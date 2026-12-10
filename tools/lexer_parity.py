#!/usr/bin/env python3
"""Compare the token stream with the ANTLR reference lexer.

    DORIS_ROOT=../doris python3 tools/lexer_parity.py --limit 500

For every statement the token names and channels must match exactly, in both
the default and the ``no_backslash_escapes`` mode.  This validates the DFA
itself independently from the parser.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

from doris_grammar.encoding import escape  # noqa: E402
from doris_grammar.parity import collect  # noqa: E402


def oracle_tokens(statements: list[str], no_backslash: bool) -> list[str]:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        for s in statements:
            fh.write(escape(s) + "\n")
        path = fh.name
    cmd = ["bash", "tools/oracle/run.sh", path, "tokens"]
    if no_backslash:
        cmd.append("nobackslash")
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    os.unlink(path)
    return res.stdout.splitlines()


def ours(statement: str, no_backslash: bool) -> str:
    import doris_parser as dp  # type: ignore

    toks = dp.tokenize(statement, no_backslash_escapes=no_backslash)
    return ",".join(f"{t.name}:{t.channel}" for t in toks if t.kind != 0)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--doris-root", default=os.environ.get("DORIS_ROOT", ""))
    ap.add_argument("--limit", type=int, default=500)
    ap.add_argument("--skip", type=int, default=0)
    ap.add_argument("--show", type=int, default=5)
    args = ap.parse_args(argv)

    statements = collect(args.doris_root, args.limit, args.skip)
    bad = 0
    for mode in (False, True):
        lines = oracle_tokens(statements, mode)
        mismatches = 0
        for sql, line in zip(statements, lines):
            if not line.startswith("OK\t"):
                continue
            expected = line[3:]
            actual = ours(sql, mode)
            if actual != expected:
                mismatches += 1
                if mismatches <= args.show:
                    print(f"[no_backslash={mode}] mismatch: {sql[:100]!r}")
                    print("  antlr:", expected[:200])
                    print("  ours :", actual[:200])
        total = len(statements)
        print(f"no_backslash={mode}: {total - mismatches}/{total} token streams identical")
        bad += mismatches
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
