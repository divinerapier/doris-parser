"""Official Doris test-case extraction and baseline generation.

Two official sources are supported:

``fe``
    SQL literals embedded in the Apache Doris **FE parser unit tests**
    (``fe/fe-core/src/test/java/org/apache/doris/nereids/**``).  These are the
    test cases the official Nereids parser itself is tested with: some expect a
    successful parse, some expect a syntax error.

``regression``
    Statements executed by the Doris end-to-end regression suite
    (``regression-test/suites/**/*.groovy``).  This is real SQL written by
    Doris developers, but it mixes the Nereids dialect with legacy FE
    statements and test-framework modifiers (``verbose``, ``memo plan``, ...).
    The ANTLR reference decides what "correct" means for each statement.

Usage::

    DORIS_ROOT=../doris python3 tools/official_cases.py build --source fe
    DORIS_ROOT=../doris python3 tools/official_cases.py build --source all
    python3 tools/official_cases.py baseline --source fe        # needs java

``build`` writes ``testdata/official/<source>-cases.txt`` (escaped statements,
one per line) and ``testdata/official/<source>-provenance.jsonl``.
``baseline`` runs the ANTLR reference oracle and writes
``testdata/official/<source>-expected.txt``: ``OK<TAB><tree>`` or ``FAIL``.
Regression statements use a tree digest instead of the full tree (the corpus
is far too large for full trees), produced by :func:`fnv1a64`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))

from doris_grammar.corpus import iter_doris_corpus  # noqa: E402
from doris_grammar.encoding import escape  # noqa: E402

SQL_KEYWORDS = {
    "select", "insert", "update", "delete", "create", "alter", "drop", "show",
    "set", "use", "explain", "analyze", "with", "values", "load", "export",
    "copy", "truncate", "merge", "call", "grant", "revoke", "begin", "commit",
    "rollback", "admin", "desc", "describe", "kill", "recover", "refresh",
    "pause", "resume", "stop", "start", "switch", "backup", "restore",
    "install", "uninstall", "warm", "cancel", "sync", "clean", "lock",
    "unlock", "unset", "build", "help", "execute", "prepare",
}

FE_TEST_ROOT = "fe/fe-core/src/test/java/org/apache/doris/nereids"


class ExtractionError(Exception):
    pass


# --------------------------------------------------------------------------
# Java literal scanning
# --------------------------------------------------------------------------


def _skip_ws_comments(src: str, i: int) -> int:
    n = len(src)
    while i < n:
        c = src[i]
        if c in " \t\r\n":
            i += 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j + 1
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            break
    return i


def _read_string(src: str, i: int) -> tuple[str, int] | None:
    """Read one Java string literal starting at ``src[i] == '"'``."""
    n = len(src)
    # text blocks: """ ... """
    if src.startswith('"""', i):
        j = src.find('"""', i + 3)
        if j < 0:
            return None
        return _unescape_java(src[i + 3 : j], text_block=True), j + 3
    if i >= n or src[i] != '"':
        return None
    j = i + 1
    out: list[str] = []
    while j < n:
        c = src[j]
        if c == "\\":
            out.append(src[j : j + 2])
            j += 2
            continue
        if c == '"':
            return _unescape_java("".join(out)), j + 1
        if c == "\n":
            return None  # invalid Java literal
        out.append(c)
        j += 1
    return None


def _unescape_java(raw: str, text_block: bool = False) -> str:
    out: list[str] = []
    i = 0
    n = len(raw)
    if text_block:
        raw = raw.lstrip("\r\n")
        raw = re.sub(r"\\(?:\r\n|\n|\r)", "", raw)
    while i < n:
        c = raw[i]
        if c != "\\" or i + 1 >= n:
            out.append(c)
            i += 1
            continue
        e = raw[i + 1]
        simple = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f",
                  '"': '"', "'": "'", "\\": "\\", "s": " "}
        if e in simple:
            out.append(simple[e])
            i += 2
        elif e == "u":
            j = i + 2
            while j < n and raw[j] == "u":
                j += 1
            hexs = raw[j : j + 4]
            if len(hexs) == 4 and re.fullmatch(r"[0-9a-fA-F]{4}", hexs):
                out.append(chr(int(hexs, 16)))
                i = j + 4
            else:
                out.append(e)
                i += 2
        elif e in "01234567":
            j = i + 1
            digits = ""
            while j < n and len(digits) < 3 and raw[j] in "01234567":
                digits += raw[j]
                j += 1
            out.append(chr(int(digits, 8)))
            i = j
        else:
            out.append(e)
            i += 2
    return "".join(out)


def _looks_like_sql(text: str) -> bool:
    t = text.strip()
    if not t or len(t) < 6:
        return False
    first = t.split(None, 1)[0].lower().strip("(`\"'")
    first = first.rstrip(";")
    return first in SQL_KEYWORDS


def extract_java_sql(path: str) -> list[tuple[str, int]]:
    """Extract SQL-looking string expressions (with ``+`` concatenation)."""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        src = fh.read()
    out: list[tuple[str, int]] = []
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        if c == "/" and src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if c == "/" and src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c == "'":
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == "'":
                    i += 1
                    break
                i += 1
            continue
        if c == '"':
            line = src.count("\n", 0, i) + 1
            first = _read_string(src, i)
            if first is None:
                i += 1
                continue
            parts = [first[0]]
            j = first[1]
            while True:
                k = _skip_ws_comments(src, j)
                if k < n and src[k] == "+":
                    k = _skip_ws_comments(src, k + 1)
                    if k < n and src[k] == '"':
                        nxt = _read_string(src, k)
                        if nxt is None:
                            break
                        parts.append(nxt[0])
                        j = nxt[1]
                        continue
                break
            text = "".join(parts)
            if _looks_like_sql(text):
                out.append((text.strip(), line))
            i = j
            continue
        i += 1
    return out


# --------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------


def collect_fe(doris_root: str) -> tuple[list[str], list[dict]]:
    base = os.path.join(doris_root, FE_TEST_ROOT)
    if not os.path.isdir(base):
        raise ExtractionError(f"FE test tree not found: {base}")
    seen: dict[str, dict] = {}
    for dirpath, _dirs, files in os.walk(base):
        for fn in sorted(files):
            if not fn.endswith(".java"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, doris_root)
            for sql, line in extract_java_sql(path):
                if sql not in seen:
                    seen[sql] = {"file": rel, "line": line}
    cases = list(seen.keys())
    provenance = [seen[s] for s in cases]
    return cases, provenance


def collect_regression(doris_root: str) -> tuple[list[str], list[dict]]:
    seen: dict[str, dict] = {}
    for st in iter_doris_corpus(doris_root):
        if st.sql not in seen:
            seen[st.sql] = {"file": st.suite, "line": st.line}
    cases = list(seen.keys())
    provenance = [seen[s] for s in cases]
    return cases, provenance


# --------------------------------------------------------------------------
# Baseline via the ANTLR reference
# --------------------------------------------------------------------------


def fnv1a64(text: str) -> str:
    h = 0xCBF29CE484222325
    for byte in text.encode("utf-8"):
        h ^= byte
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


def oracle_trees(oracle_cmd: list[str], cases: list[str]) -> list[str | None]:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        for sql in cases:
            fh.write(escape(sql) + "\n")
        path = fh.name
    try:
        res = subprocess.run(
            oracle_cmd + [path, "tree"], cwd=ROOT, capture_output=True, text=True
        )
        lines = res.stdout.splitlines()
    finally:
        os.unlink(path)
    out: list[str | None] = []
    for line in lines:
        out.append(line[3:] if line.startswith("OK\t") else None)
    if len(out) < len(cases):
        out.extend([None] * (len(cases) - len(out)))
    return out


def write_cases(source: str, cases: list[str], provenance: list[dict], outdir: str) -> dict:
    os.makedirs(outdir, exist_ok=True)
    cases_path = os.path.join(outdir, f"{source}-cases.txt")
    prov_path = os.path.join(outdir, f"{source}-provenance.jsonl")
    with open(cases_path, "w", encoding="utf-8") as fh:
        for sql in cases:
            fh.write(escape(sql) + "\n")
    with open(prov_path, "w", encoding="utf-8") as fh:
        for p in provenance:
            fh.write(json.dumps(p, ensure_ascii=False) + "\n")
    return {
        "source": source,
        "cases": len(cases),
        "cases_file": os.path.relpath(cases_path, ROOT),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "baseline", "stats"])
    ap.add_argument("--doris-root", default=os.environ.get("DORIS_ROOT", ""))
    ap.add_argument("--source", default="fe", choices=["fe", "regression", "all"])
    ap.add_argument("--outdir", default=os.path.join(ROOT, "testdata", "official"))
    ap.add_argument("--oracle", default="bash tools/oracle/run.sh")
    ap.add_argument("--digest", action="store_true", help="store tree digests instead of full trees")
    args = ap.parse_args(argv)

    if not args.doris_root:
        ap.error("--doris-root or DORIS_ROOT is required")
    sources = ["fe", "regression"] if args.source == "all" else [args.source]

    manifest_path = os.path.join(args.outdir, "manifest.json")
    manifest: dict = {}
    if os.path.exists(manifest_path):
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)

    for source in sources:
        if source == "fe":
            cases, prov = collect_fe(args.doris_root)
            digest = False
        else:
            cases, prov = collect_regression(args.doris_root)
            digest = True
        info = write_cases(source, cases, prov, args.outdir)
        if args.cmd == "build":
            print(f"{source}: {len(cases)} cases -> {info['cases_file']}")
            manifest[source] = info
            continue
        # baseline
        trees = oracle_trees(args.oracle.split(), cases)
        expected_path = os.path.join(args.outdir, f"{source}-expected.txt")
        accepted = 0
        with open(expected_path, "w", encoding="utf-8") as fh:
            for tree in trees:
                if tree is None:
                    fh.write("FAIL\n")
                else:
                    accepted += 1
                    fh.write("OK\t" + (fnv1a64(tree) if digest else tree) + "\n")
        info["expected_file"] = os.path.relpath(expected_path, ROOT)
        info["accepted"] = accepted
        info["rejected"] = len(cases) - accepted
        info["tree_format"] = "digest" if digest else "full"
        print(
            f"{source}: {len(cases)} cases, accepted {accepted}, rejected {len(cases) - accepted} "
            f"-> {expected_path}"
        )
        manifest[source] = info

    if args.cmd in ("build", "baseline"):
        os.makedirs(args.outdir, exist_ok=True)
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
