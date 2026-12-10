"""Parsing options shared by every high-level entry point."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Options:
    """Options accepted by the high-level entry points."""

    ansi_sql_syntax: bool = False
    no_backslash_escapes: bool = False
    case_sensitive: bool = False
