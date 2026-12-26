import httpx

from app.config import Settings
from app.retry import send

# Error messages name the setting to check, never its value.
HINTS = {
    401: "check LLM_API_KEY in .env",
    403: "check LLM_API_KEY in .env",
    404: "check LLM_BASE_URL and LLM_MODEL in .env",
}


class LLMError(RuntimeError):
    pass


def chat(settings: Settings, system: str, user: str, transport=None) -> str:
    """Call any OpenAI-compatible chat endpoint and return the reply text."""
    try:
        with httpx.Client(timeout=120, transport=transport) as client:
            response = send(
                client,
                "POST",
                f"{settings.llm_base_url}/chat/completions",
                headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                json={
                    "model": settings.llm_model,
                    "temperature": 0,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
    except httpx.TransportError:
        raise LLMError("Could not reach the LLM server; check LLM_BASE_URL in .env") from None
    if response.status_code >= 400:
        hint = HINTS.get(response.status_code)
        raise LLMError(f"LLM request failed with HTTP {response.status_code}" + (f"; {hint}" if hint else ""))
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMError("LLM reply was not in the OpenAI chat format") from None
    return content or ""
