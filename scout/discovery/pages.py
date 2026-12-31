"""Read public documents and retain only passages revealed by a real click."""

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from playwright.sync_api import Error as BrowserError
from playwright.sync_api import TimeoutError as BrowserTimeout
from playwright.sync_api import sync_playwright

from .network import Blocked, fetch, public_url, site
from .search import Budget

_POLICY = re.compile(
    r"retention|licen[cs](?:e|ing)|agreement|privacy|terms|data[- ]processing|customer[- ]content|"
    r"\bdpa\b|ai[- ]addendum|data[- ]ownership|training[- ]policy",
    re.IGNORECASE,
)
_WORKFLOW = re.compile(
    r"\blogs?\b|traces?|reports?|analytics|replay|workflows?|sessions?|history|records?|"
    r"support tickets?|transactions?|capture|monitor|integrations?|automation|testing|"
    r"events?|payments?|retention|export|collections?",
    re.IGNORECASE,
)
_CONTEXT = re.compile(
    r"products?|features?|platform|product|customers?|solutions?|developer|docs?|"
    r"help|api|faq|guide|operations?|how it works|learn more|details?|expand|show more",
    re.IGNORECASE,
)
_INDICATOR = re.compile(
    r"data[- ]licen[cs]|training[- ]data|datasets?|export[- ]fields?|schema|"
    r"data[- ]ownership|ai[- ]addendum|training[- ]policy|outcomes?|"
    r"data[- ]retention|model[- ]training|data[- ]partnerships?|(?:export(?:ing)?[- ]data|"
    r"data[- ]export|recording[- ]retention|audit[- ]logs?|issue[- ]history)",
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
    target = urlsplit(url)
    # Documentation frequently links to a private export screen. Keep guides
    # about settings, but don't spend the last document on an account page.
    if re.match(r"^/(?:account/)?settings(?:/|$)", target.path, re.IGNORECASE) and not (
        target.hostname or ""
    ).startswith(("docs.", "help.", "support.", "developer.", "developers.")):
        return -1
    text = label + " " + target.path
    if _REJECT.search(text) or len(label) > 150:
        return -1
    return (
        5 * bool(_WORKFLOW.search(text))
        + 7 * bool(_INDICATOR.search(text))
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
    disclosure: bool = False
    interaction: str = ""
    before: str = ""
    fetched_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    link_scores: dict[str, int] = field(default_factory=dict)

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
    # Adjacent HTML cells otherwise collapse into "CompletedCanceled". Keep each
    # row together and never invent headers or join values across rows.
    for cell in content.select("td,th"):
        cell.insert_after(" ")
    for block in content.select("p,li,dd,div,dt,tr,section,h1,h2,h3,br,blockquote"):
        block.insert_before("\n")
        block.insert_after("\n")
    text = "\n".join(normal(t) for t in content.get_text().splitlines() if t.strip())
    disclosure = any(
        rank(normal(control.get_text(" "))) > 0
        for control in soup.select("button,summary,[role=button],[role=tab][aria-controls]")[:100]
    )
    return Page(
        doc.url,
        title,
        text[:180_000],
        [u for u in sorted(links, key=links.get, reverse=True) if links[u] >= 0],
        disclosure=disclosure,
        link_scores=links,
    )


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
                docs.clear()
                docs[request.url] = doc.url
            return route.fulfill(status=doc.status, content_type=doc.content_type, body=doc.body)
        except (ValueError, OSError, BrowserError) as exc:
            if document:
                budget.failures.append(
                    str(exc)
                    if isinstance(exc, Blocked)
                    else "Browser budget exhausted"
                    if isinstance(exc, TimeoutError)
                    else "Browser navigation failed"
                )
            return route.abort()

    context.route("**/*", handle)
    context.route_web_socket("**/*", lambda socket: socket.close())
    return docs


_CONTROLS = "a[href],button,summary,[role=button],[role=tab][aria-controls]"
# Apply the same exclusions when finding a control and again after any DOM remount.
_EXCLUDED = (
    'form,[inert],[aria-disabled="true"],[disabled],[download],'
    '[target="_blank"],[role="tab"][aria-selected="true"]'
)


def _visible_text(page) -> str:
    return page.locator("body").inner_text(timeout=2000)[:180_000]


def _controls(page, publisher: str, tried):
    # Re-scan after every DOM mutation. Resolve the actual element and recheck
    # its label and destination before clicking, never replay a stale nth locator.
    elements = page.locator(_CONTROLS).evaluate_all(
        """(els, excluded) => {
            const choices = []
            // Large documentation trees often have hundreds of hidden links before
            // the article. Only count visible controls and retain their DOM indices.
            for (let i = 0; i < Math.min(els.length, 6000) && choices.length < 800; ++i) {
                const el = els[i]
                if (!el.getClientRects().length || getComputedStyle(el).visibility !== 'visible'
                        || el.closest(excluded)) continue
                choices.push({
                    i, href: el.href || '',
                    label: (el.innerText || el.getAttribute('aria-label') || '').trim(),
                    tab: el.matches('[role="tab"][aria-controls]') && !!el.hash,
                    disclosure: el.matches('details:not([open]) > summary,[role="tab"][aria-controls],[aria-expanded="false"]'),
                    navigation: !!el.closest('nav,header,footer,aside,[role="navigation"],[role="menu"],[class*="sidebar" i]'),
                    content: !!el.closest('main,article,[role="main"]'),
                })
            }
            return choices
        }""",
        _EXCLUDED,
    )
    choices = []
    for el in elements:
        if not el["label"]:
            continue
        label = normal(el["label"])
        try:
            href = public_url(el["href"]) if el["href"] else ""
            if href and site(href) != publisher:
                continue
            if href and href == page.url.split("#", 1)[0]:
                # A fragment link can expose a tab panel without loading a document.
                if not el["tab"] or el["href"].split("#", 1)[0] != href:
                    continue
                href = ""
            score = rank(label, href)
            if score <= 0 or (label, el["href"]) in tried:
                continue
            if re.search(r"\b(?:watch|play)\b.*\bvideo\b", label, re.IGNORECASE):
                continue
            # A disclosure in the document is more likely to reveal useful
            # text than a global menu. Prefer it within the same click budget.
            if el["navigation"]:
                score -= 4 if href else 12
            elif not href:
                score += 10 if el["content"] else 3
                if el["disclosure"]:
                    score += 6
            elif el["content"]:
                score += 5
            choices.append((score, el, label))
        except ValueError:
            continue
    return sorted(choices, key=lambda item: -item[0])


def _verified(page, loaded):
    current = page.url.split("#", 1)[0]
    if not loaded or current != next(reversed(loaded)):
        raise Blocked("Unverified destination")
    if page.locator('input[type="password"]:visible').count():
        raise Blocked("Login or browser challenge")
    return Page(loaded[current], page.title(), _visible_text(page))


def _interact(page, loaded, publisher, budget, qualifies):
    tried = set()
    seen = []
    inert = 0
    for _ in range(3):
        if budget.remaining() < 2:
            raise Blocked("Browser budget exhausted")
        # Hydration can replace a document in the middle of reading its controls.
        # Re-read the new document before clicking. Never count navigation itself
        # as an interaction or click a control from the previous page.
        visits = budget.browser_visits
        try:
            initial = _verified(page, loaded)
            seen.append(normal(initial.text))
            choices = _controls(page, publisher, tried)
        except BrowserError:
            if budget.browser_visits == visits or page.is_closed():
                raise
            continue
        if budget.browser_visits != visits:
            continue
        if not choices:
            if not tried:
                budget.failures.append("Missing controls")
            break
        choice = choices[0]
        if inert == 2 and budget.browser_visits < 2 and budget.visits < 8:
            # Two inert disclosures can indicate a script-dependent article.
            # Use the last click for a public, same-host article when possible.
            for candidate in choices:
                control = candidate[1]
                if (
                    control["content"]
                    and not control["navigation"]
                    and not control["tab"]
                    and urlsplit(control["href"]).hostname == urlsplit(page.url).hostname
                ):
                    choice = candidate
                    break
        _, el, label = choice
        tried.add((label, el["href"]))
        try:
            handle = page.evaluate_handle(
                """([selector, choice, excluded]) => {
                const el=document.querySelectorAll(selector)[choice.i]
                if (!el || el.closest(excluded) || (el.href || '') !== choice.href ||
                    (el.innerText || el.getAttribute('aria-label') || '').trim() !== choice.label)
                    return null
                return el
            }""",
                [_CONTROLS, el, _EXCLUDED],
            ).as_element()
            if not handle:
                continue
            handle.click(timeout=min(4500, budget.remaining() * 1000))
            until = min(monotonic() + 2, budget.deadline)
            changed = False
            previous = initial.text
            while monotonic() < until:
                page.wait_for_timeout(100)
                candidate = _verified(page, loaded)
                if candidate.text == previous:
                    continue
                previous = candidate.text
                changed = True
                candidate.interaction = f"Clicked “{label}”"
                candidate.before = " ".join(seen)
                if qualifies(candidate):
                    return candidate
            if not changed and not el["href"]:
                inert += 1
            budget.failures.append("Rejected content" if changed else "No new text")
        except BrowserTimeout:
            budget.failures.append("Browser timeout")
        except BrowserError:
            budget.failures.append("Browser navigation failed")
        if page.is_closed():
            break
    raise Blocked("No usable public interaction")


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
            try:
                page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=min(18_000, max(1, budget.remaining() * 1000)),
                )
            except BrowserTimeout:
                raise Blocked("Browser timeout") from None
            except BrowserError:
                raise Blocked("Browser navigation failed") from None
            return _interact(page, loaded, publisher, budget, qualifies)
        finally:
            browser.close()
