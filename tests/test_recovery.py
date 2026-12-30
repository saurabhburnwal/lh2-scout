"""Process-level recovery tests using real Postgres and isolated external boundaries.

The only provider input is fixture A from TEST-CASES.md. File-backed Sheet cells
and an append-only transport journal survive os._exit and fresh Python interpreters.
"""

import hashlib
import json
import multiprocessing
import os
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import httpx
import pytest
from psycopg.conninfo import make_conninfo

from scout.admission import Clock
from scout.db import connect
from scout.discovery import canonical_domain
from scout.sheets import Row, SheetError
from scout.worker import run

_CASES = Path(__file__).resolve().parents[1].joinpath("TEST-CASES.md").read_text()
_COMPANY, _MIXED, _ = re.findall(r"\x60{3}json\n(.*?)\x60{3}", _CASES, re.DOTALL)
_FIXTURE = json.loads(_COMPANY)
_WINNER = json.loads(_MIXED)["opportunities"][1]
# Reserved domain under a real public suffix, so worker canonicalization is exercised.
_DOMAIN = _FIXTURE["domain"] + ".com"
_SPAWN = multiprocessing.get_context("spawn")


def _row(company=_FIXTURE["company"], domain=_DOMAIN):
    return Row(str(uuid4()), company, domain)


def _read_log(folder, name):
    log = folder / name
    return log.read_text().splitlines() if log.exists() else []


def _log(folder, name, value):
    with (folder / name).open("a") as log:
        log.write(value + "\n")


def _result(folder, row):
    return json.loads((folder / f"{row.uid}.cells").read_text())


def _discover(company, domain):
    evidence = []
    for row in _FIXTURE["evidence"]:
        publisher = domain if row["source_group"] == "vendor" else "lab.example.org"
        evidence.append(
            {
                **row,
                "url": f"https://{publisher}/{row['id']}",
                "publisher": publisher,
                "page_text": row["passage"],
                "fetched_at": datetime.now(UTC).isoformat(),
                "content_hash": hashlib.sha256(row["passage"].encode()).hexdigest(),
                "interaction": "Clicked fixture details" if row["method"] == "playwright" else None,
            }
        )
    if company == "Timed out":
        raise TimeoutError("Fixture site timeout")
    if company == "Search limited":
        return {
            "domain": domain,
            "evidence": [],
            "status": "COLLECTION_INCOMPLETE",
            "reason": "Search HTTP 429",
        }
    if company == "Collision":
        return {
            "domain": "",
            "evidence": [],
            "status": "NEEDS_IDENTITY",
            "reason": "Provide a domain.",
        }
    if company == "Login barrier":
        return {
            "domain": domain,
            "evidence": [],
            "status": "COLLECTION_INCOMPLETE",
            "reason": "Login required",
        }
    # Deliberately mislabel incomplete observations to probe the worker's own gate.
    if company == "HTTP only":
        evidence = [e for e in evidence if e["method"] != "playwright"]
    if company == "Reposted only":
        evidence = [evidence[0], evidence[4]]
    return {"domain": domain, "evidence": evidence, "status": "ELIGIBLE", "reason": ""}


def _scan(folder, rows, run_id, action="ok", trigger="schedule", entered=None, release=None):
    """Run in a fresh interpreter. No monkeypatch or worker state is inherited."""

    os.environ["DATABASE_URL"] = make_conninfo(
        os.environ["DATABASE_URL"], application_name=f"fixture-{os.getpid()}"
    )

    class Sheet:
        def read(self):
            return rows

        def write(self, row, values):
            if row not in rows or len(values) != 10:
                raise ValueError("Unexpected write target or shape")
            _log(folder, "writes", row.uid)
            if values[0] == "COMPLETE":
                # Observe the committed assessment before acknowledging the Sheet.
                with connect() as db:
                    saved = db.execute(
                        """SELECT a.status, jsonb_array_length(a.opportunities) AS n, s.state
                        FROM assessments a JOIN sheet_rows s USING(research_key) WHERE s.uid=%s""",
                        (row.uid,),
                    ).fetchone()
                _log(folder, "commits", json.dumps(saved, sort_keys=True))
                if action == "reject_write":
                    raise SheetError("Fixture write failed")
                if action == "die_before_write":
                    os._exit(71)
            tmp = folder / f"{row.uid}.{run_id}.tmp"
            tmp.write_text(json.dumps(values))
            tmp.replace(folder / f"{row.uid}.cells")
            if action == "die_after_write":
                os._exit(72)
            if action == "lost_ack":
                raise SheetError("Fixture acknowledgement lost")
            return True

    class OutageClock(Clock):
        # Keep the two spent failures scenario by spacing them across two windows.
        elapsed = timedelta()

        def now(self):
            return datetime.now(UTC) + self.elapsed

    clock = OutageClock()

    def discover(company, website, country, *, retry):
        if action == "outage" and len(_read_log(folder, "lookups")) == 1:
            clock.elapsed += timedelta(seconds=121)
        domain = canonical_domain(website)
        _log(folder, "lookups", domain)
        return _discover(company, domain)

    def transport(request):
        packet = json.loads(json.loads(request.content)["contents"][0]["parts"][0]["text"])
        domain = packet["identity"]["domain"]
        _log(folder, "outbound", domain)
        with connect() as db:
            reserved = db.execute(
                """SELECT m.requests, m.state, m.owner FROM model_attempts m
                   JOIN assessments a USING(research_key) WHERE a.domain=%s""",
                (domain,),
            ).fetchone()
        _log(folder, "reservations", json.dumps(reserved))
        if action == "overlap":
            entered.set()
            if not release.wait(20):
                raise TimeoutError("Competing process did not start")
        if action == "die_in_transport":
            os._exit(70)
        if action == "timeout":
            raise httpx.ReadTimeout("Fixture response lost", request=request)
        if action == "outage":
            return httpx.Response(503)
        if action == "quota" and len(_read_log(folder, "outbound")) == 1:
            return httpx.Response(429, headers={"x-request-id": "fixture-rate-limit"})
        return httpx.Response(
            200,
            json={
                "responseId": f"fixture-{run_id}",
                "candidates": [{"content": {"parts": [{"text": _MIXED}]}}],
            },
        )

    if action == "die_after_response":
        # Observe the actual parser call without replacing validation or storage.
        import sys

        from scout.judge import parse

        def stop_before_validation(frame, event, _arg):
            if event == "call" and frame.f_code is parse.__code__:
                os._exit(73)

        sys.setprofile(stop_before_validation)

    run(
        Sheet(),
        run_id,
        trigger,
        discover=discover,
        transport=httpx.MockTransport(transport),
        clock=clock,
    )


def _start(*args, **kwargs):
    process = _SPAWN.Process(target=_scan, args=args, kwargs=kwargs)
    process.start()
    return process


def _finish(process, expected=0):
    process.join(25)
    if process.is_alive():
        process.kill()
        process.join()
        pytest.fail("Worker exceeded bounded wait")
    assert process.exitcode == expected


def _run(database, folder, rows, run_id, action="ok", *, exitcode=0):
    _finish(_start(folder, rows, run_id, action), exitcode)
    current = database.execute("SELECT * FROM runs WHERE id=%s", (run_id,)).fetchone()
    if not exitcode:
        assert current["status"] == "complete" and current["ended_at"]
    return current


def _accounting(db, folder, expected):
    observed = _read_log(folder, "outbound")
    assert observed == expected
    assert db.execute("SELECT coalesce(sum(requests),0) n FROM model_attempts").fetchone()[
        "n"
    ] == len(observed)
    assert db.execute("SELECT sum(model_calls) n FROM runs").fetchone()["n"] == len(observed)
    reservations = [json.loads(row) for row in _read_log(folder, "reservations")]
    assert len(reservations) == len(observed)
    assert all(
        m["requests"] == 1 and m["state"] == "DISPATCHED" and m["owner"] for m in reservations
    )


def _winner(folder, row):
    cells = _result(folder, row)
    assert cells[:5] == ["COMPLETE", "PRIORITIZE", "HIGH", _WINNER["dataset"], 3]
    assert cells[7] == _WINNER["follow_up"]
    return cells[8]


@pytest.mark.parametrize(("action", "exitcode"), [("die_in_transport", 70), ("timeout", 0)])
def test_c10_ambiguous_after_dispatch_is_frozen(database, tmp_path, action, exitcode):
    row = _row()
    _run(database, tmp_path, [row], "first", action, exitcode=exitcode)
    _accounting(database, tmp_path, [_DOMAIN])
    retry = _run(database, tmp_path, [row], "restart")
    assert retry["model_calls"] == 0
    assert _result(tmp_path, row)[:5] == ["UNCERTAIN", "", "", "", 0]
    attempt = database.execute("SELECT * FROM model_attempts").fetchone()
    assert attempt["state"] == "UNCERTAIN"
    assert attempt["received_at"] is None and attempt["payload"] is None
    _accounting(database, tmp_path, [_DOMAIN])


def test_v07_saved_raw_response_is_revalidated_after_crash(database, tmp_path):
    row = _row()
    _run(database, tmp_path, [row], "first", "die_after_response", exitcode=73)
    attempt = database.execute("SELECT * FROM model_attempts").fetchone()
    assert attempt["state"] == "RECEIVED" and attempt["payload"] == _MIXED
    assert (
        database.execute("SELECT opportunities FROM assessments").fetchone()["opportunities"] == []
    )
    retry = _run(database, tmp_path, [row], "restart")
    assert retry["model_calls"] == 0 and retry["synced"] == 1
    assert database.execute("SELECT state FROM model_attempts").fetchone()["state"] == "VALIDATED"
    _winner(tmp_path, row)
    _accounting(database, tmp_path, [_DOMAIN])


def test_c12_isolated_faults_then_pending_write(database, tmp_path):
    broken = _row("Timed out", "timeout.example.org")
    rate = _row("Search limited", "quota.example.org")
    login = _row("Login barrier", "login.example.org")
    collision = _row("Collision", "")
    good = _row()
    rows = [broken, rate, collision, login, good]
    first = _run(database, tmp_path, rows, "first", "reject_write")
    assert first["synced"] == 4 and first["failed"] == 4 and first["model_calls"] == 1
    assert _result(tmp_path, broken)[0] == "COLLECTION_INCOMPLETE"
    assert "429" in _result(tmp_path, rate)[5]
    assert "Login" in _result(tmp_path, login)[5]
    assert _result(tmp_path, collision)[0] == "NEEDS_IDENTITY"
    assert not (tmp_path / f"{good.uid}.cells").exists()
    assert (
        database.execute("SELECT count(*) n FROM assessments WHERE next_retry > now()").fetchone()[
            "n"
        ]
        == 3
    )
    assert database.execute(
        "SELECT state, attempts FROM sheet_rows WHERE uid=%s AND next_retry>now()", (good.uid,)
    ).fetchone() == {"state": "pending", "attempts": 1}
    waiting = _run(database, tmp_path, rows, "early")
    assert waiting["skipped"] == len(rows)
    assert len(_read_log(tmp_path, "writes")) == len(rows)
    database.execute(
        "UPDATE sheet_rows SET next_retry=now() - interval '1 second' WHERE uid=%s", (good.uid,)
    )
    retry = _run(database, tmp_path, rows, "restart")
    assert retry["synced"] == 1 and retry["skipped"] == 4 and retry["model_calls"] == 0
    assert len(_read_log(tmp_path, "lookups")) == len(rows)
    _winner(tmp_path, good)
    _accounting(database, tmp_path, [_DOMAIN])


@pytest.mark.parametrize(
    ("action", "exitcode", "written"),
    [("die_before_write", 71, False), ("die_after_write", 72, True), ("lost_ack", 0, True)],
)
def test_v07_sync_after_interruption(database, tmp_path, action, exitcode, written):
    row = _row()
    _run(database, tmp_path, [row], "first", action, exitcode=exitcode)
    assert json.loads(_read_log(tmp_path, "commits")[0]) == {
        "status": "COMPLETE",
        "n": 3,
        "state": "pending",
    }
    assert bool(list(tmp_path.glob("*.cells"))) == written
    previous = _result(tmp_path, row) if written else None
    saved = database.execute("SELECT * FROM assessments").fetchall()
    sources = database.execute("SELECT * FROM evidence ORDER BY id").fetchall()
    assert len(saved) == 1 and len(sources) == len(_FIXTURE["evidence"])
    assert database.execute("SELECT state FROM sheet_rows").fetchone()["state"] == "pending"
    database.execute("UPDATE sheet_rows SET next_retry = now() - interval '1 second'")
    restart = _run(database, tmp_path, [row], "restart")
    assert restart["model_calls"] == 0 and restart["synced"] == 1
    assert database.execute("SELECT * FROM assessments").fetchall() == saved
    assert database.execute("SELECT * FROM evidence ORDER BY id").fetchall() == sources
    assert database.execute("SELECT state FROM sheet_rows").fetchall() == [{"state": "synced"}]
    assert len(list(tmp_path.glob("*.cells"))) == 1
    if previous:
        assert _result(tmp_path, row) == previous
    _winner(tmp_path, row)
    assert _read_log(tmp_path, "lookups") == [_DOMAIN]
    _accounting(database, tmp_path, [_DOMAIN])


def test_c13_provider_429_no_automatic_retry(database, tmp_path):
    failed, good = _row(), _row("Different fictional", "second.example.org")
    rows = [failed, good]
    first = _run(database, tmp_path, rows, "first", "quota")
    assert first["model_calls"] == 2 and first["failed"] == 1
    assert _result(tmp_path, failed)[:5] == ["PROVIDER_ERROR", "", "", "", 0]
    assert "429" in _result(tmp_path, failed)[5]
    _winner(tmp_path, good)
    retry = _run(database, tmp_path, rows, "restart")
    assert retry["model_calls"] == 0 and retry["skipped"] == 2
    assert (
        database.execute(
            "SELECT provider_id FROM model_attempts WHERE state='PROVIDER_ERROR'"
        ).fetchone()["provider_id"]
        == "fixture-rate-limit"
    )
    _accounting(database, tmp_path, [_DOMAIN, good.website])


def test_c14_ineligible_inputs_do_not_dispatch(database, tmp_path):
    rows = [
        _row("Collision", ""),
        _row("HTTP only", "static.example.org"),
        _row("Reposted only", "copies.example.org"),
        _row("Missing identity", ""),
    ]
    result = _run(database, tmp_path, rows, "first")
    assert result["synced"] == 4 and result["model_calls"] == 0
    statuses = [
        "NEEDS_IDENTITY",
        "COLLECTION_INCOMPLETE",
        "INSUFFICIENT_EVIDENCE",
        "NEEDS_IDENTITY",
    ]
    for row, status in zip(rows, statuses, strict=True):
        cells = _result(tmp_path, row)
        assert cells[0] == status and cells[4] == 0 and cells[5] and cells[7]
        assert cells[1] not in ("PRIORITIZE", "INVESTIGATE", "DEPRIORITIZE")
    assert database.execute("SELECT * FROM model_attempts").fetchall() == []
    _accounting(database, tmp_path, [])


def test_v05_two_fresh_companies_and_cosmetic_rerun(database, tmp_path):
    one, two = _row(), _row("Different fictional", "second.example.org")
    first = _run(database, tmp_path, [one, two], "first")
    assert first["model_calls"] == 2 and first["opportunities"] == 6
    assert _winner(tmp_path, one) != _winner(tmp_path, two)
    before = database.execute("SELECT * FROM assessments ORDER BY domain").fetchall()
    assert len(before) == 2
    for item in before:
        row = database.execute(
            "SELECT url FROM evidence WHERE research_key=%s AND id='E01'", (item["research_key"],)
        ).fetchone()
        assert row["url"] == f"https://{item['domain']}/E01"
    cosmetic = replace(
        one, company=one.company.upper(), website="https://www." + _DOMAIN.upper() + "/"
    )
    rerun = _run(database, tmp_path, [cosmetic, two], "cached")
    assert rerun["skipped"] == 2 and rerun["model_calls"] == 0
    assert database.execute("SELECT * FROM assessments ORDER BY domain").fetchall() == before
    assert _read_log(tmp_path, "lookups") == [_DOMAIN, two.website]
    _accounting(database, tmp_path, [_DOMAIN, two.website])


def test_v07_changed_official_domain_replaces_mapping(database, tmp_path):
    row = _row()
    _run(database, tmp_path, [row], "first")
    previous = _winner(tmp_path, row)
    edited = replace(row, website="renamed.example.org")
    second = _run(database, tmp_path, [edited], "changed")
    assert second["model_calls"] == 1
    assert _winner(tmp_path, edited) != previous
    assert edited.website in _result(tmp_path, edited)[6]
    assert database.execute(
        "SELECT domain FROM assessments JOIN sheet_rows USING(research_key)"
    ).fetchall() == [{"domain": edited.website}]
    assert _read_log(tmp_path, "lookups") == [_DOMAIN, edited.website]
    _accounting(database, tmp_path, [_DOMAIN, edited.website])


@pytest.mark.parametrize("alias", [False, True], ids=["identical", "same-verified-domain"])
def test_v05_overlapping_workers_with_duplicate_rows(database, tmp_path, alias):
    rows = [_row(), _row("Juniper Testworks Inc (fictional)") if alias else _row()]
    entered, release = _SPAWN.Event(), _SPAWN.Event()
    owner = _start(tmp_path, rows, "scheduled", "overlap", entered=entered, release=release)
    contender = None
    try:
        assert entered.wait(15), "First process never entered the HTTP transport"
        contender = _start(tmp_path, rows[::-1], "manual", trigger="workflow_dispatch")
        # Wait for observed lock contention while the first outbound call is in flight.
        deadline = monotonic() + 12
        while monotonic() < deadline:
            waiting = database.execute(
                """SELECT count(*) n FROM pg_locks l JOIN pg_stat_activity a USING(pid)
                   WHERE locktype='advisory' AND NOT granted AND a.application_name=%s""",
                (f"fixture-{contender.pid}",),
            ).fetchone()["n"]
            if waiting:
                break
            sleep(0.02)
        assert waiting, "No overlapping lock wait was observed"
        _accounting(database, tmp_path, [_DOMAIN])
    finally:
        release.set()
        _finish(owner)
        if contender:
            _finish(contender)
    assert _winner(tmp_path, rows[0]) == _winner(tmp_path, rows[1])
    assert database.execute("SELECT count(*) n FROM assessments").fetchone()["n"] == 1
    assert (
        database.execute("SELECT count(*) n FROM sheet_rows WHERE state='synced'").fetchone()["n"]
        == 2
    )
    assert database.execute("SELECT owner, requests FROM model_attempts").fetchall() == [
        {"owner": "scheduled", "requests": 1}
    ]
    stats = database.execute("SELECT * FROM runs").fetchall()
    assert {r["trigger"] for r in stats} == {"schedule", "workflow_dispatch"}
    assert sum(r["failed"] for r in stats) == 0
    assert sum(r["synced"] for r in stats) == 2
    assert sum(r["skipped"] for r in stats) == 2
    _accounting(database, tmp_path, [_DOMAIN])
