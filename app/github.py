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


def fetch_python_files(url: str, token: str = "", transport=None) -> tuple[list[ChangedFile], list[str]]:
    """Return the changed .py files that have a diff, and the .py files GitHub sent no diff for.

    GitHub leaves out the patch of very large files, so those are listed as skipped.
    """
    owner, repo, number = parse_pr_url(url)
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    next_url = f"{API}/repos/{owner}/{repo}/pulls/{number}/files?per_page=100"
    files, skipped = [], []
    with httpx.Client(headers=headers, timeout=30, transport=transport) as client:
        while next_url:
            try:
                response = send(client, "GET", next_url)
            except RateLimitError as error:
                hint = "" if token else ". Add GITHUB_TOKEN to .env to raise the limit from 60 to 5,000 per hour"
                raise RateLimitError(f"GitHub: {error}{hint}") from None
            if response.status_code == 404:
                raise ValueError("Pull request not found. Check the URL; private repos need GITHUB_TOKEN in .env")
            response.raise_for_status()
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
