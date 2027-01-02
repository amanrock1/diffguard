import re
import threading
import time
from dataclasses import dataclass, replace
from urllib.parse import urlparse

import httpx

from app.config import Settings
from app.retry import RETRY_STATUSES, RateLimitError, send

COOLDOWN = 300  # seconds to skip the main model after it failed, when a fallback exists


class LLMError(RuntimeError):
    """A mistake retrying cannot fix, such as a wrong key or model name."""


class LLMRequestFailed(LLMError):
    """This one request failed, for example because it was too long. Others may still work."""


class LLMUnavailable(LLMRequestFailed):
    """The model is down, overloaded or too slow: worth trying the fallback model."""


class LLMRateLimited(LLMUnavailable):
    """This key has used up its limit: worth trying the second key."""


@dataclass(frozen=True)
class Endpoint:
    label: str  # shown to the user instead of the model name
    prefix: str  # which .env settings to check: LLM or LLM_FALLBACK
    base_url: str
    api_key: str
    model: str
    key_setting: str  # the .env name of the key, for error messages


@dataclass(frozen=True)
class LLMCall:
    """One answered request. Evaluation and the dashboard add these up."""

    label: str
    seconds: float
    prompt_tokens: int
    completion_tokens: int


def endpoints(settings: Settings) -> list[Endpoint]:
    result = [Endpoint("main model", "LLM", settings.llm_base_url, settings.llm_api_key, settings.llm_model,
                       "LLM_API_KEY")]
    if settings.llm_fallback_model:
        url = settings.llm_fallback_base_url or settings.llm_base_url
        key = settings.llm_fallback_api_key
        if not key and url == settings.llm_base_url:
            key = settings.llm_api_key  # never send the main key to a different server
        result.append(Endpoint("fallback model", "LLM_FALLBACK", url, key, settings.llm_fallback_model,
                               "LLM_FALLBACK_API_KEY"))
    return result


def redact(text: str, settings: Settings) -> str:
    """Remove every .env value, and account ids, from text that may be shown to the user."""
    secrets = [settings.github_token, settings.llm_api_key_2]
    for end in endpoints(settings):
        secrets += [end.api_key, end.base_url, urlparse(end.base_url).hostname, end.model]
    for value in sorted(filter(None, secrets), key=len, reverse=True):
        text = text.replace(value, "<redacted>")
    return re.sub(r"\borg[-_]\w{8,}", "<redacted>", text)  # Groq and OpenAI name the account in rate-limit errors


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
    return " ".join(str(message).split()) if message else ""


class LLM:
    """The only place that talks to a model. Works with any OpenAI-compatible API.

    One object is shared by all review threads. `calls` records what each answer cost.
    """

    def __init__(self, settings: Settings, transport=None, sleep=time.sleep, clock=time.monotonic):
        self.settings = settings
        self.endpoints = endpoints(settings)
        main = self.endpoints[0]
        self.main_keys = [main]  # the first one is in use
        if settings.llm_api_key_2:
            self.main_keys.append(replace(main, api_key=settings.llm_api_key_2, key_setting="LLM_API_KEY_2"))
        self.calls: list[LLMCall] = []
        self.sleep, self.clock = sleep, clock
        self.main_down_until = float("-inf")
        self.lock = threading.Lock()
        self.client = httpx.Client(timeout=httpx.Timeout(settings.llm_timeout, connect=10), transport=transport)

    def ask(self, system: str, user: str, use_fallback: bool = True) -> str:
        """Return the reply text, using the fallback model if the main one is unavailable."""
        main, *fallback = self.endpoints
        if not use_fallback:
            fallback = []
        order = [main, *fallback]
        if fallback and self.clock() < self.main_down_until:
            order = [*fallback, main]  # still last: better a slow model than no review
        failures = []
        for end in order:
            try:
                return self._ask_main(system, user) if end is main else self._ask_one(end, system, user)
            except LLMUnavailable as error:
                failures.append(f"{end.label}: {error}")
                if end is main:
                    self.main_down_until = self.clock() + COOLDOWN
        hint = "" if len(self.endpoints) > 1 else ". Set LLM_FALLBACK_MODEL in .env to try another model"
        raise LLMUnavailable("LLM unavailable. " + "; ".join(failures) + hint)

    def ask_main(self, system: str, user: str) -> str:
        """Main model only. For verification: our attack test showed that a small fallback model
        rejects real bugs (2 of 9 kept, against 9 of 9), and no answer is better than that."""
        return self.ask(system, user, use_fallback=False)

    def _ask_main(self, system: str, user: str) -> str:
        """Ask the main model. When a key reaches its limit, go on with the other one and stay there."""
        for _ in self.main_keys:
            end = self.main_keys[0]
            try:
                return self._ask_one(end, system, user)
            except LLMRateLimited as error:
                limited = error
                with self.lock:
                    if self.main_keys[0] is end:  # else another thread has already switched
                        self.main_keys = [*self.main_keys[1:], end]
        raise limited

    def _ask_one(self, end: Endpoint, system: str, user: str) -> str:
        attempts = self.settings.llm_max_attempts
        started = self.clock()
        try:
            response = send(
                self.client,
                "POST",
                f"{end.base_url}/chat/completions",
                attempts=attempts,
                sleep=self.sleep,
                headers={"Authorization": f"Bearer {end.api_key}"} if end.api_key else {},
                json={
                    "model": end.model,
                    "temperature": 0,
                    "max_tokens": self.settings.llm_max_tokens,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
        except RateLimitError as error:
            raise LLMRateLimited(str(error)) from None
        except httpx.LocalProtocolError:  # its text quotes the bad header, which is the key
            raise LLMError(f"{end.key_setting} in .env contains a character that is not allowed") from None
        except httpx.TransportError as error:
            raise LLMUnavailable(f"{self._network_problem(end, error)}, {attempts} attempt(s)") from None

        if response.status_code >= 400:
            self._raise_for_status(end, response)
        try:
            data = response.json()
            # Some providers leave "content" out when they block or cut off a reply.
            content = data["choices"][0]["message"].get("content")
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise LLMRequestFailed(f"{end.label}: the reply was not in the OpenAI chat format") from None
        call = LLMCall(end.label, self.clock() - started,
                       usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0)
        with self.lock:
            self.calls.append(call)
        return content or ""

    def _network_problem(self, end: Endpoint, error: httpx.TransportError) -> str:
        if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout)):
            what = f"could not connect to the LLM server; check {end.prefix}_BASE_URL in .env"
        elif isinstance(error, httpx.TimeoutException):
            what = ("the LLM server accepted the request but did not answer "
                    f"within {self.settings.llm_timeout:g} s")
        else:
            what = "the connection to the LLM server failed"
        return f"{what} ({redact(f'{type(error).__name__}: {error}', self.settings)})"

    def _raise_for_status(self, end: Endpoint, response: httpx.Response) -> None:
        status = response.status_code
        if status in (401, 403):  # never show the body: it may quote the key
            detail = f"check {end.key_setting} in .env"
        else:
            detail = redact(provider_message(response), self.settings)[:200]  # redact first, then cut
            if status == 404:
                detail = f"{detail} (check {end.prefix}_BASE_URL and {end.prefix}_MODEL in .env)".strip()
        message = f"HTTP {status}" + (f": {detail}" if detail else "")
        if status in RETRY_STATUSES:
            kind = LLMRateLimited if status == 429 else LLMUnavailable
            raise kind(f"{message}, {self.settings.llm_max_attempts} attempt(s)")
        kind = LLMRequestFailed if status in (400, 413, 422) else LLMError
        raise kind(f"LLM request failed. {end.label}: {message}")
