import os
from dataclasses import dataclass
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
REQUIRED = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")


@dataclass(frozen=True)
class Settings:
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    github_token: str
    llm_api_key_2: str = ""  # same server and model; used while the first key is rate limited
    llm_fallback_model: str = ""  # used only when the main model is unavailable
    llm_timeout: float = 120.0  # seconds to wait for a reply, per attempt
    llm_max_attempts: int = 3  # per model
    llm_fallback_base_url: str = ""  # empty means the same server as the main model
    llm_fallback_api_key: str = ""
    llm_concurrency: int = 3  # how many diff parts are reviewed at the same time
    llm_max_tokens: int = 4096  # longest reply; stops a model that repeats itself forever


def read_text(path: Path) -> str:
    """Read a text file saved by any common Windows editor or PowerShell."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):  # UTF-16, Windows PowerShell 5.1 default
        return data.decode("utf-16")
    return data.decode("utf-8-sig")  # UTF-8, with or without a byte order mark


def load_env_file(path: Path = ENV_FILE) -> None:
    """Copy KEY=VALUE lines from a .env file into os.environ.

    Variables already set in the real environment win, so a server can override
    the file. Values are never printed.
    """
    if not path.is_file():
        return
    for line in read_text(path).splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def positive_number(key: str, default, kind):
    """Read an optional positive int or float setting. The error never shows the value."""
    raw = os.getenv(key, "").strip()
    if not raw:
        return default
    try:
        value = kind(raw)
    except ValueError:
        value = 0
    if value <= 0:
        raise RuntimeError(f"{key} in .env must be a positive {kind.__name__}")
    return value


def load_settings(env_file: Path = ENV_FILE) -> Settings:
    load_env_file(env_file)
    missing = [key for key in REQUIRED if not os.getenv(key, "").strip()]
    if missing:
        raise RuntimeError(f"Add these to your .env file: {', '.join(missing)}")
    return Settings(
        llm_base_url=os.environ["LLM_BASE_URL"].strip().rstrip("/"),
        llm_api_key=os.environ["LLM_API_KEY"].strip(),
        llm_model=os.environ["LLM_MODEL"].strip(),
        llm_api_key_2=os.getenv("LLM_API_KEY_2", "").strip(),
        github_token=os.getenv("GITHUB_TOKEN", "").strip(),
        llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL", "").strip(),
        llm_timeout=positive_number("LLM_TIMEOUT", 120.0, float),
        llm_max_attempts=positive_number("LLM_MAX_ATTEMPTS", 3, int),
        llm_fallback_base_url=os.getenv("LLM_FALLBACK_BASE_URL", "").strip().rstrip("/"),
        llm_fallback_api_key=os.getenv("LLM_FALLBACK_API_KEY", "").strip(),
        llm_concurrency=positive_number("LLM_CONCURRENCY", 3, int),
        llm_max_tokens=positive_number("LLM_MAX_TOKENS", 4096, int),
    )
