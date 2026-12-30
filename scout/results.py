"""Shared projections. An opportunity never borrows fields from a different candidate."""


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
    insufficient = assessment["status"] == "INSUFFICIENT_EVIDENCE"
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
