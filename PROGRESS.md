# DiffGuard progress

Updated: 2026-12-26

## Status by feature

| # | Feature | Status |
|---|---------|--------|
| 1 | Paste a PR link and get a review | Starter code exists (CLI); not yet run end to end |
| 2 | Automatic review on PR open, inline comments | Not started (line mapping in `app/diff.py` is groundwork) |
| 3 | RAG over the repository | Not started |
| 4 | Bug and security checks with severity and fix | Partial: prompt and `Finding` model in `app/review.py` |
| 5 | Verification pass to filter false alarms | Not started |
| 6 | Evaluation on real PRs and real bugs | Not started |
| 7 | Web dashboard: history, cost, latency | Not started |
| 8 | Tests, CI, Docker, live deployment | Partial: 3 unit tests in `tests/test_core.py`; no CI, Docker or deployment |
| 9 | README with diagram, learning guide, interview notes | Not started (README is a stub) |

## Phase 0: project setup (done 2026-12-26)

- Added `CLAUDE.md` (rules and feature list), this file, and set up git.
- Already in the folder before this phase:
  - `app/config.py`: reads settings from environment variables
  - `app/llm.py`: one OpenAI-compatible chat client (httpx)
  - `app/github.py`: parses a PR URL, fetches changed `.py` files and their patches
  - `app/diff.py`: numbers patch lines so findings can point at exact new-file lines
  - `app/review.py`: prompt, `Finding` model, drops findings not on added lines
  - `app/cli.py`: `python -m app.cli <PR URL>`
  - `tests/test_core.py`: 3 tests
- Tests: **not run yet**. No virtual environment exists, and `pydantic` is not installed
  in the system Python 3.12.10.

## Known gaps to fix next

- `.env` is never loaded: `app/config.py` reads only real environment variables.
- The README tells you to set `LLM_API_KEY` in the shell, which breaks the "secrets only in
  `.env`" rule. Replace that with a `.env.example` file.
- README title says "pr-reviewer"; the project is DiffGuard.
- `parse_findings` raises an error if the model's JSON is malformed. It should handle this.
- `requirements.txt` has no versions pinned.
