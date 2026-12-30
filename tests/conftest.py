"""Isolate every database case, including subprocesses, from real service credentials."""

import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from scout.db import connect, migrate


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for key in (
        "GOOGLE_SERVICE_ACCOUNT_JSON",
        "DISPATCH_TOKEN",
        "TAVILY_API_KEY",
        "SCOUT_COOLDOWN_SECONDS",
        "DATABASE_URL",
        "WEB_DATABASE_URL",
        "REVIEWER_CODE",
        "SCOUT_REPOSITORY",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in {
        "GEMINI_API_KEY": "fixture-only",
        "GEMINI_MODEL": "fixture",
        "APP_BASE_URL": "https://scout.example",
        "SHEET_ID": "fixture-sheet",
        "DISPATCH_TOKEN": "fixture-only-dispatch",
        "SCOUT_REPOSITORY": "fixture/scout",
        "REVIEWER_CODE": "review-fixture-only",
    }.items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def empty_database(monkeypatch):
    url = os.getenv(
        "TEST_DATABASE_URL", "postgresql://postgres:scout-test@localhost:54391/scout_test"
    )
    assert conninfo_to_dict(url)["dbname"].endswith("_test")
    schema = "test_" + uuid4().hex
    dsn = make_conninfo(url, options="-c search_path=" + schema)
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            monkeypatch.setenv("DATABASE_URL", dsn)
            monkeypatch.setenv("WEB_DATABASE_URL", dsn)
            with connect() as conn:
                yield conn
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture
def database(empty_database):
    migrate()
    migrate()
    return empty_database
