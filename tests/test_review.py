import threading

import pytest

from app.github import ChangedFile
from app.llm import LLMError, LLMRequestFailed, LLMUnavailable
from app.review import REPAIR, extract_json_array, parse_findings, review_files

PATCH = "@@ -1,1 +1,2 @@\n x = 1\n+y = 1 / 0"
GOOD = '[{"line": 2, "severity": "high", "title": "t", "explanation": "e", "suggestion": "s"}]'


class FakeLLM:
    """Returns the given replies in order and records every prompt."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, system, user):
        self.prompts.append(user)
        return self.replies.pop(0)


def test_extracts_array_from_fences_and_prose():
    assert extract_json_array(f"Sure! [see below]\n```json\n{GOOD}\n```\nDone [1].") == [
        {"line": 2, "severity": "high", "title": "t", "explanation": "e", "suggestion": "s"}
    ]
    assert extract_json_array("no json here") is None
    assert extract_json_array("[1, 2") is None


def test_invalid_items_are_skipped_not_fatal():
    reply = '[1, "x", {"line": 2, "severity": "critical"}, {"line": "2", "severity": "low", ' \
            '"title": "t", "explanation": "e", "suggestion": "s"}]'
    findings = parse_findings(reply, "m.py", {2})
    assert [(f.line, f.severity) for f in findings] == [(2, "low")]


def test_model_path_cannot_override_real_path():
    reply = '[{"path": "../evil.py", "line": 2, "severity": "low", "title": "t", "explanation": "e", "suggestion": "s"}]'
    assert parse_findings(reply, "m.py", {2})[0].path == "m.py"


def test_bad_reply_is_retried_once_with_repair_note():
    llm = FakeLLM("I think it is fine.", GOOD)
    review = review_files([ChangedFile("m.py", PATCH)], llm)
    assert len(review.findings) == 1 and review.failed == []
    assert REPAIR in llm.prompts[1]


def test_two_bad_replies_mark_the_part_failed_and_continue():
    llm = FakeLLM("nope", "still nope", GOOD)
    review = review_files([ChangedFile("a.py", PATCH), ChangedFile("b.py", PATCH)], llm)
    assert review.failed == ["a.py: the model's reply was not valid JSON"]
    assert [f.path for f in review.findings] == ["b.py"]


def test_large_patch_is_sent_in_several_requests():
    patch = "@@ -1,0 +1,40 @@\n" + "\n".join(f"+line_{i} = {i}" for i in range(40))
    llm = FakeLLM(*["[]"] * 100)
    review_files([ChangedFile("m.py", patch)], llm, max_chars=200)
    assert len(llm.prompts) > 1
    assert all("<diff>" in p for p in llm.prompts)


def test_file_with_only_removed_lines_is_not_sent():
    llm = FakeLLM()
    review_files([ChangedFile("m.py", "@@ -1,1 +0,0 @@\n-x = 1")], llm)
    assert llm.prompts == []


ITEM = GOOD[1:-1]


@pytest.mark.parametrize("reply", [
    f"In hunk [1] I found:\n[{ITEM}]",
    f"The code uses items[0] and []:\n[{ITEM}]",
    f"[{ITEM.replace('high', 'High')}]",
    f"[{ITEM.replace('high', 'critical')}]",
])
def test_untidy_replies_keep_their_finding(reply):
    assert [f.severity for f in parse_findings(reply, "m.py", {2})] == ["high"]


@pytest.mark.parametrize("reply", [
    '[{"line": 2, "title": "items[0] fails on []", "expl',  # cut off
    '[{"line": 2, "title": "returns []",},]',  # trailing commas
    '[{"line": 2, "severity": "urgent"}]',  # a finding we cannot use
])
def test_broken_replies_are_unreadable_not_clean(reply):
    assert parse_findings(reply, "m.py", {2}) is None


def test_clean_reply_is_an_empty_list():
    assert parse_findings("No problems found: []", "m.py", {2}) == []


def files(*names):
    return [ChangedFile(name, PATCH) for name in names]


def test_unavailable_model_fails_one_part_and_keeps_the_rest():
    def ask(system, user):
        if "File: b.py" in user:
            raise LLMUnavailable("down")
        return GOOD

    review = review_files(files("a.py", "b.py", "c.py"), ask, workers=2)
    assert [f.path for f in review.findings] == ["a.py", "c.py"]
    assert review.failed == ["b.py: down"] and review.parts == 3


def test_rejected_request_fails_one_part_and_garbage_is_listed_separately():
    def ask(system, user):
        if "a.py" in user:
            raise LLMRequestFailed("HTTP 413")
        return "garbage" if "b.py" in user else GOOD

    review = review_files(files("a.py", "b.py", "c.py"), ask)
    assert review.unavailable == ["a.py: HTTP 413"] and len(review.unreadable) == 1
    assert [f.path for f in review.findings] == ["c.py"]


def test_wrong_key_stops_the_review_without_sending_the_rest():
    sent = []

    def ask(system, user):
        sent.append(user)
        raise LLMError("HTTP 401")

    with pytest.raises(LLMError, match="401"):
        review_files(files(*[f"{i}.py" for i in range(50)]), ask, workers=1)
    assert len(sent) < 50


def test_parts_run_in_parallel_and_results_keep_diff_order():
    together = threading.Barrier(3, timeout=5)  # passes only if 3 requests are open at once

    def ask(system, user):
        together.wait()
        return GOOD

    seen = []
    review = review_files(files("a.py", "b.py", "c.py"), ask, workers=3,
                          progress=lambda done, total, label: seen.append((done, total)))
    assert [f.path for f in review.findings] == ["a.py", "b.py", "c.py"]
    assert seen == [(1, 3), (2, 3), (3, 3)]
