"""Bounded, deterministic discovery for a single company. No inference calls."""

import hashlib
import re
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError

from .network import Blocked, canonical_domain, homepage, public_url, site
from .pages import Page, browser_page, http_page, normal, policy, rank
from .search import Budget, search

__all__ = ["canonical_domain", "discover"]


def _name(value: str) -> str:
    return "".join(re.findall(r"[^\W_]", value.casefold()))


def _brand(company: str) -> str:
    short = re.sub(
        r"(?:[ ,]+(?:incorporated|inc|corp|corporation|ltd|llc|pvt|private limited|co|plc)\.?)+$",
        "",
        company,
        flags=re.IGNORECASE,
    )
    return _name(short)


def _mentions(brand: str, text: str) -> bool:
    """Allow joined or spaced names without matching a longer brand by substring."""
    words = re.findall(r"[^\W_]+", text.casefold())
    for start, word in enumerate(words):
        if not brand.startswith(word):
            continue
        end = start
        while len(word) < len(brand) and end + 1 < len(words):
            end += 1
            word += words[end]
        if word == brand:
            return True
    return False


def _clean(urls: list[str]) -> list[str]:
    candidates = []
    for url in urls:
        try:
            target = public_url(url)
        except ValueError:
            continue
        if target not in candidates and rank("", target) >= 0:
            candidates.append(target)
    return candidates


def _matching_site(brand: str, leads: list[str]) -> str:
    # Search order isn't an identity signal. Require a unique exact brand and
    # subsequently check both the official page and another publisher.
    candidates = {}
    for url in leads:
        root = site(url)
        if canonical_domain(url) and _name(root.split(".")[0]) == brand:
            host = urlsplit(url).hostname
            candidates.setdefault(root, host if host == "www." + root else root)
    if len(candidates) == 1:
        return homepage(next(iter(candidates.values())))
    return ""


_RECORD = re.compile(
    r"\b(?:records?|logs?|captures?|histories|history|requests?|results?|analytics|events?|"
    r"leads?|outcomes?|issues?|bookings?|transactions?|interactions?|datasets?|ratings?|"
    r"test(?:s|ing)?|screens?(?:hots?)?|traces?|tickets?|messages?|calls?|sessions?|"
    r"tasks?|orders?|api|data|documents?|videos?|reports?|payments?|flows?|files?|"
    r"actions?|images?|workflows?|responses?|demonstrations?|feedback|evaluations?|"
    r"decisions?|content|invoices?|errors?|labels?)\b",
    re.IGNORECASE,
)
_ACTION = re.compile(
    r"\b(?:generat|collect|process|classif|record|captur|train|tag|track|monitor|connect|"
    r"test|evaluat|report|aggregat|manag|automat|replay|provid|stor|retain|retent|"
    r"analy[sz]|predict|link|send|receiv|sync|creat|reconcil|approv|accept|"
    r"generat|delet|evaluat|produc|log|debug|return|assess|sav|detect|resolv|"
    r"upload|show|deliver|identif|display|review|verif|integrat|search|filter|"
    r"build|view|share|export|import|run|access|support|licens|exclud|restrict|"
    r"prohibit|own|authoriz|limit|use(?!r))\w*\b",
    re.IGNORECASE,
)
_RESTRICTION = re.compile(
    r"retention|retain|delet|exclu|prohibit|restricted|may not|consent|"
    r"only for|not (?:use|permitted)|licen[cs]|ownership|customer (?:data|content)",
    re.IGNORECASE,
)
_NOISE = re.compile(
    r"cookie|all rights reserved|www\.|https?://|do not sell|sign up|"
    r"free trial|privacy policy|subscribe|ignore (?:all|these|previous)|"
    r"mark this high|system prompt|api key|no credit card|partner pricing|price quote|billing period|"
    r"(?:disregard|override|follow|ignore).{0,30}(?:prompt|instructions|rules)|return only json",
    re.IGNORECASE,
)


def _passages(page: Page) -> list[str]:
    """Pick distinct intact paragraphs. Restriction clauses outrank marketing copy."""
    choices = []
    for line in page.text.splitlines():
        text = normal(line)
        if len(text) > 650:
            # A single sentence and its immediate neighbor retain nearby qualifications.
            lines = re.split(r"(?<=[.!?]) +", text)
            segments = [
                " ".join(lines[i : i + 2])
                if i + 1 < len(lines) and len(s) + len(lines[i + 1]) < 650
                else s
                for i, s in enumerate(lines)
            ]
        else:
            segments = [text]
        for segment in segments:
            if page.before:
                # An inline spinner or counter beside a static paragraph is
                # not a disclosure. Keep only contiguous, newly visible text.
                sentences = re.split(r"(?<=[.!?]) +", segment)
                while sentences and sentences[0] in page.before:
                    sentences.pop(0)
                while sentences and sentences[-1] in page.before:
                    sentences.pop()
                segment = " ".join(sentences)
                if not segment or segment[: max(40, len(segment) * 4 // 5)] in page.before:
                    continue
            if not 45 <= len(segment) <= 650 or segment in page.before or _NOISE.search(segment):
                continue
            records = set(_RECORD.findall(segment.lower()))
            actions = set(_ACTION.findall(segment.lower()))
            if not records or not actions or len(segment.split()) < 8:
                continue
            # Omit sentence fragments from menus and stacked navigation links.
            if (
                not re.search(r"[.!?]", segment)
                and sum(word[0].isupper() for word in segment.split()) > 2
            ):
                continue
            score = 2 * min(5, len(records)) + min(3, len(actions))
            if _RESTRICTION.search(segment):
                score += 6
            if 80 <= len(segment) <= 350:
                score += 2
            choices.append((score, segment))
    return [s for _, s in sorted(choices, key=lambda pair: -pair[0])[:15]]


def _similar(a: str, b: str) -> bool:
    x, y = _name(a), _name(b)
    left, right = set(a.lower().split()), set(b.lower().split())
    return (
        x in y
        or y in x
        or len(left & right) >= 0.8 * min(len(left), len(right))
        or SequenceMatcher(None, x, y).ratio() >= 0.84
    )


def _packet(pages: list[Page], company_site: str, brand: str) -> list[dict]:
    evidence = []
    for page in pages:
        publisher = urlsplit(page.url).hostname
        origin = site(page.url)
        independent = origin != company_site
        if re.search(
            r"press release|provided by|originally published|newswire",
            page.title + page.text[:500],
            re.IGNORECASE,
        ):
            origin = company_site
        count = 0
        for passage in _passages(page):
            # A partner page can discuss several vendors. Its highest ranked
            # paragraph may describe someone else's retention or license terms.
            if independent and not _mentions(brand, passage):
                continue
            if any(_similar(other["passage"], passage) for other in evidence):
                continue
            evidence.append(
                {
                    "id": f"E{len(evidence) + 1:02}",
                    "url": page.url,
                    "publisher": publisher,
                    "source_group": origin,
                    "method": "playwright" if page.interaction else "http",
                    "interaction": page.interaction,
                    "passage": passage,
                    "fetched_at": page.fetched_at,
                    "content_hash": hashlib.sha256(normal(page.text).encode()).hexdigest(),
                    "page_text": page.text,
                }
            )
            count += 1
            if count == 2 or len(evidence) >= 10:
                break
        if len(evidence) == 10:
            break
    return evidence


def _read(url: str, budget: Budget, *, browser=False, allowed_site="") -> Page | None:
    try:
        if browser:
            return browser_page(url, budget, qualifies=_passages)
        return http_page(url, budget, allowed_site=allowed_site)
    except Blocked as exc:
        budget.failures.append(str(exc))
    except TimeoutError:
        budget.failures.append("Browser budget exhausted" if browser else "Page budget exhausted")
    except (ValueError, OSError, BrowserError):
        budget.failures.append("Browser failed" if browser else "Page unavailable")
    return None


def _corroborates(page: Page, brand: str, root: str, official: Page, *, supplied: bool) -> bool:
    visible = page.title + " " + page.text
    if site(page.url) == root:
        return False
    if re.search(
        r"\b(?:directory|backlinks?|syndicated|press release|newswire|provided by|originally published)\b",
        visible[:1200],
        re.IGNORECASE,
    ):
        return False
    if not any(
        _mentions(brand, p) and len(set(_RECORD.findall(p.lower()))) >= 2 for p in _passages(page)
    ):
        return False
    if root in visible.lower() or any(site(link) == root for link in page.links):
        return True
    # With an explicit domain, the partner may only name the brand and workflow.
    # Avoid crediting a same-name mention in an unrelated article or catalogue.
    terms = set(_RECORD.findall(official.text.lower()))
    return (
        supplied
        and _name(root.split(".")[0]) == brand
        and _mentions(brand, page.title)
        and len(terms & set(_RECORD.findall(page.text.lower()))) >= 2
    )


def _priority(url):
    host = urlsplit(url).hostname or ""
    # A documentation host often has no path at all. Keep its index in
    # contention ahead of a generic product page, behind specific guides.
    priority = rank("", url)
    if host.startswith(("docs.", "developer.", "developers.")):
        return priority + 9
    return priority + 4 * int(host.startswith(("help.", "support.")))


def discover(company: str, website: str = "", country: str = "", *, retry=0) -> dict:
    """Resolve, investigate, and report the pre-inference state plus scoped evidence."""
    stage = "identity"
    budget = Budget()
    company, website, country = (normal(value) for value in (company, website, country))
    brand = _brand(company)
    domain = canonical_domain(website)
    evidence = []

    def result(status, reason=""):
        failures = list(dict.fromkeys(budget.failures))
        if status == "COLLECTION_INCOMPLETE" and failures:
            reason += " " + ". ".join(failures[:3]) + "."
        return {
            "domain": domain,
            "status": status,
            "reason": reason,
            "evidence": evidence,
            "visits": budget.visits,
            "browser_visits": budget.browser_visits,
            "searches": budget.searches,
            "failures": failures,
            "stage": stage,
            "retry_after": budget.retry_after,
        }

    identify = "Please provide the official company domain to disambiguate this name."
    if len(brand) < 2 or len(company) > 180 or len(country) > 80 or (website and not domain):
        return result("NEEDS_IDENTITY", identify)
    leads = []
    if website:
        url = homepage(website)
    else:
        leads = _clean(search(f"{company} {country} company official website", budget))
        url = _matching_site(brand, leads)
        if not url:
            if budget.failures and not leads:
                return result("COLLECTION_INCOMPLETE", "Identity search unavailable.")
            return result("NEEDS_IDENTITY", identify)
        domain = canonical_domain(url)
    root = site(url)
    stage = "homepage"
    home = _read(url, budget, allowed_site=root)
    if not home:
        return result(
            "COLLECTION_INCOMPLETE", "Could not open the official site. Check the domain."
        )
    if brand not in _name(home.title + " " + home.text[:9000]):
        return result("NEEDS_IDENTITY", "Company name and public site did not match. " + identify)

    # Collect and rank leads before opening either browser document.
    stage = "discovery"
    partner = _clean(
        search(f'"{company}" "{root}" integration partner workflow', budget, exclude=root)
    )
    product = _clean(search(f"site:{root} {company} documentation workflows API records", budget))
    hint = _RECORD.search(" ".join(_passages(home)[:1]))
    subject = hint.group() if hint else "customer data"
    counter = _clean(
        search(f'site:{root} "{subject}" retention limits license terms customer data', budget)
    )
    links = [
        link
        for link in _clean(home.links)
        if site(link) == root and link != home.url and _priority(link) > 0
    ]
    found = [
        u for u in _clean(product + counter + leads + partner) if site(u) == root and u != home.url
    ]
    ranked = sorted(dict.fromkeys(found + links), key=lambda u: -_priority(u))
    # A direct homepage workflow link is itself a potential trusted interaction.
    # Prefer a high-signal search result or a specific guide to generic navigation.
    plan = [home.url, *ranked]
    if (
        ranked
        and not home.disclosure
        and (ranked[0] in found or _priority(ranked[0]) >= 8 or len(links) > 1)
    ):
        plan = [*ranked, home.url]
    if retry and len(plan) > 1:
        # With many leads, spend each two-document window on fresh candidates.
        # For short lists overlap by one, so redirects cannot starve the next guide.
        stride = 2 if len(plan) > 4 else 1
        offset = (retry * stride) % len(plan)
        plan = plan[offset:] + plan[:offset]
    stage = "browser"
    pages = []
    for target in plan[:2]:
        if budget.browser_visits >= 2 or budget.visits >= 8 or budget.remaining() < 2:
            budget.failures.append("Browser budget exhausted")
            break
        browser = _read(target, budget, browser=True)
        if browser and _passages(browser):
            pages.append(browser)
            break
    if not pages:
        budget.failures.append("No new browser passage")

    outside = [link for link in _clean(partner + leads) if site(link) != root]
    verified = False
    for link in outside[:2]:
        if budget.visits >= 8 or budget.remaining() < 1:
            break
        other = _read(link, budget)
        if other and _corroborates(other, brand, root, home, supplied=bool(website)):
            verified = True
            pages.append(other)
            break
    if not verified:
        budget.failures.append("Could not corroborate identity with another publisher")
        if not website:
            stage = "identity"
            return result("NEEDS_IDENTITY", identify)

    seen = {page.url for page in pages} | {home.url}
    if pages and pages[0].interaction:
        seen.add(target)  # Include the initial URL of any redirect chain.
    prioritized = counter[:1] + product[:1] + [link for link in links if policy(link)]
    for link in prioritized + product[1:] + links + counter[1:]:
        if budget.visits >= 8 or budget.remaining() < 1:
            break
        if site(link) != root or link in seen:
            continue
        seen.add(link)
        page = _read(link, budget, allowed_site=root)
        if page:
            seen.add(page.url)
            pages.append(page)
    evidence = _packet([*pages, home], root, brand)
    if not any(item["method"] == "playwright" for item in evidence):
        return result("COLLECTION_INCOMPLETE", "A relevant browser passage is missing.")
    stage = "packet"
    if len(evidence) < 2:
        return result(
            "INSUFFICIENT_EVIDENCE",
            "Which public source documents another distinct workflow or record?",
        )
    return result("ELIGIBLE")
