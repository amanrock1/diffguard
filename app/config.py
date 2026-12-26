import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    github_token: str


def load_settings() -> Settings:
    missing = [k for k in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL") if not os.getenv(k)]
    if missing:
        raise RuntimeError(f"Set these environment variables: {', '.join(missing)}")
    return Settings(
        llm_base_url=os.environ["LLM_BASE_URL"].rstrip("/"),
        llm_api_key=os.environ["LLM_API_KEY"],
        llm_model=os.environ["LLM_MODEL"],
        github_token=os.getenv("GITHUB_TOKEN", ""),
    )
