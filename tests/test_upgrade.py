"""Exercise the application on either side of the separately approved migration."""

from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from test_pipeline import LocalSheet
from test_recovery import _MIXED, _row

from scout import db, recovery
from scout.web import app


def original_schema(conn):
    base = Path(db.__file__).with_name("schema.sql").read_text().split("-- Additive upgrade.")[0]
    conn.execute(base)
    conn.execute("""CREATE VIEW public_attempts AS SELECT research_key,owner,requests,
                   state,model,dispatched_at,received_at FROM model_attempts""")


def test_previous_database_is_readable_without_migration(empty_database):
    original_schema(empty_database)
    with TestClient(app) as client:
        response = client.get("/companies")
        assert response.status_code == 200
        data = response.json()
        assert data["scope"] == "unfiltered" and data["sheet_row_count"] is None
        assert data["companies"] == []


def test_worker_and_deep_links_survive_upgrade(empty_database):
    conn = empty_database
    original_schema(conn)
    sheet = LocalSheet(_row(), _row("Second", "second.org"))
    old = sheet.scan(_MIXED, httpx.Response(503))
    assert (old["status"], old["model_calls"], old["failed"], old["synced"]) == (
        "complete",
        2,
        1,
        2,
    )
    assert sheet.scan()["skipped"] == 2 and len(sheet.calls) == 2
    assert not conn.execute("SELECT to_regclass('provider_health') AS t").fetchone()["t"]
    with TestClient(app) as client:
        rows = client.get("/companies").json()["companies"]
        assert len(rows) == 2 and all(r["scope"] == "unfiltered" for r in rows)
        assert client.get("/runs/" + old["id"]).json()["display_status"] == "Completed with issues"
        for row in rows:
            detail = client.get("/companies/" + row["id"]).json()
            assert detail["model"]["requests"] == 1
            assert "payload" not in detail["model"] and "page_text" not in detail["evidence"][0]
            if row["status"] == "PROVIDER_ERROR":
                assert "No automatic retry" in row["next_action"]
            else:
                assert len(detail["opportunities"]) == 3
        report = recovery.report(conn)
        assert len(report) == 2 and all(r["additional_calls"] == 0 for r in report)
        assert not recovery.authorize_retry(conn, rows[0]["id"])
        db.migrate()
        db.migrate()
        assert sheet.scan()["skipped"] == 2 and len(sheet.calls) == 2
        assert {r["id"] for r in client.get("/companies").json()["companies"]} == {
            r["id"] for r in rows
        }
        held = conn.execute("SELECT * FROM model_attempts WHERE state='PROVIDER_ERROR'").fetchone()
        assert held["error_kind"] == "legacy" and not held["retry_eligible"]
        sheet.rows.append(_row("Third", "third.org"))
        assert sheet.scan(httpx.Response(503))["model_calls"] == 1
        conn.execute("UPDATE assessments SET next_retry=now() WHERE next_retry IS NOT NULL")
        conn.execute("UPDATE model_attempts SET next_retry=now() WHERE retry_eligible")
        conn.execute("UPDATE provider_health SET next_eligible=now()")
        assert sheet.scan(_MIXED)["validated_assessments"] == 1
        assert len(sheet.calls) == 4 and sheet.scan()["skipped"] == 3
        assert conn.execute("SELECT count(*) n FROM model_attempts").fetchone()["n"] == 4


def test_partial_upgrade_blocks_dispatch_and_unscoped_reads(empty_database):
    original_schema(empty_database)
    empty_database.execute("ALTER TABLE model_attempts ADD COLUMN attempt_no smallint")
    sheet = LocalSheet(_row())
    assert sheet.scan(_MIXED)["status"] == "failed"
    assert not sheet.calls and not sheet.writes
    with TestClient(app) as client:
        assert client.get("/companies").status_code == 503
