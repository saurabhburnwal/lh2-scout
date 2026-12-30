"""Read-only diagnosis. This module has no dispatch, collection or Sheet client."""

import argparse
import json
import os
import re
from uuid import UUID

from . import judge
from .db import connect
from .results import disposition


def report(db, assessment_id=None):
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        rows = db.execute(
            """SELECT a.id,a.research_key,a.status,a.reason,a.next_retry,a.abstention,
            a.opportunities,a.collection,m.requests,m.state attempt_state,m.payload,
            m.http_status,m.stage,m.elapsed_ms,m.retry_after,m.cooldown_until,
            CASE WHEN s.sheet_id IS NOT NULL THEN a.research_key=ANY(s.keys) END AS active,
            EXISTS(SELECT 1 FROM sheet_rows r WHERE r.sheet_id=%(sheet)s
            AND r.research_key=a.research_key AND r.state='pending') AS pending_sync
            FROM assessments a LEFT JOIN model_attempts m USING(research_key)
            LEFT JOIN sheet_snapshots s ON s.sheet_id=%(sheet)s
            WHERE (%(id)s::uuid IS NULL OR a.id=%(id)s)
            ORDER BY a.id""",
            {"sheet": os.environ["SHEET_ID"], "id": assessment_id},
        ).fetchall()
        output = []
        for row in rows:
            info = disposition(row)
            calls = int(
                row["attempt_state"] in {"PROVIDER_ERROR", "INVALID_OUTPUT"}
                and row["requests"] == 1
            )
            review = []
            if row["opportunities"] or row["attempt_state"] in {"INVALID_OUTPUT", "RECEIVED"}:
                evidence = db.execute(
                    "SELECT * FROM evidence WHERE research_key=%s ORDER BY id",
                    (row["research_key"],),
                ).fetchall()
                review = judge.prose_review(row["opportunities"], evidence)
                if review:
                    info["next_action"] = (
                        "Review flagged rationale against original citations. Preserve the recorded decision."
                    )
            if row["attempt_state"] in {"INVALID_OUTPUT", "RECEIVED"}:
                try:
                    judge.parse(row["payload"], evidence)
                except judge.InvalidOutput:
                    info.update(
                        next_action="Original reply fails validation. No repair or redispatch.",
                        category="invalid_output",
                    )
                    calls = int(row["requests"] == 1)
                else:
                    calls = 0
                    if row["attempt_state"] == "INVALID_OUTPUT":
                        info.update(
                            next_action="Local validation passed. Operator audit required before changing a terminal result."
                        )
            elif row["attempt_state"] in {"RESERVED", "DISPATCHED"}:
                info.update(
                    next_action="Check the owner. If interrupted, quarantine as uncertain.",
                    category="uncertain",
                )
            if row["active"] is False:
                info.update(
                    next_action="Historical only. Preserve the audit trail.", next_eligible=None
                )
            elif row["pending_sync"]:
                info["next_action"] += " Check the pending Sheet write separately."
            code = row["http_status"]
            if code is None and row["attempt_state"] == "PROVIDER_ERROR":
                legacy = re.search(r"\bHTTP (\d{3})\b", row["reason"])
                code = int(legacy[1]) if legacy else None
            output.append(
                dict(
                    id=row["id"],
                    active=row["active"],
                    status=row["status"],
                    attempts=row["requests"] or 0,
                    additional_calls=calls,
                    http_status=code,
                    prose_review=review,
                    stage=row["stage"] or row["collection"].get("stage"),
                    elapsed_ms=row["elapsed_ms"],
                    retry_after=row["retry_after"],
                    cooldown_until=row["cooldown_until"],
                    **info,
                )
            )
        return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", required=True)
    parser.add_argument("--id", type=UUID)
    args = parser.parse_args()
    with connect() as db:
        print(json.dumps(report(db, args.id), default=str, indent=2))


if __name__ == "__main__":
    main()
