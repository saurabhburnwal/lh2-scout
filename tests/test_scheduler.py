"""Worker, API and browser attribution for a third-party workflow dispatch."""

from pathlib import Path

import pytest
import test_dashboard
from fastapi.testclient import TestClient
from playwright.sync_api import expect

from scout import web, worker

browser = test_dashboard.browser
served = test_dashboard.served


class EmptySheet:
    def read(self):
        return []


def scan(monkeypatch, number, event, source=""):
    monkeypatch.setattr(worker, "validate_worker", lambda: None)
    monkeypatch.setattr(worker.Sheets, "from_env", EmptySheet)
    monkeypatch.setenv("GITHUB_RUN_ID", str(number))
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("SCOUT_DISPATCH_SOURCE", source)
    worker.main()


def test_workflow_carries_safe_source():
    workflow = Path(".github/workflows/pipeline.yml").read_text()
    assert "workflow_dispatch:" in workflow and "cron-job.org" in workflow
    assert "default: manual" in workflow
    assert "SCOUT_DISPATCH_SOURCE: ${{ inputs.source }}" in workflow
    assert "-e SCOUT_DISPATCH_SOURCE" in workflow
    assert "group: scout-production" in workflow
    assert "cron: '7-59/15 * * * *'" in workflow


def test_timer_cannot_establish_a_github_schedule(database, monkeypatch):
    scan(monkeypatch, 801, "workflow_dispatch")
    scan(monkeypatch, 802, "workflow_dispatch", "cron-job.org")
    scan(monkeypatch, 803, "local", "cron-job.org")
    with TestClient(web.app) as client:
        data = client.get("/companies").json()
        assert data["last_schedule"] is None
        assert [r["id"] for r in data["history"]] == ["802", "801"]
        assert len(data["runs"]) == 2
        timer = client.get("/runs/802").json()
        assert timer["trigger"] == "workflow_dispatch"
        assert timer["source"] == "cron-job.org"
        assert timer["model_calls"] == timer["synced"] == 0
        scan(monkeypatch, 804, "schedule", "cron-job.org")
        scan(monkeypatch, 805, "workflow_dispatch", "cron-job.org")
        data = client.get("/companies").json()
        assert data["last_schedule"]["id"] == "804"
        assert len(data["runs"]) == 3
        assert (
            database.execute("SELECT trigger FROM runs WHERE id='805'").fetchone()["trigger"]
            == "external_cron"
        )


@pytest.mark.parametrize("status", ["queued", "completed"])
def test_timer_before_worker_record(database, monkeypatch, status):
    remote = {
        "event": "workflow_dispatch",
        "status": status,
        "path": ".github/workflows/pipeline.yml",
        "display_title": "Scout · cron-job.org",
    }
    monkeypatch.setattr(web, "github", lambda path: remote)
    with TestClient(web.app) as client:
        run = client.get("/runs/806").json()
        assert run["trigger"] == "workflow_dispatch" and run["source"] == "cron-job.org"
        assert run["status"] == ("failed" if status == "completed" else "queued")
        remote["display_title"] = "Scout · manual"
        assert client.get("/runs/807").json().get("source") != "cron-job.org"


@pytest.mark.parametrize("width", [390, 1366])
def test_timer_history_and_filter(database, monkeypatch, browser, served, width):
    scan(monkeypatch, 901, "schedule")
    scan(monkeypatch, 902, "workflow_dispatch", "manual")
    scan(monkeypatch, 903, "workflow_dispatch", "cron-job.org")
    tab = browser.new_page(viewport={"width": width, "height": 880})
    try:
        tab.goto(served)
        expect(tab.locator(".automation")).to_contain_text("External timer")
        tab.get_by_role("link", name="Run history").click()
        expect(
            tab.get_by_role("heading", name="Latest external timer run").locator("..")
        ).to_contain_text("#903")
        expect(tab.get_by_role("heading", name="Latest manual run").locator("..")).to_contain_text(
            "#902"
        )
        expect(
            tab.get_by_role("heading", name="Latest scheduled run").locator("..")
        ).to_contain_text("#901")
        for label, expected in (("External timer", "903"), ("Manual", "902"), ("Scheduled", "901")):
            tab.get_by_role("button", name=label, exact=True).click()
            expect(tab.locator("tbody tr")).to_have_count(1)
            expect(tab.locator("tbody tr")).to_contain_text("#" + expected)
        assert tab.evaluate("document.documentElement.scrollWidth<=innerWidth")
    finally:
        tab.close()
