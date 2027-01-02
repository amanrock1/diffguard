from app.diff import number_patch, patch_lines, split_patch

BIG = "\n".join(
    ["@@ -10,40 +10,45 @@ def f():"]
    + [f" context {i}" if i % 3 else f"+added {i}" for i in range(30)]
    + ["-removed", "\\ No newline at end of file"]
    + ["@@ -100,3 +105,4 @@"]
    + [" a", "+b", " c"]
)


def numbered_lines(pieces):
    """Every numbered line from every piece, without the hunk headers."""
    lines = []
    for piece in pieces:
        text, _ = number_patch(piece)
        lines += [line for line in text.splitlines() if not line.startswith("@@")]
    return lines


def test_form_feed_does_not_shift_line_numbers():
    text, added = number_patch("@@ -1 +1,3 @@\n+a = 1\n+\x0c\n+b = 2\r\n")
    assert added == {1, 2, 3} and text.endswith("    3 +b = 2")
    assert patch_lines("a\x0cb\nc") == ["a\x0cb", "c"]


def test_small_patch_stays_whole():
    assert split_patch(BIG, 100_000) == [BIG]


def test_pieces_respect_the_limit_and_keep_line_numbers():
    pieces = split_patch(BIG, 120)
    assert len(pieces) > 3
    assert all(len(p) <= 120 for p in pieces)
    assert all(p.startswith("@@") for p in pieces)
    # Splitting must not change any line number or lose any added line.
    assert numbered_lines(pieces) == numbered_lines([BIG])
    added = set().union(*(number_patch(p)[1] for p in pieces))
    assert added == number_patch(BIG)[1]
