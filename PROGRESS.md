# DiffGuard progress

Updated: 2026-12-26

## Status by feature

| # | Feature | Status |
|---|---------|--------|
| 1 | Paste a PR link and get a review | **CLI done** (phase 1); run on a real public PR. Web form comes later |
| 2 | Automatic review on PR open, inline comments | Not started (exact added-line numbers ready from phase 1) |
| 3 | RAG over the repository | Not started |
| 4 | Bug and security checks with severity and fix | Partial: single prompt, validated `Finding` with severity and suggestion |
| 5 | Verification pass to filter false alarms | Not started |
| 6 | Evaluation on real PRs and real bugs | Not started |
| 7 | Web dashboard: history, cost, latency | Not started |
| 8 | Tests, CI, Docker, live deployment | Partial: 45 offline tests; no CI, Docker or deployment |
| 9 | README with diagram, learning guide, interview notes | Partial: README setup, `docs/learn/phase-1.md` |

## Phase 0: project setup (done 2026-12-26)

- `CLAUDE.md` (rules, features), `PROGRESS.md`, git on `main`, `.gitattributes` (LF endings).
- Kept the starter code that was already in the folder.

## Phase 1: CLI review (done 2026-12-26)

Built:
- `.env` loading in `app/config.py` (standard library only; handles UTF-8, UTF-8 with BOM and UTF-16).
- `app/retry.py`: retries 429/5xx/network errors, honours `Retry-After` and GitHub's
  `x-ratelimit-reset`, fails fast with a clear message when the wait is over 60 s.
- Pagination through GitHub's `Link` header; `.py` files GitHub sends no patch for are reported as skipped.
- `split_patch`: large diffs go in pieces of about 12,000 characters, with correct line numbers.
- Tolerant JSON parsing, per-item validation, one repair retry, failed parts reported.
- Safer errors (setting names, never values) and terminal control characters stripped from output.
- Pinned dependencies, `.env.example`, README setup steps.

Verified (real output):
- `python -m pytest -q`: `32 passed`.
- Guide's own test (`docs/learn/phase-1.md`) against this code: `5 passed`.
- Real GitHub, real LLM: `python -m app.cli https://github.com/pallets/click/pull/3941`, giving
  `Reviewed 3 Python file(s), found 0 issue(s).`, exit code 0, 52.1 s.
- Real rate limit: with GitHub's anonymous limit at 0, the CLI printed
  `Error: Rate limit reached; it resets in about 779 seconds`, exit code 1.

Not yet shown on real data:
- A real model reply that contains findings (only covered by fake-LLM tests).
- Splitting of a real diff over 12,000 characters, and a real GitHub "no patch" file.

## Phase 1 fix: LLM timeouts and fallback (2026-12-26)

Root cause of "Could not reach the LLM server" on PR 3929: the provider was overloaded.
Requests hit `httpx.ReadTimeout` after 120 s or got `HTTP 503` ("This model is currently
experiencing high demand"). The connection itself always worked. The old message hid the
`ReadTimeout`.

Built: precise, redacted LLM errors; backoff with jitter; optional `LLM_FALLBACK_MODEL`,
`LLM_TIMEOUT`, `LLM_MAX_ATTEMPTS`.

Verified (real output):
- `python -m pytest -q`: `45 passed`.
- Real run on PR 3929, no fallback configured, after 185.8 s with exit code 1:
  `Error: LLM unavailable. main model: HTTP 503: This model is currently experiencing high
  demand. Spikes in demand are usually temporary. Please try again later., 3 attempt(s).
  Set LLM_FALLBACK_MODEL in .env to try another model`

Not yet verified on real data:
- A successful review of PR 3929 (the provider was still overloaded).
- The fallback model (needs `LLM_FALLBACK_MODEL` in `.env`; only covered by fake-server tests).

## Known gaps / next

- One unavailable file part stops the whole review, losing results from other files.
  Option: record it as failed and continue.
- No progress output during retries: the CLI is silent for minutes when the provider is slow.

- Reviews are slow (about 17 s per file, run one by one). Measure in the dashboard phase;
  consider running files in parallel.
- `.env` parser does not support comments after a value (`KEY=value # note`).
- A PR with more than 3,000 files is cut off by GitHub's API; not handled.
- GitHub's anonymous limit (60/hour) is shared by your network. Add `GITHUB_TOKEN` to `.env`.
