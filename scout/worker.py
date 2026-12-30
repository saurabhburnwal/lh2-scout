"""One scheduled or manual Sheet scan. No provider retries or implicit refresh."""

import hashlib
import json
import os
import re
import uuid
from contextlib import contextmanager
from time import monotonic

from psycopg.types.json import Jsonb

from . import admission, diagnostics, judge
from .admission import due
from .config import validate_worker
from .db import connect
from .discovery import canonical_domain
from .discovery import discover as collect_public
from .results import cells
from .sheets import SheetError, Sheets

RUBRIC = "partnership-v1"
TRANSIENT = {"COLLECTION_INCOMPLETE"}
FAILURES = TRANSIENT | {"PRE_DISPATCH", "UNCERTAIN", "INVALID_OUTPUT", "PROVIDER_ERROR"}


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


def terminal(db, key, status, reason, *, stage="dispatch", error=None, elapsed=None, cooldown=None):
    with db.transaction():
        db.execute(
            """UPDATE model_attempts SET state=%s,stage=%s, elapsed_ms=coalesce(%s,elapsed_ms),
            provider_id=coalesce(%s,provider_id), http_status=coalesce(%s,http_status),
            retry_after=coalesce(%s,retry_after), cooldown_until=coalesce(%s,cooldown_until), receipt=coalesce(%s,receipt),
            received_at=CASE WHEN %s THEN now() ELSE received_at END WHERE research_key=%s""",
            (
                status,
                stage,
                elapsed,
                error and error.request_id,
                error and error.status_code,
                error and error.retry_after,
                cooldown,
                error and error.receipt,
                error is not None,
                key,
            ),
        )
        db.execute(
            """UPDATE assessments SET status=%s,reason=%s,next_retry=NULL,updated_at=now()
                      WHERE research_key=%s""",
            (status, reason, key),
        )


def _generate(db, key, run_id, transport, evidence, model, clock, event):
    """Only a freshly committed owner can reach the transport, even after a crash."""
    until = admission.wait_until(db, model, clock)
    if until:
        # Count admission decisions independently of writes or duplicate Sheet rows.
        with db.transaction():
            admission.pending(db, key, until)
            db.execute("UPDATE runs SET deferred=deferred+1 WHERE id=%s", (run_id,))
        return None
    attempt = db.execute(
        """INSERT INTO model_attempts (research_key,owner,model,stage)
        VALUES (%s,%s,%s,'reservation') ON CONFLICT DO NOTHING RETURNING owner""",
        (key, run_id, os.environ["GEMINI_MODEL"]),
    ).fetchone()
    if not attempt:
        return None

    def dispatch():
        with db.transaction():
            changed = db.execute(
                """UPDATE model_attempts SET dispatched_at=now(),stage='dispatch',
                requests=1,state='DISPATCHED' WHERE research_key=%s AND owner=%s
                AND requests=0 AND state='RESERVED' RETURNING owner""",
                (key, run_id),
            ).fetchone()
            if not changed:
                raise RuntimeError("Generation already reserved")
            db.execute("UPDATE runs SET model_calls=model_calls+1 WHERE id=%s", (run_id,))

        event["model_attempts"] = 1

    # If an admitted recovery probe dies, leave a bounded pause for other keys.
    db.execute(
        """UPDATE provider_health SET next_eligible=%s::timestamptz+interval '2 minutes'
                  WHERE provider='gemini' AND model=%s AND next_eligible<=%s""",
        (clock.now(), model, clock.now()),
    )
    stage(db, run_id, "Evaluating opportunities")
    item = record(db, key)
    identity = {field: item[field] for field in ("company", "domain", "country")}
    receipt = {}
    start = monotonic()

    def elapsed():
        return round((monotonic() - start) * 1000)

    try:
        raw, request_id = judge.generate(
            identity,
            evidence,
            dispatch,
            transport,
            now=clock.now,
            on_receipt=lambda status, body: receipt.update(status=status, body=body),
        )
    except judge.ProviderError as exc:
        with db.transaction():
            cooldown = admission.feedback(db, model, exc.status_code, clock, exc.retry_after)
            terminal(
                db,
                key,
                "PROVIDER_ERROR",
                f"Provider HTTP {exc.status_code}. Attempt spent.",
                stage="response",
                error=exc,
                cooldown=cooldown,
                elapsed=elapsed(),
            )
        return None
    except Exception:  # noqa: BLE001 - distinguish proven zero dispatch from ambiguous execution
        sent = db.execute(
            "SELECT requests FROM model_attempts WHERE research_key=%s", (key,)
        ).fetchone()
        if sent["requests"]:
            terminal(
                db,
                key,
                "UNCERTAIN",
                "Generation outcome unknown. Automatic retries blocked.",
                elapsed=elapsed(),
            )
        else:
            terminal(
                db,
                key,
                "PRE_DISPATCH",
                "Generation stopped before dispatch. Review configuration.",
                stage="preflight",
                elapsed=elapsed(),
            )
        return None
    with db.transaction():
        admission.feedback(db, model, receipt["status"], clock)
        db.execute(
            """UPDATE model_attempts SET payload=%s,received_at=now(),state='RECEIVED',
            provider_id=%s,elapsed_ms=%s,http_status=%s,receipt=%s,stage='validation'
            WHERE research_key=%s""",
            (
                raw.replace(chr(0), r"\u0000"),
                request_id,
                elapsed(),
                receipt["status"],
                receipt["body"],
                key,
            ),
        )
    return raw


def decide(db, key, run_id, transport, clock, event):
    """Under the research lock, a receipt always takes priority over admission."""
    saved = db.execute(
        "SELECT state,payload FROM model_attempts WHERE research_key=%s", (key,)
    ).fetchone()
    evidence = sources(db, key)
    if saved:
        if saved["state"] in {"RESERVED", "DISPATCHED"}:
            terminal(
                db, key, "UNCERTAIN", "Worker stopped before a receipt was saved. Review manually."
            )
            return
        if saved["state"] != "RECEIVED":
            return
        raw = saved["payload"]
    else:
        # A saved packet may predate the current collector. Never spend an attempt
        # on a partial packet, even when the cooldown has elapsed.
        if issue := packet_issue(evidence):
            status, reason = issue
            db.execute(
                """UPDATE assessments SET status=%s, reason=%s, updated_at=now(),
                   next_retry=CASE WHEN %s THEN %s::timestamptz+interval '10 minutes' END,
                   failures=failures+%s WHERE research_key=%s""",
                (status, reason, status in TRANSIENT, clock.now(), int(status in TRANSIENT), key),
            )
            return
        model = os.environ["GEMINI_MODEL"].strip().removeprefix("models/")
        # Serializing admission through the receipt prevents a herd of half-open probes.
        with lock(db, "provider-gemini-" + model):
            raw = _generate(db, key, run_id, transport, evidence, model, clock, event)
        if raw is None:
            return
    try:
        decision = judge.parse(raw, evidence)
    except judge.InvalidOutput as exc:
        terminal(
            db, key, "INVALID_OUTPUT", "Rejected provider output at " + exc.path, stage="validation"
        )
        return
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
        db.execute(
            "UPDATE model_attempts SET state='VALIDATED',stage='validated' WHERE research_key=%s",
            (key,),
        )
        db.execute(
            "UPDATE runs SET opportunities=opportunities+%s WHERE id=%s", (len(items), run_id)
        )


def recollect(item, clock):
    return (
        item["status"] in TRANSIENT and item["collection"].get("round", 0) < 3 and due(item, clock)
    )


def save_discovery(db, row, key, result, run_id, clock, retry):
    previous = record(db, key)
    round_number = 1 + (previous["collection"].get("round", 0) if previous else 0)
    if previous:
        # Never replace a packet that belongs to any generation reservation.
        if db.execute("SELECT 1 FROM model_attempts WHERE research_key=%s", (key,)).fetchone():
            raise RuntimeError("Reserved evidence is immutable")
        db.execute(
            """INSERT INTO collection_archive(research_key,run_id,prior_status,prior_reason,
                    prior_diagnostics,prior_retry,prior_evidence)
                    SELECT a.research_key,%s,a.status,a.reason,a.collection,a.next_retry,
                        (SELECT jsonb_agg(to_jsonb(e) ORDER BY e.id) FROM evidence e
                         WHERE e.research_key=a.research_key)
                    FROM assessments a WHERE a.research_key=%s""",
            (run_id, key),
        )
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
            next_retry=CASE WHEN %s<3 THEN %s::timestamptz+greatest(
            interval '10 minutes' * %s,%s * interval '1 second') END
            WHERE research_key=%s""",
            (round_number, clock.now(), 2 ** min(retry, 6), result.get("retry_after", 0), key),
        )
    metadata = {field: result.get(field, 0) for field in ("visits", "browser_visits", "searches")}
    metadata["retry_index"] = retry
    metadata["round"] = round_number
    metadata["stage"] = result.get("stage", "collection")
    metadata["failures"] = result.get("failures", [])
    db.execute("UPDATE assessments SET collection=%s WHERE research_key=%s", (Jsonb(metadata), key))
    db.execute(
        """INSERT INTO collection_history(research_key,run_id,status,reason,diagnostics,next_retry)
        SELECT research_key,%s,status,reason,collection,next_retry FROM assessments WHERE research_key=%s""",
        (run_id, key),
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


def valid_packet(rows):
    ids = set()
    for row in rows:
        identifier = row.get("id", "")
        passage = " ".join(row.get("passage", "").split())
        if (
            not re.fullmatch(r"E[0-9]{2,4}", identifier)
            or identifier in ids
            or not passage
            or passage not in " ".join(row.get("page_text", "").split())
            or row.get("method") not in ("http", "playwright")
            or (row["method"] == "playwright" and not (row.get("interaction") or "").strip())
        ):
            return False
        ids.add(identifier)
    return True


def packet_issue(rows):
    if not valid_packet(rows) or not any(e["method"] == "playwright" for e in rows):
        return "COLLECTION_INCOMPLETE", "Missing browser evidence."
    if len({norm(e["passage"]) for e in rows}) < 2:
        return "INSUFFICIENT_EVIDENCE", "Need a second observation."
    return None


def process(db, sheets, row, run_id, discover, transport, clock, event):
    sheet = os.environ["SHEET_ID"]
    fp = fingerprint(row)
    with lock(db, "input-" + fp):
        mapping = db.execute(
            "SELECT * FROM sheet_rows WHERE sheet_id=%s AND uid=%s", (sheet, row.uid)
        ).fetchone()
        cached = db.execute(
            """SELECT a.* FROM assessments a JOIN sheet_rows s USING(research_key)
            WHERE s.fingerprint=%s AND s.sheet_id=%s
            ORDER BY (a.status='COLLECTION_INCOMPLETE'),a.updated_at DESC LIMIT 1""",
            (fp, sheet),
        ).fetchone()
        refresh = not cached or recollect(cached, clock)
        if cached:
            event["retry_index"] = cached["collection"].get("retry_index", 0)
        if refresh:
            retry = cached["failures"] if cached else 0
            event.update(
                collection="recollection" if cached else "fresh",
                retry_index=retry,
                stage="collection",
            )
            stage(db, run_id, "Collecting public evidence")
            try:
                result = discover(row.company, row.website, row.country, retry=retry)
            except Exception:  # noqa: BLE001 - isolate a single untrusted origin
                result = {
                    "domain": "",
                    "status": "COLLECTION_INCOMPLETE",
                    "evidence": [],
                    "failures": ["Collection error"],
                    "reason": "Public sources unavailable. Check the website or try later.",
                }
            if result["status"] == "ELIGIBLE":
                observed = result["evidence"]
                if not result["domain"].strip():
                    result.update(
                        status="NEEDS_IDENTITY", reason="Provide the official company domain."
                    )
                elif issue := packet_issue(observed):
                    result["status"], result["reason"] = issue
            key = (
                digest(RUBRIC, norm(result["domain"]), norm(row.country))
                if result["status"] == "ELIGIBLE" and result["domain"]
                else digest("unresolved", fp)
            )
        else:
            key = cached["research_key"]
        with lock(db, "research-" + key):
            item = record(db, key)
            new = refresh and (not item or recollect(item, clock))
            same = mapping and mapping["fingerprint"] == fp and mapping["research_key"] == key
            wake = item and (
                item["status"] == "EVALUATING"
                or (item["status"] == "DEFERRED" and due(item, clock))
            )
            if (
                not new
                and same
                and not wake
                and (
                    (mapping["state"] == "synced" and mapping["updated_at"] >= item["updated_at"])
                    or not due(mapping, clock)
                )
            ):
                diagnostics.observe(db, event, item)
                diagnostics.skipped(event, item, mapping)
                db.execute("UPDATE runs SET skipped=skipped+1 WHERE id=%s", (run_id,))
                return
            with db.transaction():
                if new:
                    save_discovery(db, row, key, result, run_id, clock, retry)
                if new or not same:
                    map_row(db, sheet, row, fp, key)
            if wake or (new and result["status"] == "ELIGIBLE"):
                decide(db, key, run_id, transport, clock, event)
            item = record(db, key)
            diagnostics.observe(db, event, item)
            stage(db, run_id, "Writing saved results")
            output = cells(item, sources(db, key), os.environ["APP_BASE_URL"])
            try:
                acknowledged = sheets.write(row, output)
            except (SheetError, OSError):
                pending = db.execute(
                    """UPDATE sheet_rows SET state='pending', attempts=attempts+1,
                    next_retry=%s::timestamptz+interval '30 seconds'*power(2,least(attempts,7))
                    WHERE sheet_id=%s AND uid=%s RETURNING next_retry""",
                    (clock.now(), sheet, row.uid),
                ).fetchone()
                event.update(sync="pending", sync_retry=pending["next_retry"])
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

            event["sync"] = "synced" if acknowledged else "stale"


def scan(db, sheets, run_id, discover, transport, clock):
    sheet = os.environ["SHEET_ID"]
    # A second worker cannot publish an older snapshot over a newer one.
    with lock(db, "sheet-" + sheet):
        rows = list(sheets.read())
        uids = {r.uid for r in rows}
        if len(uids) != len(rows) or any(not Sheets._valid_uid(uid) for uid in uids):
            raise SheetError("Incomplete Sheet identities")
        pending = {
            str(r["uid"])
            for r in db.execute(
                """
            SELECT uid FROM sheet_rows JOIN assessments a USING(research_key)
            WHERE sheet_id=%s AND state!='inactive' AND a.status='DEFERRED' AND a.next_retry<=%s""",
                (sheet, clock.now()),
            )
        }
        rows.sort(key=lambda r: r.uid not in pending)
        for row in rows:
            event = diagnostics.start(run_id, row.uid)
            try:
                process(db, sheets, row, run_id, discover, transport, clock, event)
            except Exception:  # noqa: BLE001 - isolate row failures without logging exception data
                db.execute("UPDATE runs SET failed=failed+1 WHERE id=%s", (run_id,))
            finally:
                diagnostics.emit(event)
        mappings = {
            (str(r["uid"]), r["fingerprint"]): r["research_key"]
            for r in db.execute(
                "SELECT uid,fingerprint,research_key FROM sheet_rows WHERE sheet_id=%s", (sheet,)
            )
        }
        keys = [mappings.get((row.uid, fingerprint(row))) for row in rows]
        if not all(keys):
            raise SheetError("Incomplete assessment mapping")
        with db.transaction():
            db.execute(
                """UPDATE sheet_rows SET state='inactive',next_retry=NULL
                WHERE sheet_id=%s AND NOT (uid=ANY(%s::uuid[])) AND state!='inactive'""",
                (sheet, list(uids)),
            )
            db.execute(
                """INSERT INTO sheet_snapshots(sheet_id,keys) VALUES (%s,%s)
            ON CONFLICT(sheet_id) DO UPDATE SET keys=excluded.keys,read_at=now()""",
                (sheet, keys),
            )


def run(sheets, run_id, trigger, *, discover=collect_public, transport=None, clock=admission.Clock):
    with connect() as db:
        db.execute(
            "INSERT INTO runs(id,trigger,revision) VALUES (%s,%s,%s)",
            (run_id, trigger, os.getenv("GITHUB_SHA", "local")),
        )
        error = None
        try:
            scan(db, sheets, run_id, discover, transport, clock)
        except Exception as exc:  # noqa: BLE001 - persist a sanitized scan failure
            error = "Scan interrupted: " + type(exc).__name__
        return db.execute(
            """UPDATE runs SET status=%s,ended_at=now(),stage=CASE WHEN failed>0 AND %s THEN 'Completed with issues' ELSE %s END,error=%s
            WHERE id=%s RETURNING *""",
            ("failed" if error else "complete", not error, error or "Scan complete", error, run_id),
        ).fetchone()


def main():
    validate_worker()
    trigger = os.getenv("GITHUB_EVENT_NAME", "local")
    # A tagged dispatch is never evidence of GitHub's native scheduler firing.
    if trigger == "workflow_dispatch" and os.getenv("SCOUT_DISPATCH_SOURCE") == "cron-job.org":
        trigger = "external_cron"
    stats = run(
        Sheets.from_env(),
        os.getenv("GITHUB_RUN_ID", str(uuid.uuid4())),
        trigger,
    )
    print(json.dumps(stats, default=str))
    if stats["status"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
