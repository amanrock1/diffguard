"""Collect real bugs: pull requests that maintainers later blamed for a bug.

A case needs all of this evidence, public on GitHub:
1. A merged PR about a bug, whose text says it was "introduced in #123", "caused by #123", etc.
2. PR #123 is in the same repository and was merged before the fix.
3. The fix removes lines that PR #123 added, and each line is unique enough to be sure.
4. A reviewer read both PRs and accepted the case (verdicts.json). evals.run uses only those.

Run: python -m evals.mine          (writes evals/cases.json; only links and line numbers)
Searches and diffs are kept in evals/cache, so changing a rule here does not download them again.
PR text is untrusted. It is only searched with regular expressions, never sent to a model here.
"""
import hashlib
import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from urllib.parse import quote

import httpx

from app.config import load_settings
from app.diff import HUNK, patch_lines
from app.github import API, ChangedFile, fetch_python_files, get, make_client

HERE = Path(__file__).parent
OUT = HERE / "cases.json"
SINCE = "2025-01-01"  # recent bugs are less likely to be in a model's training data
MAX_PER_REPO = 3  # so one project cannot dominate the score
MAX_ADDED = 600  # skip huge PRs
MAX_BUG_LINES = 20  # a fix that rewrites more than this is not a precise label
REPOS = """pallets/click pallets/flask pallets/werkzeug pallets/jinja pydantic/pydantic fastapi/fastapi
encode/httpx encode/starlette Kludex/starlette celery/celery scrapy/scrapy pytest-dev/pytest
sphinx-doc/sphinx pypa/pip pypa/setuptools python-poetry/poetry psf/black python/mypy
pylint-dev/pylint pylint-dev/astroid pandas-dev/pandas numpy/numpy scipy/scipy
scikit-learn/scikit-learn matplotlib/matplotlib pydata/xarray dask/dask networkx/networkx
aio-libs/aiohttp urllib3/urllib3 ansible/ansible home-assistant/core apache/airflow
huggingface/transformers huggingface/datasets huggingface/diffusers langchain-ai/langchain
Lightning-AI/pytorch-lightning python/cpython zulip/zulip getsentry/sentry streamlit/streamlit
gradio-app/gradio vllm-project/vllm BerriAI/litellm run-llama/llama_index conda/conda
ipython/ipython sympy/sympy astropy/astropy mitmproxy/mitmproxy optuna/optuna ray-project/ray
PrefectHQ/prefect dagster-io/dagster pola-rs/polars Textualize/textual sqlfluff/sqlfluff
apache/superset wagtail/wagtail saleor/saleor spack/spack modin-project/modin""".split()
PHRASES = ("introduced in", "caused by", "regression from", "introduced by")
CULPRIT = re.compile(r"(?i)\b(?:introduced|caused|broken|regress\w*|broke)\b(?P<between>[^.\n#]{0,40}?)"
                     r"(?:#|https://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/pull/)(?P<number>\d+)")
ABOUT_A_BUG = re.compile(r"(?i)\b(fix\w*|bug\w*|regress\w*|crash\w*|error\w*|broke\w*|incorrect\w*"
                         r"|wrong\w*|fail\w*|exception\w*)\b")
NOT_BLAME = re.compile(r"(?i)\b(fix\w*|resolv\w*|clos\w*|revert\w*)\b")
TEST_FILE = re.compile(r"(^|/)(tests?|testing)/|(^|/)(test_[^/]*|[^/]*_test|conftest)\.py$")


def changed_lines(patch: str, sign: str) -> list[tuple[int, str]]:
    """Added ("+", new line numbers) or removed ("-", old line numbers) lines of a patch."""
    found, old, new = [], 0, 0
    for raw in patch_lines(patch):
        match = HUNK.match(raw)
        if match:
            old, new = int(match[1]), int(match[2])
        elif raw.startswith("+"):
            if sign == "+":
                found.append((new, raw[1:]))
            new += 1
        elif raw.startswith("-"):
            if sign == "-":
                found.append((old, raw[1:]))
            old += 1
        elif not raw.startswith("\\"):
            old, new = old + 1, new + 1
    return found


def is_informative(line: str) -> bool:
    """Ignore lines such as "else:" or ")" that match by coincidence, and comments and imports."""
    text = line.strip()
    return len(text) >= 12 and not text.startswith(("#", "import ", "from ", '"""', "@"))


def cached(name: str, fetch):
    """Return the saved JSON for this name, or fetch and save it."""
    path = HERE / "cache" / f"{name.replace('/', '_')}.json"
    if not path.exists():
        data = fetch()
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
        return data
    return json.loads(path.read_text(encoding="utf-8"))


def source_files(url: str, token: str) -> list[ChangedFile]:
    """The changed Python files of a PR, without tests."""
    items = cached(url.removeprefix("https://github.com/"),
                   lambda: [asdict(f) for f in fetch_python_files(url, token)[0]])
    return [ChangedFile(**item) for item in items if not TEST_FILE.search(item["path"])]


def only_once(texts: list[str]) -> set[str]:
    return {text for text, count in Counter(texts).items() if count == 1}


def bug_lines(culprit: list[ChangedFile], fix: list[ChangedFile]) -> dict[str, list[int]]:
    """Lines the culprit PR added and the fix PR removed, as culprit line numbers per file.

    Lines are matched by text, so a text that appears twice on either side is left out: we
    could not tell which one was fixed. Lines the fix only moved or re-indented are left out too.
    """
    fixes = {f.path: f.patch for f in fix}
    result = {}
    for f in culprit:
        patch = fixes.get(f.path, "")
        removed = only_once([text.strip() for _, text in changed_lines(patch, "-")])
        put_back = {text.strip() for _, text in changed_lines(patch, "+")}
        added = changed_lines(f.patch, "+")
        unique = only_once([text.strip() for _, text in added])
        lines = [n for n, text in added
                 if is_informative(text) and text.strip() in (removed & unique) - put_back]
        if lines:
            result[f.path] = lines
    return result


def blamed_number(title: str, body: str, repo: str) -> int | None:
    """The number of the PR in this repository that the text blames for a bug, if any."""
    for line in [title, *body.splitlines()]:
        for match in CULPRIT.finditer(line):
            between = match["between"]
            prefix = re.search(r"[\w-]+/[\w-]+$", between)  # the "numpy/numpy" in numpy/numpy#123
            other = match["repo"] or (prefix and prefix[0])
            if other and other.lower() != repo.lower():
                continue
            if NOT_BLAME.search(between) or re.search(r"(?i)(\bnot|n't)\s+(\w+\s+)?$", line[:match.start()]):
                continue
            if ABOUT_A_BUG.search(title) or ABOUT_A_BUG.search(line):
                return int(match["number"])
    return None


def search(client, repos: list[str], phrase: str) -> list[dict]:
    query = f'"{phrase}" is:pr is:merged merged:>{SINCE} ' + " ".join(f"repo:{r}" for r in repos)
    time.sleep(2.1)  # GitHub allows 30 searches per minute
    items = get(client, f"{API}/search/issues?per_page=100&q={quote(query)}").json()["items"]
    return [{"repo": item["repository_url"].split("/repos/")[1], "number": item["number"],
             "title": item["title"], "body": item.get("body") or "",
             "merged": item["pull_request"]["merged_at"]} for item in items]


def candidates(client) -> list[dict]:
    """Merged PRs that blame an earlier number for a bug."""
    found = {}
    for start in range(0, len(REPOS), 4):
        repos = REPOS[start:start + 4]
        for phrase in PHRASES:
            for item in cached(f"search-{repos[0]}-{phrase}", lambda: search(client, repos, phrase)):
                culprit = blamed_number(item["title"], item["body"], item["repo"])
                if culprit and culprit < item["number"] and not item["title"].lower().startswith("revert"):
                    found[item["repo"], item["number"]] = {**item, "culprit": culprit}
    return [found[key] for key in sorted(found)]


def build_case(client, token: str, item: dict) -> dict | str:
    """A case, or the reason this candidate cannot be one."""
    repo = item["repo"]
    culprit_url = f"https://github.com/{repo}/pull/{item['culprit']}"
    fix_url = f"https://github.com/{repo}/pull/{item['number']}"
    try:
        merged = cached(f"{repo}/merged/{item['culprit']}", lambda: get(
            client, f"{API}/repos/{repo}/pulls/{item['culprit']}").json().get("merged_at"))
        if not merged or merged >= item["merged"]:
            return "blamed PR was not merged before the fix"
        culprit, fix = source_files(culprit_url, token), source_files(fix_url, token)
    except ValueError:
        return "blamed number is an issue, not a PR"
    except (httpx.HTTPError, RuntimeError):
        return "GitHub error (run again to retry)"
    added = sum(len(changed_lines(f.patch, "+")) for f in culprit)
    if not 0 < added <= MAX_ADDED or sum(len(changed_lines(f.patch, "+")) for f in fix) > MAX_ADDED:
        return "too large, or no Python source"
    lines = bug_lines(culprit, fix)
    if not 0 < sum(map(len, lines.values())) <= MAX_BUG_LINES:
        return "fix does not clearly remove lines the blamed PR added"
    return {"id": f"{repo.replace('/', '-')}-{item['culprit']}", "culprit": culprit_url, "fix": fix_url,
            "culprit_merged": merged[:10], "added_lines": added, "bug_lines": lines}


def split_of(case_id: str) -> str:
    """About a third of the cases are "dev", for tuning prompts. "test" is only for final scores.

    Hashing the id keeps a case in the same split every time, whatever else is mined.
    """
    return "dev" if hashlib.sha256(case_id.encode()).digest()[0] % 3 == 0 else "test"


def main() -> None:
    token = load_settings().github_token
    with make_client(token) as client:
        found = candidates(client)
        print(f"{len(found)} merged PRs blame an earlier number for a bug", flush=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            outcomes = list(pool.map(lambda item: build_case(client, token, item), found))
    for reason, count in Counter(o for o in outcomes if isinstance(o, str)).most_common():
        print(f"  dropped {count}: {reason}")
    unique = {}
    for case in (o for o in outcomes if isinstance(o, dict)):
        unique.setdefault(case["id"], case)  # two fixes may blame one PR: keep the first
    cases, per_repo = [], Counter()
    for case in sorted(unique.values(), key=lambda c: c["culprit_merged"], reverse=True):
        repo = case["culprit"].split("/pull/")[0]
        per_repo[repo] += 1
        if per_repo[repo] <= MAX_PER_REPO:
            cases.append({**case, "split": split_of(case["id"])})
    OUT.write_text(json.dumps(cases, indent=1) + "\n", encoding="utf-8")
    print(f"Saved {len(cases)} of {len(unique)} cases from {len(per_repo)} repositories: "
          f"{dict(Counter(c['split'] for c in cases))}")


if __name__ == "__main__":
    main()
