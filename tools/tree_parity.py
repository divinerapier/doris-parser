#!/usr/bin/env python3
"""Compare parse *trees* with the ANTLR reference parser.

    DORIS_ROOT=../doris python3 tools/tree_parity.py --limit 1000

Acceptance parity (``tools/parity.py``) says both parsers agree on *whether* a
statement parses; this tool checks that they also build the same tree: the
reference prints rule names via a custom TreePrinter, this implementation
prints ``sexpr(include_alt=False)``.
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--doris-root", default=os.environ.get("DORIS_ROOT", ""))
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--skip", type=int, default=0)
    ap.add_argument("--oracle", default="bash tools/oracle/run.sh")
    ap.add_argument("--show", type=int, default=8)
    args = ap.parse_args(argv)

    import doris_parser as dp  # type: ignore

    statements = collect(args.doris_root, args.limit, args.skip)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        for s in statements:
            fh.write(escape(s) + "\n")
        path = fh.name
    res = subprocess.run(
        args.oracle.split() + [path, "tree"], cwd=ROOT, capture_output=True, text=True
    )
    os.unlink(path)
    lines = res.stdout.splitlines()

    same = differ = skipped = 0
    examples: list[tuple[str, str, str]] = []
    for sql, line in zip(statements, lines):
        if not line.startswith("OK\t"):
            skipped += 1
            continue
        expected = line[3:]
        try:
            ours = dp.parse(sql).sexpr(include_alt=False)
        except dp.ParseError:
            skipped += 1
            continue
        if ours == expected:
            same += 1
        else:
            differ += 1
            if len(examples) < args.show:
                examples.append((sql, expected, ours))
    total = same + differ
    print(f"trees compared: {total} (identical {same}, different {differ}), skipped {skipped}")
    if total:
        print(f"tree agreement: {same / total:.2%}")
    for sql, expected, ours in examples:
        print("---", sql.replace("\n", " ")[:110])
        limit = min(len(expected), len(ours))
        pos = next((i for i in range(limit) if expected[i] != ours[i]), limit)
        print("  antlr:", expected[max(0, pos - 60) : pos + 60])
        print("  ours :", ours[max(0, pos - 60) : pos + 60])
    return 0


if __name__ == "__main__":
    sys.exit(main())
