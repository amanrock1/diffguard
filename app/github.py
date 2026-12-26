import re
from dataclasses import dataclass

import httpx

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


def fetch_python_files(url: str, token: str = "") -> list[ChangedFile]:
    owner, repo, number = parse_pr_url(url)
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    next_url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}/files?per_page=100"
    files = []
    with httpx.Client(headers=headers, timeout=30) as client:
        while next_url:
            response = client.get(next_url)
            response.raise_for_status()
            for item in response.json():
                if item["filename"].endswith(".py") and item.get("patch"):
                    files.append(ChangedFile(item["filename"], item["patch"]))
            next_url = response.links.get("next", {}).get("url")
    return files
