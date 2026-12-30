"""Offline incident replay through the worker, its database and the real HTTP boundary."""

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from uuid import uuid4

import httpx
import pytest
import test_discovery
from fastapi.testclient import TestClient
from test_discovery import BODY, BUTTON, HOME, OTHER, REVEAL, TITLE, Document
from test_recovery import _CASES, _MIXED, _discover, _row

from scout import discovery, worker
from scout.sheets import SheetError
from scout.web import app

sites = test_discovery.sites
ABSTAIN = re.findall(r"```json\n(.*?)```", _CASES, re.DOTALL)[2]
PAIR = json.loads(_MIXED)
PAIR["opportunities"] = PAIR["opportunities"][1:]


class Clock:
    def __init__(self):
        self.at = datetime(2031, 1, 1, tzinfo=UTC)
        self.waits = []

    def now(self):
        return self.at

    def advance(self, seconds):
        self.at += timedelta(seconds=seconds)

    def sleep(self, seconds):
        self.waits.append(seconds)
        self.advance(seconds)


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
        rows[3].website: ABSTAIN,
        rows[4].website: json.dumps(PAIR),
    }

    def collect(name, domain, country, *, retry):
        if domain == rows[2].website:
            return _discover("HTTP only", domain)
        data = _discover(name, domain)
        if domain == rows[3].website:
            data["evidence"] = data["evidence"][:2]
            for index, passage in enumerate(
                (
                    "At our showroom visitors test the devices in person. We record no demonstrations.",
                    "Trainers give oral feedback after practice. The sessions produce no logs or written evaluations.",
                )
            ):
                data["evidence"][index].update(
                    id=f"E{index + 11}",
                    passage=passage,
                    page_text=passage,
                    content_hash=hashlib.sha256(passage.encode()).hexdigest(),
                )
        return data

    return h, collect


def counters(run):
    return tuple(
        run[k] for k in ("new_rows", "synced", "skipped", "failed", "model_calls", "opportunities")
    )


def events(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_incident_with_admission(database, capsys):
    h, collect = incident()
    events(capsys)
    tick = Clock()
    first = h.scan(collect, clock=tick)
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
    assert counters(h.scan(collect, clock=tick)) == (0, 0, 11, 0, 0, 0)
    tick.advance(121)
    second = h.scan(collect, clock=tick)
    assert (second["model_calls"], second["failed"], second["deferred"]) == (1, 1, 2)
    tick.advance(241)
    events(capsys)
    third = h.scan(collect, clock=tick)
    assert counters(third) == (0, 2, 9, 0, 2, 2)
    assert any(e["reason_code"] == "abstention" for e in events(capsys))
    assert [cells[0] for _, cells in h.writes[-2:]] == ["INSUFFICIENT_EVIDENCE", "COMPLETE"]
    assert h.writes[-1][1][4] == 2 and len(h.calls) == 4
    assert (
        database.execute("SELECT count(*) n FROM model_attempts WHERE requests=1").fetchone()["n"]
        == 4
    )
    assert counters(h.scan(collect, clock=tick)) == (0, 0, 11, 0, 0, 0)


def test_unhinted_first_503_defers_before_reservation(database):
    a, b = _row(), _row("Other", "other.org")
    h = Harness(a, b)
    h.answers[a.website] = httpx.Response(503)
    result = h.scan()
    assert len(h.calls) == result["model_calls"] == 1
    assert result["deferred"] == result["failed"] == 1
    assert database.execute("SELECT requests, state FROM model_attempts").fetchall() == [
        {"requests": 1, "state": "PROVIDER_ERROR"}
    ]
    assert h.writes[1][1][0] == "DEFERRED"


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
        503, headers={"x-request-id": "private-id"}, content=b"private-body"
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
    assert skipped["sync"] == "skipped" and skipped["skip_reason"] == "already_synced"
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


def test_never_interactive_and_source_wait(sites, database, capsys):
    sites.docs[HOME] = TITLE + BODY
    url = HOME + "docs/records"
    sites.leads = [url]
    sites.docs[url] = Document(url, b"", "text/html", 429, retry_after="2400")
    h = Harness(_row("Juniper Testworks", HOME))
    tick = Clock()
    first = h.scan(discovery.discover, clock=tick)
    assert first["failed"] == 1 and not h.calls
    tick.advance(900)
    assert h.scan(discovery.discover, clock=tick)["skipped"] == 1
    assert h.retries == [0] and len(sites.queries) == 3
    tick.advance(1500)
    assert h.scan(discovery.discover, clock=tick)["failed"] == 1
    tick.advance(2400)
    assert h.scan(discovery.discover, clock=tick)["failed"] == 1
    tick.advance(86400)
    assert h.scan(discovery.discover, clock=tick)["skipped"] == 1
    assert h.retries == [0, 1, 2] and len(sites.queries) == 9 and not h.calls
    assert database.execute("SELECT * FROM model_attempts").fetchall() == []
    assert events(capsys)[-1]["skip_reason"] == "collection_paused"


@pytest.mark.parametrize(
    "status,hint", [(503, "90"), (429, "date"), (503, "invalid"), (503, "999999999")]
)
def test_deferred_wakes_once_with_saved_packet(status, hint, database, monkeypatch, capsys):
    tick = Clock()
    monkeypatch.setenv("SCOUT_COOLDOWN_SECONDS", "60")
    if hint == "date":
        hint = format_datetime(tick.now() + timedelta(seconds=90), usegmt=True)
    a, b = _row(), _row("Other", "other.org")
    h = Harness(a, b)
    h.answers[a.website] = httpx.Response(status, headers={"Retry-After": hint})
    first = h.scan(clock=tick)
    assert (first["failed"], first["model_calls"], first["deferred"]) == (1, 1, 1)
    deadline = database.execute("SELECT next_eligible FROM provider_health").fetchone()[
        "next_eligible"
    ]
    saved = database.execute("SELECT * FROM assessments WHERE status='DEFERRED'").fetchone()
    assert deadline == saved["next_retry"]
    wait = (deadline - tick.now()).total_seconds()
    if hint == "invalid":
        assert 48 <= wait <= 60
    else:
        assert wait == (86400 if hint == "999999999" else 90)
    assert not tick.waits
    assert database.execute("SELECT count(*) n FROM model_attempts").fetchone()["n"] == 1
    packet = worker.sources(database, saved["research_key"])
    tick.advance(wait - 1)
    assert h.scan(clock=tick)["skipped"] == 2
    assert len(h.calls) == 1 and len(h.writes) == 2
    assert events(capsys)[-1]["skip_reason"] == "provider_cooldown"
    tick.advance(1)
    result = h.scan(clock=tick)
    assert (result["model_calls"], result["synced"], result["opportunities"]) == (1, 1, 3)
    assert worker.sources(database, saved["research_key"]) == packet
    assert h.scan(clock=tick)["skipped"] == 2 and len(h.writes) == 3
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


def test_unhinted_429_short_pause_allows_c13(database):
    tick = Clock()
    row = _row()
    h = Harness(row, _row("Other", "other.org"))
    h.answers[row.website] = httpx.Response(429)
    result = h.scan(clock=tick)
    assert len(tick.waits) == 1 and 0 < tick.waits[0] <= 0.5
    assert result["model_calls"] == len(h.calls) == 2 and result["failed"] == 1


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
    tick = Clock()
    assert h.scan(discovery.discover, clock=tick)["failed"] == 1
    tick.advance(900)
    assert h.scan(discovery.discover, clock=tick)["skipped"] == 1
    assert h.retries == [0] and not h.calls


def test_deferred_packet_still_requires_two_verified_observations(database):
    a, b = _row(), _row("Other", "other.org")
    h = Harness(a, b)
    h.answers[a.website] = httpx.Response(503)
    tick = Clock()
    assert h.scan(clock=tick)["deferred"] == 1
    # Simulate an incomplete legacy packet, without altering any reserved assessment.
    database.execute("""UPDATE evidence SET interaction=NULL WHERE method='playwright'
        AND research_key IN (SELECT research_key FROM assessments WHERE status='DEFERRED')""")
    tick.advance(125)
    result = h.scan(clock=tick)
    assert result["failed"] == 1 and result["model_calls"] == 0 and len(h.calls) == 1
    assert h.writes[-1][1][0] == "COLLECTION_INCOMPLETE"
    assert database.execute("SELECT count(*) n FROM model_attempts").fetchone()["n"] == 1


def test_deferred_write_failure_does_not_hide_pending_inference(database, capsys):
    a, b = _row(), _row("Other", "other.org")
    tick = Clock()
    h = Harness(a)
    h.answers[a.website] = httpx.Response(503)
    assert h.scan(clock=tick)["failed"] == 1
    events(capsys)
    h.reject = True
    h.rows = [b]
    result = h.scan(clock=tick)
    assert result["deferred"] == result["failed"] == 1 and result["model_calls"] == 0
    (pending,) = events(capsys)
    assert pending["sync"] == "pending" and pending["reason_code"] == "deferred"
    assert (
        pending["sync_retry"]
        and pending["next_eligible"]
        and pending["sync_retry"] != pending["next_eligible"]
    )
    h.reject = False
    tick.advance(31)
    assert counters(h.scan(clock=tick)) == (0, 1, 0, 0, 0, 0)
    assert "Next eligible" in h.writes[-1][1][5]
    tick.advance(90)
    assert counters(h.scan(clock=tick)) == (0, 1, 0, 0, 1, 3)
    assert len(h.calls) == 2 and len(h.retries) == 2


def test_injected_type_error_is_not_retried(database, capsys):
    h = Harness(_row())

    def broken(*args, **kwargs):
        raise TypeError("untrusted failure")

    assert h.scan(broken)["failed"] == 1
    assert h.retries == [0] and not h.calls
    (event,) = events(capsys)
    assert event["reason_code"] == "collection_error" and "untrusted" not in json.dumps(event)


def test_due_duplicate_after_worker_restart_and_receipt_crash(database, tmp_path, monkeypatch):
    from dataclasses import replace

    from test_recovery import _accounting, _read_log, _run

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


def test_historical_counts_when_independent_requests_arrive_after_cooldown(database):
    """Keep the historical shape reproducible without disabling admission in the worker."""
    h, collect = incident()
    tick = Clock()

    def spaced(name, domain, country, *, retry):
        # Simulate independent eligible companies arriving in successive windows.
        if len(h.calls) == 1 and name == "1":
            tick.advance(121)
        if len(h.calls) == 2 and name == "3":
            tick.advance(241)
        return collect(name, domain, country, retry=retry)

    assert counters(h.scan(spaced, clock=tick)) == (5, 5, 6, 3, 4, 2)
    assert [cells[0] for _, cells in h.writes] == [
        "PROVIDER_ERROR",
        "PROVIDER_ERROR",
        "COLLECTION_INCOMPLETE",
        "INSUFFICIENT_EVIDENCE",
        "COMPLETE",
    ]
    assert counters(h.scan(spaced, clock=tick)) == (0, 0, 11, 0, 0, 0)
    assert len(h.calls) == 4 and len(h.writes) == 5
    assert (
        database.execute("SELECT count(*) n FROM model_attempts WHERE requests=1").fetchone()["n"]
        == 4
    )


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
