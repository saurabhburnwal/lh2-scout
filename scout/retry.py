"""Classify one Gemini error and calculate the earliest recovery time without sleeping."""

import json
import re
from random import randint
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .judge import ProviderError


def delay_seconds(attempt: int, retry_after: int | None) -> int:
    """Equal jitter on consecutive failures, with the server delay as a floor."""
    if attempt < 1:
        raise ValueError("Attempt numbers start at one")
    floor = 15 * 2 ** min(attempt - 1, 5)
    return max(randint(floor, floor * 2), retry_after or 0)


def _error(receipt):
    try:
        envelope = json.loads(receipt)
    except (ValueError, TypeError, RecursionError):
        # An intermediary may return a plain-text limit message.
        if isinstance(receipt, bytes):
            receipt = receipt.decode("utf-8", errors="replace")
        return {"message": receipt} if isinstance(receipt, str) else {}
    if not isinstance(envelope, dict):
        return {}
    error = envelope.get("error", envelope)
    return error if isinstance(error, dict) else {}


def _objects(items):
    if isinstance(items, list):
        yield from (item for item in items if isinstance(item, dict))


def delta_seconds(digits: str) -> int:
    """Bound parsing cost while retaining any overflow of the database int column."""
    return int(digits.lstrip("0")[:11] or "0")


def rpc_delay(receipt) -> int | None:
    """A RetryInfo protobuf duration can include fractional seconds. Round up."""
    longest = 0
    for detail in _objects(_error(receipt).get("details")):
        delay = detail.get("retryDelay")
        if not isinstance(delay, str):
            continue
        m = re.fullmatch(r"([0-9]+)(?:\.([0-9]{1,9}))?s", delay)
        if m:
            seconds = delta_seconds(m[1]) + bool(int(m[2] or "0"))
            longest = max(longest, seconds)
    return longest or None


# RESOURCE_EXHAUSTED and the standard "check your plan and billing details"
# message can both accompany ordinary per-minute limits. Inspect the window,
# limit value and billing reason before falling back to the generic text.
_HARD_LIMIT = re.compile(
    r"per\s*(?:day|month|week)|\b(?:daily|weekly|monthly|rpd|tpd)\b|/d/"
    r"|\b(?:limit|quota value)\s*[:=]?\s*0(?!\d|\.\d)"
    r"|insufficient (?:quota|credits|funds)|(?:credits|balance) exhausted"
    r"|billing (?:account )?(?:has been |is )?(?:disabled|required|suspended|inactive|not enabled)"
)
_RATE_LIMIT = re.compile(
    r"per\s*(?:minute|second|hour)|\b(?:rpm|tpm|rps)\b|/min/|rate limit|retry in [0-9]"
)
_EXHAUSTED = re.compile(
    r"quota (?:exhausted|exceeded)|(?:exhausted|exceeded) (?:your )?(?:current )?quota"
)


def _quota_signals(error):
    signals = [error.get("message"), error.get("reason"), error.get("status"), error.get("type")]
    for detail in _objects(error.get("details")):
        signals.append(detail.get("reason"))
        meta = detail.get("metadata")
        if isinstance(meta, dict):
            if str(meta.get("quota_limit_value")) == "0":
                return "quota value 0"
            signals.extend([meta.get("quota_limit"), meta.get("quota_unit")])
        for violation in _objects(detail.get("violations")):
            if str(violation.get("quotaValue")) == "0":
                return "quota value 0"
            signals.extend([violation.get("quotaId"), violation.get("description")])
    text = " ".join(s for s in signals if isinstance(s, str)).casefold()
    text = re.sub(r"[-_]+", " ", text)
    return text


def _quota_exhausted(error):
    text = _quota_signals(error)
    if _HARD_LIMIT.search(text):
        return True
    return bool(_EXHAUSTED.search(text) and not _RATE_LIMIT.search(text))


def classify(error: "ProviderError") -> str:
    """Retry confirmed transient responses only. Do not publish provider text."""
    if error.delay_overflow:
        return "permanent"
    if error.status_code in {500, 502, 503, 504}:
        return "transient"
    if error.status_code == 429:
        return "quota" if _quota_exhausted(_error(error.receipt)) else "transient"
    return "permanent"


def legacy_transient(error: "ProviderError") -> bool:
    """A historical 429 must have retained affirmative temporary-limit evidence."""
    if classify(error) != "transient":
        return False
    if error.status_code != 429:
        return True
    signals = _quota_signals(_error(error.receipt))
    return bool(_RATE_LIMIT.search(signals))
