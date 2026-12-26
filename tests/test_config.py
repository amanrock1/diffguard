import pytest

from app.config import REQUIRED, load_settings

KEYS = (*REQUIRED, "GITHUB_TOKEN")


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


def test_real_environment_wins(tmp_path, clean_env, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("LLM_BASE_URL=u\nLLM_API_KEY=k\nLLM_MODEL=from-file\n", encoding="utf-8")
    monkeypatch.setenv("LLM_MODEL", "from-env")
    assert load_settings(env).llm_model == "from-env"


def test_missing_settings_are_named_but_values_never_shown(tmp_path, clean_env):
    env = tmp_path / ".env"
    env.write_text("LLM_API_KEY=secret-value\n", encoding="utf-8")
    with pytest.raises(RuntimeError) as error:
        load_settings(env)
    assert "LLM_BASE_URL" in str(error.value) and "LLM_MODEL" in str(error.value)
    assert "secret-value" not in str(error.value)
