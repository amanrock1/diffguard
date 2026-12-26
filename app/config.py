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


def load_settings(env_file: Path = ENV_FILE) -> Settings:
    load_env_file(env_file)
    missing = [key for key in REQUIRED if not os.getenv(key)]
    if missing:
        raise RuntimeError(f"Add these to your .env file: {', '.join(missing)}")
    return Settings(
        llm_base_url=os.environ["LLM_BASE_URL"].rstrip("/"),
        llm_api_key=os.environ["LLM_API_KEY"],
        llm_model=os.environ["LLM_MODEL"],
        github_token=os.getenv("GITHUB_TOKEN", ""),
    )
