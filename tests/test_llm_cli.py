import json
from dataclasses import replace

import httpx
import pytest

from app import cli
from app.cli import clean, main
from app.config import Settings
from app.github import ChangedFile
from app.llm import COOLDOWN, LLM, LLMError, LLMUnavailable

SETTINGS = Settings("https://llm.test/v1", "sk-secret", "main-m", "", llm_max_attempts=2)
WITH_FALLBACK = Settings("https://llm.test/v1", "sk-secret", "main-m", "", llm_fallback_model="backup-m",
                         llm_max_attempts=2)
SECRETS = ("sk-secret", "llm.test", "main-m", "backup-m")
OVERLOADED = [{"error": {"code": 503, "message": "This model is currently experiencing high demand.",
                         "status": "UNAVAILABLE"}}]


def ok(text):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def run(settings, handler):
    """Ask once with a fake server; record which model each request asked for."""
    models = []

    def record(request):
        models.append(json.loads(request.content)["model"])
        return handler(request)

    llm = LLM(settings, transport=httpx.MockTransport(record), sleep=lambda s: None)
    return llm.ask("s", "u"), models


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
        assert json.loads(request.content)["max_tokens"] == SETTINGS.llm_max_tokens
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


def test_invalid_key_characters_are_never_quoted():
    def handler(request):
        raise httpx.LocalProtocolError("Illegal header value b'Bearer sk-secret\\n'")

    assert "LLM_API_KEY" in str(error_of(SETTINGS, handler))


def test_key_is_redacted_before_a_long_message_is_cut():
    body = {"error": {"message": "x" * 190 + " sk-secret"}}
    message = str(error_of(SETTINGS, lambda r: httpx.Response(503, json=body)))
    assert "sk-" not in message and "x" * 190 in message
    body = {"error": {"message": "y" * 5000}}
    assert str(error_of(SETTINGS, lambda r: httpx.Response(503, json=body))).count("y") < 250


def test_reply_without_content_is_empty_text():
    body = {"choices": [{"message": {"role": "assistant"}}]}
    assert run(SETTINGS, lambda r: httpx.Response(200, json=body))[0] == ""


def test_main_model_is_still_tried_last_when_the_fallback_is_dead():
    main_up = [False]

    def handler(request):
        if request.url.host == "localhost":
            raise httpx.ConnectError("refused", request=request)
        return ok("main is back") if main_up[0] else httpx.Response(503)

    llm = LLM(LOCAL, transport=httpx.MockTransport(handler), sleep=lambda s: None)
    with pytest.raises(LLMUnavailable):
        llm.ask("s", "u")
    main_up[0] = True
    assert llm.ask("s", "u") == "main is back"


def test_fallback_failure_does_not_extend_the_main_cooldown():
    asked = []

    def handler(request):
        asked.append(request.url.host)
        if request.url.host == "localhost":
            raise httpx.ConnectError("refused", request=request)
        return ok("main")

    llm = LLM(LOCAL, transport=httpx.MockTransport(handler), sleep=lambda s: None, clock=lambda: 0.0)
    llm.main_down_until = 50.0
    assert llm.ask("s", "u") == "main"
    assert asked == ["localhost", "localhost", "llm.test"] and llm.main_down_until == 50.0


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


LOCAL = replace(SETTINGS, llm_fallback_model="local-m", llm_fallback_base_url="http://localhost:11434/v1")


def test_main_key_is_never_sent_to_a_different_fallback_server():
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers.get("authorization")))
        return httpx.Response(503) if request.url.host == "llm.test" else ok("local")

    assert run(LOCAL, handler)[0] == "local"
    assert seen == [("llm.test", "Bearer sk-secret")] * 2 + [("localhost", None)]


def test_fallback_server_gets_its_own_key():
    def handler(request):
        if request.url.host == "llm.test":
            return httpx.Response(503)
        assert request.headers["authorization"] == "Bearer other-key"
        return ok("yes")

    assert run(replace(LOCAL, llm_fallback_api_key="other-key"), handler)[0] == "yes"


def test_main_model_is_skipped_during_cooldown_then_tried_again():
    now = [0.0]
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(503) if request.url.host == "llm.test" else ok("local")

    llm = LLM(LOCAL, transport=httpx.MockTransport(handler), sleep=lambda s: None, clock=lambda: now[0])
    llm.ask("s", "u")
    hosts.clear()
    llm.ask("s", "u")
    assert hosts == ["localhost"]
    now[0] = COOLDOWN + 1
    hosts.clear()
    llm.ask("s", "u")
    assert hosts == ["llm.test", "llm.test", "localhost"]


def test_records_tokens_of_each_answer():
    body = {"choices": [{"message": {"content": "x"}}], "usage": {"prompt_tokens": 7, "completion_tokens": 2}}
    llm = LLM(SETTINGS, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    llm.ask("s", "u")
    assert [(c.label, c.prompt_tokens, c.completion_tokens) for c in llm.calls] == [("main model", 7, 2)]


def run_cli(monkeypatch, handler):
    """Run the real CLI with a fake GitHub result and a fake LLM server."""
    patch = "@@ -1 +1,2 @@\n x = 1\n+y = 2"
    monkeypatch.setattr(cli, "load_settings", lambda: SETTINGS)
    monkeypatch.setattr(cli, "fetch_python_files", lambda url, token: ([ChangedFile("a.py", patch)], ["big.py"]))
    monkeypatch.setattr(cli, "LLM", lambda settings: LLM(settings, transport=httpx.MockTransport(handler),
                                                         sleep=lambda s: None))
    return main(["https://github.com/o/r/pull/1"])


def test_cli_prints_findings_and_totals(monkeypatch, capsys):
    finding = {"line": 2, "severity": "high", "title": "Bad y", "explanation": "e", "suggestion": "s"}
    assert run_cli(monkeypatch, lambda r: ok(json.dumps([finding]))) == 0
    out, err = capsys.readouterr()
    assert "[HIGH] a.py:2 Bad y" in out and "Skipped big.py" in out and "1 LLM call(s)" in out
    assert "[1/1] a.py" in err


def test_cli_outage_is_not_reported_as_a_clean_pr(monkeypatch, capsys):
    assert run_cli(monkeypatch, lambda r: httpx.Response(503, json=OVERLOADED)) == 1
    out, err = capsys.readouterr()
    assert "Reviewed 0 of 1 part(s)" in out and "Not reviewed: a.py: LLM unavailable" in out
    assert "a.py FAILED" in err


def test_clean_strips_terminal_control_characters():
    assert clean("ok\x1b[2Jline\nnext\ttab\x07") == "ok[2Jline\nnext\ttab"


def test_cli_usage_error(capsys):
    assert main([]) == 2
    assert "Usage" in capsys.readouterr().err
