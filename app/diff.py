import re

HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def patch_lines(patch: str) -> list[str]:
    """Split on newlines only. str.splitlines also splits on form feeds and other rare
    characters that Python source may contain, which would shift every later line number."""
    return [line.removesuffix("\r") for line in patch.removesuffix("\n").split("\n")]


def number_patch(patch: str) -> tuple[str, set[int]]:
    """Prefix each line with its line number in the new file.

    Returns the numbered text and the set of added line numbers.
    GitHub only accepts inline comments on lines that are part of the diff.
    """
    out, added, line = [], set(), 0
    for raw in patch_lines(patch):
        match = HUNK.match(raw)
        if match:
            line = int(match.group(2))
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


def split_patch(patch: str, max_chars: int) -> list[str]:
    """Split a patch into pieces of about max_chars, so a large diff fits in one LLM request.

    If a hunk is cut in the middle, the next piece starts with a new hunk header
    giving the current line numbers, so number_patch still numbers it correctly.
    """
    pieces, current, size = [], [], 0
    old = new = 0
    for raw in patch_lines(patch):
        match = HUNK.match(raw)
        if match:
            old, new = int(match.group(1)), int(match.group(2))
        length = len(raw) + 7  # the newline, and the line number number_patch adds
        if len(current) > 1 and size + length > max_chars:  # never a header alone
            pieces.append("\n".join(current))
            current, size = [], 0
            if not match:
                header = f"@@ -{old} +{new} @@"
                current, size = [header], len(header) + 7
        current.append(raw)
        size += length
        if match or raw.startswith("\\"):
            continue
        if raw.startswith("+"):
            new += 1
        elif raw.startswith("-"):
            old += 1
        else:
            old += 1
            new += 1
    if current:
        pieces.append("\n".join(current))
    return pieces
