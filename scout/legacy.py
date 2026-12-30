"""One-slot storage adapter for installations awaiting the recovery migration."""

import os

from . import judge
from .db import record, stage
from .generation import complete, reusable


def terminal(db, key, status, reason, request_id=None):
    with db.transaction():
        db.execute(
            """UPDATE model_attempts SET state=%s,
            provider_id=coalesce(%s,provider_id) WHERE research_key=%s""",
            (status, request_id, key),
        )
        db.execute(
            """UPDATE assessments SET status=%s,reason=%s,updated_at=now()
                      WHERE research_key=%s""",
            (status, reason, key),
        )


def decide(db, key, run_id, transport, evidence, event):
    """Caller holds the research lock. Only a newly inserted owner can dispatch."""
    if not reusable(evidence):
        terminal(db, key, "INVALID_OUTPUT", "Saved evidence did not pass verification.")
        return
    attempt = db.execute(
        """INSERT INTO model_attempts (research_key,owner,model)
        VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *""",
        (key, run_id, os.environ["GEMINI_MODEL"]),
    ).fetchone()
    if not attempt:
        saved = db.execute("SELECT * FROM model_attempts WHERE research_key=%s", (key,)).fetchone()
        if saved["state"] in {"RESERVED", "DISPATCHED"}:
            terminal(
                db, key, "UNCERTAIN", "Worker stopped before a receipt was saved. Review manually."
            )
            return
        if saved["state"] != "RECEIVED":
            return
        raw = saved["payload"]
    else:

        def dispatch():
            with db.transaction():
                changed = db.execute(
                    """UPDATE model_attempts SET dispatched_at=now(),
                    requests=1,state='DISPATCHED' WHERE research_key=%s AND owner=%s
                    AND requests=0 AND state='RESERVED' RETURNING owner""",
                    (key, run_id),
                ).fetchone()
                if not changed:
                    raise RuntimeError("Generation already reserved")
                db.execute("UPDATE runs SET model_calls=model_calls+1 WHERE id=%s", (run_id,))

            event["model_attempts"] = 1

        stage(db, run_id, "Evaluating opportunities")
        item = record(db, key)
        identity = {field: item[field] for field in ("company", "domain", "country")}
        received = {}
        try:
            raw, request_id = judge.generate(
                identity,
                evidence,
                dispatch,
                transport,
                on_generated=lambda: received.update(generated=True),
            )
        except judge.ProviderError as exc:
            terminal(
                db,
                key,
                "PROVIDER_ERROR",
                f"Provider HTTP {exc.status_code}. Review manually.",
                exc.request_id,
            )
            return
        except Exception:  # noqa: BLE001 - never repeat an ambiguous external request
            if event["model_attempts"]:
                terminal(
                    db, key, "UNCERTAIN", "Generation outcome unknown. Automatic retries blocked."
                )
            else:
                terminal(db, key, "PRE_DISPATCH", "Generation stopped before dispatch.")
            return
        # Persist even malformed replies, independently of validation. Escape JSON-illegal NUL.
        db.execute(
            """UPDATE model_attempts SET payload=%s, received_at=now(),
                      state='RECEIVED', provider_id=%s WHERE research_key=%s""",
            (raw.replace(chr(0), r"\u0000"), request_id, key),
        )
    try:
        if attempt and not received.get("generated"):
            raise judge.InvalidOutput("provider.candidate")
        decision = judge.parse(raw, evidence)
    except judge.InvalidOutput as exc:
        terminal(db, key, "INVALID_OUTPUT", "Rejected provider output at " + exc.path)
        return
    complete(db, key, run_id, decision, number=None)
