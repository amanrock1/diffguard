import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

from app.retry import RateLimitError, send

API = "https://api.github.com"
PR_URL = re.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)")


@dataclass
class ChangedFile:
    path: str
    patch: str
    content_url: str = ""
    content: str = ""  # the whole file after the change; empty if it could not be loaded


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
                    files.append(ChangedFile(name, item["patch"], item.get("contents_url", "")))
                elif item.get("changes", 0) > 0:
                    skipped.append(name)
            next_url = response.links.get("next", {}).get("url")
    return files, skipped


def load_contents(files: list[ChangedFile], token: str = "", transport=None) -> None:
    """Fill in the full text of each file. A file that fails keeps "": its diff is still
    reviewed, and the security scan reports that it was not covered."""
    with make_client(token, transport) as client:

        def load(file: ChangedFile) -> None:
            if not file.content_url.startswith(f"{API}/"):  # never send the token anywhere else
                return
            try:
                file.content = get(client, file.content_url, attempts=2,
                                   headers={"Accept": "application/vnd.github.raw+json"}).content.decode("utf-8")
            except (ValueError, RuntimeError, httpx.HTTPError):
                pass

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(load, files))
