"""Allowlisted operational fields for one JSON event per row, including skips."""

import hashlib
import json
import os
import re

from .admission import wait_until
from .generation import model_name


def start(run_id, uid):
    return {
        "event": "assessment",
        "run_id": run_id,
        "revision": os.getenv("GITHUB_SHA", "local"),
        # Stable over edits and key recovery. Never emit the Sheet UUID or fingerprint.
        "correlation_id": hashlib.sha256(uid.encode()).hexdigest()[:24],
        "collection": "cached",
        "retry_index": 0,
        "stage": "lookup",
        "outcome": "ROW_ERROR",
        "reason_code": "row_error",
        "evidence": {"http": 0, "playwright": 0},
        "model_attempts": 0,
        "provider_status": None,
        "cooldown_until": None,
        "next_eligible": None,
        "sync": "not_attempted",
        "skip_reason": None,
    }


def _reason(item, status):
    if item["status"] == "PROVIDER_ERROR":
        return {503: "provider_unavailable", 429: "provider_rate_limit"}.get(
            status, "provider_rejected" if status and 400 <= status < 500 else "provider_error"
        )
    if item["status"] == "INSUFFICIENT_EVIDENCE":
        return "abstention" if item["abstention"] else "insufficient_observations"
    if item["status"] == "COLLECTION_INCOMPLETE":
        failures = item.get("collection", {}).get("failures", [])
        for failure, code in (
            ("Collection error", "collection_error"),
            ("Search HTTP 429", "search_rate_limit"),
            ("Search HTTP 503", "search_unavailable"),
            ("Login or browser challenge", "access_barrier"),
            ("Browser timeout", "browser_timeout"),
            ("Unverified destination", "unverified_destination"),
            ("Source HTTP 429", "source_rate_limit"),
            ("Browser navigation failed", "browser_navigation_failed"),
            ("Browser budget exhausted", "browser_budget_exhausted"),
            ("Missing controls", "missing_controls"),
            ("No new text", "no_new_text"),
            ("Rejected content", "rejected_content"),
            ("No new browser passage", "missing_browser_evidence"),
        ):
            if failure in failures:
                return code
    return item["status"].lower()


def observe(db, event, item):
    # Read counts, never page bodies or provider payloads, even for cached skips.
    stats = db.execute(
        """SELECT count(*) FILTER (WHERE method='http') AS http,
                  count(*) FILTER (WHERE method='playwright') AS playwright
           FROM evidence WHERE research_key=%s""",
        (item["research_key"],),
    ).fetchone()
    if "collection" in item:
        latest = db.execute(
            """SELECT http_status,stage,attempt_no,retry_eligible,
                               elapsed_ms,retry_after FROM model_attempts
                               WHERE research_key=%s ORDER BY attempt_no DESC LIMIT 1""",
            (item["research_key"],),
        ).fetchone()
        if latest:
            stats.update(latest)
            event.update(
                attempt_no=latest["attempt_no"],
                elapsed_ms=latest["elapsed_ms"],
                retry_after=latest["retry_after"],
                retry_eligible=latest["retry_eligible"],
            )
        if item["status"] in {"DEFERRED", "PROVIDER_ERROR"}:
            event["cooldown_until"] = wait_until(db, model_name(os.environ["GEMINI_MODEL"]))
    status = stats.get("http_status")
    if status is None and item["status"] == "PROVIDER_ERROR":
        match = re.search(r"\bHTTP (\d{3})\b", item["reason"])
        status = int(match[1]) if match else None
    collection = item.get("collection", {})
    stage = stats.get("stage") or collection.get("stage")
    if item["status"] == "DEFERRED":
        stage = "admission"
    elif not stage:
        stage = {
            "PROVIDER_ERROR": "response",
            "PRE_DISPATCH": "preflight",
            "UNCERTAIN": "dispatch",
            "INVALID_OUTPUT": "validation",
            "COMPLETE": "validated",
        }.get(item["status"], "validated" if item["abstention"] else "collection")
    if stage not in {
        "admission",
        "identity",
        "homepage",
        "browser",
        "discovery",
        "packet",
        "preflight",
        "dispatch",
        "response",
        "validation",
        "validated",
        "reservation",
    }:
        stage = "collection"
    event.update(
        stage=stage,
        outcome=item["status"],
        reason_code=_reason(item, status),
        provider_status=status,
        evidence={method: stats[method] for method in ("http", "playwright")},
        next_eligible=item["next_retry"],
        visits=collection.get("visits", 0),
        browser_visits=collection.get("browser_visits", 0),
        searches=collection.get("searches", 0),
    )


def skipped(event, item, mapping):
    event["sync"] = "skipped"
    if mapping["state"] == "pending":
        event.update(skip_reason="sync_backoff", next_eligible=mapping["next_retry"])
    elif item["status"] == "COLLECTION_INCOMPLETE":
        event["skip_reason"] = "collection_backoff" if item["next_retry"] else "collection_paused"
    elif item["status"] == "PROVIDER_ERROR" and item["next_retry"]:
        event["skip_reason"] = "retry_backoff"
    elif item["status"] == "DEFERRED":
        event["skip_reason"] = "provider_cooldown"
    else:
        event["skip_reason"] = "already_synced"


def emit(event):
    print(json.dumps(event, default=str, separators=(",", ":")), flush=True)
