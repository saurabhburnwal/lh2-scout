"""Bounded recovery using real isolated PostgreSQL, worker and transport boundaries."""

import json
import subprocess
import sys
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from test_pipeline import LocalSheet
from test_recovery import _MIXED, _accounting, _finish, _read_log, _row, _run, _start, _winner

from scout.db import migrate
from scout.recovery import authorize_retry, report
from scout.web import app


def expire(db):
    """Advance durable deadlines without changing the reservation count or receipts."""
    db.execute("UPDATE assessments SET next_retry=now() WHERE next_retry IS NOT NULL")
    db.execute("UPDATE model_attempts SET next_retry=now() WHERE retry_eligible")
    db.execute("UPDATE provider_health SET next_eligible=now() WHERE next_eligible IS NOT NULL")


def attempts(db):
    return db.execute("SELECT * FROM model_attempts ORDER BY attempt_no").fetchall()


def detail(db):
    key = db.execute("SELECT id FROM assessments").fetchone()["id"]
    with TestClient(app) as client:
        return client.get(f"/companies/{key}").raise_for_status().json()


@pytest.mark.parametrize("errors", [[503], [503, 503], [500, 502], [504], [429]])
def test_transient_then_success_preserves_every_receipt(database, errors):
    sheet = LocalSheet(_row())
    for i, code in enumerate(errors, 1):
        failure = sheet.scan(httpx.Response(code, content=b"private-marker"))
        assert failure["model_calls"] == failure["failed"] == 1
        assert failure["successful_generations"] == failure["validated_assessments"] == 0
        current = attempts(database)[-1]
        assert current["attempt_no"] == i and current["retry_eligible"]
        assert current["receipt"] == b"private-marker" and current["next_retry"]
        assert sheet.scan()["skipped"] == 1
        assert len(sheet.calls) == len(sheet.writes) == i
        expire(database)
    recovered = sheet.scan(_MIXED)
    assert recovered["model_calls"] == recovered["successful_generations"] == 1
    assert recovered["validated_assessments"] == recovered["synced"] == 1
    assert recovered["opportunities"] == 3 and recovered["failed"] == 0
    assert len(sheet.lookups) == 1 and len({r.content for r in sheet.calls}) == 1
    assert sheet.scan()["skipped"] == 1
    assert len(sheet.calls) == len(sheet.writes) == len(errors) + 1
    records = attempts(database)
    assert [r["http_status"] for r in records] == errors + [200]
    assert [r["attempt_no"] for r in records] == list(range(1, len(records) + 1))
    assert all(r["requests"] == 1 for r in records)
    result = detail(database)
    assert "private-marker" not in json.dumps(result)
    assert result["model"]["requests"] == len(errors) + 1
    assert result["model"]["successful_generations"] == 1
    assert result["model"]["validated_assessments"] == 1
    assert [r["http_status"] for r in result["model"]["attempts"]] == errors + [200]
    assert len(result["opportunities"]) == 3 and result["next_eligible"] is None


def test_lifetime_cap_blocks_fourth_dispatch(database):
    sheet = LocalSheet(_row())
    for _ in range(3):
        assert sheet.scan(httpx.Response(503))["model_calls"] == 1
        expire(database)
    for _ in range(3):
        assert sheet.scan(_MIXED, trigger="workflow_dispatch")["skipped"] == 1
    assert len(sheet.calls) == len(sheet.writes) == 3
    assert attempts(database)[-1]["retry_eligible"] is False
    assert detail(database)["next_eligible"] is None
    assert "exhausted" in detail(database)["reason"].lower()
    with pytest.raises(psycopg.errors.CheckViolation):
        database.execute("""INSERT INTO model_attempts (research_key,owner,attempt_no,model)
            SELECT research_key,owner,4,model FROM model_attempts LIMIT 1""")


def test_retry_after_blocks_early_restart_and_changed_model(database, monkeypatch):
    sheet = LocalSheet(_row())
    sheet.scan(httpx.Response(502, headers={"Retry-After": "3600"}))
    assert database.execute("""SELECT next_retry>=dispatched_at+interval '1 hour' AS respects
               FROM model_attempts""").fetchone()["respects"]
    assert sheet.scan()["skipped"] == 1
    expire(database)
    with monkeypatch.context() as m:
        m.setenv("GEMINI_MODEL", "different")
        sheet.scan(_MIXED)
    assert len(sheet.calls) == 1
    assert sheet.scan(_MIXED)["validated_assessments"] == 1


@pytest.mark.parametrize("code", [400, 401, 403, 429])
def test_hard_failure_never_becomes_a_probe(database, code):
    sheet = LocalSheet(_row())
    sheet.scan(httpx.Response(code, json={"error": {"message": "Daily quota exhausted"}}))
    expire(database)
    assert sheet.scan(_MIXED)["skipped"] == 1 and len(sheet.calls) == len(sheet.writes) == 1
    row = attempts(database)[0]
    assert row["error_kind"] == ("quota" if code == 429 else "permanent")
    assert not row["retry_eligible"] and row["next_retry"] is None


def test_generated_but_invalid_counts_success_without_validation(database):
    sheet = LocalSheet(_row())
    stats = sheet.scan("{")
    assert stats["model_calls"] == stats["successful_generations"] == 1
    assert stats["validated_assessments"] == 0
    assert attempts(database)[0]["state"] == "INVALID_OUTPUT"
    expire(database)
    assert sheet.scan(_MIXED)["skipped"] == 1 and len(sheet.calls) == 1


def test_competing_restart_workers_share_the_retry(database, tmp_path):
    rows = [_row(), _row()]
    _run(database, tmp_path, rows, "down", "outage")
    assert _run(database, tmp_path, rows, "early")["skipped"] == 2
    expire(database)
    competing = [_start(tmp_path, rows, f"worker-{i}") for i in range(2)]
    for child in competing:
        _finish(child)
    assert _winner(tmp_path, rows[0]) == _winner(tmp_path, rows[1])
    assert len(_read_log(tmp_path, "outbound")) == 2
    assert len(_read_log(tmp_path, "writes")) == 4
    _accounting(database, tmp_path, [rows[0].website] * 2)
    assert len(_read_log(tmp_path, "lookups")) == 1
    assert [r["state"] for r in attempts(database)] == ["PROVIDER_ERROR", "VALIDATED"]
    assert _run(database, tmp_path, rows, "cached")["skipped"] == 2
    assert len(_read_log(tmp_path, "writes")) == 4 and len(_read_log(tmp_path, "outbound")) == 2


def test_interruption_after_retry_never_replays_generation(database, tmp_path):
    rows = [_row()]
    _run(database, tmp_path, rows, "down", "outage")
    expire(database)
    _run(database, tmp_path, rows, "crashed", "die_after_response", exitcode=73)
    assert attempts(database)[-1]["state"] == "RECEIVED"
    result = _run(database, tmp_path, rows, "restored")
    assert result["validated_assessments"] == 1 and result["model_calls"] == 0
    assert result["successful_generations"] == 0 and len(_read_log(tmp_path, "outbound")) == 2
    _winner(tmp_path, rows[0])


def test_retry_rechecks_playwright_support(database):
    sheet = LocalSheet(_row())
    sheet.scan(httpx.Response(503))
    database.execute("UPDATE evidence SET interaction='' WHERE method='playwright'")
    expire(database)
    sheet.scan(_MIXED)
    assert len(sheet.calls) == 1 and len(attempts(database)) == 1
    assert not detail(database)["model"]["retry_eligible"]


def test_aliases_do_not_multiply_attempts_or_writes(database):
    row = _row()
    another = type(row)(str(uuid4()), row.company, row.website, row.country)
    sheet = LocalSheet(row, another)
    assert sheet.scan(httpx.Response(503))["synced"] == 2
    assert sheet.scan()["skipped"] == 2
    expire(database)
    assert sheet.scan(_MIXED)["synced"] == 2
    assert sheet.scan()["skipped"] == 2
    assert len(sheet.calls) == 2 and len(sheet.writes) == 4 and len(sheet.lookups) == 1


def legacy(db, code=503, *, body=None, reason=None, keep_code=False):
    """Re-create the two pre-migration shapes, without editing any live configuration."""
    sheet = LocalSheet(_row())
    sheet.scan(httpx.Response(code, content=body or b""))
    db.execute(
        """UPDATE model_attempts SET error_kind=NULL, packet_digest=NULL, generated=NULL, http_status=%s,
                  retry_eligible=false,next_retry=NULL,receipt=%s""",
        (code if keep_code else None, body),
    )
    uid = db.execute(
        """UPDATE assessments SET reason=%s,next_retry=NULL RETURNING id""",
        (reason or f"Provider HTTP {code}. Review manually.",),
    ).fetchone()["id"]
    migrate()
    migrate()
    return uid, sheet


def test_legacy_recovery_cli_targets_one_id_and_keeps_failed_receipts(database):
    # Names here only identify isolated test rows. No live domains, Sheet or API.
    sheet = LocalSheet(
        _row("CircleCI", "first.example.org"), _row("New Relic", "second.example.org")
    )
    assert sheet.scan(httpx.Response(503), httpx.Response(503))["failed"] == 2
    database.execute("""UPDATE model_attempts SET http_status=NULL, error_kind=NULL, packet_digest=NULL, generated=NULL,
        next_retry=NULL,retry_eligible=false,receipt=NULL,received_at=NULL""")
    database.execute("""UPDATE assessments SET reason='Provider HTTP 503. Review manually.',
        next_retry=NULL""")
    migrate()
    migrate()
    original = attempts(database)
    assert all(r["error_kind"] == "legacy" and r["http_status"] == 503 for r in original)
    assert sheet.scan()["skipped"] == 2
    command = [sys.executable, "-m", "scout.recovery"]
    before = json.loads(subprocess.check_output([*command, "--dry-run"], text=True))
    assert len(before) == 2 and all(r["attempts"] == 1 and not r["retry_eligible"] for r in before)
    assert attempts(database) == original
    assert (
        subprocess.run([*command, "--authorize-retry"], check=False, capture_output=True).returncode
        != 0
    )
    for i, row in enumerate(before, 1):
        action = [*command, "--authorize-retry", "--id", row["id"]]
        (authorized,) = json.loads(subprocess.check_output(action, text=True))
        assert authorized["id"] == row["id"] and authorized["authorized_at"]
        assert authorized["additional_calls"] == 1 and authorized["remaining_slots"] == 2
        assert subprocess.run(action, check=False, capture_output=True).returncode != 0
        assert len(sheet.calls) == len(sheet.writes) == len(attempts(database)) == i + 1
        expire(database)
        assert sheet.scan(_MIXED)["model_calls"] == 1
        assert sheet.scan()["skipped"] == 2
        assert not authorize_retry(database, row["id"])
    assert len(sheet.calls) == len(sheet.writes) == 4 and len(sheet.lookups) == 2
    for result in report(database):
        assert result["attempts"] == 2 and result["additional_calls"] == 0
        assert result["validated_assessments"] == result["successful_generations"] == 1
        assert [entry["http_status"] for entry in result["history"]] == [503, 200]
    assert {r["owner"] for r in original} == {r["owner"] for r in attempts(database)[:2]}


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (None, False),
        (b"RESOURCE_EXHAUSTED", False),
        (b"daily quota exhausted; rate limit", False),
        (b"Requests per minute rate limit", True),
    ],
)
def test_legacy_429_requires_preserved_rate_evidence(database, body, expected):
    uid, sheet = legacy(database, 429, body=body, keep_code=True)
    assert authorize_retry(database, uid) is expected
    assert attempts(database)[0]["receipt"] == body and len(sheet.calls) == 1


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE sheet_rows SET state='pending'",
        "UPDATE sheet_snapshots SET keys='{}'",
        "UPDATE model_attempts SET state='UNCERTAIN'",
        "UPDATE model_attempts SET state='VALIDATED',generated=true",
        "UPDATE model_attempts SET state='INVALID_OUTPUT'",
        "UPDATE model_attempts SET dispatched_at=NULL",
        "UPDATE model_attempts SET http_status=403",
        "UPDATE model_attempts SET model='other'",
        "UPDATE model_attempts SET payload='saved'",
        "UPDATE evidence SET content_hash='corrupt'",
        "UPDATE evidence SET interaction=NULL",
        "UPDATE evidence SET method='http'",
    ],
)
def test_legacy_recovery_denies_unverified_states(database, change):
    uid, sheet = legacy(database)
    database.execute(change)
    before = attempts(database)
    assert not authorize_retry(database, uid)
    assert attempts(database) == before
    expire(database)
    assert sheet.scan()["model_calls"] == 0 and len(sheet.calls) == 1


def test_legacy_unknown_reason_does_not_imply_a_dispatch(database):
    uid, _ = legacy(database, reason="Unconfirmed HTTP 503. Review manually.")
    assert attempts(database)[0]["http_status"] is None
    assert not authorize_retry(database, uid)


def test_released_shape_without_snapshot_preserves_longer_cooldown(database):
    uid, sheet = legacy(database)
    database.execute("DELETE FROM sheet_snapshots")
    database.execute("UPDATE provider_health SET next_eligible=now()+interval '3 hours'")
    assert authorize_retry(database, uid)
    assert database.execute("""SELECT next_retry>=now()+interval '2 hours' AS deferred
        FROM model_attempts""").fetchone()["deferred"]
    assert sheet.scan()["model_calls"] == 0 and len(sheet.calls) == 1


@pytest.mark.parametrize("code", [500, 502, 503, 504])
def test_cross_key_cooldown_after_quota_and_server_failure(database, code):
    sheet = LocalSheet(*[_row(f"Fixture {i}", f"fixture{i}.org") for i in range(3)])
    stats = sheet.scan(httpx.Response(429, text="Daily quota exhausted"), httpx.Response(code))
    assert stats["failed"] == 2 and stats["deferred"] == 1 and stats["model_calls"] == 2
    assert len(attempts(database)) == 2
    assert sheet.scan()["skipped"] == 3
    expire(database)
    assert sheet.scan(_MIXED, _MIXED)["validated_assessments"] == 2
    assert len(sheet.calls) == 4 and len(sheet.lookups) == 3
    assert len([r for r in attempts(database) if r["error_kind"] == "quota"]) == 1


def test_invalid_fourth_candidate_never_regenerates(database):
    sheet = LocalSheet(_row())
    over = json.loads(_MIXED)
    over["opportunities"].append(over["opportunities"][0])
    result = sheet.scan(json.dumps(over))
    assert result["model_calls"] == result["successful_generations"] == 1
    assert (
        result["validated_assessments"] == 0 and attempts(database)[0]["state"] == "INVALID_OUTPUT"
    )
    expire(database)
    assert sheet.scan(_MIXED)["skipped"] == 1 and len(sheet.calls) == 1


def test_raw_decision_without_provider_candidate_is_rejected(database):
    sheet = LocalSheet(_row())
    result = sheet.scan(httpx.Response(200, json=json.loads(_MIXED)))
    assert result["model_calls"] == 1 and result["successful_generations"] == 0
    assert result["validated_assessments"] == 0 and detail(database)["status"] == "INVALID_OUTPUT"
    assert sheet.scan()["skipped"] == 1


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE evidence SET publisher='another.example.org' WHERE id='E02'",
        "DELETE FROM evidence WHERE id='E02'",
        "UPDATE evidence SET interaction='A different click' WHERE method='playwright'",
    ],
)
def test_partial_packet_changes_cannot_qualify_for_retry(database, change):
    sheet = LocalSheet(_row())
    sheet.scan(httpx.Response(503))
    database.execute(change)
    expire(database)
    assert sheet.scan(_MIXED)["model_calls"] == 0
    assert len(sheet.calls) == 1 and not attempts(database)[0]["retry_eligible"]
    assert attempts(database)[0]["http_status"] == 503


def test_deferred_pre_dispatch_rechecks_browser_evidence(database):
    sheet = LocalSheet(_row(), _row("Second", "other.org"))
    sheet.scan(httpx.Response(503, headers={"Retry-After": "180"}))
    database.execute("""UPDATE evidence SET interaction=NULL WHERE method='playwright'
        AND research_key IN (SELECT research_key FROM assessments WHERE status='DEFERRED')""")
    database.execute("UPDATE assessments SET next_retry=now() WHERE status='DEFERRED'")
    database.execute("UPDATE provider_health SET next_eligible=now()")
    assert sheet.scan(_MIXED)["model_calls"] == 0 and len(sheet.calls) == 1
    assert sheet.writes[-1][1] == "COLLECTION_INCOMPLETE"


def test_retry_deadline_grows_after_other_company_opens_cooldown(database):
    sheet = LocalSheet(_row(), _row("Second", "other.org"))
    sheet.scan(httpx.Response(503), httpx.Response(503, headers={"Retry-After": "600"}))
    database.execute("""UPDATE assessments SET next_retry=now() WHERE domain='other.org'""")
    database.execute("""UPDATE model_attempts SET next_retry=now() WHERE research_key IN
        (SELECT research_key FROM assessments WHERE domain='other.org')""")
    assert sheet.scan(_MIXED)["skipped"] == 2
    assert len(sheet.calls) == len(sheet.writes) == 2
    assert database.execute("""SELECT m.next_retry=a.next_retry AND m.next_retry>now()+interval '9 minutes' AS delayed
        FROM assessments a JOIN model_attempts m USING(research_key) WHERE a.domain='other.org'""").fetchone()[
        "delayed"
    ]


def test_exhausted_failure_survives_duplicate_after_worker_restart(database, tmp_path):
    rows = [_row()]
    for i in range(3):
        assert _run(database, tmp_path, rows, f"outage-{i}", "outage")["model_calls"] == 1
        expire(database)
    rows.append(_row())
    assert _run(database, tmp_path, rows, "duplicate")["model_calls"] == 0
    assert _run(database, tmp_path, rows, "duplicate-again")["skipped"] == 2
    _accounting(database, tmp_path, [rows[0].website] * 3)
    assert len(_read_log(tmp_path, "writes")) == 4
    assert all(m["http_status"] == 503 and not m["retry_eligible"] for m in attempts(database))
    assert detail(database)["model"]["successful_generations"] == 0
    assert detail(database)["model"]["validated_assessments"] == 0


def test_retry_requests_respect_independent_database_guards(database):
    sheet = LocalSheet(_row())
    sheet.scan(httpx.Response(503))
    with pytest.raises(psycopg.errors.UniqueViolation):
        database.execute("""INSERT INTO model_attempts (research_key,attempt_no,owner,model)
            SELECT research_key,2,owner,model FROM model_attempts""")
    database.execute("INSERT INTO runs(id,trigger,revision) VALUES ('other','fixture','test')")
    with pytest.raises(psycopg.errors.UniqueViolation):
        database.execute("""INSERT INTO model_attempts (research_key,attempt_no,owner,model)
            SELECT research_key,1,'other',model FROM model_attempts""")
    expire(database)
    sheet.scan(_MIXED)
    with pytest.raises(psycopg.errors.UniqueViolation):
        database.execute("""INSERT INTO model_attempts (research_key,attempt_no,owner,model)
            SELECT research_key,3,'other',model FROM model_attempts LIMIT 1""")


@pytest.mark.parametrize("hard", [False, True])
def test_rate_limit_persists_longest_hint_and_respects_quota(database, hard):
    sheet = LocalSheet(_row())
    response = httpx.Response(
        429,
        headers={"Retry-After": "60"},
        json={
            "error": {
                "message": "Daily quota exceeded" if hard else "Rate limit exceeded per minute",
                "details": [{"retryDelay": "121.4s"}],
            }
        },
    )
    assert sheet.scan(response)["model_calls"] == 1
    saved = attempts(database)[0]
    assert saved["retry_after"] == 122
    assert saved["retry_eligible"] is not hard
    if hard:
        assert saved["next_retry"] is None
        with pytest.raises(psycopg.errors.CheckViolation):
            database.execute("UPDATE model_attempts SET retry_eligible=true,next_retry=now()")
    else:
        assert (saved["next_retry"] - saved["dispatched_at"]).total_seconds() >= 122
    assert sheet.scan(_MIXED)["skipped"] == 1
    expire(database)
    assert sheet.scan(_MIXED)["validated_assessments"] == int(not hard)


def test_lost_second_response_freezes_remaining_slot(database, tmp_path):
    rows = [_row()]
    _run(database, tmp_path, rows, "down", "outage")
    expire(database)
    _run(database, tmp_path, rows, "lost", "die_in_transport", exitcode=70)
    expire(database)
    assert _run(database, tmp_path, rows, "resumed")["model_calls"] == 0
    assert _run(database, tmp_path, rows, "cached")["skipped"] == 1
    assert [a["state"] for a in attempts(database)] == ["PROVIDER_ERROR", "UNCERTAIN"]
    _accounting(database, tmp_path, [rows[0].website] * 2)
