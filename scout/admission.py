"""Shared Gemini admission state. Caller holds the provider/model session lock."""

import os
from datetime import UTC, datetime, timedelta
from random import uniform
from time import sleep


class Clock:
    """Eligibility uses UTC wall time. Elapsed transport duration uses monotonic time."""

    @staticmethod
    def now():
        return datetime.now(UTC)

    sleep = staticmethod(sleep)


def wait_until(db, model, clock):
    row = db.execute(
        """SELECT next_eligible FROM provider_health
        WHERE provider='gemini' AND model=%s""",
        (model,),
    ).fetchone()
    if not row or not (until := row["next_eligible"]):
        return None
    remaining = (until - clock.now()).total_seconds()
    # Only a subsecond pause can be served inline. Recheck even after sleeping.
    if 0 < remaining <= 0.5:
        clock.sleep(remaining)
    return until if until > clock.now() else None


def _delay(streak, status, hint):
    if hint:
        return min(hint, 86400)
    # C13 allows the next independent company after a single unhinted rate limit.
    if status == 429 and streak == 1:
        return uniform(0.25, 0.5)
    try:
        base = int(os.environ.get("SCOUT_COOLDOWN_SECONDS", "120"))
    except ValueError:
        base = 120
    ceiling = min(3600, max(base, 1) * 2 ** min(streak - 1, 12))
    return uniform(0.8, 1) * ceiling


def feedback(db, model, status, clock, retry_after=None):
    if status not in (429, 503):
        db.execute(
            """UPDATE provider_health SET streak=0,next_eligible=NULL
            WHERE provider='gemini' AND model=%s""",
            (model,),
        )
        return None
    streak = db.execute(
        """INSERT INTO provider_health(provider,model,streak) VALUES ('gemini',%s,1)
        ON CONFLICT(provider,model) DO UPDATE SET streak=provider_health.streak+1
        RETURNING streak""",
        (model,),
    ).fetchone()["streak"]
    until = clock.now() + timedelta(seconds=_delay(streak, status, retry_after))
    db.execute(
        """UPDATE provider_health SET next_eligible=%s
        WHERE provider='gemini' AND model=%s""",
        (until, model),
    )
    return until


def pending(db, key, until):
    db.execute(
        """UPDATE assessments SET status='DEFERRED',next_retry=%s,
        reason='Provider cooldown. Verified evidence saved. No request sent.',updated_at=now()
        WHERE research_key=%s""",
        (until, key),
    )


def due(row, clock):
    return not row["next_retry"] or row["next_retry"] <= clock.now()
