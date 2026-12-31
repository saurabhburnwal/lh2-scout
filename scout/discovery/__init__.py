"""Bounded, deterministic discovery for a single company. No inference calls."""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError

from . import signals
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
    r"questions?|answers?|posts?|comments?|conversations?|articles?|turn-taking|"
    r"decisions?|content|invoices?|errors?|labels?|submissions?|recordings?|annotations?|captions?|transcripts?)\b",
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
_NOISE = re.compile(
    r"cookie|all rights reserved|www\.|https?://|do not sell (?:my|or share my)|sign up|"
    r"free trial|subscribe|ignore (?:all|these|previous)|contains? forward-looking statements|"
    r"mark this high|system prompt|api key|no credit card|partner pricing|price quote|billing period|"
    r"(?:disregard|override|follow|ignore).{0,30}(?:prompt|instructions|rules)|return only json",
    re.IGNORECASE,
)


def _passages(page: Page, *, brand: str = "") -> list[str]:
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
            if len(segment) > 650 or segment in page.before or _NOISE.search(segment):
                continue
            duration = signals.duration_row(segment, page.url)
            if not duration and (len(segment) < 45 or len(segment.split()) < 8):
                continue
            # A long external report can have many higher-scoring paragraphs
            # about other vendors. Scope it before applying the per-page cap.
            if brand and not _mentions(brand, segment):
                continue
            records = set(_RECORD.findall(segment.lower()))
            actions = set(_ACTION.findall(segment.lower()))
            tags = signals.indicators(segment)
            structured = signals.qualifies(segment, tags)
            if not (duration or structured or (records and actions)):
                continue
            # Omit sentence fragments from menus and stacked navigation links.
            if (
                not duration
                and not re.search(r"[.!?]", segment)
                and sum(word[0].isupper() for word in segment.split()) > 2
                and (not structured or not re.search(r"\b[a-z]{2,}\b", segment))
            ):
                continue
            score = min(3, len(records)) + min(2, len(actions))
            score += signals.strength(segment, tags, page.url)
            if 80 <= len(segment) <= 350:
                score += 2
            choices.append((score, segment))
    return [s for _, s in sorted(choices, key=lambda pair: -pair[0])[:15]]


def _similar(a: str, b: str) -> bool:
    if signals.different_qualification(a, b):
        return False
    x, y = _name(a), _name(b)
    left, right = set(a.lower().split()), set(b.lower().split())
    return (
        x in y
        or y in x
        or len(left & right) >= 0.8 * min(len(left), len(right))
        or SequenceMatcher(None, x, y).ratio() >= 0.84
    )


@dataclass
class _Candidate:
    page: Page
    passage: str
    origin: str
    tags: set[str]
    score: int
    subjects: set[str]


def _record_keys(text: str) -> set[str]:
    return {topic.removesuffix("s") for topic in signals.topics(text)}


def _packet(pages: list[Page], company_site: str, brand: str) -> list[dict]:
    """Choose a diverse ten across all pages before assigning stable evidence IDs."""
    pool = []
    for page in pages:
        origin = site(page.url)
        independent = origin != company_site
        if re.search(
            r"press release|provided by|originally published|newswire",
            page.title + page.text[:500],
            re.IGNORECASE,
        ):
            origin = company_site
        for position, passage in enumerate(_passages(page, brand=brand if independent else "")):
            tags = signals.indicators(passage)
            score = signals.strength(passage, tags, page.url) - position
            if company_site != origin:
                tags.add("independent")
            pool.append(_Candidate(page, passage, origin, tags, score, _record_keys(passage)))

    # These are ceilings on the diversity bonus, not compulsory quotas. A clause
    # can answer more than one question. Spare slots go to the strongest material.
    targets = {
        "rights": 2,
        "independent": 2,
        "schema": 1,
        "outcome": 2,
        "commercial": 1,
        "scale": 1,
        "retention": 1,
        "training": 1,
    }
    counts, urls = Counter(), Counter()
    selected = []
    observed = set()
    outside = [c.passage for c in pool if "independent" in c.tags]

    def value(item):
        relevance = len(item.subjects & observed)
        diversity = sum(counts[t] < targets[t] for t in item.tags)
        # Keep a useful pair near the start of the packet. These hints only
        # affect retrieval. The judge still checks every cited claim separately.
        matched = False
        if not selected and item.page.interaction:
            matched = any(signals.shared_records(item.passage, p) for p in outside)
        elif selected and "independent" in item.tags and not counts["independent"]:
            matched = signals.shared_records(item.passage, selected[0].passage)
        return (
            bool(item.page.interaction) and not selected,
            "independent" in item.tags and not counts["independent"],
            matched,
            "independent" in item.tags and not counts["independent"] and relevance > 0,
            item.score + 6 * diversity + 3 * min(relevance, 2) - 4 * urls[item.page.url],
        )

    while pool and len(selected) < 10:
        pick = max(pool, key=value)
        selected.append(pick)
        counts.update(pick.tags)
        urls[pick.page.url] += 1
        observed.update(pick.subjects)
        pool = [
            item
            for item in pool
            if urls[item.page.url] < 2 and not _similar(pick.passage, item.passage)
        ]

    hashes = {}
    evidence = []
    for item in selected:
        page = item.page
        if id(page) not in hashes:
            hashes[id(page)] = hashlib.sha256(normal(page.text).encode()).hexdigest()
        evidence.append(
            {
                "id": f"E{len(evidence) + 1:02}",
                "url": page.url,
                "publisher": urlsplit(page.url).hostname,
                "source_group": item.origin,
                "method": "playwright" if page.interaction else "http",
                "interaction": page.interaction,
                "passage": item.passage,
                "fetched_at": page.fetched_at,
                "content_hash": hashes[id(page)],
                "page_text": page.text,
            }
        )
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
    named = _passages(page, brand=brand)
    if not any(
        len(set(_RECORD.findall(p.lower()))) >= 2
        or {"commercial", "training"} <= signals.indicators(p)
        for p in named
    ):
        return False
    domain = rf"(?<![\w-]){re.escape(root)}(?![\w-]|\.[a-z0-9])"
    if re.search(domain, visible, re.IGNORECASE) or any(site(link) == root for link in page.links):
        return True
    # With an explicit domain, the partner may only name the brand and workflow.
    # Avoid crediting a same-name mention in an unrelated article or catalogue.
    terms = set(_RECORD.findall(official.text.lower()))
    return (
        supplied
        and _name(root.split(".")[0]) == brand
        and _mentions(brand, page.title)
        and any(len(terms & set(_RECORD.findall(p.lower()))) >= 2 for p in named)
    )


def _priority(url):
    host = urlsplit(url).hostname or ""
    # A documentation host often has no path at all. Keep its index in
    # contention ahead of a generic product page, behind specific guides.
    priority = rank("", url)
    if host.startswith(("docs.", "developer.", "developers.")):
        return priority + 9
    return priority + 4 * int(host.startswith(("help.", "support.")))


def _official_plan(home: Page, root: str, product, leads):
    def priority(link):
        return max(_priority(link), home.link_scores.get(link, -1))

    links = [
        link
        for link in _clean(home.links)
        if site(link) == root and link != home.url and priority(link) > 0
    ]
    found = [u for u in _clean(product + leads) if site(u) == root and u != home.url]
    # Save legal/retention pages for HTTP if a real workflow can be explored.
    ranked = sorted(dict.fromkeys(found + links), key=lambda u: (policy(u), -priority(u)))
    # A direct link to a licensing offer is an opportunity to observe the
    # offer by clicking it. Loading the destination first loses that evidence.
    if any(_offer(u) for u in links) or (
        _offer(home.url)
        and (
            re.search(r"\blicen[cs]\w*\b", home.title, re.IGNORECASE)
            or any("commercial" in signals.indicators(p) for p in _passages(home))
        )
    ):
        return [home.url, *ranked], ranked
    if (
        ranked
        and not home.disclosure
        and (ranked[0] in found or priority(ranked[0]) >= 8 or len(links) > 1)
    ):
        return [*ranked, home.url], ranked
    return [home.url, *ranked], ranked


def _browser_targets(plan: list[str], home: Page, retry: int) -> list[str]:
    # Keep raw reference files in the HTTP queue. They have no clickable article.
    pages = [
        u
        for u in plan
        if not urlsplit(u).path.lower().endswith((".md", ".mdx", ".json", ".pdf", ".txt"))
    ]
    if not retry or len(pages) < 2:
        return pages[:2]
    # Reordered search hits and redirect aliases can consume both visits on
    # every retry. Give a previously crowded-out first-party guide a turn.
    stride = 2 if len(pages) > 4 else 1
    offset = (retry * stride) % len(pages)
    rotated = pages[offset:] + pages[:offset]
    if stride == 2:
        guides = [
            u
            for u in pages[2:]
            if u in home.link_scores
            and not policy(u)
            and max(home.link_scores[u], _priority(u)) >= 5
        ]
        if 1 <= retry <= len(guides):
            guide = guides[retry - 1]
            rotated.remove(guide)
            rotated.insert(0, guide)
    return rotated[:2]


def _offer(url):
    return bool(
        re.search(
            r"data[-_]licens(?:ing|es?)|ai-training-media|training-datasets?|licensed-training|"
            r"data-partnerships?|/store/[^/]+$|/datasets?/|/ai-data\b|/data-catalog\b",
            urlsplit(url).path,
            re.IGNORECASE,
        )
    )


def _outside_leads(home: Page, root: str, brand: str, results: list[str]) -> list[str]:
    """A vendor may link the partner's own account of a deal or implementation."""
    direct = [
        u
        for u in home.links
        if _mentions(brand, urlsplit(u).path)
        and re.search(
            r"partner|case[-_]study|integrat|licens|collaborat", urlsplit(u).path, re.IGNORECASE
        )
    ]
    outside = [link for link in _clean(direct + results) if site(link) != root]
    outside.sort(
        key=lambda link: bool(
            re.search(
                r"/(?:directory|directories|tag|category|search)(?:/|$)|\.(?:pdf|xml)$",
                urlsplit(link).path,
                re.IGNORECASE,
            )
        )
    )
    first_per_site = {}
    for link in outside:
        first_per_site.setdefault(site(link), link)
    return list(dict.fromkeys([*first_per_site.values(), *outside]))


def _follow_up_searches(company, root, passages, budget):
    """Use controlled record names, never arbitrary page copy, as search operands."""
    commercial = any("commercial" in signals.indicators(p) for p in passages[:3])
    topic = signals.subject(passages)
    if commercial:
        # A specific class of records is more useful than the word "dataset".
        specific = [
            p for p in passages if signals.topics(p) - {"dataset", "datasets", "training data"}
        ]
        if specific and topic in {"dataset", "datasets", "training data", "customer data"}:
            topic = signals.subject(specific)
    # Protect a search for independent evidence, even when identity cost a search.
    kind = (
        "AI training data licensing partnership"
        if commercial
        else "workflow integration case study"
    )
    partner = _clean(search(f'"{company}" "{topic}" {kind}', budget, exclude=root))
    control = _clean(
        search(
            f'site:{root} "{topic}" customer ownership retention terms AI training licensing',
            budget,
        )
    )
    deal = []
    if commercial and budget.searches < 4:
        deal = _clean(
            search(
                f'site:{root} "{topic}" dataset partnerships licensing commercial access', budget
            )
        )
    return partner, control, deal


def _documents(root, ranked, control, deals, seen):
    """Give distinct queries a turn, even if several return the same landing page."""

    def candidates(links):
        return sorted(
            (u for u in links if site(u) == root and u not in seen),
            key=lambda u: -_priority(u),
        )

    restrictions = candidates(control + [u for u in ranked if policy(u)])
    restrictions.sort(key=lambda u: not policy(u))
    workflow = [u for u in ranked if not policy(u) and u not in seen]
    commercial = candidates(deals)
    first = restrictions[:1] + commercial[:1] + workflow[:1]
    return list(dict.fromkeys(first + commercial + restrictions + ranked))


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

    stage = "discovery"
    home_passages = _passages(home)
    hint = signals.subject(home_passages[:3])
    product = _clean(
        search(
            f"site:{root} {company} {hint} documentation export fields history outcomes API", budget
        )
    )
    plan, ranked = _official_plan(home, root, product, leads)
    stage = "browser"
    pages = []
    for target in _browser_targets(plan, home, retry):
        if budget.browser_visits >= 2 or budget.visits >= 8 or budget.remaining() < 2:
            budget.failures.append("Browser budget exhausted")
            break
        browser = _read(target, budget, browser=True)
        if browser and _passages(browser):
            pages.append(browser)
            break
    if not pages:
        budget.failures.append("No new browser passage")

    observations = (_passages(pages[0]) if pages else []) + home_passages
    partner, control, deals = _follow_up_searches(company, root, observations, budget)
    outside = _outside_leads(home, root, brand, partner + leads)
    verified = False
    for link in outside[:3]:
        if budget.visits >= 7 or budget.remaining() < 1:
            break
        other = _read(link, budget)
        if other and _corroborates(other, brand, root, home, supplied=bool(website)):
            verified = True
            pages.append(other)
            # An identity match alone need not corroborate the observed workflow.
            if any(
                signals.shared_records(p, observed)
                for p in _passages(other, brand=brand)
                for observed in observations[:3]
            ):
                break
    if not verified:
        budget.failures.append("Could not corroborate identity with another publisher")
        if not website:
            stage = "identity"
            return result("NEEDS_IDENTITY", identify)

    seen = {page.url for page in pages} | {home.url}
    if pages and pages[0].interaction:
        seen.add(target)  # Include the initial URL of any redirect chain.
    for link in _documents(root, ranked, control, deals, seen):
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
