# Phase 3: measuring DiffGuard on real bugs

## What we built

A test set of 53 real bugs from 35 public Python projects, and a runner that checks how many
of them DiffGuard would have caught before they were merged.

| File | Job |
|---|---|
| `evals/mine.py` | Finds fix PRs that blame an earlier PR, and works out which lines were the bug |
| `evals/cases.json` | 84 candidate cases: links and line numbers only, no copied code |
| `evals/verdicts.json` | Which cases are genuine, and why the others were rejected |
| `evals/run.py` | Reviews the PRs that introduced the bugs, judges the findings, saves after every PR |
| `evals/score.py` | Turns saved results into numbers; no network, so it is easy to test |
| `evals/Modelfile` | Settings of the local model |

## How a real bug becomes a test case

```
fix PR says "crash introduced in #123"            689 found
  -> #123 is a PR, merged before the fix
  -> the fix removes lines that #123 added        201 left
  -> at most 3 per project, newest first           84 left
  -> two separate groups of AI agents read every case
     and both must accept it                       53 left   (22 dev, 31 test)
```

The two groups gave the same answer for 93% of cases. Cohen's kappa was 0.84. Kappa corrects
for agreement by chance, and above 0.8 is usually called strong.

**Be honest about this in interviews:** the labellers were AI agents, not people. Check at
least ten cases yourself (read the two PRs, then the reason in `verdicts.json`), and say so.

## Results

Baseline: the phase 2 reviewer with the local model `qwen2.5-coder:7b`, seeing only the diff.

| | dev (22 bugs) | test (31 bugs) |
|---|---|---|
| Bugs pointed at (within 3 lines) | 8 | 15 |
| ...what random comments would reach | 10.5 | 13.5 |
| Bugs confirmed by the judge | 1 (4.5%) | 1 (3.2%) |
| 95% interval of the confirmed rate | 0.8% to 21.8% | 0.6% to 16.2% |
| Comments per PR | 8.2 | 6.0 |
| Median time per PR | 20.0 s | 10.2 s |

**What this says.** The small model alone is no better than random comments, and it is noisy. A
weak baseline is not a failure: it is the number that verification, RAG and Bug Memory have to
beat, and without it we could not show that they help.

Without the luck row, "15 of 31 bugs located" would sound good and would be misleading.

**A judge mistake.** The one confirmed test bug (zulip 40203) is probably wrong. The comment warned
of an infinite loop; the real bug was that data tables lost their columns. Both mention a table
inside a table, and that was enough to fool the judge. Always read a sample of your results.

## Why it is built this way

- **dev and test.** Change prompts while looking at dev. Run test only for final numbers.
- **Outage is not a miss.** If the provider was down, the case is left out and retried. But if
  the model answered with garbage, that is the model's own fault and counts as a miss.
- **Luck.** `located_by_luck` is how many bugs the same number of random comments would land
  near. If `bugs_located` is not clearly higher, the tool is guessing.
- **One judge for all.** If each model judged itself, a generous judge would look like a good
  reviewer.
- **The judge sees only the part of the fix that removed the bug lines.** Less to read means
  fewer mistakes.
- **Output limit.** A tiny model once repeated itself for 12,699 tokens on one small PR.
  `LLM_MAX_TOKENS` stops that.

## Rebuild it yourself

1. Write `changed_lines(patch, sign)`: walk the patch and keep two counters, old and new.
2. Write `bug_lines(culprit, fix)`: text removed by the fix that the culprit added. Drop any
   text that appears twice, because you cannot tell which one was fixed.
3. Write `blamed_number(title, body, repo)` and list tricky sentences as tests first: "fixed by
   #123", "not caused by #123", "numpy/numpy#123", "rename the helper introduced in #123".
4. Write `summarise` with made-up results before you ever call a model.
5. Write the runner last. Save after every case and make it resume.

## A test that checks your version

Save as `tests/test_my_phase3.py` and run `.\.venv\Scripts\python.exe -m pytest tests/test_my_phase3.py -q`.

```python
from app.github import ChangedFile
from evals.mine import blamed_number, bug_lines
from evals.score import interval, luck, summarise


def test_only_real_blame_counts():
    assert blamed_number("Fix crash", "Introduced in #12", "o/r") == 12
    assert blamed_number("Fix crash", "Caused by other/repo#12", "o/r") is None
    assert blamed_number("Rename", "Rename the helper introduced in #12", "o/r") is None


def test_bug_line_was_added_then_removed():
    culprit = [ChangedFile("a.py", "@@ -1,1 +1,2 @@\n x = 1\n+result = x / count")]
    fix = [ChangedFile("a.py", "@@ -2 +2 @@\n-result = x / count\n+result = x / max(count, 1)")]
    assert bug_lines(culprit, fix) == {"a.py": [2]}


def test_few_cases_mean_a_wide_interval():
    low, high = interval(5, 10)
    assert low < 0.25 and high > 0.75


def test_outage_is_left_out_but_garbage_is_a_miss():
    cases = [{"id": i, "bug_lines": {"a.py": [5]}} for i in ("good", "garbage", "outage")]
    base = {"failed": [], "unreadable": 0, "added": {"a.py": list(range(1, 50))}, "seconds": 1,
            "tokens_in": 1, "tokens_out": 1, "findings": []}
    hit = {"path": "a.py", "line": 5, "same_bug": True}
    out = summarise(cases, {"good": {**base, "findings": [hit]}, "garbage": {**base, "unreadable": 1},
                            "outage": {**base, "failed": ["down"]}})
    assert (out["cases"], out["confirmed_rate"]) == (2, 0.5)
    assert luck(base, {"a.py": [5]}) == 0
```

## Interview questions

**Q: How do you know your reviewer works?**
A: I test it on PRs that really introduced bugs. Maintainers later wrote "introduced in #123" in
the fix, so I know which PR was guilty and which lines were wrong. I measure how many of those
bugs DiffGuard reports, and I show the confidence interval because the sample is small.

**Q: What is wrong with your evaluation?**
A: Four things. It misses bugs fixed only by adding code. The judge is a model. The labels were
checked by AI agents, and I checked a sample by hand (say this only after you have done it). And I cannot call the other findings false alarms with
certainty, because some may be real bugs nobody reported.

**Q: Why not use `git blame`?**
A: Blame names the last person to touch a line, and that is often a formatting change. I need the
maintainer's own statement as well. I get fewer cases, but I trust them.

**Q: What is data contamination?**
A: The model may have seen the repository in training, including the fix. I use recent PRs, which
lowers the risk but does not remove it.

**Q: Why report the luck number?**
A: A tool that comments on every line finds every bug. Comparing with random comments shows
whether the model knows something or is only noisy.

**Q: What was the best bug in your own evaluation code?**
A: Broken model replies were counted as "no bugs found", because text like `items[0]` inside a
broken reply parses as a valid JSON list. An independent review found it. I then broke the code on
purpose in 15 ways and added tests until every one was caught. That is called mutation testing.
