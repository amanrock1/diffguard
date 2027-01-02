import pytest

from app.config import REQUIRED, load_settings

KEYS = (*REQUIRED, "GITHUB_TOKEN", "LLM_API_KEY_2", "LLM_FALLBACK_MODEL", "LLM_TIMEOUT", "LLM_MAX_ATTEMPTS",
        "LLM_FALLBACK_BASE_URL", "LLM_FALLBACK_API_KEY", "LLM_CONCURRENCY", "LLM_MAX_TOKENS")


@pytest.fixture
def clean_env(monkeypatch):
    """Remove real settings so tests never depend on (or touch) the real .env."""
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)


def test_loads_values_quotes_and_comments(tmp_path, clean_env):
    env = tmp_path / ".env"
    env.write_text(
        "# comment\n\nLLM_BASE_URL=https://llm.test/v1/\nexport LLM_API_KEY='abc=123'\nLLM_MODEL=\"m\"\n",
        encoding="utf-8",
    )
    s = load_settings(env)
    assert (s.llm_base_url, s.llm_api_key, s.llm_model, s.github_token) == ("https://llm.test/v1", "abc=123", "m", "")


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
def test_reads_files_saved_by_powershell(tmp_path, clean_env, encoding):
    env = tmp_path / ".env"
    env.write_text("LLM_BASE_URL=u\nLLM_API_KEY=k\nLLM_MODEL=m\n", encoding=encoding)
    assert load_settings(env).llm_base_url == "u"


def test_stray_spaces_and_newlines_are_removed(tmp_path, clean_env, monkeypatch):
    for key in KEYS[:4]:
        monkeypatch.setenv(key, f" {key.lower()}\n")
    s = load_settings(tmp_path / "missing")
    assert (s.llm_base_url, s.llm_api_key, s.llm_model, s.github_token) == tuple(k.lower() for k in KEYS[:4])


def test_real_environment_wins(tmp_path, clean_env, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("LLM_BASE_URL=u\nLLM_API_KEY=k\nLLM_MODEL=from-file\n", encoding="utf-8")
    monkeypatch.setenv("LLM_MODEL", "from-env")
    assert load_settings(env).llm_model == "from-env"


def test_optional_llm_settings(tmp_path, clean_env):
    env = tmp_path / ".env"
    base = "LLM_BASE_URL=u\nLLM_API_KEY=k\nLLM_MODEL=m\n"
    env.write_text(base, encoding="utf-8")
    s = load_settings(env)
    assert (s.llm_fallback_model, s.llm_timeout, s.llm_max_attempts) == ("", 120.0, 3)


def test_optional_llm_settings_from_file(tmp_path, clean_env):
    env = tmp_path / ".env"
    env.write_text("LLM_BASE_URL=u\nLLM_API_KEY=k\nLLM_MODEL=m\nLLM_FALLBACK_MODEL=b\n"
                   "LLM_TIMEOUT=45.5\nLLM_MAX_ATTEMPTS=5\nLLM_API_KEY_2=k2\n", encoding="utf-8")
    s = load_settings(env)
    assert (s.llm_fallback_model, s.llm_timeout, s.llm_max_attempts) == ("b", 45.5, 5)
    assert s.llm_api_key_2 == "k2"


@pytest.mark.parametrize("line", ["LLM_TIMEOUT=soon", "LLM_MAX_ATTEMPTS=0", "LLM_MAX_ATTEMPTS=2.5"])
def test_bad_numbers_are_named_without_value(tmp_path, clean_env, line):
    env = tmp_path / ".env"
    env.write_text(f"LLM_BASE_URL=u\nLLM_API_KEY=k\nLLM_MODEL=m\n{line}\n", encoding="utf-8")
    key, value = line.split("=")
    with pytest.raises(RuntimeError, match=key) as error:
        load_settings(env)
    assert value not in str(error.value)


def test_missing_settings_are_named_but_values_never_shown(tmp_path, clean_env):
    env = tmp_path / ".env"
    env.write_text("LLM_API_KEY=secret-value\n", encoding="utf-8")
    with pytest.raises(RuntimeError) as error:
        load_settings(env)
    assert "LLM_BASE_URL" in str(error.value) and "LLM_MODEL" in str(error.value)
    assert "secret-value" not in str(error.value)
