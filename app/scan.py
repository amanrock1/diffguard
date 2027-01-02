"""Security scan with Bandit, which reads Python code as a syntax tree and never runs it."""
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.diff import number_patch
from app.github import ChangedFile
from app.review import Finding

BATCH = 10  # files per Bandit process, so one hostile file can only spoil its own batch
TIMEOUT = 30  # seconds per batch
MAX_FILES = 200


def run_bandit(contents: list[str]) -> tuple[list[dict], set[int]]:
    """Bandit's results and the positions it could not scan. In both, a file is its position in `contents`."""
    with tempfile.TemporaryDirectory() as folder:
        # Our own file names: a path from the PR could point outside this folder.
        names = [f"file_{index}.py" for index in range(len(contents))]
        for name, text in zip(names, contents):
            # Bytes, because Windows would turn \n into \r\n and shift the line numbers.
            (Path(folder) / name).write_bytes(text.encode("utf-8"))
        done = subprocess.run(
            # -I: do not import anything from this folder. --ignore-nosec: a "# nosec" comment in
            # the PR must not switch the scanner off. -ll: medium severity and above.
            [sys.executable, "-I", "-m", "bandit", "-q", "-ll", "--ignore-nosec", "-f", "json", *names],
            cwd=folder, capture_output=True, encoding="utf-8", timeout=TIMEOUT)
    report = json.loads(done.stdout)
    position = {name: index for index, name in enumerate(names)}
    results = [{**result, "file": position[Path(result["filename"]).name]} for result in report["results"]]
    return results, {position[Path(error["filename"]).name] for error in report["errors"]}


def scan_batch(files: list[ChangedFile]) -> tuple[list[Finding], list[str]]:
    try:
        results, broken = run_bandit([file.content for file in files])
    except (subprocess.TimeoutExpired, ValueError, KeyError, OSError):
        return [], [file.path for file in files]
    findings = []
    for result in results:
        file = files[result["file"]]
        _, added = number_patch(file.patch)
        lines = [line for line in result["line_range"] if line in added]
        if lines:
            findings.append(Finding(
                path=file.path, line=lines[0], severity=result["issue_severity"].lower(),
                category="security", source="bandit",
                title=f"{result['test_id']}: {result['test_name'].replace('_', ' ')}",
                explanation=result["issue_text"], suggestion=f"See {result['more_info']}"))
    return findings, [files[index].path for index in sorted(broken)]


def scan_files(files: list[ChangedFile]) -> tuple[list[Finding], list[str]]:
    """Bandit findings on lines this PR added, and the files that could not be scanned.

    Callers must show the second list: "not scanned" must never look like "nothing found".
    """
    files = [file for file in files if number_patch(file.patch)[1]]
    # A lone \r ends a line for Python but not in a diff, so line numbers would not match.
    ready = [f for f in files if f.content and "\r" not in f.content.replace("\r\n", "\n")][:MAX_FILES]
    chosen = {id(file) for file in ready}
    unscanned = [file.path for file in files if id(file) not in chosen]
    batches = [ready[start:start + BATCH] for start in range(0, len(ready), BATCH)]
    findings = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for found, broken in pool.map(scan_batch, batches):
            findings += found
            unscanned += broken
    return findings, unscanned
