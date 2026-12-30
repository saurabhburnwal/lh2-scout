"""The web role can only select safe results. Worker connections own durable writes."""

import os
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


def connect(*, web=False):
    name = "WEB_DATABASE_URL" if web else "DATABASE_URL"
    return psycopg.connect(
        os.environ[name],
        autocommit=True,
        row_factory=dict_row,
        connect_timeout=10,
        prepare_threshold=None,
    )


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


def migrate():
    with connect() as conn, conn.transaction():
        conn.execute(Path(__file__).with_name("schema.sql").read_text())


def bounded_recovery(db):
    """Detect the installed schema, independently of the runtime role's grants.

    Never interpret a permissions error or a partial upgrade as a legacy database.
    The old writer requires a unique reservation per research key.
    """
    flags = db.execute("""
        SELECT to_regclass('public_attempt_history') IS NOT NULL AS history,
               to_regclass('public_membership') IS NOT NULL AS membership,
               to_regclass('collection_archive') IS NOT NULL AS archive,
               to_regclass('collection_history') IS NOT NULL AS collections,
               to_regclass('provider_health') IS NOT NULL AS provider,
               to_regclass('sheet_snapshots') IS NOT NULL AS snapshots,
               EXISTS (SELECT FROM pg_attribute WHERE attrelid='model_attempts'::regclass
                       AND attname='attempt_no' AND NOT attisdropped) AS slots,
               EXISTS (SELECT FROM pg_attribute WHERE attrelid='runs'::regclass
                       AND attname='validated_assessments' AND NOT attisdropped) AS counters
    """).fetchone()
    if any(flags.values()) and not all(flags.values()):
        raise psycopg.ProgrammingError("Incomplete recovery schema")
    return flags["slots"]


if __name__ == "__main__":
    migrate()
