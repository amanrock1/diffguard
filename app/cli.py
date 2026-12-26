import sys
from functools import partial

from app.config import load_settings
from app.github import fetch_python_files
from app.llm import chat
from app.review import review_files


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m app.cli <pull request URL>")
    settings = load_settings()
    files = fetch_python_files(sys.argv[1], settings.github_token)
    findings = review_files(files, partial(chat, settings))
    print(f"Reviewed {len(files)} Python file(s), found {len(findings)} issue(s).")
    for f in findings:
        print(f"\n[{f.severity.upper()}] {f.path}:{f.line} {f.title}\n{f.explanation}\nFix: {f.suggestion}")


if __name__ == "__main__":
    main()
