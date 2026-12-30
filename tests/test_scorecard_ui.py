"""Isolated browser tests for evidence coverage. All companies and scores are fixtures."""

import pytest
import test_frontend as ui
from playwright.sync_api import expect
from test_mutations import _exercise
from test_recovery import _MIXED

browser = ui.browser
served = ui.served
records = ui.records
page = ui.page


def test_mixed_scorecards_match_saved_verdicts(database, served, browser):
    detail, _, _ = _exercise(database, _MIXED)
    tab = browser.new_page(viewport={"width": 390, "height": 844})
    try:
        tab.goto(served + "/?company=" + detail["id"])
        comparison = tab.locator("[data-jump]")
        expect(comparison).to_have_count(3)
        for i, item in enumerate(detail["opportunities"]):
            card = item["scorecard"]
            # Match the native rendering of JSON numbers (e.g. 35.0 -> 35, 12.5 -> 12.5).
            expected = f"{card['score']:g}/100"
            expect(comparison.nth(i)).to_contain_text(f"Evidence coverage {expected}")
            comparison.nth(i).click()
            section = tab.locator(f"#opportunity-{i}")
            coverage = section.get_by_role("button", name="Evidence coverage", exact=False)
            expect(coverage).to_contain_text(expected)
            for blocker in card["blockers"]:
                expect(section.get_by_text(blocker, exact=True)).to_be_visible()
            coverage.click()
            for f in card["factors"]:
                factor = section.locator(f'[data-factor="{f["key"]}"]')
                expect(factor).to_contain_text(f["state"].capitalize())
                expect(factor).to_contain_text(f["reason"])
                citations = factor.locator("[data-citation]")
                assert (
                    citations.evaluate_all("els => els.map(e => e.dataset.citation)")
                    == f["evidence_ids"]
                )
        expect(tab.locator("#opportunity-0")).to_contain_text("2 source groups cited")
        expect(tab.locator("#opportunity-2")).to_contain_text("1 source group cited")
        assert tab.locator("#detail").evaluate("el => el.scrollWidth <= el.clientWidth")
    finally:
        tab.close()


def example_scorecard():
    rows = [
        ("rights", "Ownership and licensing", 25, "restricted", ["E01"]),
        ("proprietary", "Proprietary data", 20, "unknown", []),
        ("task", "AI usefulness", 15, "supported", ["E02"]),
        ("scale", "Scale", 10, "partial", ["E99"]),
        ("quality", "Data quality", 10, "unknown", []),
        ("access", "Accessibility", 10, "supported", ["E01"]),
        ("partnership", "Partnership readiness", 10, "unknown", []),
    ]
    return {
        "score": 55,
        "covered_weight": 60,
        "blockers": ["Redistribution is restricted for this dataset."],
        "factors": [
            {
                "key": key,
                "label": label,
                "weight": weight,
                "state": state,
                "reason": f"Fixture {label} " + "x" * 180,
                "evidence_ids": ids,
            }
            for key, label, weight, state, ids in rows
        ],
    }


@pytest.mark.parametrize("width", [360, 1366])
def test_scorecard_citations_and_scope(page, served, records, width):
    row = records[0]
    primary = row["opportunities"][1]
    primary["scorecard"] = example_scorecard()
    row["opportunities"][0].pop("scorecard", None)
    page.set_viewport_size({"width": width, "height": 820})
    page.goto(served + "/?company=" + row["id"])
    detail = page.locator("#detail")
    candidate = page.locator("#opportunity-1")
    coverage = candidate.get_by_role("button", name="Evidence coverage", exact=False)
    expect(coverage).to_have_attribute("aria-expanded", "false")
    expect(coverage).to_contain_text("55/100")
    expect(candidate).to_contain_text(primary["fit"].capitalize())
    expect(candidate.get_by_text(primary["scorecard"]["blockers"][0])).to_be_visible()
    coverage.press("Enter")
    expect(coverage).to_have_attribute("aria-expanded", "true")
    factors = candidate.locator("[data-factor]")
    expect(factors).to_have_count(7)
    for i, item in enumerate(primary["scorecard"]["factors"]):
        factor = factors.nth(i)
        expect(factor).to_contain_text(item["label"])
        expect(factor).to_contain_text(item["reason"])
        expect(factor).to_contain_text(item["state"].capitalize())
    expect(factors.nth(3)).to_contain_text("Source E99 unavailable")
    assert detail.evaluate("el => el.scrollWidth <= el.clientWidth")
    citation = factors.first.get_by_role("button", name="Show source E01", exact=False)
    citation.press("Enter")
    source = detail.locator("#source-E01")
    expect(source.locator("summary")).to_be_focused()
    expect(source.locator("blockquote")).to_have_text(row["evidence"][0]["passage"])
    ui.button(source, "Back to citation").click()
    expect(citation).to_be_focused()
    coverage.press("Space")
    expect(coverage).to_have_attribute("aria-expanded", "false")
    expect(candidate.locator(".fact").first).to_be_visible()
    page.locator('[data-jump="0"]').click()
    expect(page.locator("#opportunity-0")).not_to_contain_text("Evidence coverage")


def test_no_evidence_shows_zero_without_granting_permission(page, served, records):
    row = records[0]
    empty = example_scorecard()
    empty.update(score=0, covered_weight=0, blockers=[])
    for f in empty["factors"]:
        f.update(state="unknown", evidence_ids=[], reason="No relevant source.")
    row["opportunities"][1]["scorecard"] = empty
    page.goto(served + "/?company=" + row["id"])
    candidate = page.locator("#opportunity-1")
    coverage = candidate.get_by_role("button", name="Evidence coverage", exact=False)
    expect(coverage).to_contain_text("0/100")
    coverage.click()
    expect(candidate.locator("[data-factor] button")).to_have_count(0)
    expect(candidate).to_contain_text("Unknown")
    expect(candidate).to_contain_text("licensing")


@pytest.mark.parametrize("width", [360, 1366])
def test_external_timer_when_native_schedule_absent(page, served, records, width):
    timer = dict(ui.run(512, "workflow_dispatch", "complete"), source="cron-job.org")
    data = dict(ui.workspace(records, [timer]), scope="unfiltered", last_clean_schedule=None)
    page.route(served + "/companies", lambda route: route.fulfill(json=data))
    page.set_viewport_size({"width": width, "height": 820})
    page.goto(served)
    activity = page.get_by_label("Automation activity")
    expect(activity).to_contain_text("External timer")
    expect(activity).to_contain_text("Complete")
    expect(activity).not_to_contain_text("None recorded")
    expect(activity).not_to_contain_text("No successful schedule yet")
    expect(page.get_by_text("Showing all saved assessments.", exact=False)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("link", name="Run history").click()
    expect(page.get_by_role("main")).to_contain_text("GitHub schedule")
    latest = page.get_by_role("heading", name="Latest scheduled run").locator("..")
    expect(latest).not_to_contain_text("#512")
    expect(latest).to_contain_text("No run recorded")


def test_interrupted_workspace_read_recovers_without_user_action(page, served, records):
    requests = []

    def workspace(route):
        requests.append(route.request.method)
        if len(requests) == 1:
            route.abort("connectionreset")
        else:
            route.fulfill(json=ui.workspace(records))

    page.route(served + "/companies", workspace)
    page.goto(served)
    expect(page.get_by_role("link", name=records[0]["company"])).to_be_visible()
    assert requests == ["GET", "GET"]


@pytest.mark.parametrize("width", [360, 1366])
def test_offline_keeps_results_then_refreshes_on_reconnect(page, served, records, width):
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(served)
    company = page.get_by_role("link", name=records[0]["company"])
    expect(company).to_be_visible()
    page.get_by_role("searchbox").fill("Juniper")
    try:
        page.context.set_offline(True)
        expect(page.get_by_text("You’re offline.", exact=False)).to_be_visible()
        expect(company).to_be_visible()
        records[0]["company"] = "Juniper after reconnect (fictional)"
    finally:
        page.context.set_offline(False)
    expect(page.get_by_text("You’re offline.", exact=False)).to_have_count(0)
    expect(page.get_by_role("link", name=records[0]["company"])).to_be_visible()
    expect(page.get_by_role("searchbox")).to_have_value("Juniper")
