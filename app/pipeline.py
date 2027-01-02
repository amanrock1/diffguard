"""The whole review of one PR: model review, security scan, then verification."""
from app.github import ChangedFile
from app.review import Ask, Finding, Review, review_files
from app.scan import scan_files
from app.verify import ORDER, verify


def without_duplicates(findings: list[Finding]) -> list[Finding]:
    """One finding per line and category. Model findings come first and explain more than Bandit's."""
    unique: dict[tuple, Finding] = {}
    for finding in findings:
        unique.setdefault((finding.path, finding.line, finding.category), finding)
    return list(unique.values())


def review_pull_request(files: list[ChangedFile], ask: Ask, workers: int = 1, progress=None,
                        ask_verifier: Ask | None = None) -> Review:
    review = review_files(files, ask, workers=workers, progress=progress)
    scanned, review.unscanned = scan_files(files)
    kept, review.rejected = verify(review.findings + scanned, files, ask_verifier or ask)
    # Only now remove duplicates: before, a wrong finding could push out a right one on the same line.
    review.findings = sorted(without_duplicates(kept), key=lambda finding: ORDER[finding.severity])
    return review
