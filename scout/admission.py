"""Shared Gemini admission state. Caller holds the provider/model session lock."""

import os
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
    # The default still permits an isolated unhinted rate limit. Operators can
    # opt into an earlier pause for service unavailability on fragile models.
    value = os.getenv("SCOUT_COOLDOWN_SECONDS", "").strip()
    configured = int(value) if value.isdecimal() and len(value) <= 4 else 0
    early_pause = status == 503 and 1 <= configured <= 3600
    threshold = 1 if early_pause else 2
    if streak >= threshold or retry_after:
        seconds = configured if early_pause else 120
        delay = retry_after or uniform(0.8, 1) * min(
            3600, seconds * 2 ** min(12, max(0, streak - threshold))
        )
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
