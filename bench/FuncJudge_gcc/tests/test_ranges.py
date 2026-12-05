"""Fixed-input tests for the grader's range arithmetic and extent scoring.

Run: python3 tooleval/grader/test_ranges.py   (also collected by pytest)
No lab data needed.
"""
from __future__ import annotations

import sys
from pathlib import Path

from funcjudge_gcc.score import _extent  # noqa: E402
from funcjudge_gcc.truth import contains, intersect, merge, size, subtract  # noqa: E402


def test_merge_and_size():
    assert merge([(5, 7), (1, 3), (3, 5)]) == [(1, 7)]          # touching ranges join
    assert merge([(1, 3), (4, 6)]) == [(1, 3), (4, 6)]          # a one-byte gap stays a gap
    assert merge([(2, 2), (9, 4)]) == []                        # empty and inverted ranges vanish
    assert size([(0, 4), (2, 6)]) == 6
    assert size([(10, 11)]) == 1                                # a one-byte function is one byte


def test_intersect_subtract_contains():
    a, b = [(0, 10), (20, 30)], [(5, 25)]
    assert intersect(a, b) == [(5, 10), (20, 25)]
    assert subtract(a, b) == [(0, 5), (25, 30)]
    assert subtract(b, a) == [(10, 20)]
    assert subtract([(0, 10)], [(0, 10)]) == []
    assert contains(a, 9) and not contains(a, 10) and contains(a, 20)   # ends are exclusive


def test_extent_exact_and_one_byte():
    e = _extent([(100, 101)], [(100, 101)], [], [])
    assert e["exact"] and e["tool_bytes"] == 1 and e["missing"] == 0 and e["extra"] == 0
    # The mistake this grader must never make: an inclusive end read as exclusive loses the byte.
    e = _extent([(100, 101)], [(100, 100)], [], [])
    assert not e["exact"] and e["missing"] == 1 and e["tool_bytes"] == 0
    # ... and an exclusive end read as inclusive adds one.
    e = _extent([(100, 101)], [(100, 102)], [(101, 110)], [])
    assert not e["exact"] and e["extra"] == 1 and e["extra_in_other_function"] == 1


def test_extent_padding():
    truth, tool = [(0, 32)], [(0, 12), (16, 32)]                # the tool leaves out bytes 12..15
    all_padding = _extent(truth, tool, [], [(12, 16)])
    assert not all_padding["exact"] and all_padding["exact_ignoring_padding"]
    assert all_padding["missing"] == 4 and all_padding["missing_padding"] == 4
    half_padding = _extent(truth, tool, [], [(12, 14)])
    assert not half_padding["exact_ignoring_padding"] and half_padding["missing_padding"] == 2
    # Padding never excuses bytes the tool adds.
    extra = _extent(truth, [(0, 12), (16, 40)], [], [(12, 16)])
    assert not extra["exact_ignoring_padding"] and extra["extra"] == 8


def test_split_function():
    truth = [(0x401070, 0x401078), (0x401510, 0x4017f8)]        # cold part first, as in the lab
    assert _extent(truth, [(0x401510, 0x4017f8), (0x401070, 0x401078)], [], [])["exact"]
    e = _extent(truth, [(0x401510, 0x4017f8)], [], [])
    assert not e["exact"] and e["missing"] == 8


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
