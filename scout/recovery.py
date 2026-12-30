"""Inspect saved work or authorize one verified legacy error. Never dispatch or write Sheets."""

import argparse
import json
import os
import re
from uuid import UUID

import psycopg

from . import admission, judge, retry
from .db import bounded_recovery, connect, sources
from .generation import MAX_ATTEMPTS, deadline, model_name, packet_digest, reusable
from .results import disposition


def report(db, assessment_id=None):
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        upgraded = bounded_recovery(db)
        rows = db.execute(
            """SELECT a.id,a.research_key,a.status,a.reason,a.next_retry,a.abstention,
            a.opportunities,a.collection,m.total_requests AS requests,m.state attempt_state,
            m.payload,m.attempt_no,m.retry_eligible,m.error_kind,m.successful_generations,
            m.validated_assessments,m.generated,m.authorized_at,m.model,
            m.http_status,m.stage,m.elapsed_ms,m.retry_after,
            CASE WHEN s.sheet_id IS NOT NULL THEN a.research_key=ANY(s.keys) END AS active,
            EXISTS(SELECT 1 FROM sheet_rows r WHERE r.sheet_id=%(sheet)s
            AND r.research_key=a.research_key AND r.state='pending') AS pending_sync
            FROM assessments a LEFT JOIN LATERAL (
                SELECT t.*,sum(t.requests) OVER () AS total_requests,
                       sum(t.generated::int) OVER () AS successful_generations,
                       sum((t.state='VALIDATED')::int) OVER () AS validated_assessments
                FROM model_attempts t WHERE t.research_key=a.research_key
                ORDER BY t.attempt_no DESC LIMIT 1
            ) m ON true
            LEFT JOIN sheet_snapshots s ON s.sheet_id=%(sheet)s
            WHERE (%(id)s::uuid IS NULL OR a.id=%(id)s)
            ORDER BY a.id"""
            if upgraded
            else """SELECT a.*, '{}'::jsonb AS collection, m.requests, m.state attempt_state,
            m.payload, CASE WHEN m.owner IS NOT NULL THEN 1 END AS attempt_no,
            false AS retry_eligible, CASE WHEN m.state='PROVIDER_ERROR' THEN 'legacy' END error_kind,
            NULL AS generated, NULL AS authorized_at, NULL AS successful_generations,
            (m.state='VALIDATED')::int AS validated_assessments, NULL AS http_status,
            NULL AS stage, NULL AS elapsed_ms, NULL AS retry_after, NULL AS active,
            EXISTS(SELECT 1 FROM sheet_rows r WHERE r.sheet_id=%(sheet)s
            AND r.research_key=a.research_key AND r.state='pending') AS pending_sync
            FROM assessments a LEFT JOIN model_attempts m USING(research_key)
            WHERE (%(id)s::uuid IS NULL OR a.id=%(id)s) ORDER BY a.id""",
            {"sheet": os.environ["SHEET_ID"], "id": assessment_id},
        ).fetchall()
        model = model_name(os.getenv("GEMINI_MODEL", ""))
        cooldown = admission.wait_until(db, model) if upgraded else None
        output = []
        for row in rows:
            info = disposition(row)
            calls = int(
                row["active"] is not False
                and bool(row["retry_eligible"])
                and row["attempt_state"] == "PROVIDER_ERROR"
                and row["attempt_no"] < MAX_ATTEMPTS
                and row["next_retry"] is not None
                and row["http_status"] in {429, 500, 502, 503, 504}
                and model_name(row["model"]) == model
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
                    if row["generated"] is False or not row["payload"]:
                        raise judge.InvalidOutput("provider.candidate")
                    judge.parse(row["payload"], evidence)
                except judge.InvalidOutput:
                    info.update(
                        next_action="Original reply fails validation. No repair or redispatch.",
                        category="invalid_output",
                    )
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
                    remaining_slots=(MAX_ATTEMPTS if upgraded else 1) - (row["attempt_no"] or 0),
                    error_kind=row["error_kind"],
                    retry_eligible=bool(row["retry_eligible"]),
                    authorized_at=row["authorized_at"],
                    successful_generations=row["successful_generations"]
                    if row["attempt_no"]
                    else 0,
                    validated_assessments=row["validated_assessments"] or 0,
                    history=db.execute(
                        """SELECT attempt_no,requests,state,http_status,error_kind,
                        generated,retry_eligible,next_retry,dispatched_at,received_at
                        FROM model_attempts WHERE research_key=%s ORDER BY attempt_no"""
                        if upgraded
                        else """SELECT 1 AS attempt_no,requests,state,dispatched_at,received_at
                        FROM model_attempts WHERE research_key=%s""",
                        (row["research_key"],),
                    ).fetchall(),
                    http_status=code,
                    prose_review=review,
                    stage=row["stage"] or row["collection"].get("stage"),
                    elapsed_ms=row["elapsed_ms"],
                    retry_after=row["retry_after"],
                    cooldown_until=cooldown if row["status"] == "DEFERRED" or calls else None,
                    **info,
                )
            )
        return output


def authorize_retry(db, assessment_id):
    """Atomically release a confirmed legacy error for one later admission check."""
    sheet = os.environ["SHEET_ID"]
    model = model_name(os.environ["GEMINI_MODEL"])
    with db.transaction():
        # Take the worker's locks in the same order. These expire on rollback.
        def acquire(key):
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))

        if not bounded_recovery(db):
            return False
        acquire("sheet-" + sheet)
        item = db.execute(
            "SELECT research_key FROM assessments WHERE id=%s", (assessment_id,)
        ).fetchone()
        if not item:
            return False
        key = item["research_key"]
        acquire("research-" + key)
        saved = db.execute(
            """SELECT m.* FROM model_attempts m JOIN assessments a USING(research_key)
               WHERE a.id=%(id)s AND a.research_key=%(key)s AND a.status='PROVIDER_ERROR'
               AND a.opportunities='[]' AND a.primary_index IS NULL AND a.abstention IS NULL
               AND m.state='PROVIDER_ERROR' AND m.error_kind='legacy'
               AND m.attempt_no=1 AND m.requests=1 AND m.dispatched_at IS NOT NULL
               AND m.generated IS NOT TRUE AND m.payload IS NULL AND NOT m.retry_eligible
               AND m.authorized_at IS NULL AND m.http_status IN (429,500,502,503,504)
               AND NOT EXISTS(SELECT FROM model_attempts t
                   WHERE t.research_key=a.research_key AND t.attempt_no>1)
               AND EXISTS(SELECT FROM sheet_rows r WHERE r.sheet_id=%(sheet)s
                   AND r.research_key=a.research_key AND r.state='synced')
               AND NOT EXISTS(SELECT FROM sheet_snapshots s WHERE s.sheet_id=%(sheet)s
                   AND NOT coalesce(a.research_key=ANY(s.keys),false))
               FOR UPDATE OF a,m""",
            {"sheet": sheet, "key": key, "id": assessment_id},
        ).fetchone()
        if not saved or not model or model_name(saved["model"]) != model:
            return False
        error = judge.ProviderError(
            saved["http_status"], retry_after=saved["retry_after"], receipt=saved["receipt"]
        )
        evidence = sources(db, key)
        if not retry.legacy_transient(error) or not reusable(evidence):
            return False
        digest = packet_digest(evidence)
        if saved["packet_digest"] and saved["packet_digest"] != digest:
            return False
        acquire("provider-gemini-" + model)
        until = deadline(
            db, model, 1, error.retry_after, saved["received_at"] or saved["dispatched_at"]
        )
        db.execute(
            """UPDATE model_attempts SET authorized_at=now(),retry_eligible=true,
            error_kind='transient',next_retry=%s,packet_digest=%s WHERE research_key=%s AND attempt_no=1""",
            (until, digest, key),
        )
        db.execute(
            """UPDATE assessments SET next_retry=%s,reason=%s,updated_at=now()
                      WHERE research_key=%s""",
            (
                until,
                (
                    f"Provider HTTP {error.status_code}. Attempt 1 of {MAX_ATTEMPTS}. "
                    "Recovery authorized for a later eligible scan."
                ),
                key,
            ),
        )
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--authorize-retry", action="store_true")
    parser.add_argument("--id", type=UUID)
    args = parser.parse_args()
    if args.authorize_retry and not args.id:
        parser.error("--authorize-retry requires one --id")
    for name in ("DATABASE_URL", "SHEET_ID", "GEMINI_MODEL"):
        if not os.getenv(name, "").strip():
            parser.error(f"Missing {name}")
    try:
        with connect() as db:
            if args.authorize_retry and not authorize_retry(db, args.id):
                raise SystemExit("Recovery refused. Check the assessment with --dry-run.")
            print(json.dumps(report(db, args.id), default=str, indent=2))
    except psycopg.Error:
        raise SystemExit(
            "Database error. Check access and migration, then inspect --dry-run."
        ) from None


if __name__ == "__main__":
    main()
