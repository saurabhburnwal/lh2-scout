"""One scheduled or manual Sheet scan. No provider retries or implicit refresh."""

import hashlib
import json
import os
import re
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from . import judge
from .db import connect, migrate
from .discovery import canonical_domain, discover
from .results import cells
from .sheets import SheetError, Sheets

RUBRIC = "partnership-v1"
TRANSIENT = {"COLLECTION_INCOMPLETE"}
FAILURES = TRANSIENT | {"UNCERTAIN", "INVALID_OUTPUT", "PROVIDER_ERROR"}


def norm(value):
    return " ".join(value.casefold().split())


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def fingerprint(row):
    domain = canonical_domain(row.website) or norm(row.website).rstrip("/")
    return digest(RUBRIC, norm(row.company), domain, norm(row.country))


@contextmanager
def lock(db, key):
    # Session locks survive commits through the HTTP call and disappear on process death.
    # Use a direct Postgres connection, never a transaction pooler, for workers.
    db.execute("SELECT pg_advisory_lock(hashtextextended(%s, 0))", (key,))
    try:
        yield
    finally:
        db.execute("SELECT pg_advisory_unlock(hashtextextended(%s, 0))", (key,))


def stage(db, run_id, value):
    db.execute("UPDATE runs SET stage=%s WHERE id=%s", (value, run_id))


def record(db, key):
    return db.execute("SELECT * FROM assessments WHERE research_key=%s", (key,)).fetchone()


def sources(db, key):
    return db.execute("SELECT * FROM evidence WHERE research_key=%s ORDER BY id", (key,)).fetchall()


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


def decide(db, key, run_id, transport):
    """Caller holds the research lock. Only a newly inserted owner can dispatch."""
    attempt = db.execute(
        """INSERT INTO model_attempts (research_key,owner,model)
        VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *""",
        (key, run_id, os.environ["GEMINI_MODEL"]),
    ).fetchone()
    evidence = sources(db, key)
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

        stage(db, run_id, "Evaluating opportunities")
        item = record(db, key)
        identity = {field: item[field] for field in ("company", "domain", "country")}
        try:
            raw, request_id = judge.generate(identity, evidence, dispatch, transport)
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
            terminal(db, key, "UNCERTAIN", "Generation outcome unknown. Automatic retries blocked.")
            return
        # Persist even malformed replies, independently of validation. Escape JSON-illegal NUL.
        db.execute(
            """UPDATE model_attempts SET payload=%s, received_at=now(),
                      state='RECEIVED', provider_id=%s WHERE research_key=%s""",
            (raw.replace(chr(0), r"\u0000"), request_id, key),
        )
    try:
        decision = judge.parse(raw, evidence)
    except judge.InvalidOutput as exc:
        terminal(db, key, "INVALID_OUTPUT", "Rejected provider output at " + exc.path)
        return
    items = decision["opportunities"]
    with db.transaction():
        db.execute(
            """UPDATE assessments SET status=%s,reason='',opportunities=%s,
                       primary_index=%s,abstention=%s,updated_at=now() WHERE research_key=%s""",
            (
                "COMPLETE" if items else "INSUFFICIENT_EVIDENCE",
                Jsonb(items),
                decision["primary_index"],
                Jsonb(decision["abstention"]),
                key,
            ),
        )
        db.execute("UPDATE model_attempts SET state='VALIDATED' WHERE research_key=%s", (key,))
        db.execute(
            "UPDATE runs SET opportunities=opportunities+%s WHERE id=%s", (len(items), run_id)
        )


def due(row):
    return not row["next_retry"] or row["next_retry"] <= datetime.now(UTC)


def save_discovery(db, row, key, result, run_id):
    status = result["status"]
    if status == "ELIGIBLE":
        status = "EVALUATING"
    db.execute(
        """INSERT INTO assessments (research_key,company,domain,country,status,reason)
        VALUES (%s,%s,%s,%s,%s,%s)
        ON CONFLICT (research_key) DO UPDATE SET status=excluded.status,
        reason=excluded.reason,updated_at=now(),next_retry=NULL""",
        (
            key,
            row.company[:180],
            result["domain"][:255],
            row.country[:80],
            status,
            result["reason"],
        ),
    )
    if status in TRANSIENT:
        db.execute(
            """UPDATE assessments SET failures=failures+1,
            next_retry=now()+interval '10 minutes' * power(2,least(failures,6))
            WHERE research_key=%s""",
            (key,),
        )
    db.execute("DELETE FROM evidence WHERE research_key=%s", (key,))
    with db.cursor() as cur:
        cur.executemany(
            """INSERT INTO evidence
            (research_key,id,url,publisher,source_group,passage,method,fetched_at,
             content_hash,interaction,page_text) VALUES
            (%(key)s,%(id)s,%(url)s,%(publisher)s,%(source_group)s,%(passage)s,
             %(method)s,%(fetched_at)s,%(content_hash)s,%(interaction)s,%(page_text)s)""",
            [dict({"interaction": None}, **source, key=key) for source in result["evidence"]],
        )
    db.execute("UPDATE runs SET new_rows=new_rows+1 WHERE id=%s", (run_id,))


def map_row(db, sheet, row, fp, key):
    db.execute(
        """INSERT INTO sheet_rows(sheet_id,uid,fingerprint,research_key)
        VALUES (%s,%s,%s,%s) ON CONFLICT (sheet_id,uid) DO UPDATE
        SET fingerprint=excluded.fingerprint,research_key=excluded.research_key,
        state='pending',updated_at=now(),attempts=0,next_retry=NULL""",
        (sheet, row.uid, fp, key),
    )


def process(db, sheets, row, run_id, discover, transport):
    sheet = os.environ["SHEET_ID"]
    fp = fingerprint(row)
    with lock(db, "input-" + fp):
        mapping = db.execute(
            "SELECT * FROM sheet_rows WHERE sheet_id=%s AND uid=%s", (sheet, row.uid)
        ).fetchone()
        cached = db.execute(
            """SELECT a.* FROM assessments a JOIN sheet_rows s USING(research_key)
            WHERE s.fingerprint=%s AND s.sheet_id=%s ORDER BY a.updated_at DESC LIMIT 1""",
            (fp, sheet),
        ).fetchone()
        refresh = not cached or (cached["status"] in TRANSIENT and due(cached))
        if refresh:
            stage(db, run_id, "Collecting public evidence")
            try:
                result = discover(row.company, row.website, row.country)
            except Exception:  # noqa: BLE001 - isolate a single untrusted origin
                result = {
                    "domain": "",
                    "status": "COLLECTION_INCOMPLETE",
                    "evidence": [],
                    "reason": "Public sources unavailable. Check the website or try later.",
                }
            if result["status"] == "ELIGIBLE":
                observed = result["evidence"]
                if not result["domain"].strip():
                    result.update(
                        status="NEEDS_IDENTITY", reason="Provide the official company domain."
                    )
                elif not any(
                    e["method"] == "playwright" and e["passage"].strip() for e in observed
                ):
                    result.update(
                        status="COLLECTION_INCOMPLETE", reason="Missing browser evidence."
                    )
                elif len({norm(e["passage"]) for e in observed if e["passage"].strip()}) < 2:
                    result.update(
                        status="INSUFFICIENT_EVIDENCE", reason="Need a second observation."
                    )
            key = (
                digest(RUBRIC, norm(result["domain"]), norm(row.country))
                if result["status"] == "ELIGIBLE" and result["domain"]
                else digest("unresolved", fp)
            )
        else:
            key = cached["research_key"]
        with lock(db, "research-" + key):
            item = record(db, key)
            new = refresh and (not item or (item["status"] in TRANSIENT and due(item)))
            same = mapping and mapping["fingerprint"] == fp and mapping["research_key"] == key
            if (
                not new
                and same
                and item["status"] != "EVALUATING"
                and (
                    (mapping["state"] == "synced" and mapping["updated_at"] >= item["updated_at"])
                    or not due(mapping)
                )
            ):
                db.execute("UPDATE runs SET skipped=skipped+1 WHERE id=%s", (run_id,))
                return
            with db.transaction():
                if new:
                    save_discovery(db, row, key, result, run_id)
                if new or not same:
                    map_row(db, sheet, row, fp, key)
            if record(db, key)["status"] == "EVALUATING":
                decide(db, key, run_id, transport)
            item = record(db, key)
            stage(db, run_id, "Writing saved results")
            output = cells(item, sources(db, key), os.environ["APP_BASE_URL"])
            try:
                acknowledged = sheets.write(row, output)
            except (SheetError, OSError):
                db.execute(
                    """UPDATE sheet_rows SET state='pending', attempts=attempts+1,
                    next_retry=now()+interval '30 seconds'*power(2,least(attempts,7))
                    WHERE sheet_id=%s AND uid=%s""",
                    (sheet, row.uid),
                )
                raise
            with db.transaction():
                db.execute(
                    """UPDATE sheet_rows SET state=%s,updated_at=now(),next_retry=NULL
                    WHERE sheet_id=%s AND uid=%s""",
                    ("synced" if acknowledged else "stale", sheet, row.uid),
                )
                db.execute(
                    """UPDATE runs SET synced=synced+%s,skipped=skipped+%s,
                    failed=failed+%s WHERE id=%s""",
                    (
                        int(acknowledged),
                        int(not acknowledged),
                        int(item["status"] in FAILURES),
                        run_id,
                    ),
                )


def run(sheets, run_id, trigger, *, discover=discover, transport=None):
    with connect() as db:
        db.execute(
            "INSERT INTO runs(id,trigger,revision) VALUES (%s,%s,%s)",
            (run_id, trigger, os.getenv("GITHUB_SHA", "local")),
        )
        error = None
        try:
            rows = sheets.read()
            for row in rows:
                try:
                    process(db, sheets, row, run_id, discover, transport)
                except Exception as exc:  # noqa: BLE001 - continue independent rows
                    print("Row processing error:", type(exc).__name__, flush=True)
                    db.execute("UPDATE runs SET failed=failed+1 WHERE id=%s", (run_id,))
        except Exception as exc:  # noqa: BLE001 - persist a sanitized scan failure
            error = "Scan interrupted: " + type(exc).__name__
        return db.execute(
            """UPDATE runs SET status=%s,ended_at=now(),stage=%s,error=%s
            WHERE id=%s RETURNING *""",
            ("failed" if error else "complete", error or "Scan complete", error, run_id),
        ).fetchone()


def main():
    required = [
        "DATABASE_URL",
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "GEMINI_API_KEY",
        "TAVILY_API_KEY",
        "GEMINI_MODEL",
        "SHEET_ID",
        "APP_BASE_URL",
    ]
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise SystemExit("Missing " + ", ".join(missing))
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+/?", os.environ["APP_BASE_URL"]):
        raise SystemExit("Invalid APP_BASE_URL")
    migrate()
    stats = run(
        Sheets.from_env(),
        os.getenv("GITHUB_RUN_ID", str(uuid.uuid4())),
        os.getenv("GITHUB_EVENT_NAME", "local"),
    )
    print(json.dumps(stats, default=str))
    if stats["status"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
