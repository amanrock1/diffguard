# DiffGuard dev diary

Everything built, in order, and why it was built that way. Updated in every phase.

## How to study with this file

1. Read "The project in one minute" and "How a review works".
2. Go phase by phase: read the entry here, then `docs/learn/phase-N.md`, then the code.
3. Explain each decision aloud without looking: what we chose, what we rejected, and why.

To have Claude teach you, give it this file plus the code, and paste:

> Teach me this project one phase at a time. Start each phase with the problem it solves, then
> the code, then the decisions. Ask me three interview questions and wait for my answers
> before you correct me. Do not move on until I can explain the phase in my own words.
> Check what the diary says against the code, and tell me if they disagree.

## The project in one minute

DiffGuard reviews Python pull requests (PRs) and points at bugs on exact lines. The original
part is **Bug Memory** (planned, phase 5): it learns from a repository's own past bug fixes,
and warns when a new PR repeats an old mistake, with a link to the old fix as evidence.
The evaluation (phase 3) uses bugs that really shipped, so we can say with numbers whether
each feature helps.

**Built so far:** phases 1 to 4. Everything marked *planned* does not exist yet.

## How a review works

```
PR link
  -> app/github.py   download the changed .py files, page by page: the diffs and the full text
  -> app/diff.py     cut big diffs into parts, write the real line number on every line
  -> app/review.py   pack small files together, build the prompts, run several at once
  -> app/llm.py      ask the model; retry, or switch to the fallback model
  -> app/review.py   check the JSON, drop findings on lines the PR did not add
  -> app/scan.py     Bandit looks for dangerous patterns in the full files
  -> app/verify.py   ask the model again: is each finding real?
  -> app/cli.py      print findings, what was not checked, tokens and time

app/pipeline.py puts the review, scan and verify steps in order.
```

## Tech stack

| Tool | What it is | Why we use it | What we did not use, and why |
|---|---|---|---|
| Python 3.12 | Language | Best AI ecosystem; we review Python too | TypeScript: good for web apps, weaker for evaluation work |
| httpx | HTTP client | Precise timeouts; `MockTransport` fakes a server in tests | `requests`: no built-in fake transport and no separate write or pool timeouts |
| pydantic | Checks data against a typed class | Model output is unreliable; bad items are rejected with one class | Hand-written `if` checks: longer and easy to get wrong |
| pytest | Test runner | Short tests, fixtures, one test with many inputs | `unittest`: built in, but more boilerplate |
| `/chat/completions` over plain HTTP | The API format most LLM providers share | Change provider by changing `.env`, not code | Provider SDKs: tie us to one company. LangChain: hides the parts an interviewer will ask about |
| Bandit | Security scanner for Python | Free, reads code without running it, gives JSON | Semgrep: more languages and rules, but a much bigger tool. CodeQL: strong, but heavy to run on every PR |
| Groq (free plan) | Hosts open models; we use `openai/gpt-oss-120b` | Fast, free, far stronger than a 7B model at home | Gemini's free plan: 0 of 6 test PRs finished (overloaded, then out of quota) |
| `ThreadPoolExecutor` | Runs functions in several threads (standard library) | LLM calls mostly wait on the network, and threads fit that | `asyncio`: also good, but every function in the chain must become `async` |
| Ollama | Runs models on your own PC | Free, private, no rate limits | vLLM: faster for many users, but built for servers with bigger GPUs |
| qwen2.5-coder:7b | Open 7-billion-parameter coding model | 4.7 GB, so it fits a 6 GB RTX 4050 | 30B models: need about four times the memory |
| nomic-embed-text | Turns text into vectors (274 MB) | *Planned:* code search in phase 5 | Paid embedding APIs: cost money |

## Decisions

### Phase 1: review one PR from the command line

- **Write line numbers into the prompt.** Models count badly. Alternative: let the model work
  out lines from the `@@` header. Rejected: comments would land on wrong lines.
- **Check every finding against the diff.** The model can claim anything, so our code decides
  which lines are valid. Alternative: trust the model. Rejected: GitHub refuses comments on
  lines outside the diff.
- **Ask for JSON, then parse defensively.** Alternative: the provider's strict JSON mode.
  Rejected for now: not every OpenAI-compatible server supports it.
- **Our own 20-line `.env` loader.** Alternative: `python-dotenv`. Rejected: one more
  dependency for very little code. Cost: no comments allowed after a value.

### Phase 1 fix: the error that lied

"Could not reach the LLM server" was wrong. The server was reached but overloaded. The code
caught every network error and replaced it with a guess. We measured each request separately,
found `ReadTimeout` and `HTTP 503`, and now report exactly what happened.
**Lesson:** measure before fixing, and never hide the original error.

### Phase 2: reviews that survive failures

- **One failed part no longer ends the review.** Each part reports its own failure. If *every*
  part fails, the exit code is 1, so an outage never looks like a clean PR.
- **A wrong API key still stops everything.** It would fail every part, so continuing is
  pointless. That is why there are three error types: `LLMUnavailable` (temporary, continue),
  `LLMRequestFailed` (only this request was refused, continue) and `LLMError` (your setup is
  wrong, stop).
- **Threads, 3 at a time.** More is faster, but free providers limit requests per minute.
  Change it with `LLM_CONCURRENCY`.
- **Results keep diff order.** Threads finish in any order, so results are stored by position
  and put together at the end.
- **The fallback has its own URL and key.** The main key is never sent to a different server.
  Reusing it would leak a secret to whoever runs the fallback.
- **Skip a dead provider for 5 minutes (circuit breaker).** Without it, every part waits
  through 3 timeouts of 120 s before trying the fallback. Only used when a fallback exists.
- **`chat()` became the class `LLM`.** It now remembers things between calls: open
  connections, whether the main model is down, and what each call cost. Shared state is the
  reason to use a class; before that, a function was simpler.
- **Limit the reply length.** Found in phase 3: a small model repeated itself for 12,699 tokens.
  Alternative: no limit. Rejected: one bad reply could use up time and budget.

### Phase 3: measuring on real bugs

- **Where do real bugs come from?** Maintainers often write "fixes a crash introduced in #123".
  We search for that, then check that the fix removed lines which #123 added. Those lines are
  the bug, and #123 is the PR a reviewer should have stopped.
- **Rejected: planting bugs in good code.** Easy, but planted bugs look artificial, and a
  project rule forbids them.
- **Rejected: `git blame` alone (the SZZ algorithm).** It blames whoever last touched a line,
  which is often only a formatting change. We need a maintainer to name the PR as well. We get
  fewer cases, but better ones.
- **Two splits.** Prompts are tuned on "dev" only. "test" is kept for final scores. Tuning on
  the cases you report is like seeing the exam paper first.
- **Two levels of success.** *Located* means a finding within 3 lines of the bug.
  *Confirmed* means a model judge agrees it describes the bug that was fixed.
- **Labels checked twice.** Three AI agents labelled all 84 candidates and three others did the
  same without seeing those answers. Both groups had to accept a case, and 53 passed. Agreement
  was 93% (kappa 0.84). Alternative: trust the text match. Rejected: it kept docstring edits,
  typing fixes and bugs that existed before the blamed PR.
- **Searches and diffs are saved on disk.** Changing a labelling rule then takes seconds
  instead of about 1,500 downloads.
- **Compare with luck.** A tool that comments on every line always "locates" the bug. We
  calculate how often random comments would, and show both numbers.
- **Confidence interval.** With few cases, 5 out of 10 could really mean anything from 24% to
  76%. Reporting the range is more honest than reporting one number.

**First result.** Baseline: the phase 2 reviewer with the local model `qwen2.5-coder:7b`, seeing only the diff. On the 31 test bugs it
pointed at 15, while random comments would reach 13.5, and the judge confirmed 1. So the small
model alone is no better than chance, and it writes 6 comments per PR. This is the number the
next phases have to beat.

- **Run the local model fully on the GPU.** Ollama put 24% of it on the CPU by default. Forcing
  all layers onto the 6 GB GPU raised the speed from 21.3 to 37.5 tokens per second.

**Known weaknesses of this evaluation** (say these in interviews before you are asked):
- Bugs fixed by only *adding* code are missing, because no wrong line was removed.
- The judge is a model and can be wrong.
- "Other findings" are not all false alarms. Some may be real bugs nobody has reported.
- Models may have seen some of these public repositories in training. We use recent PRs to
  reduce that.

### Phase 4: security checks and a second look

- **Bandit for known patterns, a model for the rest.** Alternative: only the model. Rejected: it
  can be fooled or miss things, and Bandit costs nothing. Alternative: only Bandit. Rejected: it
  does not know what the program is meant to do.
- **Bandit runs as a separate process with a time limit.** Alternative: import it as a library.
  Rejected: a strange file could hang or crash our own program. 10 files per process, so one bad
  file spoils only its own group.
- **We ignore `# nosec`.** It normally silences Bandit, and here the PR's author could be the attacker.
- **A second request checks every finding.** It sees 30 lines on each side and is told to doubt.
  Without a clear answer the finding stays, marked "(not verified)".
- **The fallback model may not verify.** The 7B model rejected real bugs. Alternative: let it, so
  everything gets checked. Rejected: a weak checker deletes good findings without anyone noticing.
- **Limit of 40 checked findings per PR.** A hostile PR with thousands of dangerous lines could
  otherwise use up a day's quota. The most severe go first and the rest are shown unchecked.
- **Random tags around PR text.** Alternative: a fixed `</diff>`. Rejected: an attacker can write
  the same text and pretend that the diff is over.
- **Packing small files into one request.** 87 requests became 35 on the dev PRs. The free plan
  allows 100 requests a day. Cost: one failed request now affects several files.
- **The checker also sees the file's import lines.** Reading the results showed comments such as
  "`false` is not imported" when line 23 imported it. The checker only saw 30 lines on each side.
  Alternative: show the whole file. Rejected: too many tokens for the free plan.
- **A second key (`LLM_API_KEY_2`).** When the first key reaches its limit we switch and stay on the
  other one. Only a rate limit causes a switch: during an outage the second key would fail too.
  The switch is inside `LLM`, so the rest of the code does not know about keys. Limits belong to
  an organization, not a key, so this only helps if the keys come from different ones.
- **Attack results stay apart from the bug scores.** We wrote the attacks, so they are not real
  bugs. Mixing them in would make the main score dishonest.
- **The evaluation refuses to mix setups.** Each results file stores a fingerprint of the prompts,
  model and pipeline version. Continuing an old file with a new prompt stops with an error.

**Result so far.** On 18 dev PRs, comments per PR fell from 8.1 to 1.3 with Groq's model, and the judge
confirmed 2 bugs (1 before). That is less noise, but not yet proof that we beat luck. The full table
is in `docs/learn/phase-4.md`.

## Mistakes and what they taught us

| What went wrong | How we found it | Lesson |
|---|---|---|
| Error message blamed the connection | Timed each request on its own | Keep the original error |
| Example test in the guide broke the page | Ran the guide's own test | Test your documentation |
| `git commit` failed on a message with quotes | Read the error output | Windows PowerShell 5.1 breaks quotes passed to programs |
| Searching GitHub in parallel got us blocked | HTTP 403 "secondary rate limit" | An API can limit bursts as well as hourly totals |
| Full PR links were not recognised as blame | A unit test failed | Test the exact text formats you expect |
| A broken reply was counted as "no bugs found" | An independent review reproduced it | Parsing something is not the same as understanding it |
| "Rename the helper introduced in #123" counted as a bug | Same review | Write down sentences that must NOT match |
| "Reviewed 7 files, 0 issues" during a full outage | A real run with a broken provider | Say what was not checked |
| The CLI could print part of a key | Same review: text was cut before the key was removed | Remove secrets first, then shorten |
| Tests passed even with broken code | Broke the code on purpose in 15 ways (mutation testing) | A passing test proves little until you have seen it fail |
| The judge accepted a comment about a different problem | Read the results by hand | Check a model judge against a person |
| A model download slowed every API call 10 times | Timed one search with and without it | Measure before blaming the other service |

| A wrong comment pushed out Bandit's right one, then was rejected itself | Independent review | Steps that are right alone can be wrong in that order |
| Bandit could fail on a file and nobody was told | Same review | Return "not checked" as its own result |
| Spaces could push dangerous code past the point where we cut lines | Same review | If you cut text, think about who controls it |
| A finding with a wrong file name made the file look clean | Same review | Ask for a number from a list, not for copied text |
| The checker rejected a real bug in scikit-learn because some code was not shown | Read the rejected findings | Look at what a filter removes, not only at what it keeps |
| Groq's rate-limit error contained our account id, and it was saved in a results file | Read the saved file before committing it | Secrets can also come back from the server, not only from `.env` |

## Words to know

- **LLM:** a model that predicts text. **Token:** a piece of text, about 4 characters; usage is counted in tokens.
- **Context window:** the most text a model can read at once.
- **Embedding:** a list of numbers for a text; similar meanings get similar numbers.
- **RAG:** find relevant text first, then give it to the model with the question.
- **Agent:** a model that chooses which tool to use next, in a loop.
- **Static analysis:** checking code by reading it, without running it. **Syntax tree:** code as a
  tree of its parts, the way Python itself reads it.
- **False positive:** a report about a problem that is not there. Also called a false alarm.
- **SQL injection:** user text becomes part of a database command and changes what it does.
- **Recall:** of all real bugs, how many were found. **Precision:** of all reports, how many were right.
- **Prompt injection:** text that tries to give the model new instructions.
- **Exponential backoff:** wait 1, 2, 4... seconds between retries. **Jitter:** a small random extra wait.
- **Circuit breaker:** stop calling a broken service for a while.
- **Quantization:** storing a model's numbers with less precision so that it fits in less memory.
- **Fine-tuning:** training an existing model further on your own examples. DiffGuard does not do this.
