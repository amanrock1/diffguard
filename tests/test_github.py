import httpx
import pytest

from app.github import fetch_python_files, get, make_client
from app.retry import RateLimitError

URL = "https://github.com/o/r/pull/5"
PAGE2 = "https://api.github.com/repos/o/r/pulls/5/files?per_page=100&page=2"


def handler(request):
    if "page=2" in str(request.url):
        return httpx.Response(200, json=[{"filename": "b.py", "patch": "@@ -1 +1 @@\n+b", "changes": 1}])
    return httpx.Response(
        200,
        headers={"link": f'<{PAGE2}>; rel="next"'},
        json=[
            {"filename": "a.py", "patch": "@@ -1 +1 @@\n+a", "changes": 1},
            {"filename": "notes.md", "patch": "@@ -1 +1 @@\n+x", "changes": 1},
            {"filename": "huge.py", "changes": 9000},  # GitHub drops the patch
            {"filename": "moved.py", "changes": 0},  # pure rename: nothing to review
        ],
    )


def test_follows_pagination_and_reports_skipped_files():
    files, skipped = fetch_python_files(URL, transport=httpx.MockTransport(handler))
    assert [f.path for f in files] == ["a.py", "b.py"]
    assert skipped == ["huge.py"]


def test_sends_token_only_when_given():
    seen = []

    def record(request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json=[])

    fetch_python_files(URL, transport=httpx.MockTransport(record))
    fetch_python_files(URL, token="t", transport=httpx.MockTransport(record))
    assert seen == [None, "Bearer t"]


def test_rate_limit_without_token_suggests_one(monkeypatch):
    limited = httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "9999999999"})
    with pytest.raises(RateLimitError, match="GITHUB_TOKEN"):
        fetch_python_files(URL, transport=httpx.MockTransport(lambda r: limited))


def test_invalid_token_is_never_quoted():
    def handler(request):
        raise httpx.LocalProtocolError("Illegal header value b'Bearer gh-secret\\n'")

    with pytest.raises(RuntimeError, match="GITHUB_TOKEN") as error:
        get(make_client("t", httpx.MockTransport(handler)), "https://x.test", sleep=lambda s: None)
    assert "gh-secret" not in str(error.value)


def test_missing_pr_gives_clear_error():
    with pytest.raises(ValueError, match="not found"):
        fetch_python_files(URL, transport=httpx.MockTransport(lambda r: httpx.Response(404)))
