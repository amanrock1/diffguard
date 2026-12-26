# pr-reviewer

AI code review for Python pull requests.

## Run (PowerShell)

    python -m venv .venv
    .\.venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    python -m pytest
    $env:LLM_BASE_URL = "<OpenAI-compatible base URL>"
    $env:LLM_MODEL = "<model name>"
    $env:LLM_API_KEY = "<your key>"
    python -m app.cli https://github.com/OWNER/REPO/pull/NUMBER
