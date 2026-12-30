import json
import os

import pytest

from scout.config import WEB, WORKER, ConfigurationError, validate_web, validate_worker


@pytest.mark.parametrize("web", [True, False])
def test_separate_config(web, monkeypatch):
    for key in WEB + WORKER:
        monkeypatch.delenv(key, raising=False)
    keys = WEB if web else WORKER
    check = validate_web if web else validate_worker
    values = {
        "DATABASE_URL": "postgresql://worker@localhost/scout_test",
        "WEB_DATABASE_URL": "postgresql://reader@localhost/scout_test",
        "SCOUT_REPOSITORY": "fixture/demo",
        "APP_BASE_URL": "https://scout.example",
        "GOOGLE_SERVICE_ACCOUNT_JSON": json.dumps(
            {
                "type": "service_account",
                "client_email": "fixture@example.org",
                "token_uri": "https://example.org",
                "private_key": "fixture-only",
            }
        ),
    }
    for key in keys:
        monkeypatch.setenv(key, values.get(key, "fixture-only"))
    check()
    for key in keys:
        current = os.environ.pop(key)
        with pytest.raises(ConfigurationError, match=key):
            check()
        monkeypatch.setenv(key, current)
    for key in (
        ["PORT", "WEB_DATABASE_URL", "SCOUT_REPOSITORY"]
        if web
        else ["DATABASE_URL", "GOOGLE_SERVICE_ACCOUNT_JSON", "APP_BASE_URL", "GEMINI_MODEL"]
    ):
        with monkeypatch.context() as m:
            m.setenv(key, "secret/value#")
            with pytest.raises(ConfigurationError, match=key) as caught:
                check()
            assert "secret/value" not in str(caught.value)
