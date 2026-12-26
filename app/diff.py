import re

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def number_patch(patch: str) -> tuple[str, set[int]]:
    """Prefix each line with its line number in the new file.

    Returns the numbered text and the set of added line numbers.
    GitHub only accepts inline comments on lines that are part of the diff.
    """
    out, added, line = [], set(), 0
    for raw in patch.splitlines():
        match = HUNK.match(raw)
        if match:
            line = int(match.group(1))
            out.append(raw)
        elif raw.startswith("-"):
            out.append(f"      {raw}")
        elif raw.startswith("\\"):
            continue
        else:
            if raw.startswith("+"):
                added.add(line)
            out.append(f"{line:>5} {raw}")
            line += 1
    return "\n".join(out), added
