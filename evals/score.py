"""Turn saved review results into numbers. No network and no model calls, so it is easy to test."""
from math import sqrt
from statistics import median

NEAR = 3  # a finding within this many lines of a bug line counts as pointing at it


def is_near(finding: dict, bug_lines: dict[str, list[int]]) -> bool:
    return any(abs(finding["line"] - line) <= NEAR for line in bug_lines.get(finding["path"], []))


def interval(hits: int, total: int) -> tuple[float, float]:
    """95% Wilson interval: the range the true rate plausibly lies in, given this few cases."""
    if not total:
        return 0.0, 1.0
    z, rate = 1.96, hits / total
    centre = rate + z * z / (2 * total)
    spread = z * sqrt(rate * (1 - rate) / total + z * z / (4 * total * total))
    return max(0.0, (centre - spread) / (1 + z * z / total)), min(1.0, (centre + spread) / (1 + z * z / total))


def luck(result: dict, bug_lines: dict[str, list[int]]) -> float:
    """Chance that the same number of findings on random added lines would be near the bug."""
    added = [(path, line) for path, lines in result["added"].items() for line in lines]
    near = sum(is_near({"path": path, "line": line}, bug_lines) for path, line in added)
    return 1 - (1 - near / len(added)) ** len(result["findings"]) if added else 0.0


def summarise(cases: list[dict], results: dict[str, dict]) -> dict:
    """Cases hit by an outage are left out: an outage is not a missed bug.

    An unreadable reply is the model's own failure, so that case stays in and counts against it.
    """
    done = [(c, results[c["id"]]) for c in cases if c["id"] in results and not results[c["id"]]["failed"]]
    located = [any(is_near(f, c["bug_lines"]) for f in r["findings"]) for c, r in done]
    confirmed = [any(f.get("same_bug") for f in r["findings"]) for c, r in done]
    total = len(done)
    findings = sum(len(r["findings"]) for _, r in done)
    useful = sum(bool(f.get("same_bug")) for _, r in done for f in r["findings"])
    return {
        "cases": total,
        "not_reviewed": len(cases) - total,
        "bugs_located": sum(located),
        "located_by_luck": round(sum(luck(r, c["bug_lines"]) for c, r in done), 1),
        "bugs_confirmed": sum(confirmed),
        "confirmed_rate": round(sum(confirmed) / total, 3) if total else 0.0,
        "confirmed_rate_95": [round(x, 3) for x in interval(sum(confirmed), total)],
        "findings": findings,
        "findings_per_pr": round(findings / total, 2) if total else 0.0,
        "other_findings": findings - useful,
        "unreadable_parts": sum(r["unreadable"] for _, r in done),
        "tokens_in": sum(r["tokens_in"] for _, r in done),
        "tokens_out": sum(r["tokens_out"] for _, r in done),
        "median_seconds": round(median([r["seconds"] for _, r in done]), 1) if done else 0.0,
    }
