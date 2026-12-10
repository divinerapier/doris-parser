"""Command line entry point: ``python -m doris_grammar build``."""

from __future__ import annotations

import argparse
import os
import sys
import time

from .emit import build_ir, emit_go, emit_json, emit_python, emit_rust


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="doris_grammar", description="Doris grammar compiler")
    sub = ap.add_subparsers(dest="cmd", required=True)
    build = sub.add_parser("build", help="compile the vendored grammar into parse tables")
    build.add_argument("--grammar-dir", default="grammar")
    build.add_argument("--root", default=".", help="repository root")
    build.add_argument("--commit", default="", help="apache/doris commit the grammar came from")
    build.add_argument("--langs", default="py,go,rust,json")
    build.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "build":
        t0 = time.time()
        ir = build_ir(args.grammar_dir, args.commit)
        langs = [x.strip() for x in args.langs.split(",") if x.strip()]
        root = args.root
        if "json" in langs:
            emit_json(ir, os.path.join(root, "build", "doris.ir.json"))
        if "py" in langs:
            emit_python(ir, os.path.join(root, "python", "doris_parser", "_tables.py"))
        if "go" in langs:
            emit_go(ir, os.path.join(root, "go", "tables_gen.go"))
        if "rust" in langs:
            emit_rust(ir, os.path.join(root, "rust", "src", "tables_gen.rs"))
        if not args.quiet:
            lex = ir["lexer"]
            print(
                f"grammar: {len(ir['tokens']['names'])} tokens, "
                f"{len(ir['parser']['rule_names'])} parser rules, "
                f"{len(lex['variants'])} lexer variant(s), "
                f"{sum(len(v['accept']) for v in lex['variants'])} DFA states, "
                f"{len(ir['parser']['program']) // 3} VM instructions "
                f"({time.time() - t0:.2f}s)"
            )
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
