import httpx
import pytest

from app.cli import clean, main
from app.config import Settings
from app.llm import LLMError, chat

SETTINGS = Settings("https://llm.test/v1", "sk-secret", "test-model", "")


def test_chat_sends_openai_request_and_returns_text():
    def handler(request):
        assert str(request.url) == "https://llm.test/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer sk-secret"
        return httpx.Response(200, json={"choices": [{"message": {"content": "[]"}}]})

    assert chat(SETTINGS, "sys", "user", transport=httpx.MockTransport(handler)) == "[]"


def test_chat_retries_rate_limit():
    replies = [httpx.Response(429, headers={"retry-after": "0"}),
               httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})]
    assert chat(SETTINGS, "s", "u", transport=httpx.MockTransport(lambda r: replies.pop(0))) == "ok"


@pytest.mark.parametrize("response", [httpx.Response(401, text="bad key sk-secret"), httpx.Response(200, json={})])
def test_chat_errors_are_clear_and_never_leak_the_key(response):
    with pytest.raises(LLMError) as error:
        chat(SETTINGS, "s", "u", transport=httpx.MockTransport(lambda r: response))
    assert "sk-secret" not in str(error.value)


def test_clean_strips_terminal_control_characters():
    assert clean("ok\x1b[2Jline\nnext\ttab\x07") == "ok[2Jline\nnext\ttab"


def test_cli_usage_error(capsys):
    assert main([]) == 2
    assert "Usage" in capsys.readouterr().err
