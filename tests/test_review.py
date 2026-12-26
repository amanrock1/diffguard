from app.github import ChangedFile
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
    assert review.failed == ["a.py (part 1 of 1)"]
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
