"""Command line interface: ``python -m doris_parser``.

    python -m doris_parser parse "select 1"
    python -m doris_parser parse --rule expression --json "a + f(b)"
    python -m doris_parser tokenize "select 1 -- hi"

SQL may also be piped on stdin (``echo "select 1" | python -m doris_parser``).
"""

from __future__ import annotations

import argparse
import json
import sys

from . import ParseError, parse, tokenize
from . import __version__


def _read_sql(args) -> str:
    if args.sql:
        return " ".join(args.sql)
    return sys.stdin.read()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="doris_parser", description="Doris SQL parser")
    ap.add_argument(
        "--version", action="version", version=f"doris-parser {__version__}"
    )
    sub = ap.add_subparsers(dest="cmd")

    p_parse = sub.add_parser("parse", help="parse SQL and print the tree")
    p_parse.add_argument("sql", nargs="*")
    p_parse.add_argument("--rule", default="multiStatements")
    p_parse.add_argument(
        "--json", action="store_true", help="print JSON instead of s-expression"
    )
    p_parse.add_argument(
        "--ansi", action="store_true", help="enable the ansiSQLSyntax option"
    )
    p_parse.add_argument("--no-backslash-escapes", action="store_true")
    p_parse.add_argument("--case-sensitive", action="store_true")

    p_tok = sub.add_parser("tokenize", help="print the token stream")
    p_tok.add_argument("sql", nargs="*")
    p_tok.add_argument(
        "--all", action="store_true", help="include hidden channel tokens"
    )
    p_tok.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    if args.cmd is None:
        ap.print_help()
        return 2
    sql = _read_sql(args)
    try:
        if args.cmd == "parse":
            tree = parse(
                sql,
                args.rule,
                ansi_sql_syntax=args.ansi,
                no_backslash_escapes=args.no_backslash_escapes,
                case_sensitive=args.case_sensitive,
            )
            if args.json:
                print(json.dumps(tree.to_dict(), indent=2, ensure_ascii=False))
            else:
                print(tree.sexpr())
            return 0
        toks = tokenize(
            sql,
            no_backslash_escapes=getattr(args, "no_backslash_escapes", False),
            case_sensitive=getattr(args, "case_sensitive", False),
            include_hidden=args.all,
        )
        if args.json:
            print(
                json.dumps(
                    [
                        {
                            "kind": t.kind,
                            "name": t.name,
                            "text": t.text,
                            "line": t.line,
                            "column": t.column,
                            "channel": t.channel,
                        }
                        for t in toks
                    ],
                    indent=2,
                    ensure_ascii=False,
                )
            )
        else:
            for t in toks:
                print(f"{t.line}:{t.column}\t{t.name}\t{t.text!r}\tchannel={t.channel}")
        return 0
    except ParseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
