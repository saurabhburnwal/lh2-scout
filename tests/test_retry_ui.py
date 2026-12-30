"""Retry observability in the production bundle with the isolated frontend fixtures."""

import pytest
import test_frontend as ui
from playwright.sync_api import expect

from scout.results import primary

browser = ui.browser
served = ui.served
records = ui.records
page = ui.page


def attempt(number, code):
    return {
        "attempt_no": number,
        "requests": 1,
        "state": "VALIDATED" if code == 200 else "PROVIDER_ERROR",
        "http_status": code,
        "error_kind": {200: None, 429: "quota_exhausted", 503: "transient"}[code],
        "dispatched_at": ui.STAMP,
    }


def assert_counts(element, total, generated, validated):
    for field, count in [
        ("http_attempts", total),
        ("successful_generations", generated),
        ("validated_assessments", validated),
    ]:
        counter = element.locator(f'[data-field="{field}"]')
        expect(counter).to_be_visible()
        expect(counter).to_have_text(str(count))


@pytest.mark.parametrize("width", [375, 981, 1024, 1440])
def test_recovered_attempts_and_run_accounting(page, served, records, width):
    item = records[0]
    item["model"].update(
        requests=3,
        successful_generations=1,
        validated_assessments=1,
        retry_eligible=False,
        attempts=[attempt(1, 503), attempt(2, 503), attempt(3, 200)],
    )
    run = ui.run(12345678901, "schedule", "complete")
    run.update(model_calls=4, successful_generations=2, validated_assessments=1, failed=1)
    old = ui.run(200, "workflow_dispatch", "complete")
    page.route(
        served + "/companies", lambda route: route.fulfill(json=ui.workspace(records, [run, old]))
    )
    page.set_viewport_size({"width": width, "height": 840})
    page.goto(served + "/?company=" + item["id"])
    report = page.locator("#report")
    assert_counts(report, 3, 1, 1)
    history = report.locator('[data-field="attempt_history"]')
    expect(history.locator("summary")).to_contain_text("HTTP 503")
    expect(history.locator("summary")).to_contain_text("HTTP 200")
    history.locator("summary").click()
    expect(history.get_by_role("listitem")).to_have_count(3)
    expect(history.get_by_role("listitem").first).to_contain_text("Provider error")
    expect(history.get_by_role("listitem").last).to_contain_text("Validated")
    expect(report.locator('[data-field="retry_status"]')).to_have_count(0)
    assert page.locator("#detail").evaluate("el => el.scrollWidth <= el.clientWidth")
    page.keyboard.press("Escape")
    page.get_by_role("link", name="Run history").click()
    rows = page.locator(".runs tbody tr")
    assert_counts(rows.first, 4, 2, 1)
    expect(rows.first).to_contain_text("Completed with issues")
    assert rows.first.get_by_role("link").evaluate("el => el.offsetHeight < 30")
    expect(rows.last.locator('[data-field="successful_generations"]')).to_have_text("—")
    expect(rows.last.locator('[data-field="validated_assessments"]')).to_have_text("—")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("eligible", [True, False])
def test_provider_retry_eligibility_comes_from_server(page, served, records, eligible):
    item = records[0]
    when = "2026-01-07T13:09:25Z" if eligible else None
    action = "A later scan can retry." if eligible else "Provider quota exhausted."
    code = 503 if eligible else 429
    item.update(
        status="PROVIDER_ERROR",
        reason=f"Provider HTTP {code}.",
        opportunities=[],
        opportunity_count=0,
        primary_index=None,
        next_eligible=when,
        next_action=action,
    )
    item["primary"] = primary(item)
    item["model"].update(
        state="PROVIDER_ERROR",
        attempts=[attempt(1, code)],
        successful_generations=0,
        validated_assessments=0,
        retry_eligible=eligible,
        next_retry=when,
    )
    page.goto(served)
    row = page.locator("#rows tr").filter(has_text=item["company"])
    expect(row).not_to_contain_text("attempt spent")
    if eligible:
        expect(row).to_contain_text("Retry")
    row.get_by_role("link").click()
    report = page.locator("#report")
    assert_counts(report, 1, 0, 0)
    expect(report).to_contain_text(action)
    state = report.locator('[data-field="retry_status"]')
    next_time = report.locator('[data-field="next_eligible"]')
    if eligible:
        expect(state).to_have_text("Retry pending")
        expect(next_time).to_have_attribute("datetime", when)
    else:
        expect(state).to_have_text("No automatic retry")
        expect(next_time).to_have_count(0)


@pytest.mark.parametrize("attempted", [True, False])
def test_deferred_scan_distinguishes_retry_from_first_attempt(page, served, records, attempted):
    item = records[0]
    when = "2026-01-07T13:09:25Z"
    item.update(
        status="DEFERRED",
        reason="Provider cooldown.",
        opportunities=[],
        opportunity_count=0,
        primary_index=None,
        next_eligible=when,
        next_action="The next eligible scan can assess the saved evidence.",
    )
    item["primary"] = primary(item)
    if attempted:
        item["model"].update(
            state="PROVIDER_ERROR",
            attempts=[attempt(1, 503)],
            successful_generations=0,
            validated_assessments=0,
            retry_eligible=True,
            next_retry=when,
        )
    else:
        item["model"] = None
    page.goto(served + "/?company=" + item["id"])
    report = page.locator("#report")
    expect(report.locator('[data-field="next_eligible"]')).to_have_attribute("datetime", when)
    expect(report).to_contain_text(item["reason"])
    if attempted:
        assert_counts(report, 1, 0, 0)
        expect(report.locator('[data-field="retry_status"]')).to_have_text("Retry pending")
    else:
        expect(report).to_contain_text("No model request")
        expect(report.locator('[data-field="retry_status"]')).to_have_count(0)
        expect(report.locator('[data-field="attempt_history"]')).to_have_count(0)
