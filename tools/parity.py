#!/usr/bin/env python3
"""Compare this toolkit's parser with the ANTLR reference on real Doris SQL.

    DORIS_ROOT=../doris python3 tools/parity.py --limit 5000

Requires java and the ANTLR jars used by tools/oracle/run.sh.
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from doris_grammar.parity import main  # noqa: E402

if __name__ == "__main__":
    argv = [a for a in sys.argv[1:]]
    if "--root" not in argv:
        argv += ["--root", ROOT]
    if "--doris-root" not in argv and os.environ.get("DORIS_ROOT"):
        argv += ["--doris-root", os.environ["DORIS_ROOT"]]
    sys.exit(main(argv))
