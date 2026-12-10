#!/usr/bin/env python3
"""Coverage report: how much of the Doris regression suite parses, and why not.

    DORIS_ROOT=../doris python3 tools/coverage.py --limit 20000 --out docs/coverage.md

Writes a Markdown report comparing this implementation with the ANTLR
reference parser and grouping the statements both reject by leading keyword.
"""

from __future__ import annotations

import argparse
import collections
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

from doris_grammar.parity import collect, run_oracle  # noqa: E402


def leading_keyword(sql: str) -> str:
    for token in sql.strip().split():
        cleaned = token.strip("(`").upper()
        if cleaned:
            return cleaned
    return "?"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--doris-root", default=os.environ.get("DORIS_ROOT", ""))
    ap.add_argument("--limit", type=int, default=20000)
    ap.add_argument("--skip", type=int, default=0)
    ap.add_argument("--oracle", default="bash tools/oracle/run.sh")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)

    import doris_parser as dp  # type: ignore

    statements = collect(args.doris_root, args.limit, args.skip)
    print(f"statements: {len(statements)}")
    oracle = run_oracle(args.oracle.split(), statements, ROOT)

    both_ok = both_fail = 0
    we_fail: list[str] = []
    we_ok: list[str] = []
    rejects: collections.Counter = collections.Counter()
    for sql, o in zip(statements, oracle):
        try:
            dp.parse(sql)
            ours = True
        except dp.ParseError:
            ours = False
        except RecursionError:
            ours = False
        if o == "OK" and ours:
            both_ok += 1
        elif o != "OK" and not ours:
            both_fail += 1
            rejects[leading_keyword(sql)] += 1
        elif o == "OK":
            we_fail.append(sql)
        else:
            we_ok.append(sql)

    total = len(statements)
    lines = [
        "# Grammar coverage",
        "",
        f"Measured against {total} unique statements extracted from the Apache Doris",
        "regression suite (`regression-test/suites`) with `tools/coverage.py`.",
        "",
        "| outcome | count | share |",
        "| --- | ---: | ---: |",
        f"| accepted by this parser **and** the ANTLR reference | {both_ok} | {both_ok / total:.2%} |",
        f"| rejected by both | {both_fail} | {both_fail / total:.2%} |",
        f"| accepted here, rejected by the reference | {len(we_ok)} | {len(we_ok) / total:.2%} |",
        f"| accepted by the reference, rejected here | {len(we_fail)} | {len(we_fail) / total:.2%} |",
        "",
        "Statements rejected by both are outside the Nereids grammar: legacy FE",
        "commands (`ALTER SYSTEM`, `WARM UP`, `kill`, ...) and the regression",
        "framework's plan modifiers (`verbose`, `memo plan`, `physical plan`,",
        "`shape plan`, `analyzed plan`).  They are rejected identically by the",
        "reference ANTLR parser, so the table below documents grammar gaps rather",
        "than parser defects.  Grouped by leading keyword:",
        "",
        "| leading keyword | statements |",
        "| --- | ---: |",
    ]
    for kw, count in rejects.most_common(25):
        lines.append(f"| `{kw}` | {count} |")
    if we_fail:
        lines += ["", "## Reference accepts, we reject", ""]
        for sql in we_fail[:20]:
            lines.append(f"* `{sql.strip().splitlines()[0][:120]}`")
    if we_ok:
        lines += ["", "## We accept, reference rejects", ""]
        for sql in we_ok[:20]:
            lines.append(f"* `{sql.strip().splitlines()[0][:120]}`")
    report = "\n".join(lines) + "\n"
    print(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
