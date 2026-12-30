"""One scheduled or manual Sheet scan. Resume only due, verified work."""

import hashlib
import json
import os
import uuid

from psycopg.types.json import Jsonb

from . import diagnostics, legacy
from .admission import due
from .config import validate_worker
from .db import bounded_recovery, connect, lock, record, sources, stage
from .discovery import canonical_domain
from .discovery import discover as collect_public
from .generation import decide, valid_packet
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


def recollect(item):
    return (
        item["status"] in TRANSIENT and item.get("collection", {}).get("round", 0) < 3 and due(item)
    )


def save_discovery(db, row, key, result, run_id, upgraded, retry_index):
    previous = record(db, key)
    round_number = 1 + (previous.get("collection", {}).get("round", 0) if previous else 0)
    # Never replace a packet that belongs to any generation reservation.
    if (
        previous
        and db.execute("SELECT 1 FROM model_attempts WHERE research_key=%s", (key,)).fetchone()
    ):
        raise RuntimeError("Reserved evidence is immutable")
    if previous and upgraded:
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
            next_retry=CASE WHEN %s<3 THEN now()+greatest(
            interval '10 minutes' * %s,%s * interval '1 second') END
            WHERE research_key=%s""",
            (round_number, 2 ** min(6, retry_index), result.get("retry_after", 0), key),
        )
    if upgraded:
        details = {
            field: result.get(field, 0) for field in ("visits", "browser_visits", "searches")
        }
        details["round"] = round_number
        details["retry_index"] = retry_index
        details["stage"] = result.get("stage", "collection")
        details["failures"] = result.get("failures", [])
        db.execute(
            "UPDATE assessments SET collection=%s WHERE research_key=%s", (Jsonb(details), key)
        )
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


def process(db, sheets, row, run_id, discover, transport, upgraded, event):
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
        refresh = not cached or recollect(cached)
        if cached:
            event["retry_index"] = cached.get("collection", {}).get("retry_index", 0)
        if refresh:
            stage(db, run_id, "Collecting public evidence")
            retry_index = cached["failures"] if cached else 0
            event.update(collection="recollection" if cached else "fresh", retry_index=retry_index)
            try:
                result = discover(row.company, row.website, row.country, retry=retry_index)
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
                elif not valid_packet(observed) or not any(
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
            new = refresh and (not item or recollect(item))
            same = mapping and mapping["fingerprint"] == fp and mapping["research_key"] == key
            wake = item and (
                item["status"] == "EVALUATING"
                or (
                    upgraded
                    and item["status"] in {"DEFERRED", "PROVIDER_ERROR"}
                    and item["next_retry"] is not None
                    and due(item)
                )
            )
            if (
                not new
                and same
                and not wake
                and (
                    (mapping["state"] == "synced" and mapping["updated_at"] >= item["updated_at"])
                    or not due(mapping)
                )
            ):
                diagnostics.observe(db, event, item)
                diagnostics.skipped(event, item, mapping)
                db.execute("UPDATE runs SET skipped=skipped+1 WHERE id=%s", (run_id,))
                return
            with db.transaction():
                if new:
                    save_discovery(db, row, key, result, run_id, upgraded, retry_index)
                if new or not same:
                    map_row(db, sheet, row, fp, key)
            evidence = sources(db, key)
            if wake or (new and result["status"] == "ELIGIBLE"):
                evaluate = decide if upgraded else legacy.decide
                evaluate(db, key, run_id, transport, evidence, event)
            item = record(db, key)
            diagnostics.observe(db, event, item)
            if upgraded and item["status"] == "DEFERRED":
                db.execute("UPDATE runs SET deferred=deferred+1 WHERE id=%s", (run_id,))
            if (
                wake
                and same
                and mapping["updated_at"] >= item["updated_at"]
                and (mapping["state"] == "synced" or not due(mapping))
            ):
                diagnostics.skipped(event, item, mapping)
                # The scan encountered a longer cooldown or a different model.
                db.execute(
                    "UPDATE runs SET skipped=skipped+1 WHERE id=%s",
                    (run_id,),
                )
                return
            stage(db, run_id, "Writing saved results")
            output = cells(item, evidence, os.environ["APP_BASE_URL"])
            try:
                acknowledged = sheets.write(row, output)
            except (SheetError, OSError):
                pending = db.execute(
                    """UPDATE sheet_rows SET state='pending', attempts=attempts+1,
                    next_retry=now()+interval '30 seconds'*power(2,least(attempts,7))
                    WHERE sheet_id=%s AND uid=%s RETURNING next_retry""",
                    (sheet, row.uid),
                ).fetchone()
                event.update(sync="pending", sync_retry=pending["next_retry"])
                raise
            event["sync"] = "synced" if acknowledged else "stale"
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


def scan(db, sheets, run_id, discover, transport):
    sheet = os.environ["SHEET_ID"]
    # A second worker cannot publish an older snapshot over a newer one.
    with lock(db, "sheet-" + sheet):
        upgraded = bounded_recovery(db)
        rows = list(sheets.read())
        uids = {r.uid for r in rows}
        if len(uids) != len(rows) or any(not Sheets._valid_uid(uid) for uid in uids):
            raise SheetError("Incomplete Sheet identities")
        pending = {
            str(r["uid"])
            for r in db.execute(
                """
            SELECT uid FROM sheet_rows JOIN assessments a USING(research_key)
            WHERE sheet_id=%s AND state!='inactive' AND a.status IN ('DEFERRED','PROVIDER_ERROR')
            AND a.next_retry<=now()""",
                (sheet,),
            )
        }
        rows.sort(key=lambda r: r.uid not in pending)
        for row in rows:
            event = diagnostics.start(run_id, row.uid)
            try:
                process(db, sheets, row, run_id, discover, transport, upgraded, event)
            except Exception as exc:  # noqa: BLE001 - continue independent rows
                event["error_type"] = type(exc).__name__
                db.execute("UPDATE runs SET failed=failed+1 WHERE id=%s", (run_id,))
            finally:
                diagnostics.emit(event)
        if not upgraded:
            return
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


def run(sheets, run_id, trigger, *, discover=collect_public, transport=None):
    with connect() as db:
        # Match the migration lock through the lifetime of this direct connection.
        # Concurrent workers share it, but the schema cannot change under a scan.
        db.execute("SELECT pg_advisory_lock_shared(27392654)")
        db.execute(
            "INSERT INTO runs(id,trigger,revision) VALUES (%s,%s,%s)",
            (run_id, trigger, os.getenv("GITHUB_SHA", "local")),
        )
        error = None
        try:
            scan(db, sheets, run_id, discover, transport)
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
