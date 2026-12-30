"""Shared Gemini admission state. Caller holds the provider/model session lock."""

from datetime import UTC, datetime
from random import uniform


def wait_until(db, model):
    row = db.execute(
        """SELECT next_eligible FROM provider_health
        WHERE provider='gemini' AND model=%s AND next_eligible > now()""",
        (model,),
    ).fetchone()
    return row and row["next_eligible"]


def feedback(db, model, status, retry_after=None):
    if status not in (429, 500, 502, 503, 504) and not retry_after:
        db.execute(
            """UPDATE provider_health SET streak=0,next_eligible=NULL
            WHERE provider='gemini' AND model=%s""",
            (model,),
        )
        return
    streak = db.execute(
        """INSERT INTO provider_health(provider,model,streak) VALUES ('gemini',%s,1)
        ON CONFLICT(provider,model) DO UPDATE SET streak=provider_health.streak+1
        RETURNING streak""",
        (model,),
    ).fetchone()["streak"]
    if streak >= 2 or retry_after:
        delay = retry_after or uniform(0.8, 1) * min(3600, 120 * 2 ** min(5, max(0, streak - 2)))
        db.execute(
            """UPDATE provider_health SET next_eligible=now()+%s * interval '1 second'
            WHERE provider='gemini' AND model=%s""",
            (delay, model),
        )


def pending(db, key, until):
    # Extending an existing pause changes only scheduling metadata. The Sheet
    # projection and its timestamp must remain stable across failed probes.
    db.execute(
        """UPDATE assessments SET status='DEFERRED',next_retry=%s,
        reason='Provider cooldown. Verified evidence saved. No request sent.',
        updated_at=CASE WHEN status='DEFERRED' THEN updated_at ELSE now() END
        WHERE research_key=%s""",
        (until, key),
    )


def due(row):
    return not row["next_retry"] or row["next_retry"] <= datetime.now(UTC)
