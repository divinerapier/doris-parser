"""The library's error hierarchy.

Every error raised by this package derives from :class:`DorisError`, so a
caller can catch the whole library with one ``except``::

    from doris_parser import DorisError

    try:
        parse_one(sql)
    except DorisError as exc:      # LexError, ParseError or RewriteError
        report(exc)

The concrete classes stay specific: :class:`~doris_parser.lexer.LexError`
(unrecognisable input), :class:`~doris_parser.parser.ParseError` (syntax /
expectation error with line, column and expected tokens) and
:class:`doris_parser.sql.RewriteError` (a rewrite that cannot be applied).
"""

from __future__ import annotations


class DorisError(Exception):
    """Base class of every error raised by this package."""
