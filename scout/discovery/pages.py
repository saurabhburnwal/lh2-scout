"""Read public documents and retain only passages revealed by a real click."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

from .network import Blocked, fetch, public_url, site
from .search import Budget

_POLICY = re.compile(
    r"retention|license|agreement|privacy|terms|data[- ]processing|customer[- ]content",
    re.IGNORECASE,
)
_WORKFLOW = re.compile(
    r"logs?|traces?|reports?|analytics|replay|workflows?|sessions?|history|records?|"
    r"support tickets?|transactions?|capture|monitor|integrations?|automation|testing|"
    r"events?|payments?|retention|export|collections?",
    re.IGNORECASE,
)
_CONTEXT = re.compile(
    r"products?|features?|platform|product|customers?|solutions?|developer|docs?|"
    r"help|api|faq|guide|operations?|how it works|learn more|details?|expand|show more",
    re.IGNORECASE,
)
_REJECT = re.compile(
    r"\b(?:buy|delete|demo|download|accept|subscribe|contact|free trial|start now|"
    r"log ?in|sign ?up|sign ?in|register|pricing|contact sales|cookie|checkout|"
    r"submit|send|join|enable|disable|agree|request a|apply|purchase|copy|paste)\b",
    re.IGNORECASE,
)
_BARRIER = re.compile(
    r"verify (?:that )?you are (?:a )?human|access denied|just a moment\.\.\.|"
    r"sign in to (?:continue|view)|are you a robot|enable javascript and cookies|"
    r"complete (?:the |this )?captcha|checking your browser|please log in to continue",
    re.IGNORECASE,
)


def normal(text: str) -> str:
    return " ".join(text.split())


def rank(label: str, url: str = "") -> int:
    text = label + " " + urlsplit(url).path
    if _REJECT.search(text) or len(label) > 150:
        return -1
    return (
        5 * bool(_WORKFLOW.search(text))
        + 3 * bool(_CONTEXT.search(text))
        + bool(_POLICY.search(text))
    )


def policy(url: str) -> bool:
    return bool(_POLICY.search(urlsplit(url).path))


@dataclass
class Page:
    url: str
    title: str
    text: str
    links: list[str] = field(default_factory=list)
    interaction: str = ""
    before: str = ""
    fetched_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def __post_init__(self):
        if _BARRIER.search(self.title + "\n" + self.text[:1200]):
            raise Blocked("Login or browser challenge")


def http_page(url: str, budget: Budget, *, allowed_site: str = "") -> Page:
    doc = fetch(url, budget, allowed_site=allowed_site)
    soup = BeautifulSoup(doc.body, "html.parser")
    title = normal(soup.title.get_text(" ")) if soup.title else ""
    if soup.select_one('input[type="password"]') and not soup.select_one("main p, article p"):
        raise Blocked("Login or browser challenge")
    links = {}
    for a in soup.select("a[href]")[:800]:
        try:
            target = public_url(urljoin(doc.url, a["href"]))
        except ValueError:
            continue
        if target != doc.url:
            links[target] = max(rank(normal(a.get_text(" ")), target), links.get(target, -1))
    for tag in soup.select("script, style, noscript, nav, header, footer, svg, form, [hidden]"):
        tag.decompose()
    content = soup.select_one("main, [role=main], article") or soup.body or soup
    # Keep inline links inside their original sentence. Split only at block boundaries.
    for block in content.select("p,li,dd,div,dt,tr,section,h1,h2,h3,br,blockquote"):
        block.insert_before("\n")
        block.insert_after("\n")
    text = "\n".join(normal(t) for t in content.get_text().splitlines() if t.strip())
    return Page(doc.url, title, text[:180_000], sorted(links, key=links.get, reverse=True))


def _intercept(context, publisher: str, budget: Budget):
    """Supply every permitted request from the same address-pinned transport."""
    assets = 0
    docs = {}
    start = monotonic()

    def handle(route):
        nonlocal assets
        request = route.request
        document = request.resource_type == "document"
        if request.method != "GET" or request.resource_type not in {
            "document",
            "stylesheet",
            "script",
            "fetch",
            "xhr",
        }:
            return route.abort()
        if not document:
            if assets >= 12 or monotonic() - start > 10:
                return route.abort()
            assets += 1
        try:
            if document and request.frame.parent_frame is not None:
                return route.abort()
            doc = fetch(
                request.url, budget, browser=True, asset=not document, allowed_site=publisher
            )
            if document:
                docs[request.url] = doc.url
            return route.fulfill(status=doc.status, content_type=doc.content_type, body=doc.body)
        except (ValueError, OSError, BrowserError) as exc:
            if document:
                budget.failures.append(
                    str(exc) if isinstance(exc, Blocked) else "Browser navigation failed"
                )
            return route.abort()

    context.route("**/*", handle)
    context.route_web_socket("**/*", lambda socket: socket.close())
    return docs


_CONTROLS = "a[href],button:not(form button),summary,[role=button]:not(form *)"


def _visible_text(page) -> str:
    return page.locator("body").inner_text(timeout=2000)[:180_000]


def _controls(page, publisher: str):
    # Read labels and layout in a single DOM query. Each action is a Playwright click.
    elements = page.locator(_CONTROLS).evaluate_all("""els => els.slice(0, 800).map((el, i) => ({
        i, href: el.href || '', label: (el.innerText || el.getAttribute('aria-label') || '').trim(),
        visible: !!el.getClientRects().length && getComputedStyle(el).visibility === 'visible',
        unsafe: !!el.closest('form,[inert]') || el.hasAttribute('download') || el.target === '_blank'
    }))""")
    choices = []
    for el in elements:
        if el["unsafe"] or not el["visible"] or not el["label"]:
            continue
        label = normal(el["label"])
        try:
            href = public_url(el["href"]) if el["href"] else ""
            if href and (site(href) != publisher or href == page.url):
                continue
            score = rank(label, href)
            if score > 0:
                choices.append((score + (3 if href else 0), el["i"], label))
        except ValueError:
            continue
    return sorted(choices, key=lambda item: -item[0])


def browser_page(url: str, budget: Budget, *, qualifies) -> Page:
    publisher = site(public_url(url))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,
            env={"LANG": "C.UTF-8"},
            args=[
                "--host-resolver-rules=MAP * ~NOTFOUND",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--proxy-server=http://blocked.invalid:8080",
                "--proxy-bypass-list=<-loopback>",
            ],
        )
        try:
            context = browser.new_context(
                service_workers="block",
                accept_downloads=False,
                locale="en-US",
                viewport={"width": 1440, "height": 950},
            )
            loaded = _intercept(context, publisher, budget)
            page = context.new_page()
            page.set_default_timeout(3000)
            page.goto(url, wait_until="domcontentloaded", timeout=18_000)
            initial = _visible_text(page)
            Page(page.url, page.title(), initial)
            if page.locator('input[type="password"]:visible').count():
                raise Blocked("Login or browser challenge")
            for _, index, label in _controls(page, publisher)[:3]:
                if budget.remaining() < 2:
                    break
                try:
                    page.locator(_CONTROLS).nth(index).click(timeout=5500)
                    page.wait_for_function(
                        "prior => document.body && document.body.innerText !== prior",
                        arg=initial,
                        timeout=2000,
                    )
                    page.wait_for_load_state("domcontentloaded", timeout=4000)
                    text = _visible_text(page)
                    current = page.url.split("#", 1)[0]
                    if current not in loaded:
                        raise Blocked("Unverified navigation")
                    if text != initial:
                        candidate = Page(
                            loaded[current],
                            page.title(),
                            text,
                            interaction=f"Clicked “{label}”",
                            before=normal(initial),
                        )
                        if qualifies(candidate):
                            return candidate
                        if current != url:
                            break
                except BrowserError:
                    if page.url != url:
                        break
            raise Blocked("No usable public interaction")
        finally:
            browser.close()
