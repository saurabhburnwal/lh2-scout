"""Shared projections. An opportunity never borrows fields from a different candidate."""

import re


def primary(assessment):
    items = assessment["opportunities"]
    if items:
        item = items[assessment["primary_index"]]
        return {
            "dataset": item["dataset"],
            "fit": item["fit"],
            "confidence": item["confidence"],
            "why": item["rationale"],
            "follow_up": item["follow_up"],
            "evidence_ids": [eid for fact in item["facts"] for eid in fact["evidence_ids"]],
        }
    abstention = assessment["abstention"]
    insufficient = bool(abstention) and assessment["status"] == "INSUFFICIENT_EVIDENCE"
    return {
        "dataset": "",
        "fit": "INSUFFICIENT_EVIDENCE" if insufficient else "",
        "confidence": "LOW" if insufficient else "",
        "why": abstention["reason"] if abstention else assessment["reason"],
        "follow_up": abstention["follow_up"]
        if abstention
        else {
            "NEEDS_IDENTITY": "What is the company's official domain?",
            "COLLECTION_INCOMPLETE": "Can you provide a public product or documentation site?",
            "INSUFFICIENT_EVIDENCE": "Which workflow produces verifiable records and outcomes?",
        }.get(assessment["status"], ""),
        "evidence_ids": abstention["evidence_ids"] if abstention else [],
    }


def cells(assessment, evidence, app_url):
    item = primary(assessment)
    if assessment["status"] == "DEFERRED" and assessment.get("next_retry"):
        # A later extension does not trigger another write. The linked assessment
        # carries the latest deadline.
        item["why"] += (
            f" Next eligible from {assessment['next_retry'].isoformat()}."
            " Check the assessment for any extension."
        )
    sources = {e["id"]: e for e in evidence}
    chosen = sources.get(next(iter(item["evidence_ids"]), None))
    quote = ""
    if chosen:
        excerpt = chosen["passage"]
        quote = excerpt[:190] + ("…" if len(excerpt) > 190 else "") + "\n" + chosen["url"]
    return [
        assessment["status"],
        item["fit"],
        item["confidence"],
        item["dataset"],
        len(assessment["opportunities"]),
        item["why"],
        quote,
        item["follow_up"],
        f"{app_url.rstrip('/')}/?company={assessment['id']}",
        assessment["updated_at"].isoformat(),
    ]


def disposition(row):
    """Use only safe persisted fields. A Sheet write is independent of a verdict."""

    status = row["status"]
    next_time = row.get("next_retry")
    category, action = {
        "COMPLETE": ("assessed", "Review the cited opportunities."),
        "NEEDS_IDENTITY": ("identity", "Correct the official company domain in the Sheet."),
        "DEFERRED": (
            "deferred",
            "The next eligible scan can assess the saved evidence.",
        ),
        "UNCERTAIN": ("uncertain", "Audit the original request. Automatic redispatch is blocked."),
        "PRE_DISPATCH": (
            "pre_dispatch",
            "Check the worker configuration and reservation. No request sent.",
        ),
        "INVALID_OUTPUT": (
            "invalid_output",
            "Review the rejected citations or format. No automatic retry.",
        ),
        "PROVIDER_ERROR": (
            "provider_failure",
            "No automatic retry. Review the recorded failure.",
        ),
        "COLLECTION_INCOMPLETE": (
            "collection",
            "A due scan can retry collection."
            if next_time
            else "Collection paused. Review public access and the official domain.",
        ),
        "INSUFFICIENT_EVIDENCE": ("abstention", "Review the evidence and follow-up question.")
        if row["abstention"]
        else ("collection", "Provide a distinct, verifiable source before assessment."),
    }.get(status, ("pending", "Check the worker and saved receipt before proceeding."))
    if status == "PROVIDER_ERROR":
        code = re.search(r"HTTP (\d{3})\b", row["reason"])
        if row.get("retry_eligible") and next_time:
            action = "A later scan can retry the saved evidence after the wait."
        elif row.get("error_kind") == "legacy":
            action = "On hold. Review the original response before authorizing recovery."
        elif row.get("error_kind") == "quota":
            action = "Quota exhausted. Check provider limits before starting new assessments."
        if code and code[1].startswith("4") and code[1] != "429":
            category = "provider_rejected"
    if row.get("attempt_state") == "RECEIVED":
        category, action = "received", "Resume local validation of the saved receipt. No new call."
    return {"category": category, "next_action": action, "next_eligible": next_time}
