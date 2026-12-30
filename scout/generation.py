"""One owned transport per scan, with durable admission and receipt validation."""

import hashlib
import json
import os
import re
from time import monotonic

from psycopg.types.json import Jsonb

from . import admission, judge, retry
from .db import lock, record, stage

MAX_ATTEMPTS = 3


def valid_packet(rows):
    ids = set()
    for row in rows:
        identifier = row.get("id", "")
        passage = " ".join(row.get("passage", "").split())
        page = " ".join(row.get("page_text", "").split())
        if (
            not re.fullmatch(r"E[0-9]{2,4}", identifier)
            or identifier in ids
            or not passage
            or passage not in page
            or hashlib.sha256(page.encode()).hexdigest() != row.get("content_hash")
            or row.get("method") not in ("http", "playwright")
            or (row["method"] == "playwright" and not (row.get("interaction") or "").strip())
        ):
            return False
        ids.add(identifier)
    return True


def reusable(rows):
    """A retry must still have the original grounded and interactive packet."""
    return (
        valid_packet(rows)
        and any(row["method"] == "playwright" for row in rows)
        and len({" ".join(row["passage"].casefold().split()) for row in rows}) >= 2
    )


def packet_digest(rows):
    """Bind the ordered packet to its reservation, including citations and interactions."""
    fields = (
        "id",
        "url",
        "publisher",
        "source_group",
        "passage",
        "method",
        "interaction",
        "content_hash",
    )
    packet = [[row[k] for k in fields] + [row["fetched_at"].timestamp()] for row in rows]
    return hashlib.sha256(json.dumps(packet).encode()).hexdigest()


def model_name(name):
    return name.strip().removeprefix("models/")


def deadline(db, model, number, hint, anchor=None):
    delay = retry.delay_seconds(number, hint)
    return db.execute(
        """SELECT greatest(now(),coalesce(%s::timestamptz,now()) + %s * interval '1 second',
                  %s::timestamptz) AS at""",
        (anchor, delay, admission.wait_until(db, model)),
    ).fetchone()["at"]


def _finish(
    db,
    key,
    number,
    status,
    reason,
    *,
    stage="dispatch",
    error=None,
    elapsed=None,
    kind=None,
    until=None,
):
    with db.transaction():
        db.execute(
            """UPDATE model_attempts SET state=%s,stage=%s,elapsed_ms=coalesce(%s,elapsed_ms),
            provider_id=coalesce(%s,provider_id),http_status=coalesce(%s,http_status),
            retry_after=coalesce(%s,retry_after),receipt=coalesce(%s,receipt),
            received_at=CASE WHEN %s THEN now() ELSE received_at END,
            error_kind=%s,retry_eligible=%s,next_retry=%s
            WHERE research_key=%s AND attempt_no=%s""",
            (
                status,
                stage,
                elapsed,
                error and error.request_id,
                error and error.status_code,
                error and error.retry_after,
                error and error.receipt,
                error is not None,
                kind,
                until is not None,
                until,
                key,
                number,
            ),
        )
        db.execute(
            """UPDATE assessments SET status=%s,reason=%s,next_retry=%s,updated_at=now()
            WHERE research_key=%s""",
            (status, reason, until, key),
        )


def _failure(db, key, number, model, error, elapsed):
    kind = retry.classify(error)
    until = None
    with db.transaction():
        admission.feedback(db, model, error.status_code, error.retry_after)
        if kind == "transient" and number < MAX_ATTEMPTS:
            until = deadline(db, model, number, error.retry_after)
            message = "Retry pending on a later eligible scan."
        elif kind == "transient":
            message = "Retry budget exhausted."
        elif kind == "quota":
            message = "Quota exhausted. Check the provider allowance."
        else:
            message = "Automatic retry blocked. Review the provider response."
        _finish(
            db,
            key,
            number,
            "PROVIDER_ERROR",
            f"Provider HTTP {error.status_code}. Attempt {number} of {MAX_ATTEMPTS}. {message}",
            stage="response",
            error=error,
            elapsed=elapsed,
            kind=kind,
            until=until,
        )


def _reserve(db, key, run_id, model, prior, evidence):
    """Hold the key and provider locks. Consume eligibility only alongside a new slot."""
    until = admission.wait_until(db, model)
    if until:
        with db.transaction():
            if prior:
                db.execute(
                    """UPDATE model_attempts SET next_retry=greatest(next_retry,%s)
                    WHERE research_key=%s AND attempt_no=%s AND retry_eligible""",
                    (until, key, prior["attempt_no"]),
                )
                db.execute(
                    """UPDATE assessments SET next_retry=greatest(next_retry,%s)
                    WHERE research_key=%s""",
                    (until, key),
                )
            else:
                admission.pending(db, key, until)
        return None

    number = prior["attempt_no"] + 1 if prior else 1
    with db.transaction():
        if prior:
            due = db.execute(
                """SELECT 1 FROM model_attempts WHERE research_key=%s
                AND attempt_no=%s AND owner<>%s AND state='PROVIDER_ERROR' AND requests=1
                AND dispatched_at IS NOT NULL AND generated IS NOT TRUE AND payload IS NULL
                AND http_status IN (429,500,502,503,504) AND error_kind='transient'
                AND retry_eligible AND next_retry<=now() FOR UPDATE""",
                (key, number - 1, run_id),
            ).fetchone()
            if not due:
                return None
        attempt = db.execute(
            """INSERT INTO model_attempts(research_key,attempt_no,owner,model,stage,generated,packet_digest)
            VALUES (%s,%s,%s,%s,'reservation',false,%s)
            ON CONFLICT DO NOTHING RETURNING attempt_no""",
            (key, number, run_id, model, packet_digest(evidence)),
        ).fetchone()
        if not attempt:
            return None
        if prior:
            db.execute(
                """UPDATE model_attempts SET retry_eligible=false
                WHERE research_key=%s AND attempt_no=%s""",
                (key, number - 1),
            )
        db.execute(
            """UPDATE assessments SET status='EVALUATING',reason='',next_retry=NULL
                      WHERE research_key=%s""",
            (key,),
        )
        # Leave a bounded pause if a half-open probe dies before provider feedback.
        db.execute(
            """UPDATE provider_health SET next_eligible=now()+interval '2 minutes'
            WHERE provider='gemini' AND model=%s AND next_eligible<=now()""",
            (model,),
        )
    return number


def _generate(db, key, run_id, transport, evidence, item, prior, model, event):
    number = _reserve(db, key, run_id, model, prior, evidence)
    if number is None:
        return None

    def dispatch():
        with db.transaction():
            changed = db.execute(
                """UPDATE model_attempts SET dispatched_at=now(),stage='dispatch',
                requests=1,state='DISPATCHED' WHERE research_key=%s AND attempt_no=%s AND owner=%s
                AND requests=0 AND state='RESERVED' RETURNING owner""",
                (key, number, run_id),
            ).fetchone()
            if not changed:
                raise RuntimeError("Generation already reserved")
            db.execute("UPDATE runs SET model_calls=model_calls+1 WHERE id=%s", (run_id,))

        event["model_attempts"] = 1

    stage(db, run_id, "Evaluating opportunities")
    identity = {field: item[field] for field in ("company", "domain", "country")}
    receipt = {"generated": False}
    start = monotonic()

    def elapsed():
        return round((monotonic() - start) * 1000)

    try:
        raw, request_id = judge.generate(
            identity,
            evidence,
            dispatch,
            transport,
            on_receipt=lambda status, body: receipt.update(status=status, body=body),
            on_generated=lambda: receipt.update(generated=True),
        )
    except judge.ProviderError as exc:
        _failure(db, key, number, model, exc, elapsed())
        return None
    except Exception:  # noqa: BLE001 - leave ambiguous execution terminal
        sent = db.execute(
            "SELECT requests FROM model_attempts WHERE research_key=%s AND attempt_no=%s",
            (key, number),
        ).fetchone()
        if sent["requests"]:
            _finish(
                db,
                key,
                number,
                "UNCERTAIN",
                "Generation outcome unknown. Automatic retries blocked.",
                elapsed=elapsed(),
            )
        else:
            _finish(
                db,
                key,
                number,
                "PRE_DISPATCH",
                "Generation stopped before dispatch. Review configuration.",
                stage="preflight",
                elapsed=elapsed(),
            )
        return None
    with db.transaction():
        admission.feedback(db, model, receipt["status"])
        saved = db.execute(
            """UPDATE model_attempts SET payload=%s,received_at=now(),state='RECEIVED',
            provider_id=%s,elapsed_ms=%s,http_status=%s,receipt=%s,stage='validation',generated=%s
            WHERE research_key=%s AND attempt_no=%s RETURNING attempt_no,payload,generated""",
            (
                raw.replace(chr(0), r"\u0000"),
                request_id,
                elapsed(),
                receipt["status"],
                receipt["body"],
                receipt["generated"],
                key,
                number,
            ),
        ).fetchone()
        if saved["generated"]:
            db.execute(
                """UPDATE runs SET successful_generations=successful_generations+1
                WHERE id=%s""",
                (run_id,),
            )
    return saved


def decide(db, key, run_id, transport, evidence, event):
    """Under the research lock, always resume validation before considering a dispatch."""
    prior = db.execute(
        """SELECT attempt_no,state,model,retry_eligible,payload,generated,packet_digest FROM model_attempts
           WHERE research_key=%s ORDER BY attempt_no DESC LIMIT 1""",
        (key,),
    ).fetchone()
    item = record(db, key)
    if item["opportunities"] or item["abstention"]:
        return
    if prior and prior["state"] in {"RESERVED", "DISPATCHED"}:
        _finish(
            db,
            key,
            prior["attempt_no"],
            "UNCERTAIN",
            "Worker stopped before a receipt was saved. Review manually.",
        )
        return
    if prior and prior["state"] == "RECEIVED":
        if not reusable(evidence) or (
            prior["packet_digest"] and prior["packet_digest"] != packet_digest(evidence)
        ):
            _finish(
                db,
                key,
                prior["attempt_no"],
                "INVALID_OUTPUT",
                "Saved evidence changed before validation. Review manually.",
                stage="evidence",
            )
            return
        saved = prior
    else:
        model = model_name(os.environ["GEMINI_MODEL"])
        if prior:
            if (
                prior["state"] != "PROVIDER_ERROR"
                or item["status"] != "PROVIDER_ERROR"
                or not prior["retry_eligible"]
                or prior["attempt_no"] >= MAX_ATTEMPTS
                or model_name(prior["model"]) != model
            ):
                return
            if not reusable(evidence) or prior["packet_digest"] != packet_digest(evidence):
                _finish(
                    db,
                    key,
                    prior["attempt_no"],
                    "PROVIDER_ERROR",
                    "Saved evidence does not pass verification. Automatic retry blocked.",
                    stage="evidence",
                    kind="invalid_evidence",
                )
                return
        elif item["status"] not in {"DEFERRED", "EVALUATING"}:
            return
        elif not reusable(evidence):
            # No reservation exists. Let discovery replace an unusable deferred packet
            # under its own bounded collection budget.
            db.execute(
                """UPDATE assessments SET status='COLLECTION_INCOMPLETE',
                reason='Saved evidence does not pass verification.',
                next_retry=CASE WHEN coalesce((collection->>'round')::int,0)<3
                    THEN now()+interval '10 minutes' END,updated_at=now()
                WHERE research_key=%s""",
                (key,),
            )
            return
        with lock(db, "provider-gemini-" + model):
            saved = _generate(db, key, run_id, transport, evidence, item, prior, model, event)
        if saved is None:
            return
    number = saved["attempt_no"]
    try:
        if saved["generated"] is False:
            raise judge.InvalidOutput("provider.candidate")
        decision = judge.parse(saved["payload"], evidence)
    except judge.InvalidOutput as exc:
        _finish(
            db,
            key,
            number,
            "INVALID_OUTPUT",
            "Rejected provider output at " + exc.path,
            stage="validation",
        )
        return
    complete(db, key, run_id, decision, number)


def complete(db, key, run_id, decision, number):
    """Persist one validated decision, even when it contains several opportunities."""
    items = decision["opportunities"]
    with db.transaction():
        db.execute(
            """UPDATE assessments SET status=%s,reason='',next_retry=NULL,opportunities=%s,
                       primary_index=%s,abstention=%s,updated_at=now() WHERE research_key=%s""",
            (
                "COMPLETE" if items else "INSUFFICIENT_EVIDENCE",
                Jsonb(items),
                decision["primary_index"],
                Jsonb(decision["abstention"]),
                key,
            ),
        )
        if number is None:
            db.execute("UPDATE model_attempts SET state='VALIDATED' WHERE research_key=%s", (key,))
            db.execute(
                "UPDATE runs SET opportunities=opportunities+%s WHERE id=%s", (len(items), run_id)
            )
            return
        db.execute(
            """UPDATE model_attempts SET state='VALIDATED',stage='validated',generated=true
               WHERE research_key=%s AND attempt_no=%s""",
            (key, number),
        )
        db.execute(
            """UPDATE runs SET opportunities=opportunities+%s,
               validated_assessments=validated_assessments+1 WHERE id=%s""",
            (len(items), run_id),
        )
