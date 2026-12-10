"""Parity benchmark: compare this toolkit's parsers with the ANTLR reference.

Two modes:

``python -m doris_grammar.parity --oracle <cmd> --limit 5000``
    Extract statements from a Doris checkout, parse them with the Python
    runtime and with the reference oracle (``tools/oracle/run.sh``) and report
    the acceptance matrix.

The oracle is a development tool; it needs ``java`` plus the ANTLR jars (see
``tools/oracle/run.sh``).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time

from .corpus import iter_doris_corpus


def collect(doris_root: str, limit: int, skip: int = 0) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for st in iter_doris_corpus(doris_root):
        if st.sql in seen:
            continue
        seen.add(st.sql)
        if len(seen) <= skip:
            continue
        out.append(st.sql)
        if len(out) >= limit:
            break
    return out


def run_oracle(oracle_cmd: list[str], statements: list[str], workdir: str) -> list[str]:
    from .encoding import escape

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        for s in statements:
            fh.write(escape(s) + "\n")
        path = fh.name
    try:
        res = subprocess.run(
            oracle_cmd + [path, "accept"],
            cwd=workdir,
            capture_output=True,
            text=True,
            check=True,
        )
        return [line.split("\t")[0] for line in res.stdout.splitlines()]
    finally:
        os.unlink(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="doris_grammar.parity")
    ap.add_argument("--doris-root", default=os.environ.get("DORIS_ROOT", ""))
    ap.add_argument("--oracle", default="bash tools/oracle/run.sh")
    ap.add_argument("--limit", type=int, default=3000)
    ap.add_argument("--skip", type=int, default=0, help="skip the first N unique statements")
    ap.add_argument("--root", default=".")
    ap.add_argument("--show", type=int, default=10)
    args = ap.parse_args(argv)

    sys.path.insert(0, os.path.join(args.root, "python"))
    import doris_parser as dp  # type: ignore

    statements = collect(args.doris_root, args.limit, args.skip)
    print(f"statements: {len(statements)}")
    if args.oracle:
        oracle = run_oracle(args.oracle.split(), statements, args.root)
    else:
        oracle = ["OK"] * len(statements)
    both_ok = both_fail = 0
    o_ok_w_fail: list[str] = []
    w_ok_o_fail: list[str] = []
    t0 = time.time()
    for sql, o in zip(statements, oracle):
        try:
            dp.parse(sql)
            ours = "OK"
        except dp.ParseError:
            ours = "FAIL"
        except RecursionError:
            ours = "CRASH"
        if o == "OK" and ours == "OK":
            both_ok += 1
        elif o == "OK":
            o_ok_w_fail.append(sql)
        elif ours == "OK":
            w_ok_o_fail.append(sql)
        else:
            both_fail += 1
    dt = time.time() - t0
    total = len(statements)
    print(
        f"both_ok={both_ok} both_fail={both_fail} "
        f"oracle_ok_we_fail={len(o_ok_w_fail)} we_ok_oracle_fail={len(w_ok_o_fail)}"
    )
    print(f"acceptance={both_ok / total:.2%}  parity={(total - len(o_ok_w_fail) - len(w_ok_o_fail)) / total:.2%}")
    print(f"python runtime: {dt:.2f}s total, {dt / max(total, 1) * 1000:.2f}ms/statement")
    for s in o_ok_w_fail[: args.show]:
        print(" * oracle accepts, we reject:", s.replace("\n", " ")[:150])
    for s in w_ok_o_fail[: args.show]:
        print(" + we accept, oracle rejects:", s.replace("\n", " ")[:150])
    return 0 if not o_ok_w_fail and not w_ok_o_fail else 1


if __name__ == "__main__":
    sys.exit(main())
