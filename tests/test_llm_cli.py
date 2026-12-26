import json

import httpx
import pytest

from app.cli import clean, main
from app.config import Settings
from app.llm import LLMError, LLMUnavailable, chat

SETTINGS = Settings("https://llm.test/v1", "sk-secret", "main-m", "", llm_max_attempts=2)
WITH_FALLBACK = Settings("https://llm.test/v1", "sk-secret", "main-m", "", llm_fallback_model="backup-m",
                         llm_max_attempts=2)
SECRETS = ("sk-secret", "llm.test", "main-m", "backup-m")
OVERLOADED = [{"error": {"code": 503, "message": "This model is currently experiencing high demand.",
                         "status": "UNAVAILABLE"}}]


def ok(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def run(settings, handler):
    """Call chat with a fake server; record which model each request asked for."""
    models = []

    def record(request):
        models.append(json.loads(request.content)["model"])
        return handler(request)

    return chat(settings, "s", "u", transport=httpx.MockTransport(record), sleep=lambda s: None), models


def error_of(settings, handler):
    with pytest.raises(LLMError) as error:
        run(settings, handler)
    message = str(error.value)
    assert not any(secret in message for secret in SECRETS), message
    return error.value


def test_chat_sends_openai_request_and_returns_text():
    def handler(request):
        assert str(request.url) == "https://llm.test/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer sk-secret"
        return ok("[]")

    assert run(SETTINGS, handler) == ("[]", ["main-m"])


def test_chat_retries_rate_limit():
    replies = [httpx.Response(429, headers={"retry-after": "0"}), ok("fine")]
    assert run(SETTINGS, lambda r: replies.pop(0)) == ("fine", ["main-m", "main-m"])


def test_read_timeout_is_reported_as_timeout_not_as_unreachable():
    def handler(request):
        raise httpx.ReadTimeout("The read operation timed out", request=request)

    error = error_of(SETTINGS, handler)
    assert isinstance(error, LLMUnavailable)
    assert "did not answer within 120 s" in str(error)
    assert "ReadTimeout: The read operation timed out" in str(error)
    assert "2 attempt(s)" in str(error) and "LLM_FALLBACK_MODEL" in str(error)


def test_connect_error_names_the_setting_to_check():
    def handler(request):
        raise httpx.ConnectError("[Errno 11001] getaddrinfo failed for llm.test", request=request)

    error = error_of(SETTINGS, handler)
    assert "could not connect" in str(error) and "LLM_BASE_URL" in str(error)


def test_503_shows_provider_message():
    error = error_of(SETTINGS, lambda r: httpx.Response(503, json=OVERLOADED))
    assert "HTTP 503: This model is currently experiencing high demand." in str(error)


def test_falls_back_when_main_model_is_unavailable():
    def handler(request):
        if json.loads(request.content)["model"] == "main-m":
            return httpx.Response(503, json=OVERLOADED)
        return ok("from backup")

    assert run(WITH_FALLBACK, handler) == ("from backup", ["main-m", "main-m", "backup-m"])


def test_reports_both_models_when_both_fail():
    error = error_of(WITH_FALLBACK, lambda r: httpx.Response(503, json=OVERLOADED))
    assert "main model: HTTP 503" in str(error) and "fallback model: HTTP 503" in str(error)


@pytest.mark.parametrize("status", [401, 400])
def test_config_errors_do_not_fall_back(status):
    models = []

    def handler(request):
        models.append(json.loads(request.content)["model"])
        return httpx.Response(status, json={"error": {"message": "bad key sk-secret for model main-m"}})

    error = error_of(WITH_FALLBACK, handler)
    assert not isinstance(error, LLMUnavailable)
    assert models == ["main-m"]


def test_bad_reply_shape_is_clear():
    error = error_of(SETTINGS, lambda r: httpx.Response(200, json={}))
    assert "OpenAI chat format" in str(error)


def test_clean_strips_terminal_control_characters():
    assert clean("ok\x1b[2Jline\nnext\ttab\x07") == "ok[2Jline\nnext\ttab"


def test_cli_usage_error(capsys):
    assert main([]) == 2
    assert "Usage" in capsys.readouterr().err
