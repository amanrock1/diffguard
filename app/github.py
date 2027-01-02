import re
from dataclasses import dataclass

import httpx

from app.retry import RateLimitError, send

API = "https://api.github.com"
PR_URL = re.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")


@dataclass
class ChangedFile:
    path: str
    patch: str


def parse_pr_url(url: str) -> tuple[str, str, int]:
    match = PR_URL.match(url.strip())
    if not match:
        raise ValueError(f"Not a GitHub pull request URL: {url}")
    owner, repo, number = match.groups()
    return owner, repo, int(number)


def make_client(token: str = "", transport=None) -> httpx.Client:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(headers=headers, timeout=30, transport=transport)


def get(client: httpx.Client, url: str, **options) -> httpx.Response:
    """GET from the GitHub API with retries and clear errors."""
    try:
        response = send(client, "GET", url, **options)
    except RateLimitError as error:
        has_token = "authorization" in client.headers
        hint = "" if has_token else ". Add GITHUB_TOKEN to .env to raise the limit from 60 to 5,000 per hour"
        raise RateLimitError(f"GitHub: {error}{hint}") from None
    except httpx.LocalProtocolError:  # its text quotes the bad header, which is the token
        raise RuntimeError("GITHUB_TOKEN in .env contains a character that is not allowed") from None
    if response.status_code == 404:
        raise ValueError("Pull request not found. Check the URL; private repos need GITHUB_TOKEN in .env")
    response.raise_for_status()
    return response


def fetch_python_files(url: str, token: str = "", transport=None) -> tuple[list[ChangedFile], list[str]]:
    """Return the changed .py files that have a diff, and the .py files GitHub sent no diff for.

    GitHub leaves out the patch of very large files, so those are listed as skipped.
    """
    owner, repo, number = parse_pr_url(url)
    next_url = f"{API}/repos/{owner}/{repo}/pulls/{number}/files?per_page=100"
    files, skipped = [], []
    with make_client(token, transport) as client:
        while next_url:
            response = get(client, next_url)
            for item in response.json():
                name = item["filename"]
                if not name.endswith(".py"):
                    continue
                if item.get("patch"):
                    files.append(ChangedFile(name, item["patch"]))
                elif item.get("changes", 0) > 0:
                    skipped.append(name)
            next_url = response.links.get("next", {}).get("url")
    return files, skipped
