import json

import pytest

from app.config import Settings
from app.github import ChangedFile
from app.llm import LLMCall, LLMRequestFailed, LLMUnavailable
from evals import run
from evals.score import interval, is_near, luck, summarise

BUGS = {"a.py": [10]}


def finding(line, path="a.py", **extra):
    return {"path": path, "line": line, "title": "t", "explanation": "e", "suggestion": "s", **extra}


def result(*findings, failed=(), unreadable=0):
    return {"findings": list(findings), "failed": list(failed), "unreadable": unreadable,
            "added": {"a.py": list(range(1, 101))}, "seconds": 2.0, "tokens_in": 100, "tokens_out": 10}


def test_near_needs_same_file_and_close_line():
    assert is_near(finding(13), BUGS) and is_near(finding(7), BUGS)
    assert not is_near(finding(14), BUGS) and not is_near(finding(10, "b.py"), BUGS)


def test_interval_is_wide_for_few_cases_and_narrow_for_many():
    assert interval(5, 10) == pytest.approx((0.237, 0.763), abs=0.001)
    low, high = interval(500, 1000)
    assert high - low < 0.07


def test_luck_grows_with_the_number_of_findings():
    assert luck(result(), BUGS) == 0
    assert luck(result(finding(50)), BUGS) == pytest.approx(0.07)  # 7 of 100 lines are near
    assert luck(result(*[finding(50)] * 10), BUGS) > 0.5


def test_summary_skips_outages_but_counts_unreadable_replies_as_misses():
    cases = [{"id": i, "bug_lines": BUGS} for i in ("found", "wrong", "garbage", "outage", "not run")]
    summary = summarise(cases, {
        "found": result(finding(10, same_bug=True), *[finding(80)] * 9),
        "wrong": result(finding(11, same_bug=False)),
        "garbage": result(unreadable=1),
        "outage": result(failed=["a.py: down"]),
    })
    assert (summary["cases"], summary["not_reviewed"], summary["unreadable_parts"]) == (3, 2, 1)
    assert (summary["bugs_located"], summary["bugs_confirmed"]) == (2, 1)
    assert summary["confirmed_rate"] == 0.333
    assert (summary["findings"], summary["other_findings"]) == (11, 10)
    assert summary["located_by_luck"] == 0.6  # 10 random comments hit 0.52 of the time, 1 hits 0.07


@pytest.mark.parametrize("reply, answer", [
    ("YES", True), ("**Yes**", True), ("Answer: YES", True), ("no.", False),
    ("It could be YES at first, but NO", False),
])
def test_judge_answers(reply, answer):
    assert run.same_bug(lambda system, user: reply, finding(10), "fix") is answer


@pytest.mark.parametrize("reply", ["", "Maybe", "NOTHING"])
def test_unclear_judge_is_an_error_not_a_no(reply):
    with pytest.raises(LLMRequestFailed):
        run.same_bug(lambda system, user: reply, finding(10), "fix")


CULPRIT = [ChangedFile("a.py", "@@ -9,1 +9,2 @@\n before\n+wrong = compute(x)")]
FIX = [ChangedFile("a.py", "@@ -1 +1 @@\n-first\n+unrelated hunk\n@@ -10,1 +10,1 @@\n-wrong = compute(x)\n+right = compute(y)"),
       ChangedFile("b.py", "@@ -1 +1 @@\n-wrong = compute(x)\n+other file")]
GOOD = '[{"line": 10, "severity": "high", "title": "t", "explanation": "e", "suggestion": "s"}]'


def case(name, **extra):
    return {"id": name, "culprit": "culprit", "fix": "fix", "bug_lines": BUGS, "split": "dev", **extra}


def test_judge_sees_only_the_hunk_that_fixed_the_bug():
    text = run.fix_hunks(case("x"), "a.py", CULPRIT, FIX)
    assert "right = compute(y)" in text and "unrelated" not in text and "other file" not in text


class FakeLLM:
    made = []

    def __init__(self, settings):
        self.settings, self.calls, self.asked = settings, [], 0
        FakeLLM.made.append(self)

    def ask(self, system, user):
        self.asked += 1
        self.calls.append(LLMCall("main model", 1.0, 100, 10))
        if system == run.JUDGE:
            return FakeLLM.judge_reply()
        return FakeLLM.review_reply()


@pytest.fixture
def evals(tmp_path, monkeypatch):
    """The real runner with fake PRs, a fake model and a temporary results folder."""
    FakeLLM.made = []
    FakeLLM.judge_reply = staticmethod(lambda: "YES")
    FakeLLM.review_reply = staticmethod(lambda: GOOD)
    monkeypatch.setattr(run, "LLM", FakeLLM)
    monkeypatch.setattr(run, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(run, "CASES", tmp_path / "cases.json")
    monkeypatch.setattr(run, "VERDICTS", tmp_path / "verdicts.json")
    monkeypatch.setattr(run, "source_files", lambda url, token: CULPRIT if url == "culprit" else FIX)
    monkeypatch.setattr(run, "load_settings", lambda: Settings(
        "https://main.test", "sk-main", "main-m", "gh", llm_fallback_model="backup"))

    def setup(cases, rejected=()):
        (tmp_path / "cases.json").write_text(json.dumps(cases))
        (tmp_path / "verdicts.json").write_text(json.dumps({c["id"]: {"ok": c["id"] not in rejected} for c in cases}))

    def go(*args, name="r"):
        FakeLLM.made = []
        run.main(["--split", "dev", "--name", name, *args])
        saved = json.loads((tmp_path / "results" / f"{name}.json").read_text())
        return saved, FakeLLM.made[1].asked  # the judge is created first, then the reviewer

    return setup, go


def raise_unavailable():
    raise LLMUnavailable("down")


def test_local_run_never_gets_the_main_key_and_no_run_uses_a_fallback(evals):
    setup, go = evals
    setup([case("a")])
    go("--model", "tiny")
    assert [llm.settings.llm_model for llm in FakeLLM.made] == [run.LOCAL_MODEL, "tiny"]
    assert all(llm.settings.llm_api_key == "" and "localhost" in llm.settings.llm_base_url for llm in FakeLLM.made)
    go("--model", "main", name="m")
    judge, reviewer = FakeLLM.made
    assert reviewer.settings.llm_api_key == "sk-main" and judge.settings.llm_api_key == ""
    assert reviewer.settings.llm_fallback_model == judge.settings.llm_fallback_model == ""


def test_scores_and_leaves_judge_cost_out(evals):
    setup, go = evals
    setup([case("a"), case("b")])
    saved, _ = go()
    assert saved["summary"]["bugs_confirmed"] == 2
    assert [r["tokens_in"] for r in saved["results"].values()] == [100, 100]


def test_resume_reruns_only_outages_and_changed_labels(evals):
    setup, go = evals
    setup([case("a"), case("b")])
    assert go()[1] == 2
    assert go()[1] == 0
    setup([case("a"), case("b", fix="a different fix")])
    assert go()[1] == 1
    FakeLLM.judge_reply = staticmethod(raise_unavailable)
    saved, _ = go(name="outage")
    assert saved["summary"]["not_reviewed"] == 2
    FakeLLM.judge_reply = staticmethod(lambda: "YES")
    saved, asked = go(name="outage")
    assert asked == 2 and saved["summary"]["not_reviewed"] == 0


def test_limit_continues_and_summary_covers_the_whole_split(evals):
    setup, go = evals
    setup([case("a"), case("b"), case("c")])
    saved, asked = go("--limit", "2")
    assert asked == 2 and (saved["summary"]["cases"], saved["summary"]["not_reviewed"]) == (2, 1)
    saved, asked = go("--limit", "2")
    assert asked == 1 and saved["summary"]["cases"] == 3


def test_refuses_to_mix_models_in_one_file(evals):
    setup, go = evals
    setup([case("a")])
    go("--model", "tiny")
    with pytest.raises(SystemExit, match="another --name"):
        go("--model", "main")


def test_rejected_and_other_split_cases_are_never_used(evals):
    setup, go = evals
    setup([case("a"), case("b"), case("c", split="test")], rejected=["b"])
    saved, asked = go()
    assert asked == 1 and list(saved["results"]) == ["a"]
