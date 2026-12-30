"""Frozen-page retrieval benchmark. Only the explicit capture command uses the network."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from statistics import mean

from scout.discovery import Blocked, Budget, Page, _passages, http_page, site

MANIFEST = Path(__file__).with_name("signals.csv")
HOLDOUT = Path(__file__).with_name("holdout.csv")


def cases(manifest=MANIFEST):
    with manifest.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def capture(path, manifest=MANIFEST):
    """Store the initial HTTP reader's output locally. No retries outside Scout's budget."""
    with path.open("x", encoding="utf-8") as stream:
        path.chmod(0o600)
        pages = []
        for case in cases(manifest):
            url = case["url"]
            try:
                page = http_page(url, Budget(), allowed_site=site(url))
                pages.append(
                    {
                        "url": page.url,
                        "title": page.title,
                        "text": page.text,
                        "fetched_at": page.fetched_at,
                    }
                )
            except (Blocked, TimeoutError) as error:
                pages.append({"error": str(error) if isinstance(error, Blocked) else "Timeout"})
        digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        json.dump({"manifest": digest, "pages": pages}, stream)


def matches(patterns, text):
    return all(re.search(p, text, re.IGNORECASE) for p in patterns.split(";"))


def rank(page, patterns, passages):
    """A hit needs both the target concepts and an exact excerpt on a single page."""
    for pos, passage in enumerate(passages, 1):
        if passage in page.text and matches(patterns, passage):
            return pos
    return None


def measure(path, manifest=MANIFEST):
    raw = path.read_bytes()
    snapshot = json.loads(raw)
    if snapshot["manifest"] != hashlib.sha256(manifest.read_bytes()).hexdigest():
        raise ValueError("Snapshot does not match signals manifest")
    records = []
    for case, saved in zip(cases(manifest), snapshot["pages"], strict=True):
        row = {"company": case["company"]}
        if "error" in saved:
            row.update(result="unavailable", error=saved["error"])
        else:
            page = Page(**saved)
            if site(page.url) != site(case["url"]):
                raise ValueError("Saved page belongs to another case")
            patterns = case["required_patterns"]
            position = rank(page, patterns, _passages(page))
            present = any(matches(patterns, line) for line in page.text.splitlines())
            result = "miss" if present else "absent"
            if position:
                result = "top_two" if position <= 2 else "lower"
            row.update(result=result, rank=position)
        records.append(row)
    return {
        "snapshot_sha256": hashlib.sha256(raw).hexdigest(),
        "manifest_sha256": snapshot["manifest"],
        "total": len(records),
        "available": sum(r["result"] != "unavailable" for r in records),
        "target_found": sum(r["result"] not in ("absent", "unavailable") for r in records),
        "top_two": sum(r["result"] == "top_two" for r in records),
        "cases": records,
    }


FITS = {"PRIORITIZE", "INVESTIGATE", "DEPRIORITIZE"}
ABSTAIN = "INSUFFICIENT_EVIDENCE"


def fraction(count, total):
    return {"count": count, "of": total, "rate": round(count / total, 4) if total else None}


def assess(assessments, reviews):
    """Compare by assessment and dataset, never by array position or primary fit alone."""
    statuses = Counter()
    ids, predictions, fact_counts = set(), {}, {}
    multiple = 0
    for row in assessments:
        key, status = row["id"], row["status"]
        if not key or key in ids:
            raise ValueError("Missing or duplicate assessment ID")
        ids.add(key)
        statuses[status] += 1
        items = row.get("opportunities", [])
        if bool(items) != (status == "COMPLETE") or len(items) > 3:
            raise ValueError("Unexpected opportunity count for status")
        if status == ABSTAIN:
            predictions[key, ""] = ABSTAIN
        evidence = row.get("evidence", [])
        sources = {e["id"]: e["source_group"].strip().casefold() for e in evidence}
        if len(sources) != len(evidence) or not all(sources.values()):
            raise ValueError("Duplicate citation ID or empty source group")
        for item in items:
            dataset = item["dataset"].strip().casefold()
            pair = key, dataset
            if not dataset or pair in predictions or item["fit"] not in FITS or not item["facts"]:
                raise ValueError("Invalid or duplicate opportunity")
            predictions[pair] = item["fit"]
            fact_counts[pair] = len(item["facts"])
            cited = set()
            for fact in item["facts"]:
                refs = fact["evidence_ids"]
                if not refs or not set(refs).issubset(sources):
                    raise ValueError("Missing or unresolved citation")
                cited.update(sources[eid] for eid in refs)
            multiple += len(cited) >= 2

    labelled, seen = set(), set()
    matched = agreed = reviewed = supported = 0
    for review in reviews:
        pair = review["id"], review["dataset"].strip().casefold()
        if not pair[0] or pair in seen:
            raise ValueError("Missing ID or duplicate review")
        seen.add(pair)
        expected = review["expected_fit"]
        if expected:
            if expected not in (FITS if pair[1] else {ABSTAIN}):
                raise ValueError("Invalid fit label")
            labelled.add(pair)
            if pair in predictions:
                matched += 1
                agreed += predictions[pair] == expected
        marks = review["support"]
        if marks:
            if len(marks) != fact_counts.get(pair) or set(marks) - set("YN?"):
                raise ValueError("Provide one Y, N or ? support mark per saved fact")
            reviewed += marks.count("Y") + marks.count("N")
            supported += marks.count("Y")

    def measured(name):
        values = [a[name] for a in assessments if a.get(name) is not None]
        if any(type(v) is not int or v < 0 for v in values):
            raise ValueError(f"Expected nonnegative integers for {name}")
        return values

    times, writes = measured("elapsed_ms"), measured("duplicate_writes")
    return {
        "statuses": dict(statuses),
        "decision_or_abstention": fraction(statuses["COMPLETE"] + statuses[ABSTAIN], len(ids)),
        "provider_error": fraction(statuses["PROVIDER_ERROR"], len(ids)),
        "fit_agreement": fraction(agreed, matched),
        "unmatched_labels": len(labelled) - matched,
        "unlabelled_predictions": len(predictions) - matched,
        "claim_support": fraction(supported, reviewed),
        "unreviewed_claims": sum(fact_counts.values()) - reviewed,
        "multiple_source_groups": fraction(multiple, len(fact_counts)),
        "timed_assessments": len(times),
        "mean_elapsed_ms": mean(times) if times else None,
        "write_audits": len(writes),
        "duplicate_writes": sum(writes) if writes else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("capture", "measure"):
        sub = commands.add_parser(command)
        sub.add_argument("snapshot", type=Path)
        sub.add_argument(
            "--holdout", dest="manifest", action="store_const", const=HOLDOUT, default=MANIFEST
        )
    review = commands.add_parser("review")
    review.add_argument("assessments", type=Path)
    review.add_argument("--labels", type=Path)
    args = parser.parse_args()
    if args.command == "capture":
        capture(args.snapshot, args.manifest)
        return
    if args.command == "review":
        labels = []
        if args.labels:
            with args.labels.open(encoding="utf-8", newline="") as stream:
                labels = list(csv.DictReader(stream))
        report = assess(json.loads(args.assessments.read_text(encoding="utf-8")), labels)
    else:
        report = measure(args.snapshot, args.manifest)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
