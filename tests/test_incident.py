"""Offline incident replay through the worker, its database and the real HTTP boundary."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from uuid import uuid4

import httpx
import pytest
import test_discovery
from assessment_cases import ABSTENTION, ABSTENTION_PASSAGES
from fastapi.testclient import TestClient
from test_discovery import BODY, BUTTON, HOME, OTHER, REVEAL, TITLE, Document
from test_recovery import _MIXED, _discover, _row

from scout import discovery, worker
from scout.sheets import SheetError
from scout.web import app

sites = test_discovery.sites
PAIR = json.loads(_MIXED)
PAIR["opportunities"] = PAIR["opportunities"][1:]


class Harness:
    def __init__(self, *rows):
        self.rows = list(rows)
        self.calls = []
        self.writes = []
        self.retries = []
        self.reject = False
        self.answers = {}

    def read(self):
        return self.rows

    def write(self, row, cells):
        if self.reject:
            raise SheetError("private-write-error")
        self.writes.append((row.uid, cells))
        return True

    def send(self, request):
        packet = json.loads(json.loads(request.content)["contents"][0]["parts"][0]["text"])
        self.calls.append(packet)
        domain = packet["identity"]["domain"]
        response = self.answers.get(domain, _MIXED)
        if isinstance(response, httpx.Response):
            return response
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": response}]}}]}
        )

    def scan(self, collect=None, **kwargs):
        def lookup(name, domain, country, *, retry=0):
            self.retries.append(retry)
            if collect:
                return collect(name, domain, country, retry=retry)
            return _discover(name, domain)

        return worker.run(
            self,
            str(uuid4()),
            "schedule",
            discover=lookup,
            transport=httpx.MockTransport(self.send),
            **kwargs,
        )


def counters(run):
    return tuple(
        run[k] for k in ("new_rows", "synced", "skipped", "failed", "model_calls", "opportunities")
    )


def events(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_worker_passes_persisted_failures_even_on_legacy_rows(database):
    h = Harness(_row("Login barrier", "closed.org"))
    h.scan()
    database.execute("UPDATE assessments SET failures=5,collection='{}',next_retry=now()")
    h.scan()
    assert h.retries == [0, 5]
    record = database.execute(
        "SELECT failures,extract(epoch from next_retry-now()) delay FROM assessments"
    ).fetchone()
    assert record["failures"] == 6 and 19190 < record["delay"] <= 19200
    assert not h.calls


def test_private_fields_never_enter_row_events(database, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    h = Harness(_row("PrivateName", "private.org"))
    h.answers["private.org"] = httpx.Response(
        503, headers={"x-request-id": "private-id", "Retry-After": "90"}, content=b"private-body"
    )
    run = h.scan()
    lines = events(capsys)
    assert len(lines) == 1
    e = lines[0]
    assert e["run_id"] == run["id"] and e["revision"] == "a" * 40
    assert e["stage"] == "response" and e["reason_code"] == "provider_unavailable"
    assert e["provider_status"] == 503 and e["model_attempts"] == 1
    assert e["evidence"] == {"http": 4, "playwright": 1} and e["retry_index"] == 0
    assert e["sync"] == "synced" and e["collection"] == "fresh" and e["cooldown_until"]
    h.scan()
    (skipped,) = events(capsys)
    assert skipped["correlation_id"] == e["correlation_id"] and skipped["model_attempts"] == 0
    assert skipped["sync"] == "skipped" and skipped["skip_reason"] == "retry_backoff"
    text = json.dumps([e, skipped]).lower()
    assert all(
        s not in text
        for s in (
            "private",
            "fixture-sheet",
            h.rows[0].uid,
            "http://",
            "https://",
            "sandbox records",
        )
    )


def guide_site(sites):
    failed = "https://docs.juniper-testworks.com/guide/logs"
    guide = HOME + "docs/exports"
    sites.leads = [failed, OTHER]
    sites.docs[HOME] = TITLE + BODY + f'<a href="{guide}">Workflow documentation</a>'
    sites.docs[failed] = Document(failed, b"", "text/html", 302, "/unavailable")
    end = "https://docs.juniper-testworks.com/unavailable"
    sites.docs[end] = Document(end, b"", "text/html", 404)
    sites.docs[guide] = TITLE + "<main></main>" + BUTTON
    return failed, end, guide


def test_real_browser_rotation_sync_and_history(sites, database, monkeypatch, capsys):
    failed, end, guide = guide_site(sites)
    with monkeypatch.context() as offline:
        offline.delenv("TAVILY_API_KEY")
        direct = discovery.discover("Juniper Testworks", HOME)
    assert direct["status"] == "ELIGIBLE" and direct["evidence"][0]["url"] == guide
    assert (direct["searches"], direct["browser_visits"], direct["visits"]) == (0, 1, 2)
    sites.visits.clear()
    h = Harness(_row("Juniper Testworks", HOME))
    h.answers["juniper-testworks.com"] = json.dumps(PAIR)
    first = h.scan(discovery.discover)
    assert counters(first) == (1, 1, 0, 1, 0, 0) and not h.calls
    assert sites.visits[:3] == [HOME, failed, end]
    old = database.execute("SELECT * FROM assessments").fetchone()
    diag = old["collection"]
    assert (diag["searches"], diag["browser_visits"], diag["visits"]) == (3, 2, 7)
    assert "Browser navigation failed" in diag["failures"]
    assert database.execute("SELECT count(*) n FROM model_attempts").fetchone()["n"] == 0
    assert counters(h.scan(discovery.discover)) == (0, 0, 1, 0, 0, 0)
    assert h.retries == [0]
    database.execute("UPDATE assessments SET next_retry=now()")
    sites.visits.clear()
    h.reject = True
    retry = h.scan(discovery.discover)
    assert h.retries == [0, 1]
    assert sites.visits[:2] == [HOME, guide] and len(sites.queries) == 6
    assert counters(retry) == (1, 0, 0, 1, 1, 2)
    assert len(h.calls) == 1 and h.calls[0]["evidence"][0]["method"] == "playwright"
    new = database.execute(
        "SELECT a.* FROM assessments a JOIN sheet_rows s USING(research_key) WHERE s.uid=%s",
        (h.rows[0].uid,),
    ).fetchone()
    assert new["id"] != old["id"] and new["status"] == "COMPLETE"
    assert new["collection"]["browser_visits"] == 1 and new["collection"]["visits"] == 5
    click = worker.sources(database, new["research_key"])[0]
    assert (click["id"], click["passage"], click["url"], click["source_group"]) == (
        "E01",
        REVEAL,
        guide,
        "juniper-testworks.com",
    )
    assert click["interaction"] == "Clicked “Expand workflow details”"
    logs = events(capsys)
    assert [x["collection"] for x in logs] == ["fresh", "cached", "recollection"]
    assert logs[0]["reason_code"] == "browser_navigation_failed"
    assert logs[2]["evidence"] == {"playwright": 1, "http": 2}
    assert logs[1]["skip_reason"] == "collection_backoff" and logs[1]["next_eligible"]
    assert logs[2]["sync"] == "pending" and logs[2]["retry_index"] == 1
    with TestClient(app) as client:
        data = client.get("/companies").json()
        assert [r["id"] for r in data["companies"]] == [str(new["id"])]
        assert client.get(f"/companies/{old['id']}").json()["scope"] == "historical"
        detail = client.get(f"/companies/{new['id']}").json()
        assert detail["scope"] == "current" and len(detail["opportunities"]) == 2
    h.reject = False
    assert h.scan(discovery.discover)["skipped"] == 1
    database.execute("UPDATE sheet_rows SET next_retry=now()")
    assert counters(h.scan(discovery.discover)) == (0, 1, 0, 0, 0, 0)
    assert counters(h.scan(discovery.discover)) == (0, 0, 1, 0, 0, 0)
    assert len(h.writes) == 2 and len(h.calls) == 1 and h.retries == [0, 1]
    assert h.writes[-1][1][8].endswith(str(new["id"]))


def test_retries_reach_fifth_document_without_repeating_static_sources(sites, database):
    sites.docs[HOME] = TITLE + BODY
    sites.leads = [HOME + f"docs/logs-{i}" for i in range(5)]
    for url in sites.leads:
        sites.docs[url] = TITLE + BODY
    sites.docs[sites.leads[-1]] = TITLE + "<main></main>" + BUTTON
    h = Harness(_row("Juniper Testworks", HOME))
    h.answers["juniper-testworks.com"] = json.dumps(
        dict(
            PAIR,
            opportunities=[
                dict(PAIR["opportunities"][0], facts=PAIR["opportunities"][0]["facts"][:1])
            ],
        )
    )
    for _ in range(3):
        result = worker.run(h, str(uuid4()), "schedule", transport=httpx.MockTransport(h.send))
        database.execute("UPDATE assessments SET next_retry=now() WHERE next_retry IS NOT NULL")
    assert result["opportunities"] == len(h.calls) == 1
    history = database.execute(
        "SELECT diagnostics FROM collection_history ORDER BY collected_at"
    ).fetchall()
    assert [r["diagnostics"]["browser_visits"] for r in history] == [2, 2, 1]
    assert all(
        r["diagnostics"]["visits"] <= 8 and r["diagnostics"]["searches"] <= 4 for r in history
    )


def test_unresolved_to_existing_key_reuses_verified_result(database):
    a, b = _row("Login barrier", "reuse.org"), _row("Alias", "reuse.org")
    h = Harness(a, b)
    assert h.scan()["model_calls"] == 1
    old = database.execute(
        "SELECT id FROM assessments WHERE status='COLLECTION_INCOMPLETE'"
    ).fetchone()["id"]
    database.execute("UPDATE assessments SET next_retry=now() WHERE id=%s", (old,))
    result = h.scan(lambda name, domain, country, *, retry: _discover("Resolved", domain))
    assert h.retries == [0, 0, 1] and result["model_calls"] == 0 and len(h.calls) == 1
    assert h.writes[-1][0] == a.uid and h.writes[-1][1] == h.writes[1][1]
    assert (
        database.execute("SELECT count(distinct research_key) n FROM sheet_rows").fetchone()["n"]
        == 1
    )
    with TestClient(app) as client:
        data = client.get("/companies").json()
        assert len(data["companies"]) == 1 and data["sheet_row_count"] == 2
        assert client.get(f"/companies/{old}").json()["scope"] == "historical"


def test_search_unavailable_respects_long_source_hint(database, sites, monkeypatch):
    def unavailable(*args, **kwargs):
        return httpx.Response(503, headers={"Retry-After": "1800"})

    monkeypatch.setattr(httpx, "post", unavailable)
    h = Harness(_row("Unknown fixture", ""))
    assert h.scan(discovery.discover)["failed"] == 1
    remaining = database.execute(
        "SELECT extract(epoch from next_retry-now()) s FROM assessments"
    ).fetchone()["s"]
    assert 1790 < remaining <= 1800
    assert h.scan(discovery.discover)["skipped"] == 1
    assert h.retries == [0] and not h.calls


def test_injected_type_error_is_not_retried(database, capsys):
    h = Harness(_row())

    def broken(*args, **kwargs):
        raise TypeError("untrusted failure")

    assert h.scan(broken)["failed"] == 1
    assert h.retries == [0] and not h.calls
    (event,) = events(capsys)
    assert event["reason_code"] == "collection_error" and "untrusted" not in json.dumps(event)


def test_diagnostic_status_and_sync_are_independent(database, capsys, monkeypatch):
    h = Harness(_row())
    h.answers[h.rows[0].website] = httpx.Response(403)
    h.scan()
    h.rows = [_row("Invalid", "invalid.org")]
    h.answers["invalid.org"] = "{"
    h.scan()
    h.rows = [_row("Transport", "timeout.org")]

    def timeout(request):
        raise httpx.ReadTimeout("private timeout", request=request)

    original = h.send
    h.send = timeout
    h.scan()
    h.send = original
    monkeypatch.setenv("GEMINI_MODEL", "bad/model")
    h.rows = [_row("Preflight", "preflight.org")]
    h.scan()
    output = events(capsys)
    assert [(x["reason_code"], x["provider_status"], x["model_attempts"]) for x in output] == [
        ("provider_rejected", 403, 1),
        ("invalid_output", 200, 1),
        ("uncertain", None, 1),
        ("pre_dispatch", None, 0),
    ]
    assert all(x["sync"] == "synced" for x in output)
    assert "private" not in json.dumps(output)
    assert database.execute("SELECT sum(requests) n FROM model_attempts").fetchone()["n"] == 3


def test_discovery_dns_fixture_keeps_local_database_on_loopback(sites):
    import ipaddress
    import socket

    addresses = socket.getaddrinfo("localhost", 5432, type=socket.SOCK_STREAM)
    assert addresses and all(ipaddress.ip_address(row[4][0]).is_loopback for row in addresses)


def test_first_503_configured_cooldown_then_real_pending_probe(database, monkeypatch, capsys):
    monkeypatch.setenv("SCOUT_COOLDOWN_SECONDS", "60")
    first, pending = _row(), _row("Other", "other.org")
    sheet = Harness(first, pending)
    sheet.answers[first.website] = httpx.Response(503)
    result = sheet.scan()
    assert result["deferred"] == result["failed"] == 1
    assert result["model_calls"] == len(sheet.calls) == 1
    assert database.execute("SELECT count(*) n FROM model_attempts").fetchone()["n"] == 1
    failed, deferred = events(capsys)
    assert failed["cooldown_until"] == deferred["next_eligible"]
    assert deferred["stage"] == "admission" and deferred["model_attempts"] == 0
    wait = database.execute(
        "SELECT extract(epoch FROM next_eligible-now()) s FROM provider_health"
    ).fetchone()["s"]
    assert 45 < wait <= 60
    assert sheet.scan()["skipped"] == 2 and len(sheet.calls) == 1
    database.execute("UPDATE provider_health SET next_eligible=now()")
    database.execute("UPDATE assessments SET next_retry=now() WHERE status='DEFERRED'")
    assert sheet.scan()["opportunities"] == 3
    assert [x["identity"]["domain"] for x in sheet.calls] == [first.website, pending.website]
    assert sheet.retries == [0, 0] and len(sheet.writes) == 3
    assert database.execute("SELECT streak,next_eligible FROM provider_health").fetchone() == {
        "streak": 0,
        "next_eligible": None,
    }


def test_static_browser_and_source_wait(sites, database, capsys):
    sites.docs[HOME] = TITLE + BODY
    url = HOME + "docs/records"
    sites.leads = [url]
    sites.docs[url] = Document(url, b"", "text/html", 429, retry_after="2400")
    sheet = Harness(_row("Juniper Testworks", HOME))
    for index in range(3):
        assert sheet.scan(discovery.discover)["failed"] == 1
        if index < 2:
            wait = database.execute(
                "SELECT extract(epoch FROM next_retry-now()) s FROM assessments"
            ).fetchone()["s"]
            assert 2390 < wait <= 2400
            assert sheet.scan(discovery.discover)["skipped"] == 1
            database.execute("UPDATE assessments SET next_retry=now()")
    assert sheet.scan(discovery.discover)["skipped"] == 1
    assert sheet.retries == [0, 1, 2] and len(sites.queries) == 9 and not sheet.calls
    assert database.execute("SELECT * FROM model_attempts").fetchall() == []
    assert events(capsys)[-1]["skip_reason"] == "collection_paused"


def incident():
    """This same fixture also runs on the archived incident worker without a clock."""
    h = Harness(*[_row("Collision", f"old{i}.org") for i in range(6)])
    assert h.scan()["synced"] == 6
    h.writes.clear()
    rows = [_row(str(i), f"product{i}.org") for i in range(5)]
    h.rows.extend(rows)
    h.answers = {
        rows[0].website: httpx.Response(503),
        rows[1].website: httpx.Response(503),
        rows[3].website: ABSTENTION,
        rows[4].website: json.dumps(PAIR),
    }

    def collect(name, domain, country, *, retry):
        if domain == rows[2].website:
            return _discover("HTTP only", domain)
        data = _discover(name, domain)
        if domain == rows[3].website:
            data["evidence"] = data["evidence"][:2]
            for index, passage in enumerate(ABSTENTION_PASSAGES):
                data["evidence"][index].update(
                    id=f"E{index + 11}",
                    passage=passage,
                    page_text=passage,
                    content_hash=hashlib.sha256(passage.encode()).hexdigest(),
                )
        return data

    return h, collect


def test_historical_mix_before_upgrade(empty_database, capsys):
    from test_upgrade import original_schema

    original_schema(empty_database)
    sheet, collect = incident()
    assert counters(sheet.scan(collect)) == (5, 5, 6, 3, 4, 2)
    assert [row[0] for _, row in sheet.writes] == [
        "PROVIDER_ERROR",
        "PROVIDER_ERROR",
        "COLLECTION_INCOMPLETE",
        "INSUFFICIENT_EVIDENCE",
        "COMPLETE",
    ]
    assert counters(sheet.scan(collect)) == (0, 0, 11, 0, 0, 0)
    assert len(sheet.calls) == 4 and len(sheet.writes) == 5
    attempted = [e for e in events(capsys) if e["model_attempts"]]
    assert [e["stage"] for e in attempted] == ["response", "response", "validated", "validated"]


def test_mitigated_mix_default_threshold(database, capsys):
    sheet, collect = incident()
    events(capsys)
    result = sheet.scan(collect)
    assert counters(result) == (5, 5, 6, 3, 2, 0) and result["deferred"] == 2
    output = events(capsys)
    assert len(output) == 11 and sum(x["model_attempts"] for x in output) == 2
    assert counters(sheet.scan(collect)) == (0, 0, 11, 0, 0, 0)
    database.execute("UPDATE provider_health SET next_eligible=now()")
    database.execute("UPDATE assessments SET next_retry=now() WHERE status='DEFERRED'")
    assert counters(sheet.scan(collect)) == (0, 2, 9, 0, 2, 2)
    assert any(x["reason_code"] == "abstention" for x in events(capsys))
    assert [row[0] for _, row in sheet.writes[-2:]] == ["INSUFFICIENT_EVIDENCE", "COMPLETE"]
    assert sheet.writes[-1][1][4] == 2 and len(sheet.calls) == 4
    assert counters(sheet.scan(collect)) == (0, 0, 11, 0, 0, 0)


def test_due_duplicate_after_worker_restart_and_receipt_crash(database, tmp_path, monkeypatch):
    from dataclasses import replace

    from test_recovery import _accounting, _read_log, _run

    monkeypatch.setenv("SCOUT_COOLDOWN_SECONDS", "120")
    a, b = _row(), _row("Other", "other.org")
    other = replace(b, uid=str(uuid4()))
    assert _run(database, tmp_path, [a], "one", "outage")["failed"] == 1
    # Independent input and Sheet locks must still honor the provider lock.
    monkeypatch.setenv("SHEET_ID", "other-fixture")
    waiting = _run(database, tmp_path, [b, other], "two")
    assert waiting["synced"] == 2 and waiting["model_calls"] == 0
    assert database.execute("SELECT count(*) n FROM model_attempts").fetchone()["n"] == 1
    assert _run(database, tmp_path, [b, other], "early")["skipped"] == 2
    _accounting(database, tmp_path, [a.website])
    database.execute("UPDATE provider_health SET next_eligible=now()")
    database.execute("UPDATE assessments SET next_retry=now() WHERE status='DEFERRED'")
    _run(database, tmp_path, [b, other], "crash", "die_after_response", exitcode=73)
    assert (
        database.execute("SELECT count(*) n FROM model_attempts WHERE state='RECEIVED'").fetchone()[
            "n"
        ]
        == 1
    )
    resumed = _run(database, tmp_path, [b, other], "restart")
    assert (resumed["model_calls"], resumed["synced"], resumed["opportunities"]) == (0, 2, 3)
    assert _run(database, tmp_path, [b, other], "cached")["skipped"] == 2
    assert len(_read_log(tmp_path, "lookups")) == 2
    assert len(_read_log(tmp_path, "writes")) == 5
    _accounting(database, tmp_path, [a.website, b.website])


def wake_deferred(db):
    """Advance only the model cooldown and unspent packets. Keep retries on hold."""
    db.execute("UPDATE provider_health SET next_eligible=now()")
    db.execute("UPDATE assessments SET next_retry=now() WHERE status='DEFERRED'")


@pytest.mark.parametrize(
    "status,hint", [(503, "90"), (429, "date"), (503, "invalid"), (503, "999999999")]
)
def test_deferred_wakes_once_with_saved_packet(status, hint, database, monkeypatch, capsys):
    from scout.recovery import report

    monkeypatch.setenv("SCOUT_COOLDOWN_SECONDS", "60")
    if hint == "date":
        hint = format_datetime(datetime.now(UTC) + timedelta(seconds=90), usegmt=True)
    a, b = _row(), _row("Other", "other.org")
    h = Harness(a, b)
    h.answers[a.website] = httpx.Response(status, headers={"Retry-After": hint})
    first = h.scan()
    assert (first["failed"], first["model_calls"], first["deferred"]) == (1, 1, 1)
    deadline = database.execute("SELECT next_eligible FROM provider_health").fetchone()[
        "next_eligible"
    ]
    saved = database.execute("SELECT * FROM assessments WHERE status='DEFERRED'").fetchone()
    assert deadline == saved["next_retry"]
    (failed,) = database.execute("SELECT received_at,retry_after FROM model_attempts").fetchall()
    wait = (deadline - failed["received_at"]).total_seconds()
    if hint == "invalid":
        assert 48 <= wait <= 60
    elif status == 429:
        assert 85 <= wait <= 91 and wait == failed["retry_after"]
    else:
        assert wait == int(hint)
    assert all(row["cooldown_until"] == deadline for row in report(database))
    packet = worker.sources(database, saved["research_key"])
    assert h.scan()["skipped"] == 2
    assert len(h.calls) == 1 and len(h.writes) == 2
    assert events(capsys)[-1]["skip_reason"] == "provider_cooldown"
    wake_deferred(database)
    result = h.scan()
    assert (result["model_calls"], result["synced"], result["opportunities"]) == (1, 1, 3)
    assert worker.sources(database, saved["research_key"]) == packet
    assert h.scan()["skipped"] == 2 and len(h.writes) == 3
    assert h.retries == [0, 0] and [c["identity"]["domain"] for c in h.calls] == [
        a.website,
        b.website,
    ]
    assert (
        database.execute("SELECT count(*) n FROM model_attempts WHERE requests=1").fetchone()["n"]
        == 2
    )
    assert database.execute("SELECT next_eligible,streak FROM provider_health").fetchone() == {
        "next_eligible": None,
        "streak": 0,
    }


def test_deferred_write_failure_does_not_hide_pending_inference(database, capsys, monkeypatch):
    monkeypatch.setenv("SCOUT_COOLDOWN_SECONDS", "120")
    a, b = _row(), _row("Other", "other.org")
    h = Harness(a)
    h.answers[a.website] = httpx.Response(503)
    assert h.scan()["failed"] == 1
    events(capsys)
    h.reject = True
    h.rows = [b]
    result = h.scan()
    assert result["deferred"] == result["failed"] == 1 and result["model_calls"] == 0
    (pending,) = events(capsys)
    assert pending["sync"] == "pending" and pending["reason_code"] == "deferred"
    assert (
        pending["sync_retry"]
        and pending["next_eligible"]
        and pending["sync_retry"] != pending["next_eligible"]
    )
    assert h.scan()["skipped"] == 1
    (waiting,) = events(capsys)
    assert waiting["skip_reason"] == "sync_backoff"
    assert waiting["sync_retry"] == pending["sync_retry"]
    assert waiting["next_eligible"] == pending["next_eligible"]
    h.reject = False
    database.execute("UPDATE sheet_rows SET next_retry=now() WHERE state='pending'")
    assert counters(h.scan()) == (0, 1, 0, 0, 0, 0)
    assert "Next eligible" in h.writes[-1][1][5]
    wake_deferred(database)
    assert counters(h.scan()) == (0, 1, 0, 0, 1, 3)
    assert len(h.calls) == 2 and len(h.retries) == 2


def test_incident_with_configured_admission(database, monkeypatch, capsys):
    monkeypatch.setenv("SCOUT_COOLDOWN_SECONDS", "120")
    h, collect = incident()
    events(capsys)
    first = h.scan(collect)
    assert counters(first) == (5, 5, 6, 2, 1, 0)
    assert first["deferred"] == 3 and len(h.calls) == 1
    log = events(capsys)
    assert len(log) == 11 and sum(x["model_attempts"] for x in log) == 1
    assert [e["outcome"] for e in log[-5:]] == [
        "PROVIDER_ERROR",
        "DEFERRED",
        "COLLECTION_INCOMPLETE",
        "DEFERRED",
        "DEFERRED",
    ]
    assert counters(h.scan(collect)) == (0, 0, 11, 0, 0, 0)
    wake_deferred(database)
    second = h.scan(collect)
    assert (second["model_calls"], second["failed"], second["deferred"]) == (1, 1, 2)
    assert second["synced"] == 1
    wake_deferred(database)
    events(capsys)
    assert counters(h.scan(collect)) == (0, 2, 9, 0, 2, 2)
    assert any(e["reason_code"] == "abstention" for e in events(capsys))
    assert [cells[0] for _, cells in h.writes[-2:]] == ["INSUFFICIENT_EVIDENCE", "COMPLETE"]
    assert h.writes[-1][1][4] == 2 and len(h.calls) == 4
    assert (
        database.execute("SELECT count(*) n FROM model_attempts WHERE requests=1").fetchone()["n"]
        == 4
    )
    assert counters(h.scan(collect)) == (0, 0, 11, 0, 0, 0)
