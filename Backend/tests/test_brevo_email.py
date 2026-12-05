import json
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from app.core.config import get_settings
from app.core.exceptions import EmailDeliveryError
from app.services import email_service


class _Response:
    status = 201

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _set_brevo_env(monkeypatch):
    monkeypatch.setenv("BREVO_API_KEY", "test-api-key")
    monkeypatch.setenv("BREVO_SENDER_EMAIL", "verified@example.invalid")
    monkeypatch.setenv("BREVO_SENDER_NAME", "Dentora")
    get_settings.cache_clear()


def test_brevo_transactional_request_is_mocked(monkeypatch):
    _set_brevo_env(monkeypatch)
    captured = {}

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return _Response()

    monkeypatch.setattr(email_service, "urlopen", fake_urlopen)
    email_service.send_verification_email("patient@example.invalid", "123456")

    request = captured["request"]
    payload = json.loads(request.data)
    assert request.full_url == "https://api.brevo.com/v3/smtp/email"
    assert request.get_header("Api-key") == "test-api-key"
    assert captured["timeout"] == 10
    assert payload["subject"] == "Verify your email address | Dentora"
    assert payload["sender"] == {"name": "Dentora", "email": "verified@example.invalid"}
    assert "123456" in payload["htmlContent"]
    assert "5 minutes" in payload["htmlContent"]
    get_settings.cache_clear()


def test_brevo_provider_error_is_sanitized(monkeypatch):
    _set_brevo_env(monkeypatch)

    def fail_urlopen(*_args, **_kwargs):
        raise HTTPError("https://api.brevo.com", 401, "unauthorized", {}, None)

    monkeypatch.setattr(email_service, "urlopen", fail_urlopen)
    with pytest.raises(EmailDeliveryError) as error:
        email_service.send_verification_email("patient@example.invalid", "654321")
    assert "api key" not in str(error.value).lower()
    assert "654321" not in str(error.value)
    get_settings.cache_clear()


def test_brevo_missing_credentials_fails_without_sending(monkeypatch):
    # Settings loads Backend/.env as well as process env. Supply an isolated
    # empty provider config so a developer's local credentials cannot affect
    # this test.
    monkeypatch.setattr(
        email_service,
        "get_settings",
        lambda: SimpleNamespace(brevo_api_key=None, brevo_sender_email=None),
    )
    with pytest.raises(EmailDeliveryError, match="BREVO_API_KEY"):
        email_service.send_verification_email("patient@example.invalid", "123456")
