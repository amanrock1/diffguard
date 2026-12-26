import time
from urllib.parse import urlparse

import httpx

from app.config import Settings
from app.retry import RETRY_STATUSES, RateLimitError, send

# Error messages name the setting to check, never its value.
HINTS = {
    401: "check LLM_API_KEY in .env",
    403: "check LLM_API_KEY in .env",
    404: "check LLM_BASE_URL and LLM_MODEL in .env",
}


class LLMError(RuntimeError):
    pass


class LLMUnavailable(LLMError):
    """The model is down, overloaded or too slow: worth trying the fallback model."""


def redact(text: str, settings: Settings) -> str:
    """Remove every .env value from text that may be shown to the user."""
    secrets = [settings.llm_api_key, settings.llm_base_url, urlparse(settings.llm_base_url).hostname,
               settings.llm_model, settings.llm_fallback_model]
    for value in sorted(filter(None, secrets), key=len, reverse=True):
        text = text.replace(value, "<redacted>")
    return text


def provider_message(response: httpx.Response) -> str:
    """The error text from the provider's JSON body, e.g. {"error": {"message": "..."}}."""
    try:
        data = response.json()
    except ValueError:
        return ""
    if isinstance(data, list) and data:  # some providers wrap the error in a list
        data = data[0]
    error = data.get("error", data) if isinstance(data, dict) else None
    message = error.get("message") if isinstance(error, dict) else error
    return " ".join(str(message).split())[:200] if message else ""


def ask_model(client: httpx.Client, settings: Settings, model: str, system: str, user: str, sleep) -> str:
    attempts = settings.llm_max_attempts
    try:
        response = send(
            client,
            "POST",
            f"{settings.llm_base_url}/chat/completions",
            attempts=attempts,
            sleep=sleep,
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            json={
                "model": model,
                "temperature": 0,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
        )
    except RateLimitError as error:
        raise LLMUnavailable(str(error)) from None
    except httpx.TransportError as error:
        if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout)):
            what = "could not connect to the LLM server; check LLM_BASE_URL in .env"
        elif isinstance(error, httpx.TimeoutException):
            what = f"the LLM server accepted the request but did not answer within {settings.llm_timeout:g} s"
        else:
            what = "the connection to the LLM server failed"
        detail = redact(f"{type(error).__name__}: {error}", settings)
        raise LLMUnavailable(f"{what} ({detail}), {attempts} attempt(s)") from None

    status = response.status_code
    if status >= 400:
        if status in HINTS and status != 404:
            detail = HINTS[status]  # auth errors: never echo the body, it may quote the key
        else:
            detail = redact(provider_message(response), settings) or HINTS.get(status, "")
        message = f"HTTP {status}" + (f": {detail}" if detail else "")
        if status in RETRY_STATUSES:
            raise LLMUnavailable(f"{message}, {attempts} attempt(s)")
        raise LLMError(f"LLM request failed with {message}")
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMError("LLM reply was not in the OpenAI chat format") from None
    return content or ""


def chat(settings: Settings, system: str, user: str, transport=None, sleep=time.sleep) -> str:
    """Call any OpenAI-compatible chat endpoint and return the reply text.

    If the main model is unavailable and LLM_FALLBACK_MODEL is set, try that model.
    Configuration errors (bad key, unknown model) are raised at once, never hidden by a fallback.
    """
    models = [("main model", settings.llm_model)]
    if settings.llm_fallback_model:
        models.append(("fallback model", settings.llm_fallback_model))
    timeout = httpx.Timeout(settings.llm_timeout, connect=10)
    failures = []
    with httpx.Client(timeout=timeout, transport=transport) as client:
        for label, model in models:
            try:
                return ask_model(client, settings, model, system, user, sleep)
            except LLMUnavailable as error:
                failures.append(f"{label}: {error}")
    hint = "" if settings.llm_fallback_model else ". Set LLM_FALLBACK_MODEL in .env to try another model"
    raise LLMUnavailable("LLM unavailable. " + "; ".join(failures) + hint)
