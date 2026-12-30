"""V06 compares the rendered dashboard, real Postgres, HTTP and Sheet boundaries."""

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

import httpx
import pytest
from assessment_cases import ABSTENTION, ABSTENTION_PASSAGES
from playwright.sync_api import sync_playwright
from test_mutations import _exercise
from test_recovery import _MIXED, _discover, _row

from scout.db import connect


def check_mixed_result(expected, attempts, db, api, ui, sheet):
    import json

    assert attempts == 1, f"Observed {attempts} outbound requests"
    raw = expected["opportunities"]
    assert len(raw) == 3
    # Fixture A intentionally puts the winner second.
    ordered = [raw[1], raw[2], raw[0]]
    assert [item["fit"] for item in ordered] == ["PRIORITIZE", "INVESTIGATE", "DEPRIORITIZE"]
    assert len({id(raw), id(db), id(api), id(ui)}) == 4, "Read each layer independently"

    def project(item):
        return {
            key: item[key]
            for key in (
                "dataset",
                "workflow",
                "ai_task",
                "fit",
                "confidence",
                "confidence_reason",
                "facts",
                "rationale",
                "limitation",
                "follow_up",
            )
        }

    for layer, actual in (("Postgres", db), ("API", api), ("dashboard", ui)):
        assert len(actual) == 3, f"{layer} lost or added an opportunity"
        for index, (observed, wanted) in enumerate(zip(actual, ordered)):
            left = json.dumps(project(observed), sort_keys=True, ensure_ascii=False)
            right = json.dumps(project(wanted), sort_keys=True, ensure_ascii=False)
            assert left == right, f"{layer} differs from fixture at position {index + 1}"

    winner = ordered[0]
    assert int(sheet["opportunity_count"]) == 3
    assert sheet["primary_dataset"] == winner["dataset"]
    for key in ("fit", "confidence", "follow_up"):
        assert sheet[key] == winner[key], f"Sheet mixed candidate fields at {key}"
    assert sheet["assessment_url"].startswith("https://")


@pytest.fixture
def served(database):
    with serve_app() as host:
        yield host


@contextmanager
def serve_app():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    host = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "scout.web:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-access-log",
        ]
    )
    try:
        for _ in range(100):
            assert process.poll() is None
            try:
                if httpx.get(host + "/health", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.1)
        else:
            pytest.fail("Web process did not start")
        yield host
    finally:
        process.terminate()
        process.wait(timeout=10)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        chrome = pw.chromium.launch()
        yield chrome
        chrome.close()


def rendered(page):
    observed = []
    for section in page.locator("details.candidate").all():
        if not section.evaluate("el=>el.open"):
            section.locator("summary").click()
        item = {}
        for field in (
            "dataset",
            "workflow",
            "ai_task",
            "fit",
            "confidence",
            "confidence_reason",
            "rationale",
            "limitation",
            "follow_up",
        ):
            el = section.locator(f'[data-field="{field}"]')
            assert el.is_visible()
            item[field] = el.inner_text()
        for field in ["fit", "confidence"]:
            item[field] = item[field].upper()
        item["facts"] = []
        for fact in section.locator(".fact").all():
            item["facts"].append(
                {
                    "claim": fact.locator('[data-field="claim"]').inner_text(),
                    "evidence_ids": [
                        btn.get_attribute("data-citation")
                        for btn in fact.locator("[data-citation]").all()
                    ],
                }
            )
        observed.append(item)
    return observed


@pytest.mark.parametrize("count", [3, 0, 1, 2], ids=["A-C15", "B", "C01-one", "C01-two"])
def test_all_layers(count, database, served, browser):
    a = json.loads(_MIXED)
    row = _row()
    research = _discover(row.company, row.website)
    if count == 0:
        expected = json.loads(ABSTENTION)
        research["evidence"] = research["evidence"][:2]
        for source, eid, text in zip(
            research["evidence"],
            ["E11", "E12"],
            ABSTENTION_PASSAGES,
        ):
            source.update(
                id=eid,
                passage=text,
                page_text=text,
                content_hash=hashlib.sha256(text.encode()).hexdigest(),
            )
    elif count < 3:
        expected = {"opportunities": a["opportunities"][1 : 1 + count], "abstention": None}
    else:
        expected = a
    detail, output, _ = _exercise(database, expected, row=row, research=research)
    assert detail["opportunity_count"] == output[4] == count
    sheet = dict(
        zip(
            [
                "status",
                "fit",
                "confidence",
                "primary_dataset",
                "opportunity_count",
                "why",
                "evidence",
                "follow_up",
                "assessment_url",
                "updated",
            ],
            output,
        )
    )
    with connect() as db:
        saved = db.execute("SELECT * FROM assessments").fetchone()
        assert db.execute("SELECT count(*) AS n FROM sheet_rows").fetchone()["n"] == 1
        calls = db.execute("SELECT requests FROM model_attempts").fetchone()["requests"]
        assert calls == 1
    url = served + "/companies/" + detail["id"]
    api = httpx.get(url).raise_for_status().json()
    assert saved["opportunities"] == api["opportunities"]
    assert api["model"]["successful_generations"] == api["model"]["validated_assessments"] == 1
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(served)
    page.get_by_role("link", name=row.company).click(timeout=6000)
    page.locator("#report h2").wait_for(timeout=4000)
    assert page.url == sheet["assessment_url"].replace(os.environ["APP_BASE_URL"], served)
    page.reload()
    page.locator("#report h2").wait_for(timeout=4000)
    ui = rendered(page)
    assert len(ui) == count
    if count == 3:
        args = (expected, calls, saved["opportunities"], api["opportunities"])
        check_mixed_result(*args, ui, sheet)
        with pytest.raises(AssertionError, match="dashboard lost"):
            check_mixed_result(*args, ui[:-1], sheet)

        def broken_serializer(value):
            return {**value, "opportunities": value["opportunities"][:-1]}

        with pytest.raises(AssertionError, match="API lost"):
            check_mixed_result(
                expected,
                calls,
                saved["opportunities"],
                broken_serializer(api)["opportunities"],
                ui,
                sheet,
            )
    if count:
        wanted = expected["opportunities"]
        if count == 3:
            wanted = [wanted[1], wanted[2], wanted[0]]
        assert ui == wanted
        assert output[5] == wanted[0]["rationale"]
        assert output[7] == wanted[0]["follow_up"]
        assert output[3] == wanted[0]["dataset"]
        assert output[1:3] == [wanted[0]["fit"], wanted[0]["confidence"]]
    else:
        empty = expected["abstention"]
        assert saved["primary_index"] is api["primary_index"] is None
        assert saved["abstention"] == api["abstention"] == empty
        assert output[1:5] == ["INSUFFICIENT_EVIDENCE", "LOW", "", 0]
        assert output[5] == empty["reason"] and output[7] == empty["follow_up"]
        assert page.locator('#report [data-field="confidence"]').inner_text() == "Low"
        for key in ["reason", "follow_up"]:
            assert page.locator(f'#report [data-field="{key}"]').inner_text() == empty[key]
    for citation in page.locator("[data-citation]").all():
        eid = citation.get_attribute("data-citation")
        source = next(e for e in api["evidence"] if e["id"] == eid)
        citation.click()
        shown = page.locator("#source-" + eid)
        assert shown.locator("blockquote").is_visible()
        assert shown.locator("blockquote").inner_text() == source["passage"]
        assert shown.locator("a").get_attribute("href") == source["url"]
        assert source["method"].casefold() in shown.locator("summary").inner_text().casefold()
    assert api["evidence"][0]["url"] in output[6]
    assert not errors
    page.set_viewport_size({"width": 375, "height": 812})
    assert page.evaluate(
        "document.querySelector('#detail').scrollWidth <= document.querySelector('#detail').clientWidth"
    )
    page.keyboard.press("Escape")
    page.locator("#detail").wait_for(state="hidden", timeout=2000)
    assert page.evaluate("document.body.scrollWidth <= window.innerWidth")
    page.close()


def test_empty_and_unauthorized(served, browser):
    page = browser.new_page()
    page.goto(served)
    page.get_by_text("No companies reviewed yet").wait_for(timeout=5000)
    page.get_by_text("Run now").click()
    page.get_by_label("Reviewer code").fill("wrong")
    page.get_by_text("Start scan").click()
    page.get_by_text("Enter a valid reviewer code.").wait_for(timeout=3000)
    page.keyboard.press("Escape")
    page.get_by_text("Run history").click()
    page.get_by_text("No completed scans yet.").wait_for(timeout=3000)
    page.close()


@pytest.mark.parametrize("width", [390, 1366])
def test_current_history_and_budget_actions(database, served, browser, width):
    from playwright.sync_api import expect
    from test_pipeline import LocalSheet

    sheet = LocalSheet(_row("First", "one.org"))
    clean = sheet.scan(_MIXED)
    sheet.rows += [_row("Second", "two.org"), _row("Third", "three.org")]
    mixed = sheet.scan(
        httpx.Response(503, headers={"Retry-After": "120"}), trigger="workflow_dispatch"
    )
    assert mixed["synced"] == 2 and mixed["failed"] == 1 and mixed["model_calls"] == 1
    assert sheet.scan(trigger="local")["skipped"] == 3
    page = browser.new_page(viewport={"width": width, "height": 840})
    try:
        page.goto(served)
        expect(page.locator(".automation")).to_contain_text("Completed with issues")
        expect(page.locator(".totals")).to_contain_text("3 Sheet rows")
        page.get_by_role("link", name="Second", exact=True).click()
        expect(page.locator("#report")).to_contain_text("Provider HTTP 503")
        expect(page.locator("#report")).to_contain_text("Attempt 1 of 3")
        expect(page.locator('#report [data-field="retry_status"]')).to_contain_text("Retry pending")
        expect(page.locator('#report [data-field="next_eligible"]')).to_be_visible()
        expect(page.locator('#report [data-field="attempt_history"]')).to_contain_text("503")
        page.keyboard.press("Escape")
        page.get_by_role("link", name="Third", exact=True).click()
        expect(page.locator("#report")).to_contain_text("Next eligible")
        expect(page.locator("#report")).to_contain_text("No model request")
        page.keyboard.press("Escape")
        page.get_by_role("link", name="Run history").click()
        expect(page.locator("tbody tr")).to_have_count(2)
        expect(page.locator("tbody tr").first).to_contain_text("Completed with issues")
        expect(page.locator("body")).to_contain_text("Last completed scan")
        expect(page.locator("body")).to_contain_text("Last clean scheduled scan")
        expect(page.locator(".automation")).to_contain_text("Last clean scheduled scan")
        assert clean["failed"] == 0 and page.evaluate(
            "document.documentElement.scrollWidth<=innerWidth"
        )
    finally:
        page.close()


def test_recovered_history_matches_database_after_two_503s(database, served, browser):
    from playwright.sync_api import expect
    from test_generation_recovery import expire
    from test_pipeline import LocalSheet
    from test_retry_ui import assert_counts

    sheet = LocalSheet(_row())
    for _ in range(2):
        assert sheet.scan(httpx.Response(503))["failed"] == 1
        expire(database)
    assert sheet.scan(_MIXED)["validated_assessments"] == 1
    uid = database.execute("SELECT id FROM assessments").fetchone()["id"]
    page = browser.new_page(viewport={"width": 390, "height": 844})
    try:
        page.goto(f"{served}/?company={uid}")
        report = page.locator("#report")
        assert_counts(report, 3, 1, 1)
        history = report.locator('[data-field="attempt_history"]')
        history.locator("summary").click()
        entries = history.get_by_role("listitem")
        expect(entries).to_have_count(3)
        for index, code in enumerate([503, 503, 200]):
            expect(entries.nth(index)).to_contain_text(f"HTTP {code}")
        expect(report.locator("details.candidate")).to_have_count(3)
        page.keyboard.press("Escape")
        page.get_by_role("link", name="Run history").click()
        rows = page.locator(".runs tbody tr")
        expect(rows).to_have_count(3)
        for index in range(3):
            validated = int(index == 0)
            assert_counts(rows.nth(index), 1, validated, validated)
    finally:
        page.close()


def test_previous_schema_scope_and_held_failure(empty_database, browser):
    from test_pipeline import LocalSheet
    from test_upgrade import original_schema

    original_schema(empty_database)
    sheet = LocalSheet(_row())
    assert sheet.scan(httpx.Response(503))["failed"] == 1
    with serve_app() as host:
        page = browser.new_page(viewport={"width": 390, "height": 830})
        try:
            page.goto(host)
            page.get_by_text("Showing all saved assessments.", exact=False).wait_for(timeout=5000)
            page.locator("#rows a").first.click(timeout=5000)
            report = page.locator("#report")
            report.get_by_text("No automatic retry", exact=False).first.wait_for(timeout=5000)
            assert "503" in report.inner_text()
            assert not report.locator('[data-field="next_eligible"]').count()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        finally:
            page.close()
