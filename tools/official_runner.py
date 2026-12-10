#!/usr/bin/env python3
"""Run the official Doris test corpus through all three runtimes.

The corpus lives in ``testdata/official`` (see ``tools/official_cases.py``):

``<source>-cases.txt``
    Escaped statements, one per line.
``<source>-expected.txt``
    One verdict per line, produced by the ANTLR reference: ``FAIL`` or
    ``OK<TAB><tree>`` (``fe``) / ``OK<TAB><tree-digest>`` (``regression``).

Usage::

    python3 tools/official_runner.py --source fe
    python3 tools/official_runner.py --source regression --json build/official/results.json

A case passes when the runtime matches the reference verdict *and* tree; the
report also counts cases where the three runtimes disagree with each other,
which is a failure even when one of them is right.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

from doris_grammar.encoding import unescape  # noqa: E402
from official_cases import fnv1a64  # noqa: E402

DEFAULT_OUTDIR = os.path.join(ROOT, "testdata", "official")


def load_manifest(outdir: str) -> dict:
    path = os.path.join(outdir, "manifest.json")
    if not os.path.exists(path):
        raise SystemExit(f"missing {path}; run tools/official_cases.py build")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_corpus(source: str, outdir: str) -> tuple[list[str], list[str], bool]:
    cases_path = os.path.join(outdir, f"{source}-cases.txt")
    expected_path = os.path.join(outdir, f"{source}-expected.txt")
    if not os.path.exists(cases_path) or not os.path.exists(expected_path):
        raise SystemExit(f"missing corpus for {source!r}; run tools/official_cases.py build")
    with open(cases_path, encoding="utf-8") as fh:
        cases = [unescape(line.rstrip("\n")) for line in fh]
    with open(expected_path, encoding="utf-8") as fh:
        expected = [line.rstrip("\n") for line in fh]
    if len(cases) != len(expected):
        raise SystemExit(f"{cases_path} and {expected_path} are not aligned")
    manifest = load_manifest(outdir)
    digest = manifest.get(source, {}).get("tree_format") == "digest"
    return cases, expected, digest


def normalize_fail(line: str) -> str:
    """Keep the verdict, drop the (language specific) error message."""
    return "FAIL" if line.startswith("FAIL") else line


def normalize_tree(tree: str, digest: bool) -> str:
    return "OK\t" + (fnv1a64(tree) if digest else tree)


def build_go() -> str:
    out = os.path.join(ROOT, "build", "official", "dorisparser")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    env = dict(os.environ, GOCACHE=os.environ.get("GOCACHE", "/tmp/dorisparser-gocache"))
    res = subprocess.run(
        ["go", "build", "-p=1", "-o", out, "./cmd/dorisparser"],
        cwd=os.path.join(ROOT, "go"),
        capture_output=True,
        text=True,
        env=env,
    )
    if res.returncode != 0:
        raise SystemExit(f"go build failed: {res.stderr[:600]}")
    return out


def build_rust() -> str:
    res = subprocess.run(
        ["cargo", "build", "--quiet", "--example", "parse"],
        cwd=os.path.join(ROOT, "rust"),
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise SystemExit(f"cargo build failed: {res.stderr[:600]}")
    return os.path.join(ROOT, "rust", "target", "debug", "examples", "parse")


def run_batch(cmd: list[str], cases_path: str) -> list[str]:
    with open(cases_path, encoding="utf-8") as fh:
        data = fh.read()
    res = subprocess.run(cmd, input=data, capture_output=True, text=True, cwd=ROOT)
    if res.returncode != 0:
        raise SystemExit(f"{' '.join(cmd)} failed: {res.stderr[:600]}")
    return res.stdout.splitlines()


def evaluate(
    name: str,
    verdicts: list[str],
    cases: list[str],
    expected: list[str],
    digest: bool,
) -> dict:
    started = time.time()
    failures: list[dict] = []
    for index, verdict in enumerate(verdicts):
        if verdict == expected[index]:
            continue
        failures.append(
            {
                "index": index,
                "sql": cases[index][:400],
                "expected": expected[index][:300],
                "got": verdict[:300],
            }
        )
    return {
        "language": name,
        "total": len(verdicts),
        "passed": len(verdicts) - len(failures),
        "failed": len(failures),
        "seconds": round(time.time() - started, 3),
        "failures": failures[:40],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="fe")
    ap.add_argument("--outdir", default=DEFAULT_OUTDIR)
    ap.add_argument("--json", default="")
    ap.add_argument("--skip-build", action="store_true")
    args = ap.parse_args(argv)

    cases, expected, digest = load_corpus(args.source, args.outdir)
    cases_path = os.path.join(args.outdir, f"{args.source}-cases.txt")

    import doris_parser as dp  # type: ignore

    started = time.time()
    py_verdicts: list[str] = []
    for sql in cases:
        try:
            py_verdicts.append(normalize_tree(dp.parse(sql).sexpr(include_alt=False), digest))
        except dp.ParseError:
            py_verdicts.append("FAIL")
    py_seconds = round(time.time() - started, 3)

    results = [evaluate("python", py_verdicts, cases, expected, digest)]
    results[0]["seconds"] = py_seconds

    go_bin = (
        os.path.join(ROOT, "build", "official", "dorisparser") if args.skip_build else build_go()
    )
    rust_bin = (
        os.path.join(ROOT, "rust", "target", "debug", "examples", "parse")
        if args.skip_build
        else build_rust()
    )

    for name, cmd in (("go", [go_bin, "-batch"]), ("rust", [rust_bin, "--batch"])):
        t0 = time.time()
        lines = run_batch(cmd, cases_path)
        if len(lines) != len(cases):
            raise SystemExit(f"{name} produced {len(lines)} lines for {len(cases)} cases")
        verdicts: list[str] = []
        for line in lines:
            if line.startswith("FAIL"):
                verdicts.append("FAIL")
            else:
                tree = line[3:] if line.startswith("OK\t") else line
                verdicts.append(normalize_tree(tree, digest))
        entry = evaluate(name, verdicts, cases, expected, digest)
        entry["seconds"] = round(time.time() - t0, 3)
        results.append(entry)

    # three-way consistency
    failed_masks = [
        {f["index"] for f in entry["failures"]} for entry in results
    ]
    inconsistent = 0
    for index in range(len(cases)):
        states = {index in mask for mask in failed_masks}
        if len(states) > 1:
            inconsistent += 1

    report = {
        "source": args.source,
        "cases": len(cases),
        "tree_format": "digest" if digest else "full",
        "languages": results,
        "inconsistent": inconsistent,
    }
    print(f"source={args.source} cases={len(cases)} ({report['tree_format']} trees)")
    for entry in results:
        print(
            f"  {entry['language']:8s} {entry['passed']}/{entry['total']} passed, "
            f"{entry['failed']} failed, {entry['seconds']}s"
        )
    print(f"  three-way inconsistent: {inconsistent}")
    if args.json:
        os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        print(f"  wrote {args.json}")
    return 1 if inconsistent or any(entry["failed"] for entry in results) else 0


if __name__ == "__main__":
    sys.exit(main())
