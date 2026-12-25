from __future__ import annotations

import pytest

from src.export import sanitize_cell


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("=cmd|' /C calc'!A0", "'=cmd|' /C calc'!A0"),
        ("+1", "'+1"),
        ("-1", "'-1"),
        ("@x", "'@x"),
        ("\tx", "'\tx"),
        ("\rx", "'\rx"),
        ("обычный текст", "обычный текст"),
        ("", ""),
        (None, ""),
        (5, 5),
    ],
)
def test_sanitize_cell(value, expected):
    assert sanitize_cell(value) == expected
