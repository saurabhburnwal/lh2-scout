"""Offline integration checks for durable admission, reconciliation and safe diagnostics."""

import json
import os
import subprocess
import sys
from dataclasses import replace
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from test_recovery import _MIXED, _accounting, _discover, _finish, _read_log, _row, _run, _start

from scout import worker
from scout.sheets import SheetError
from scout.web import app


class LocalSheet:
    def __init__(self, *rows):
        self.rows = list(rows)
        self.calls = []
        self.writes = []
        self.lookups = []

    def read(self):
        if self.rows is None:
            raise SheetError
        return self.rows

    def write(self, row, values):
        self.writes.append((row.uid, values[0]))
        return True

    def scan(self, *responses, trigger="schedule", collect=None):
        def send(request):
            self.calls.append(request)
            response = responses[len(self.calls) - first - 1]
            if isinstance(response, httpx.Response):
                return response
            return httpx.Response(
                200, json={"candidates": [{"content": {"parts": [{"text": response}]}}]}
            )

        def lookup(name, url, country, *, retry):
            self.lookups.append(url)
            return (collect or _discover)(name, url)

        first = len(self.calls)
        return worker.run(
            self, str(uuid4()), trigger, discover=lookup, transport=httpx.MockTransport(send)
        )


def companies():
    with TestClient(app) as client:
        return client.get("/companies").json()


def test_outage_restart_and_competing_workers(database, tmp_path):
    rows = [_row(str(i), f"service{i}.org") for i in range(3)]
    first = _run(database, tmp_path, rows, "first", "outage")
    assert (first["model_calls"], first["failed"], first["synced"]) == (2, 2, 3)
    pending = database.execute("SELECT * FROM assessments WHERE status='DEFERRED'").fetchone()
    assert pending["next_retry"] and len(worker.sources(database, pending["research_key"])) == 5
    assert _run(database, tmp_path, rows, "early")["skipped"] == 3
    _accounting(database, tmp_path, [r.website for r in rows[:2]])
    database.execute("UPDATE provider_health SET next_eligible=now()")
    database.execute("UPDATE assessments SET next_retry=now() WHERE status='DEFERRED'")
    procs = [_start(tmp_path, rows, f"due{i}") for i in range(2)]
    for proc in procs:
        _finish(proc)
    _accounting(database, tmp_path, [r.website for r in rows])
    assert len(_read_log(tmp_path, "lookups")) == 3
    assert len(_read_log(tmp_path, "writes")) == 4
    assert database.execute("SELECT streak, next_eligible FROM provider_health").fetchone() == {
        "streak": 0,
        "next_eligible": None,
    }
    assert (
        database.execute(
            "SELECT count(*) AS n FROM model_attempts WHERE http_status=503 AND elapsed_ms>=0"
        ).fetchone()["n"]
        == 2
    )


def test_retry_hint_model_scope_and_dry_run(database, monkeypatch):
    sheet = LocalSheet(_row(), _row("Two", "new.org"))
    hint = httpx.Response(429, headers={"Retry-After": "120", "x-request-id": "private-marker"})
    assert sheet.scan(hint)["model_calls"] == 1
    assert len(sheet.calls) == 1
    row = database.execute("SELECT * FROM model_attempts").fetchone()
    assert row["retry_after"] == 120 and row["provider_id"] == "private-marker"
    before = database.execute("SELECT * FROM assessments ORDER BY id").fetchall()
    output = subprocess.check_output(
        [sys.executable, "-m", "scout.recovery", "--dry-run"], text=True
    )
    assert all(
        t not in output for t in ("private-marker", os.environ["SHEET_ID"], "payload", "passage")
    )
    report = json.loads(output)
    assert sorted(r["attempts"] for r in report) == [0, 1]
    assert sum(r["additional_calls"] for r in report) == 1
    assert database.execute("SELECT * FROM assessments ORDER BY id").fetchall() == before
    monkeypatch.setenv("GEMINI_MODEL", "another")
    sheet.rows.append(_row("Three", "three.org"))
    assert sheet.scan(_MIXED)["opportunities"] == 3


def test_permanent_invalid_and_predispatch(database, monkeypatch):
    sheet = LocalSheet(_row(), _row("Two", "another.org"))
    assert sheet.scan(httpx.Response(403), "{")["failed"] == 2
    assert sheet.scan()["skipped"] == 2
    monkeypatch.setenv("GEMINI_MODEL", "bad/name")
    sheet.rows.append(_row("Three", "three.org"))
    assert sheet.scan()["model_calls"] == 0
    assert {r["category"] for r in companies()["companies"]} == {
        "provider_rejected",
        "invalid_output",
        "pre_dispatch",
    }
    assert len(sheet.calls) == 2


def test_reconcile_alias_edit_delete_failed_scope(database, monkeypatch):
    first = _row()
    alias = replace(first, uid=str(uuid4()), company="Alias")
    sheet = LocalSheet(first, alias)
    assert sheet.scan(_MIXED)["synced"] == 2
    initial = companies()
    assert initial["sheet_row_count"] == 2 and len(initial["companies"]) == 1
    old = initial["companies"][0]["id"]
    sheet.rows.reverse()
    assert sheet.scan()["skipped"] == 2
    sheet.rows = [replace(first, website="changed.org")]
    assert sheet.scan(_MIXED)["model_calls"] == 1
    assert [r["domain"] for r in companies()["companies"]] == ["changed.org"]
    with TestClient(app) as client:
        previous = client.get("/companies/" + old).json()
        assert previous["scope"] == "historical" and len(previous["evidence"]) == 5
    sheet.rows = None
    assert sheet.scan()["status"] == "failed"
    assert companies()["sheet_row_count"] == 1
    sheet.rows = [first, first]
    assert sheet.scan()["status"] == "failed"
    assert companies()["companies"][0]["domain"] == "changed.org"
    with monkeypatch.context() as other:
        other.setenv("SHEET_ID", "unrelated")
        assert companies()["companies"] == []
    sheet.rows = []
    assert sheet.scan()["status"] == "complete" and companies()["companies"] == []
    sheet.rows = [first]
    assert sheet.scan()["model_calls"] == 0
    assert companies()["companies"][0]["id"] == old


def test_collection_recovers_and_history_separates_clean_and_mixed(database):
    sheet = LocalSheet(_row())
    clean = sheet.scan(_MIXED)
    sheet.rows.append(_row("New", "fresh.org"))

    def blocked(name, url):
        return {
            "status": "COLLECTION_INCOMPLETE",
            "reason": "No new browser passage",
            "evidence": [],
            "domain": url,
            "visits": 3,
            "browser_visits": 2,
            "searches": 3,
            "stage": "browser",
        }

    mixed = sheet.scan(collect=blocked)
    assert mixed["failed"] == mixed["synced"] == 1
    data = companies()
    assert data["last_clean_schedule"]["id"] == clean["id"]
    assert data["last_completed"]["id"] == mixed["id"]
    assert data["last_completed"]["display_status"] == "Completed with issues"
    issue = next(r for r in data["companies"] if r["category"] == "collection")
    assert issue["collection"]["browser_visits"] == 2 and issue["next_eligible"]
    database.execute("UPDATE assessments SET next_retry=now() WHERE status='COLLECTION_INCOMPLETE'")
    assert sheet.scan(_MIXED, trigger="workflow_dispatch")["model_calls"] == 1
    assert sheet.scan(trigger="local")["skipped"] == 2
    data = companies()
    assert len(data["history"]) == 3 and data["last_completed"]["trigger"] == "workflow_dispatch"
    assert len(data["companies"]) == data["sheet_row_count"] == 2
    assert issue["id"] not in {r["id"] for r in data["companies"]}


def test_collection_stops_and_retains_diagnostics(database):
    sheet = LocalSheet(_row("Login barrier", "locked.org"))
    for _ in range(5):
        sheet.scan()
        database.execute("UPDATE assessments SET next_retry=now() WHERE next_retry IS NOT NULL")
    assert len(sheet.lookups) == 3 and not sheet.calls
    assert companies()["companies"][0]["next_eligible"] is None


def test_prior_long_blocked_series_still_gets_a_due_collection(database):
    sheet = LocalSheet(_row())
    assert sheet.scan(collect=lambda name, url: _discover("Login barrier", url))["model_calls"] == 0
    database.execute("UPDATE assessments SET failures=8,next_retry=now(),collection='{}'")
    assert sheet.scan(_MIXED)["model_calls"] == 1
    assert len(sheet.lookups) == 2


def test_unverified_or_noninteractive_packet_never_spends(database):
    sheet = LocalSheet(_row(), _row("Two", "two.org"))

    def collect(name, url):
        data = _discover(name, url)
        data["evidence"][0]["interaction" if url == "two.org" else "page_text"] = ""
        return data

    result = sheet.scan(_MIXED, _MIXED, collect=collect)
    assert not sheet.calls and result["model_calls"] == 0
    assert all(status == "COLLECTION_INCOMPLETE" for _, status in sheet.writes)


def test_pending_write_and_deferred_company_do_not_block_each_other(database):
    sheet = LocalSheet(_row())
    write = sheet.write

    def unavailable(*_):
        raise SheetError

    sheet.write = unavailable
    assert sheet.scan(_MIXED)["failed"] == 1
    database.execute("UPDATE sheet_rows SET next_retry=now()")
    sheet.write = write
    sheet.rows = [_row("Other", "another.org"), _row("Third", "third.org"), *sheet.rows]
    stats = sheet.scan(httpx.Response(503, headers={"Retry-After": "100"}))
    assert stats["model_calls"] == 1 and stats["synced"] == 3 and stats["deferred"] == 1
    assert len(sheet.calls) == 2 and sheet.writes[-1][1] == "COMPLETE"


def test_restored_uuid_syncs_saved_result_without_inference(database):
    row = _row()
    sheet = LocalSheet(row)
    assert sheet.scan(_MIXED)["synced"] == 1
    sheet.rows = []
    sheet.scan()
    sheet.rows = [row]
    assert sheet.scan()["synced"] == 1
    assert len(sheet.calls) == 1 and len(sheet.lookups) == 1


def test_older_prose_is_flagged_without_rewriting(database):
    sheet = LocalSheet(_row())
    sheet.scan(_MIXED)
    row = database.execute("SELECT id,opportunities FROM assessments").fetchone()
    database.execute("""UPDATE assessments SET opportunities=jsonb_set(opportunities,
        '{0,rationale}',to_jsonb('A theatrical opening with no supporting observation.'::text))""")
    with TestClient(app) as client:
        detail = client.get(f"/companies/{row['id']}").json()
    assert detail["prose_review"] == [0]
    assert (
        detail["opportunities"]
        == database.execute("SELECT opportunities FROM assessments").fetchone()["opportunities"]
    )
    assert sheet.scan()["model_calls"] == 0


def test_probe_failure_protects_remaining_pending_rows(database):
    sheet = LocalSheet(*[_row(str(i), f"vendor{i}.org") for i in range(4)])
    first = sheet.scan(httpx.Response(429, headers={"Retry-After": "30"}))
    assert first["deferred"] == 3 and len(sheet.calls) == 1
    database.execute("UPDATE provider_health SET next_eligible=now()")
    database.execute("UPDATE assessments SET next_retry=now() WHERE status='DEFERRED'")
    second = sheet.scan(httpx.Response(503))
    assert second["model_calls"] == 1 and second["deferred"] == 2
    assert len(sheet.writes) == 5  # Initial four results, then only the probe changed.
    assert second["synced"] == 1 and second["skipped"] == 3
    assert database.execute("SELECT count(*) n FROM model_attempts").fetchone()["n"] == 2
    assert sheet.scan()["skipped"] == 4 and len(sheet.lookups) == 4


def test_recovery_report_for_legacy_error_and_bad_citation(database):
    from scout.recovery import report

    response = json.loads(_MIXED)
    response["opportunities"] = response["opportunities"][2:]
    sheet = LocalSheet(_row(), _row("Second", "different.org"))
    assert sheet.scan(httpx.Response(503), json.dumps(response))["failed"] == 2
    database.execute("""UPDATE model_attempts SET http_status=NULL,error_kind='legacy',
        retry_eligible=false,next_retry=NULL WHERE state='PROVIDER_ERROR'""")
    database.execute("""UPDATE assessments SET reason='Provider HTTP 503. Review manually.',
        next_retry=NULL WHERE status='PROVIDER_ERROR'""")
    rows = report(database)
    assert {r["category"] for r in rows} == {"provider_failure", "invalid_output"}
    assert {r["http_status"] for r in rows} == {503, 200}
    assert sum(r["attempts"] for r in rows) == 2
    assert all(r["additional_calls"] == 0 and not r["retry_eligible"] for r in rows)
    assert all(r["remaining_slots"] == 2 for r in rows)
    assert len(sheet.calls) == 2 and sheet.scan()["skipped"] == 2


def test_nonretryable_provider_error_does_not_implicate_credentials(database):
    sheet = LocalSheet(_row(), _row("Second", "second.org"))
    assert sheet.scan(httpx.Response(403), _MIXED)["failed"] == 1
    assert len(sheet.calls) == 2
    assert (
        database.execute("SELECT count(*) n FROM model_attempts WHERE requests=1").fetchone()["n"]
        == 2
    )
    failure = next(r for r in companies()["companies"] if r["status"] == "PROVIDER_ERROR")
    assert "key" not in failure["reason"].lower()
