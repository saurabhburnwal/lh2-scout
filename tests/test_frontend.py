"""Playwright UI contracts with fictional HTTP responses and the real production bundle.

The provider-to-DOM assertions, including 0/1/2/3 candidates, live in test_dashboard.
These fixtures exercise browser-only cases such as an API-selected second candidate.
"""

import re
from urllib.parse import urlsplit
from uuid import UUID

import pytest
import test_dashboard
from playwright.sync_api import expect
from test_recovery import _FIXTURE, _MIXED, _discover

from scout.judge import parse
from scout.results import primary

browser = test_dashboard.browser
served = test_dashboard.served
STAMP = "2026-01-07T13:07:00Z"
CODE = "not-a-live-code"
SHEET = "https://docs.google.com/spreadsheets/d/fixture-only/edit"


def company(index, name, domain, primary_index):
    row = {
        "company": name,
        "id": str(UUID(int=index)),
        "country": "India",
        "domain": domain,
        "opportunity_count": 3,
        "updated_at": STAMP,
        "status": "COMPLETE",
        "reason": "",
        "primary_index": primary_index,
        "abstention": None,
    }
    sources = _discover(name, domain)["evidence"]
    validated = parse(_MIXED, sources)["opportunities"]
    # Deliberately provide a different server order from the database ranking.
    row["opportunities"] = [validated[2], validated[0], validated[1]]
    row["evidence"] = [{k: v for k, v in e.items() if k != "page_text"} for e in sources]
    row["primary"] = primary(row)
    return row


def run(number, trigger, status):
    return {
        "id": str(number),
        "trigger": trigger,
        "status": status,
        "url": f"https://github.com/fixture/scout/actions/runs/{number}",
        "revision": "fixture",
        "started_at": STAMP,
        "ended_at": None if status == "running" else "2026-01-07T13:09:48Z",
        "stage": {
            "complete": "Scan complete",
            "failed": "Sheet unavailable",
            "running": "Collecting public evidence",
        }[status],
        "new_rows": 3,
        "synced": 4,
        "skipped": 5,
        "failed": int(status == "failed"),
        "model_calls": 2,
        "opportunities": 6,
        "error": None,
    }


@pytest.fixture
def records():
    first = company(1, _FIXTURE["company"], _FIXTURE["domain"], 1)
    first["model"] = {
        "model": "fixture",
        "requests": 1,
        "state": "VALIDATED",
        "owner": "201",
        "received_at": STAMP,
        "dispatched_at": STAMP,
    }
    return [
        first,
        company(2, "Zephyr (fictional)", "aeronaut.example", 0),
        company(3, "Acorn (fictional)", "desk.example", 2),
    ]


def workspace(records, history=()):
    return {
        "companies": [
            {
                k: v
                for k, v in row.items()
                if k not in {"opportunities", "evidence", "abstention", "model", "primary_index"}
            }
            for row in records
        ],
        "history": list(history),
        "runs": list({r["trigger"]: r for r in reversed(history)}.values()),
        "last_schedule": next(
            (r for r in history if r["trigger"] == "schedule" and r["status"] == "complete"), None
        ),
    }


@pytest.fixture
def page(browser, served, records):
    context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
    tab = context.new_page()
    tab.set_default_timeout(5000)
    faults = []
    tab.on("pageerror", lambda exc: faults.append(str(exc)))
    tab.on(
        "console",
        lambda msg: (
            faults.append(msg.text)
            if msg.type == "error" and not msg.text.startswith("Failed to load resource:")
            else None
        ),
    )
    tab.add_init_script("""window.violations = [];
    window.addEventListener("securitypolicyviolation", e => window.violations.push(e.violatedDirective))""")

    def allow_local(route):
        request = route.request
        path = urlsplit(request.url).path
        if (
            request.method == "GET"
            and request.url.startswith(served + "/")
            and (path in ("/", "/health") or path.startswith("/static/"))
        ):
            route.continue_()
        else:
            faults.append("Unhandled network request in isolated browser test")
            route.abort()

    context.route("**/*", allow_local)
    tab.route(served + "/companies", lambda route: route.fulfill(json=workspace(records)))
    by_url = {served + "/companies/" + item["id"]: item for item in records}
    tab.route(served + "/companies/*", lambda route: route.fulfill(json=by_url[route.request.url]))
    yield tab
    try:
        assert not tab.evaluate("window.violations")
        assert not faults
        assert CODE not in tab.url
        assert CODE not in tab.evaluate("JSON.stringify([localStorage,sessionStorage])")
    finally:
        context.close()


def button(page, label):
    return page.get_by_role("button", name=label, exact=True)


def test_search_sort_and_filter(page, served, records):
    page.goto(served)
    results = page.locator('a[href*="?company="]:visible')
    names = [row["company"] for row in records]
    expect(results).to_have_count(3)
    search = page.get_by_role("searchbox")
    for needle, position in (("JUNIPER", 0), ("aeronaut.example", 1), ("support tickets", 2)):
        search.fill(needle)
        expect(results).to_have_text([names[position]])
    search.fill("missing fixture")
    expect(results).to_have_count(0)
    button(page, "Clear filters").click()
    expect(results).to_have_count(3)
    order = button(page, "Sort by Company")
    order.click()
    expect(results).to_have_text(sorted(names))
    order.click()
    expect(results).to_have_text(sorted(names, reverse=True))
    page.get_by_role("combobox", name="Confidence").select_option(value="MEDIUM")
    expect(results).to_have_count(2)
    button(page, "Investigate 1").click()
    expect(results).to_have_text([names[2]])
    button(page, "Clear filters").click()
    expect(results).to_have_count(3)


def test_keyboard_route_and_focus(page, served, records):
    page.goto(served)
    search = page.get_by_role("searchbox")
    search.fill("Juniper")
    target = page.get_by_role("link", name=records[0]["company"])
    url = served + "/?company=" + records[0]["id"]
    expect(target).to_have_attribute("href", "/?company=" + records[0]["id"])
    target.focus()
    page.keyboard.press("Enter")
    expect(page).to_have_url(url)
    expect(page.locator("#report h2")).to_have_text(records[0]["company"])
    page.go_back()
    expect(page.locator("#detail")).to_be_hidden()
    expect(target).to_be_focused()
    expect(search).to_have_value("Juniper")
    page.go_forward()
    expect(page).to_have_url(url)
    expect(page.locator("#report h2")).to_be_visible()
    page.keyboard.press("Escape")
    expect(target).to_be_focused()
    expect(search).to_have_value("Juniper")


def test_sheet_deep_link_and_nonzero_primary(page, served, records):
    record = records[0]
    url = served + "/?company=" + record["id"]
    page.goto(url)
    candidates = page.locator("details.candidate")
    expect(candidates).to_have_count(3)
    expect(candidates.locator('[data-field="dataset"]')).to_have_text(
        [x["dataset"] for x in record["opportunities"]]
    )
    assert candidates.evaluate_all("items=>items.map(item=>item.open)") == [False, True, False]
    expect(candidates.nth(1)).to_have_attribute("data-primary", "true")
    button(page, "Copy link").click()
    page.wait_for_function("async url=>await navigator.clipboard.readText()===url", arg=url)
    page.locator('[data-jump="2"]').click()
    selected = candidates.nth(2)
    expect(selected.locator(".fact")).to_be_visible()
    button(selected, "Copy question").click()
    page.wait_for_function(
        "async question=>await navigator.clipboard.readText()===question",
        arg=record["opportunities"][2]["follow_up"],
    )
    evidence_button = selected.locator('[data-citation="E03"]')
    publisher = record["evidence"][2]["publisher"]
    expect(evidence_button).to_have_accessible_name(f"Show source E03 {publisher}")
    evidence_button.click()
    source = page.locator("#source-E03")
    expect(source).to_have_attribute("data-highlighted", "true")
    expect(source.locator("summary")).to_be_focused()
    expect(source.locator("blockquote")).to_be_in_viewport()
    expected = record["evidence"][2]
    assert source.locator("blockquote").inner_text() == expected["passage"]
    link = source.locator("a")
    expect(link).to_have_attribute("href", expected["url"])
    expect(link).to_have_attribute("rel", re.compile("noreferrer"))
    expect(link).to_have_attribute("target", "_blank")
    expect(source).not_to_have_attribute("data-highlighted", "true")
    button(source, "Back to citation").click()
    expect(selected.locator('[data-citation="E03"]')).to_be_focused()


def test_untrusted_passage_and_url_are_inert(page, served, records):
    entry = records[0]["evidence"][0]
    entry.update(url="javascript:alert(1)", passage="<img src=x onerror=alert(1)>")
    page.goto(served + "/?company=" + records[0]["id"])
    page.locator('[data-citation="E01"]').click()
    source = page.locator("#source-E01")
    expect(source.locator("blockquote")).to_have_text(entry["passage"])
    expect(source.locator("a,img")).to_have_count(0)


def test_protected_sheet_and_cancel(page, served):
    bodies = []

    def sheet(route):
        bodies.append(route.request.post_data_json)
        route.fulfill(json={"url": SHEET})

    page.route(served + "/sheet", sheet)
    page.goto(served)
    button(page, "Open Sheet").click()
    field = page.get_by_label("Reviewer code")
    expect(field).to_have_attribute("type", "password")
    field.fill(CODE)
    page.keyboard.press("Escape")
    expect(page.get_by_role("dialog")).to_be_hidden()
    assert not bodies
    button(page, "Open Sheet").click()
    expect(field).to_have_value("")
    field.fill(CODE)
    button(page, "Unlock Sheet").click()
    expect(page.locator(f'a[href="{SHEET}"]')).to_be_visible()
    assert bodies == [{"code": CODE}]
    page.keyboard.press("Escape")
    expect(page.locator(f'a[href="{SHEET}"]')).to_have_count(0)


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (422, "Check the request and try again."),
        (429, "Too many attempts. Wait one minute."),
        (502, "GitHub could not confirm the workflow request."),
    ],
)
def test_dispatch_error_no_replay(page, served, status, message):
    requests = []

    def rejected(route):
        requests.append(route.request.post_data_json)
        detail = [{"input": CODE, "msg": "Validation error"}] if status == 422 else message
        route.fulfill(status=status, json={"detail": detail})

    page.route(served + "/runs", rejected)
    page.clock.install()
    page.goto(served)
    button(page, "Run now").click()
    page.get_by_label("Reviewer code").fill(CODE)
    button(page, "Start scan").click()
    expect(page.get_by_role("dialog")).to_contain_text(message)
    expect(page.get_by_role("dialog")).not_to_contain_text(CODE)
    expect(page.get_by_label("Reviewer code")).to_have_value("")
    page.clock.run_for(15000)
    assert requests == [{"code": CODE}]


def test_loading_error_recovers(page, served, records):
    def unavailable(route):
        route.fulfill(status=503, json={"detail": "Database unavailable. Retry shortly."})

    page.route(served + "/companies", unavailable)
    page.goto(served)
    retry = button(page, "Retry")
    expect(retry).to_be_visible()
    page.unroute(served + "/companies", unavailable)
    retry.click()
    expect(page.get_by_role("link", name=records[0]["company"])).to_be_visible()
    page.route(
        served + "/companies/*",
        lambda route: route.fulfill(status=404, json={"detail": "Assessment not found"}),
    )
    page.get_by_role("link", name=records[0]["company"]).click()
    expect(page.locator("#detail")).to_contain_text(re.compile("not found", re.IGNORECASE))
    page.keyboard.press("Escape")
    expect(page.locator("#detail")).to_be_hidden()


@pytest.mark.parametrize("outcome", ["complete", "failed"])
def test_one_dispatch_refresh_and_stop_polling(page, served, records, outcome):
    posts, polls = [], []
    final = run(201, "workflow_dispatch", outcome)

    def summary(route):
        data = workspace(records, [final]) if len(polls) >= 2 else workspace(records[:1])
        route.fulfill(json=data)

    def dispatch(route):
        posts.append((route.request.method, route.request.post_data_json))
        route.fulfill(
            status=202, json={"id": "201", "trigger": final["trigger"], "status": "queued"}
        )

    def poll(route):
        polls.append(route.request.method)
        route.fulfill(json=final if len(polls) >= 2 else run(201, "workflow_dispatch", "running"))

    page.route(served + "/companies", summary)
    page.route(served + "/runs", dispatch)
    page.route(served + "/runs/201", poll)
    page.clock.install()
    page.goto(served)
    expect(page.locator('a[href*="?company="]:visible')).to_have_count(1)
    button(page, "Run now").click()
    page.get_by_label("Reviewer code").fill(CODE)
    button(page, "Start scan").dblclick()
    expect(button(page, "Run now")).to_be_disabled()
    expect(page.get_by_text("Collecting public evidence", exact=False).first).to_be_visible()
    page.clock.run_for(5100)
    expect(page.locator('a[href*="?company="]:visible')).to_have_count(3)
    expect(page.get_by_label("Automation activity")).to_contain_text(outcome.title())
    expect(button(page, "Run now")).to_be_enabled()
    page.clock.run_for(20000)
    assert posts == [("POST", {"code": CODE})]
    assert polls == ["GET", "GET"]


@pytest.mark.parametrize(
    ("width", "height"),
    [(1920, 1080), (1440, 900), (1280, 800), (1024, 768), (768, 1024), (390, 844), (375, 812)],
)
def test_layout_and_history(page, served, records, width, height):
    def fits():
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")

    history = [
        run(203, "schedule", "failed"),
        run(202, "workflow_dispatch", "complete"),
        run(201, "schedule", "complete"),
    ]
    page.route(served + "/companies", lambda route: route.fulfill(json=workspace(records, history)))
    page.set_viewport_size({"width": width, "height": height})
    page.goto(served)
    row = page.get_by_role("link", name=records[0]["company"])
    expect(row).to_be_visible()
    fits()
    row.press("Enter")
    expect(page.locator("#report h2")).to_be_visible()
    page.locator('[data-citation="E01"]').click()
    quote = page.locator("#source-E01 blockquote")
    expect(quote).to_be_in_viewport()
    assert quote.evaluate("el=>el.scrollWidth<=el.clientWidth")
    assert page.locator("#detail").evaluate("el=>el.scrollWidth<=el.clientWidth")
    page.keyboard.press("Escape")
    page.get_by_role("link", name="Run history").click()
    expect(page).to_have_url(served + "/?view=runs")
    latest = ["Latest scheduled run", "Latest manual run", "Last successful schedule"]
    for item, title in zip(history, latest, strict=True):
        selector = f'a[href="{item["url"]}"]'
        summary = page.get_by_role("heading", name=title).locator("..")
        expect(summary.locator(selector)).to_be_visible()
        entry = page.locator("tbody tr").filter(has=page.locator(selector))
        expect(entry).to_contain_text(item["stage"])
        expect(entry).to_contain_text(item["status"].title())
        for i, key in enumerate(
            ["new_rows", "synced", "skipped", "failed", "model_calls", "opportunities"], start=3
        ):
            expect(entry.locator("td").nth(i)).to_contain_text(str(item[key]))
    fits()


def test_mobile_close_restores_scrolled_company_list(page, served, records):
    many = [
        {**records[0], "id": str(UUID(int=i)), "company": f"Research fixture {i:02}"}
        for i in range(24)
    ]
    page.route(served + "/companies", lambda route: route.fulfill(json=workspace(many)))
    by_id = {company["id"]: company for company in many}
    page.route(
        served + "/companies/*",
        lambda route: route.fulfill(json=by_id[route.request.url.rsplit("/", 1)[-1]]),
    )
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(served)
    name = many[12]["company"]
    link = page.get_by_role("link", name=name, exact=True)
    link.scroll_into_view_if_needed()
    before = link.bounding_box()["y"]
    link.click()
    expect(page.locator("#report h2")).to_have_text(name)
    button(page, "Close assessment").click()
    expect(link).to_be_focused()
    assert abs(link.bounding_box()["y"] - before) < 3


@pytest.mark.parametrize(("column", "rank"), [("Fit", [0, 2, 1]), ("Confidence", [0, 1, 2])])
def test_ranked_sort_keeps_ungraded_last(page, served, records, column, rank):
    # Make confidence order deliberately different from fit order.
    records[2]["opportunities"][2]["confidence"] = "LOW"
    records[2]["primary"] = primary(records[2])
    ungraded = []
    for i, status in enumerate(("PROVIDER_ERROR", "NEEDS_IDENTITY"), start=4):
        row = {
            **records[1],
            "id": str(UUID(int=i)),
            "company": f"Ungraded fixture {i}",
            "status": status,
            "opportunities": [],
            "opportunity_count": 0,
            "primary_index": None,
        }
        row["primary"] = primary(row)
        ungraded.append(row)
    page.route(
        served + "/companies", lambda route: route.fulfill(json=workspace(ungraded + records))
    )
    page.goto(served)
    results = page.locator('a[href*="?company="]:visible')
    sort = button(page, "Sort by " + column)
    for indices in (rank, rank[::-1]):
        sort.click()
        ranked = [records[i]["company"] for i in indices]
        expect(results).to_have_text(ranked + [row["company"] for row in ungraded])


def test_clipboard_refusal_preserves_exact_question_and_link(page, served, records):
    page.add_init_script("""window.refused = [];
        navigator.clipboard.writeText = async text => {
            window.refused.push(text);
            throw new DOMException('Clipboard denied by fixture', 'NotAllowedError');
        };""")
    item = records[0]
    url = served + "/?company=" + item["id"]
    page.goto(url)
    primary_section = page.locator("details.candidate[data-primary=true]")
    button(primary_section, "Copy question").click()
    expect(primary_section.get_by_role("status")).to_have_text(
        "Select the question to copy it manually."
    )
    question = item["opportunities"][item["primary_index"]]["follow_up"]
    assert primary_section.locator('[data-field="follow_up"]').inner_text() == question
    button(page, "Copy link").click()
    expect(button(page, "Use address bar")).to_be_visible()
    assert page.evaluate("window.refused") == [question, url]
    assert page.url == url


def test_retry_scheduled_status_get_then_stop(page, served, records):
    polls = []

    def snapshot(route):
        status = "complete" if len(polls) > 1 else "running"
        route.fulfill(json=workspace(records, [run(412, "schedule", status)]))

    def progress(route):
        polls.append(route.request.method)
        if len(polls) == 1:
            route.fulfill(status=503, json={"detail": "Status unavailable."})
        else:
            route.fulfill(json=run(412, "schedule", "complete"))

    page.route(served + "/companies", snapshot)
    page.route(served + "/runs/412", progress)
    page.clock.install()
    page.goto(served)
    expect(page.get_by_role("alert")).to_contain_text("Status unavailable.")
    page.clock.run_for(15000)
    assert polls == ["GET"]
    button(page, "Retry").click()
    activity = page.get_by_label("Automation activity")
    expect(activity).to_contain_text("Complete")
    expect(activity).not_to_contain_text("No successful schedule yet")
    expect(button(page, "Run now")).to_be_enabled()
    page.clock.run_for(20000)
    assert polls == ["GET", "GET"]


def test_strongest_primary_recommendation_precedes_raw_volume(page, served, records):
    # Fictional companies. A single high-confidence recommendation outranks
    # multiple weaker options. A high-confidence negative stays below both.
    high, negative, medium = records
    high["opportunity_count"] = 1
    negative["primary"].update(fit="DEPRIORITIZE", confidence="HIGH")
    medium["primary"].update(fit="PRIORITIZE", confidence="MEDIUM")
    page.route(
        served + "/companies",
        lambda route: route.fulfill(json=workspace([negative, medium, high])),
    )
    page.goto(served)
    results = page.locator('a[href*="?company="]:visible')
    ranked = [item["company"] for item in (high, medium, negative)]
    expect(results).to_have_text(ranked)
    button(page, "Sort by Opportunities").click()
    expect(results.last).to_have_text(high["company"])
    button(page, "Restore best fit").click()
    expect(results).to_have_text(ranked)
    button(page, "Sort by Company").click()
    page.set_viewport_size({"width": 390, "height": 820})
    order = page.get_by_role("combobox", name="Sort companies")
    order.select_option(label="Best fit")
    expect(results).to_have_text(ranked)
    button(page, "Reverse order").click()
    expect(results).to_have_text(ranked[::-1])
