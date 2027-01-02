# Phase 2: reviews that survive failures

## What we built

- Several parts of a PR are reviewed at the same time, with progress shown.
- If the model is unavailable for one part, the other parts still get reviewed.
- The fallback model can run on another server, such as Ollama on your own PC.
- A provider that just failed is skipped for 5 minutes when a fallback exists.
- Every answered call records its tokens and time.

| File | What changed |
|---|---|
| `app/llm.py` | `chat()` became the class `LLM`: one shared connection pool, fallback server, cooldown, call log |
| `app/review.py` | `make_parts`, `review_part`, and a parallel `review_files` |
| `app/retry.py` | Also retries GitHub's burst limit (403 with `Retry-After`) |
| `app/cli.py` | Progress, "reviewed X of Y", token totals, exit code 1 when nothing was reviewed |

## Why

On a real PR the provider failed in three different ways in one run: quota used up (429), no
answer (timeout) and overload (503). Before this phase, the first failure threw away the review.

**Temporary or permanent?** This is the main idea. There are three error types:

- `LLMUnavailable`: no answer. Try again, try another model, or skip this part.
- `LLMRequestFailed`: this one request was refused, for example because it was too long. Only
  that part fails.
- `LLMError`: your settings are wrong. The whole review stops at once.

Each is a subclass of the next, so one `except LLMError` can catch them all.

**No answer, or a useless answer?** `Review` keeps `unavailable` and `unreadable` parts apart.
The evaluation in phase 3 needs this: an outage is not the model's fault, but garbage is.

**Why threads work here.** Python's GIL lets only one thread run Python code at a time, but a
thread waiting for the network releases it. Our threads spend nearly all their time waiting.

**Why a lock.** `self.calls` is shared by all threads. `list.append` happens to be safe in
CPython, but the lock makes the intent clear and stays correct if we later do more than append.

**Why the main key stays home.** If the fallback has a different URL and no key of its own, we
send no key. Sending the main key would hand your secret to another company.

## Rebuild it yourself

1. Split `review_files` into `make_parts` (pure: files in, prompts out) and `review_part` (asks the model).
2. Submit every part to a `ThreadPoolExecutor`. Keep a dictionary from future to position.
3. Loop over `as_completed`. Store each result by position. Catch only `LLMRequestFailed`.
4. On any other error, cancel the waiting parts and raise it again.
5. Build the final list in position order.
6. Turn `chat` into a class. Move the HTTP client, the call log and `main_down_until` into it.

## A test that checks your version

Save as `tests/test_my_phase2.py` and run `.\.venv\Scripts\python.exe -m pytest tests/test_my_phase2.py -q`.

```python
import threading

import pytest

from app.github import ChangedFile
from app.llm import LLMError, LLMUnavailable
from app.review import review_files

PATCH = "@@ -1 +1,2 @@\n x = 1\n+y = 1 / 0"
GOOD = '[{"line": 2, "severity": "high", "title": "t", "explanation": "e", "suggestion": "s"}]'
FILES = [ChangedFile(name, PATCH) for name in ("a.py", "b.py", "c.py")]


# max_chars=60 is so small that every file gets its own request (phase 4 packs small files together)
def test_runs_in_parallel_and_keeps_order():
    gate = threading.Barrier(3, timeout=5)

    def ask(system, user):
        gate.wait()  # only opens when 3 requests are waiting at the same time
        return GOOD

    assert [f.path for f in review_files(FILES, ask, workers=3, max_chars=60).findings] == ["a.py", "b.py", "c.py"]


def test_outage_fails_one_part_only():
    def ask(system, user):
        if "b.py" in user:
            raise LLMUnavailable("down")
        return GOOD

    review = review_files(FILES, ask, workers=2, max_chars=60)
    assert len(review.findings) == 2 and len(review.failed) == 1


def test_wrong_key_stops_everything():
    def ask(system, user):
        raise LLMError("HTTP 401")

    with pytest.raises(LLMError):
        review_files(FILES, ask, workers=2)
```

## Interview questions

**Q: Why threads and not asyncio or multiprocessing?**
A: The work is waiting for a few slow HTTP calls, which threads handle well, and the rest of the
code stays ordinary functions. asyncio suits thousands of connections. Multiprocessing helps
when the CPU is the limit, and here it is not.

**Q: How did you test that it is really parallel?**
A: With a `threading.Barrier(3)`. Each fake call waits until three calls have arrived. If the code
ran them one by one, the barrier would time out and the test would fail. No timing guesses.

**Q: What is a circuit breaker, and where do you use one?**
A: It stops calling a service that just failed. After the main model fails, calls go straight to
the fallback for 5 minutes. Otherwise every part would wait through several timeouts first.

**Q: The LLM is down. Why not just report zero findings?**
A: "No bugs found" and "not reviewed" mean opposite things to the reader. We list each part that
was not reviewed, and exit with code 1 if nothing was.

**Q: What breaks if you raise concurrency to 50?**
A: Free providers limit requests per minute, so most calls would get HTTP 429 and wait. The right
number depends on the provider, which is why it is a setting.
