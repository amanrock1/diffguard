import pytest

from app.github import ChangedFile
from evals import mine
from evals.mine import TEST_FILE, blamed_number, bug_lines, build_case, changed_lines, split_of

CULPRIT_PATCH = "@@ -5,2 +5,5 @@\n def f(items):\n+    total = sum(items)\n+    return total / len(items)\n+    else:\n pass"
FIX_PATCH = ("@@ -6,2 +6,2 @@\n     total = sum(items)\n-    return total / len(items)\n-    else:\n"
             "+    return total / len(items) if items else 0")


def labels(culprit, fix, path="app/a.py"):
    return bug_lines([ChangedFile("app/a.py", culprit)], [ChangedFile(path, fix)])


def test_changed_lines_numbers_each_side():
    assert [n for n, _ in changed_lines(CULPRIT_PATCH, "+")] == [6, 7, 8]
    assert [n for n, _ in changed_lines(FIX_PATCH, "-")] == [7, 8]


def test_bug_lines_are_added_by_culprit_and_removed_by_fix():
    assert labels(CULPRIT_PATCH, FIX_PATCH) == {"app/a.py": [7]}  # "else:" is too common to count
    assert labels(CULPRIT_PATCH, FIX_PATCH, path="app/b.py") == {}


def test_ambiguous_or_only_moved_lines_are_not_labelled():
    twice = "@@ -1,0 +1,3 @@\n+return compute(value)\n+something else here\n+return compute(value)"
    assert labels(twice, "@@ -1,1 +1,0 @@\n-return compute(value)") == {}
    once = "@@ -1,0 +1,1 @@\n+return compute(value)"
    assert labels(once, "@@ -1,1 +1,2 @@\n-return compute(value)\n+if value:\n+    return compute(value)") == {}


@pytest.mark.parametrize("title, body, number", [
    ("Fix crash", "It was introduced in #123.", 123),
    ("Handle empty list", "This regression was introduced in #123", 123),
    ("Fix x", "A regression from https://github.com/o/r/pull/45", 45),
    ("Fix x", "Caused by o/r#45", 45),
    ("Fix x", "Caused by the change in #7, closes #8", 7),
    ("Fix x", "A regression from https://github.com/other/repo/pull/45", None),
    ("Fix x", "Crash caused by numpy/numpy#123", None),
    ("Fix x", "Crash caused by a typo, fixed by #123", None),
    ("Fix x", "This was not caused by #123", None),
    ("Rename helper", "Rename the helper introduced in #123", None),
    ("Deprecate option", "Deprecate the parameter introduced in #123", None),
    ("Fix x", "Closes #99", None),
    ("Fix x", "It was introduced last year. See #5", None),
])
def test_blamed_number(title, body, number):
    assert blamed_number(title, body, "o/r") == number


def test_test_files_are_recognised():
    assert all(TEST_FILE.search(p) for p in ("tests/a.py", "x/test/b.py", "pkg/test_c.py", "d_test.py", "conftest.py"))
    assert not any(TEST_FILE.search(p) for p in ("app/latest.py", "src/contest.py", "app/testimony.py"))


def test_split_never_changes():
    # Fixed answers: a random or per-process hash would fail here.
    assert [split_of(f"case-{i}") for i in range(6)] == ["test", "dev", "test", "test", "dev", "dev"]
    share = sum(split_of(str(i)) == "dev" for i in range(3000)) / 3000
    assert 0.3 < share < 0.37


def case_from(monkeypatch, merged="2025-02-01", culprit_patch=CULPRIT_PATCH):
    patches = {"1": culprit_patch, "9": FIX_PATCH}
    monkeypatch.setattr(mine, "cached", lambda name, fetch: merged)
    monkeypatch.setattr(mine, "source_files",
                        lambda url, token: [ChangedFile("app/a.py", patches[url.rsplit("/", 1)[1]])])
    return build_case(None, "", {"repo": "o/r", "number": 9, "culprit": 1, "merged": "2025-03-01"})


def test_build_case_keeps_a_clear_bug(monkeypatch):
    case = case_from(monkeypatch)
    assert case["bug_lines"] == {"app/a.py": [7]} and case["culprit"] == "https://github.com/o/r/pull/1"


def test_a_fix_that_rewrites_everything_is_not_a_precise_label(monkeypatch):
    lines = [f"value_number_{i} = {i}" for i in range(30)]
    added = "@@ -0,0 +1,30 @@\n" + "\n".join("+" + line for line in lines)
    monkeypatch.setitem(globals(), "FIX_PATCH", "@@ -1,30 +0,0 @@\n" + "\n".join("-" + line for line in lines))
    assert "does not clearly remove" in case_from(monkeypatch, culprit_patch=added)


@pytest.mark.parametrize("change, reason", [
    ({"merged": None}, "not merged before"),
    ({"merged": "2025-04-01"}, "not merged before"),
    ({"culprit_patch": "@@ -0,0 +1,700 @@\n" + "\n".join(f"+x{i} = {i}" for i in range(700))}, "too large"),
    ({"culprit_patch": "@@ -1 +1 @@\n+unrelated_line = 1"}, "does not clearly remove"),
])
def test_build_case_drops_weak_evidence(monkeypatch, change, reason):
    assert reason in case_from(monkeypatch, **change)
