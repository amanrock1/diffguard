import pytest

from app.diff import number_patch
from app.github import ChangedFile, parse_pr_url
from app.review import review_files

PATCH = "@@ -1,2 +1,3 @@\n def div(a, b):\n-    return a\n+    x = 0\n+    return a / x"


def test_number_patch_tracks_new_lines():
    text, added = number_patch(PATCH)
    assert added == {2, 3}
    assert "    3 +    return a / x" in text


def test_parse_pr_url():
    assert parse_pr_url("https://github.com/a/b/pull/7") == ("a", "b", 7)
    with pytest.raises(ValueError):
        parse_pr_url("https://example.com")


def test_review_drops_comments_outside_the_diff():
    reply = """[{"line": 3, "severity": "high", "title": "t", "explanation": "e", "suggestion": "s"},
                {"line": 99, "severity": "low", "title": "t", "explanation": "e", "suggestion": "s"}]"""
    review = review_files([ChangedFile("m.py", PATCH)], lambda system, user: reply)
    assert [f.line for f in review.findings] == [3]
