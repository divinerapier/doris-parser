"""Line oriented escaping used by the fixture and oracle files.

Statements are stored one per line with ``\\``, ``\\n``, ``\\r`` and ``\\t``
escaped so that both the fixtures and the Java oracle can stay line based.
"""

from __future__ import annotations

_UNESCAPE = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\"}


def escape(sql: str) -> str:
    """Escape a statement so it fits on one line."""
    return (
        sql.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def unescape(escaped: str) -> str:
    """Inverse of :func:`escape`."""
    out: list[str] = []
    i = 0
    n = len(escaped)
    while i < n:
        ch = escaped[i]
        if ch == "\\" and i + 1 < n:
            out.append(_UNESCAPE.get(escaped[i + 1], escaped[i + 1]))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)
