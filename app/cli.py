import re
import sys
import time

import httpx

from app.config import load_settings
from app.github import fetch_python_files, load_contents
from app.llm import LLM
from app.pipeline import review_pull_request

# Control characters (except newline and tab) could move the cursor or recolor the
# terminal. Model output is shaped by untrusted PR text, so strip them before printing.
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean(text: str) -> str:
    return CONTROL.sub("", text)


def show_progress(done: int, total: int, label: str) -> None:
    print(f"  [{done}/{total}] {clean(label)}", file=sys.stderr, flush=True)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("Usage: python -m app.cli <pull request URL>", file=sys.stderr)
        return 2
    started = time.monotonic()
    try:
        settings = load_settings()
        files, skipped = fetch_python_files(args[0], settings.github_token)
        load_contents(files, settings.github_token)
        llm = LLM(settings)
        print(f"Reviewing {len(files)} Python file(s)...", file=sys.stderr, flush=True)
        review = review_pull_request(files, llm.ask, workers=settings.llm_concurrency, progress=show_progress,
                                     ask_verifier=llm.ask_main)
    except (ValueError, RuntimeError, httpx.HTTPError) as error:
        print(f"Error: {clean(str(error))}", file=sys.stderr)
        return 1

    reviewed = review.parts - len(review.failed)
    print(f"Reviewed {reviewed} of {review.parts} part(s) with added lines, from {len(files)} changed Python "
          f"file(s). Found {len(review.findings)} issue(s); {len(review.rejected)} more were "
          "removed as false alarms.")
    for name in skipped:
        print(f"Skipped {clean(name)}: GitHub sent no diff (file too large).")
    for part in review.failed:
        print(f"Not reviewed: {clean(part)}")
    for name in review.unscanned:
        print(f"Security scan did not cover: {clean(name)}")
    for f in review.findings:
        unchecked = " (not verified)" if f.verified is None else ""
        print(f"\n[{f.severity.upper()} {f.category}] {clean(f.path)}:{f.line} {clean(f.title)}{unchecked}")
        print(clean(f.explanation))
        print(f"Fix: {clean(f.suggestion)}")
    tokens_in = sum(call.prompt_tokens for call in llm.calls)
    tokens_out = sum(call.completion_tokens for call in llm.calls)
    fallbacks = sum(call.label == "fallback model" for call in llm.calls)
    print(f"\n{len(llm.calls)} LLM call(s), {fallbacks} by the fallback model, {tokens_in} tokens in, "
          f"{tokens_out} out, {time.monotonic() - started:.1f} s")
    # Exit 1 when nothing was reviewed, so a script never mistakes an outage for a clean PR.
    return 1 if review.parts and len(review.failed) == review.parts else 0


if __name__ == "__main__":
    # A file or pipe on Windows may not support every character a model writes.
    sys.stdout.reconfigure(errors="replace")
    sys.stderr.reconfigure(errors="replace")
    sys.exit(main())
