"""Validate only the credentials needed by the current process. Errors name keys only."""

import json
import os
import re

from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict

WORKER = (
    "DATABASE_URL",
    "GOOGLE_SERVICE_ACCOUNT_JSON",
    "GEMINI_API_KEY",
    "TAVILY_API_KEY",
    "GEMINI_MODEL",
    "SHEET_ID",
    "APP_BASE_URL",
)
WEB = ("WEB_DATABASE_URL", "DISPATCH_TOKEN", "SCOUT_REPOSITORY", "REVIEWER_CODE", "SHEET_ID")


class ConfigurationError(RuntimeError):
    pass


def _required(keys):
    missing = [name for name in keys if not os.getenv(name, "").strip()]
    if missing:
        raise ConfigurationError("Missing " + ", ".join(missing))
    try:
        db = conninfo_to_dict(os.environ[keys[0]])
    except (ValueError, ProgrammingError):
        raise ConfigurationError("Invalid " + keys[0]) from None
    if not db.get("dbname") or not db.get("host"):
        raise ConfigurationError("Incomplete " + keys[0])
    if not re.fullmatch(r"[A-Za-z0-9_-]+", os.environ["SHEET_ID"]):
        raise ConfigurationError("Invalid SHEET_ID")
    return db


def validate_worker():
    db = _required(WORKER)
    if "-pooler." in db["host"]:
        raise ConfigurationError("DATABASE_URL requires direct session access")
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+/?", os.environ["APP_BASE_URL"]):
        raise ConfigurationError("Invalid APP_BASE_URL")
    if not re.fullmatch(r"(?:models/)?[a-zA-Z0-9.-]+", os.environ["GEMINI_MODEL"]):
        raise ConfigurationError("Invalid GEMINI_MODEL")
    try:
        account = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
        if (
            not isinstance(account, dict)
            or account.get("type") != "service_account"
            or not all(account.get(key) for key in ("client_email", "private_key", "token_uri"))
        ):
            raise ValueError
    except ValueError:
        raise ConfigurationError("Invalid GOOGLE_SERVICE_ACCOUNT_JSON") from None


def validate_web():
    _required(WEB)
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", os.environ["SCOUT_REPOSITORY"]):
        raise ConfigurationError("Invalid SCOUT_REPOSITORY")
    port = os.getenv("PORT", "8000")
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise ConfigurationError("Invalid PORT")
