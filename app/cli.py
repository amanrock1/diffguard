import re
import sys
from functools import partial

import httpx

from app.config import load_settings
from app.github import fetch_python_files
from app.llm import chat
from app.review import review_files

# Control characters (except newline and tab) could move the cursor or recolor the
# terminal. Model output is shaped by untrusted PR text, so strip them before printing.
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean(text: str) -> str:
    return CONTROL.sub("", text)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("Usage: python -m app.cli <pull request URL>", file=sys.stderr)
        return 2
    try:
        settings = load_settings()
        files, skipped = fetch_python_files(args[0], settings.github_token)
        review = review_files(files, partial(chat, settings))
    except (ValueError, RuntimeError, httpx.HTTPError) as error:
        print(f"Error: {clean(str(error))}", file=sys.stderr)
        return 1

    print(f"Reviewed {len(files)} Python file(s), found {len(review.findings)} issue(s).")
    for name in skipped:
        print(f"Skipped {clean(name)}: GitHub sent no diff (file too large).")
    for part in review.failed:
        print(f"Could not read the model's reply for {clean(part)}.")
    for f in review.findings:
        print(f"\n[{f.severity.upper()}] {clean(f.path)}:{f.line} {clean(f.title)}")
        print(clean(f.explanation))
        print(f"Fix: {clean(f.suggestion)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
