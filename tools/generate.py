#!/usr/bin/env python3
"""Regenerate all parse tables from the vendored Doris grammar.

    python3 tools/generate.py            # build all targets
    python3 tools/generate.py --langs py # only the Python tables

The generated files are checked in; this script needs only Python 3.
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from doris_grammar.__main__ import main  # noqa: E402

#: Commit of apache/doris the vendored grammar was taken from.
GRAMMAR_COMMIT = "9da919af700d94a4f152e9fb1b0ede5de716ddac"

if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv:
        argv = ["build"]
    if argv[0] == "build":
        argv += ["--root", ROOT, "--grammar-dir", os.path.join(ROOT, "grammar")]
        if "--commit" not in argv:
            argv += ["--commit", GRAMMAR_COMMIT]
    sys.exit(main(argv))
