# DiffGuard progress

Updated: 2027-01-02

## Status by phase

| Phase | Contents | Status |
|---|---|---|
| 1 | Review from a PR link (CLI) | Done |
| 2 | Reliable, parallel reviews with a fallback model | Done |
| 3 | Evaluation on real bugs | Done: 53 checked bugs, baseline measured |
| 4 | Security checks, verification pass, prompt injection tests | Built and tested; final scores wait for Groq's limit |
| 5 | RAG, Bug Memory, agent mode | Not started |
| 6 | Web app, history, cost and latency dashboard, usage limits | Not started |
| 7 | GitHub App with inline comments, re-review, per-repo settings | Not started |
| 8 | CI, Docker, live deployment | Not started |
| 9 | README with diagram, interview notes | Started: learning guides and dev diary |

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

## Phase 2: reliable reviews (2027-01-02)

- Parts run in parallel. A failed part is reported and the rest continue.
- The fallback model can use another server. The main key is never sent there.
- Reply length limit, token totals, and exit code 1 when nothing was reviewed.
- Real outage on PR 3929: all 3 parts failed in different ways (HTTP 429, a timeout, HTTP 503).
  Each was reported and the exit code was 1.

- Real fallback on PR 3929 (Gemini unavailable, local model answered), exit code 0:
  `Reviewed 3 of 3 part(s) with added lines, from 7 changed Python file(s). Found 3 issue(s).`
  `3 LLM call(s), 3 by the fallback model, 2108 tokens in, 297 out, 12.0 s`
  The three comments were weak. The fallback works; the review quality is not good yet.

## Phase 3: evaluation on real bugs (2027-01-02)

- 689 fix PRs blamed an earlier number, 84 became candidates, and 53 from 35 projects were
  accepted by both groups of AI labellers (93% agreement, kappa 0.84).
- An independent review of the code found 10 problems. All were fixed and covered by tests.
- `python -m pytest -q`: `115 passed`.

Baseline: the phase 2 reviewer with the local model `qwen2.5-coder:7b`, seeing only the diff.

| | dev (22 bugs) | test (31 bugs) |
|---|---|---|
| Bugs pointed at (within 3 lines) | 8 | 15 |
| ...what random comments would reach | 10.5 | 13.5 |
| Bugs confirmed by the judge | 1 (4.5%) | 1 (3.2%) |
| 95% interval of the confirmed rate | 0.8% to 21.8% | 0.6% to 16.2% |
| Comments per PR | 8.2 | 6.0 |
| Median time per PR | 20.0 s | 10.2 s |

**The baseline is no better than chance.** That is the starting point phases 4 and 5 must beat.
Reading the results by hand, the one "confirmed" test bug (zulip 40203) looks like a mistake by
the judge: the comment warns of an infinite loop, and the real bug was lost table columns.

No score for Gemini yet: 0 of 6 attempted dev PRs finished (HTTP 503, then quota used up, HTTP 429).

## Phase 4: security checks, verification, attack tests (2027-01-02)

- Bandit scan, a second request that checks every finding, small files packed into one request.
- An independent review found 10 problems. All are fixed and covered by tests.
- `LLM_API_KEY_2`: takes over when the first key is rate limited. Checked with both real keys.
- `python -m pytest -q`: `176 passed`.

Dev split, the same 18 of 22 PRs in every row (both Groq keys reached their limit before the last 4):

| | Comments per PR | Pointed at | By luck | Confirmed by the judge |
|---|---|---|---|---|
| Phase 3 baseline (local 7B) | 8.1 | 6 | 8.7 | 1 |
| Local 7B after verification | 1.5 | 0 | 1.4 | 0 |
| Groq `gpt-oss-120b` after verification | 1.3 | 5 | 3.8 | 2 |

Less noise, but too few bugs found to claim that it beats chance (95% interval 3% to 33%).
Attack test: 9 of 9 caught on Groq, 7 of 9 on the local model (run before the import lines were added).

Real run on click PR 3929 while Groq was rate limited, exit code 0. The local model reviewed it and its
comments were marked "(not verified)":
`Reviewed 1 of 1 part(s) with added lines, from 7 changed Python file(s). Found 3 issue(s); 0 more were removed as false alarms.`
`1 LLM call(s), 1 by the fallback model, 2073 tokens in, 304 out, 14.2 s`

To do when the limit resets:
1. `python -m evals.run --split dev --name groq120b-dev --model main` (continues with the last 4 PRs)
2. `python -m evals.injection --model main`
3. `python -m evals.run --split test --name groq120b-test --model main` (the final score)

## Known gaps / next

- The judge is the same small model and can be too generous. Measure it against hand labels.
- Most remaining bugs need code that is not in the diff. That is the job of phase 5.
- A verifier fooled by a false comment can still reject Bandit's warning (seen on the 7B model).
- The labels were checked by AI agents only. The owner should check about ten by hand.
- Bugs fixed by only adding code are not in the evaluation.
- `.env` does not support comments after a value (`KEY=value # note`).
- A PR with more than 3,000 files is cut off by GitHub's API; not handled.
