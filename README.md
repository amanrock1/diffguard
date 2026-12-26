# DiffGuard

AI code review for Python pull requests. Work in progress: see [PROGRESS.md](PROGRESS.md).

## Setup (Windows PowerShell)

    python -m venv .venv
    .\.venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    Copy-Item .env.example .env
    notepad .env          # fill in your LLM settings; .env is git-ignored

## Use

    python -m pytest
    python -m app.cli https://github.com/OWNER/REPO/pull/NUMBER

## Learn

Each phase has a guide in [docs/learn](docs/learn).
