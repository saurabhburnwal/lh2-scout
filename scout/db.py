"""The web role can only select safe results. Worker connections own durable writes."""

import os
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


def migrate():
    with connect() as conn, conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(27392654)")
        conn.execute(Path(__file__).with_name("schema.sql").read_text())


if __name__ == "__main__":
    migrate()
