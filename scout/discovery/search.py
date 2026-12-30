"""Tavily is for link discovery only. No snippets enter the evidence packet."""

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic, sleep

import httpx


def retry_seconds(value: str | None) -> float:
    if not value:
        return 1.0
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            delay = parsedate_to_datetime(value) - datetime.now(UTC)
            return max(0.0, delay.total_seconds())
        except (OverflowError, TypeError, ValueError):
            return 1.0


@dataclass
class Budget:
    deadline: float = field(default_factory=lambda: monotonic() + 90)
    visits: int = 0
    browser_visits: int = 0
    searches: int = 0
    failures: list[str] = field(default_factory=list)
    search_available: bool = True
    retry_after: float = 0
    limited_until: dict[str, float] = field(default_factory=dict)

    def remaining(self) -> float:
        return max(0.0, self.deadline - monotonic())

    def visit(self, browser: bool = False):
        if self.visits >= 8 or self.remaining() <= 0 or (browser and self.browser_visits >= 2):
            raise TimeoutError("Page budget reached")
        self.visits += 1
        self.browser_visits += int(browser)


def search(query: str, budget: Budget, *, exclude: str = "") -> list[str]:
    """One retry at most, counted as another of the four basic searches."""
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        budget.failures.append("Search unavailable")
        return []
    body = {
        "query": query[:380],
        "search_depth": "basic",
        "auto_parameters": False,
        "include_answer": False,
        "include_raw_content": False,
        "max_results": 8,
    }
    if exclude:
        body["exclude_domains"] = [exclude]
    for attempt in range(2):
        if not budget.search_available or budget.searches >= 4 or budget.remaining() < 1:
            break
        budget.searches += 1
        try:
            response = httpx.post(
                "https://api.tavily.com/search",
                headers={"Authorization": f"Bearer {key}"},
                json=body,
                timeout=min(8.0, budget.remaining()),
                follow_redirects=False,
                trust_env=False,
            )
            if response.status_code == 200:
                return [
                    hit["url"]
                    for hit in response.json()["results"][:8]
                    if isinstance(hit, dict) and isinstance(hit.get("url"), str)
                ]
            budget.failures.append(f"Search HTTP {response.status_code}")
            if response.status_code not in {429, 500, 502, 503, 504}:
                budget.search_available = False
                break
            delay = retry_seconds(response.headers.get("Retry-After"))
            if response.status_code == 429 and (attempt or delay > 3):
                budget.search_available = False
                budget.retry_after = max(budget.retry_after, min(delay, 86400))
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            budget.failures.append("Search failed")
            delay = 1.0
        if attempt or not budget.search_available or delay > min(3, budget.remaining()):
            break
        sleep(delay)
    return []
