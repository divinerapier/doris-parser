#!/usr/bin/env python3
"""Single-source version management for doris-parser.

Authority: repository-root ``VERSION`` (one line, semver ``X.Y.Z``).

Synced consumers:
  - ``python/pyproject.toml``              → ``version = "X.Y.Z"``
  - ``python/doris_parser/__init__.py``    → ``__version__ = "X.Y.Z"``
  - ``rust/Cargo.toml``                    → ``version = "X.Y.Z"``

Go has no package version field; consumers use prefixed tags ``go/vX.Y.Z``.
Python / Rust release tags are ``python/vX.Y.Z`` and ``rust/vX.Y.Z``.

Subcommands:
  check   verify pyproject / ``__version__`` / Cargo match VERSION; optionally
          verify a release tag
  sync    rewrite pyproject / ``__version__`` / Cargo from VERSION
  bump    bump VERSION (major|minor|patch) then sync
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
VERSION_FILE = ROOT / "VERSION"
PYPROJECT = ROOT / "python" / "pyproject.toml"
PY_INIT = ROOT / "python" / "doris_parser" / "__init__.py"
CARGO = ROOT / "rust" / "Cargo.toml"

SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
# First unquoted assignment under [project] / [package] — keep simple and robust.
PY_VERSION_RE = re.compile(
    r'(?m)^(version\s*=\s*")(\d+\.\d+\.\d+)("\s*)$'
)
PY_INIT_VERSION_RE = re.compile(
    r'(?m)^(__version__\s*=\s*")(\d+\.\d+\.\d+)("\s*)$'
)
CARGO_VERSION_RE = re.compile(
    r'(?m)^(version\s*=\s*")(\d+\.\d+\.\d+)("\s*)$'
)
TAG_RE = re.compile(r"^(go|python|rust)/v(\d+\.\d+\.\d+)$")


def read_version() -> str:
    if not VERSION_FILE.is_file():
        raise SystemExit(f"missing authority file: {VERSION_FILE}")
    text = VERSION_FILE.read_text(encoding="utf-8").strip()
    if not text or text.startswith("#"):
        raise SystemExit(f"VERSION is empty: {VERSION_FILE}")
    # Allow a trailing comment on the same line.
    ver = text.split("#", 1)[0].strip()
    if not SEMVER_RE.match(ver):
        raise SystemExit(f"VERSION must be X.Y.Z, got {ver!r}")
    return ver


def write_version(ver: str) -> None:
    if not SEMVER_RE.match(ver):
        raise SystemExit(f"refusing non-semver version: {ver!r}")
    VERSION_FILE.write_text(ver + "\n", encoding="utf-8")


def _extract_toml_version(path: Path, pattern: re.Pattern[str], label: str) -> str:
    if not path.is_file():
        raise SystemExit(f"missing {label}: {path}")
    text = path.read_text(encoding="utf-8")
    m = pattern.search(text)
    if not m:
        raise SystemExit(f"no version = \"X.Y.Z\" in {path}")
    return m.group(2)


def _replace_toml_version(path: Path, pattern: re.Pattern[str], ver: str, label: str) -> bool:
    """Rewrite version field. Returns True if the file changed."""
    if not path.is_file():
        raise SystemExit(f"missing {label}: {path}")
    text = path.read_text(encoding="utf-8")
    new_text, n = pattern.subn(rf'\g<1>{ver}\g<3>', text, count=1)
    if n != 1:
        raise SystemExit(f"could not update version in {path}")
    if new_text == text:
        return False
    path.write_text(new_text, encoding="utf-8")
    return True


def python_version() -> str:
    return _extract_toml_version(PYPROJECT, PY_VERSION_RE, "python/pyproject.toml")


def python_init_version() -> str:
    return _extract_toml_version(
        PY_INIT, PY_INIT_VERSION_RE, "python/doris_parser/__init__.py"
    )


def rust_version() -> str:
    return _extract_toml_version(CARGO, CARGO_VERSION_RE, "rust/Cargo.toml")


def sync(ver: str | None = None) -> list[str]:
    ver = ver or read_version()
    changed: list[str] = []
    if _replace_toml_version(PYPROJECT, PY_VERSION_RE, ver, "python/pyproject.toml"):
        changed.append("python/pyproject.toml")
    if _replace_toml_version(
        PY_INIT, PY_INIT_VERSION_RE, ver, "python/doris_parser/__init__.py"
    ):
        changed.append("python/doris_parser/__init__.py")
    if _replace_toml_version(CARGO, CARGO_VERSION_RE, ver, "rust/Cargo.toml"):
        changed.append("rust/Cargo.toml")
    return changed


def parse_release_tag(tag: str) -> tuple[str, str]:
    m = TAG_RE.match(tag.strip())
    if not m:
        raise SystemExit(
            f"unsupported release tag {tag!r}; expected go/vX.Y.Z, "
            "python/vX.Y.Z, or rust/vX.Y.Z"
        )
    return m.group(1), m.group(2)


def detect_ci_tag() -> str | None:
    """Pick up a release tag from GitHub Actions env when present."""
    if os.environ.get("GITHUB_REF_TYPE") == "tag":
        name = os.environ.get("GITHUB_REF_NAME", "").strip()
        if TAG_RE.match(name):
            return name
    ref = os.environ.get("GITHUB_REF", "").strip()
    if ref.startswith("refs/tags/"):
        name = ref[len("refs/tags/") :]
        if TAG_RE.match(name):
            return name
    return None


def check(tag: str | None = None) -> None:
    authority = read_version()
    errors: list[str] = []

    py = python_version()
    if py != authority:
        errors.append(
            f"python/pyproject.toml version={py!r} != VERSION {authority!r}"
        )

    py_init = python_init_version()
    if py_init != authority:
        errors.append(
            f"python/doris_parser/__init__.py __version__={py_init!r} "
            f"!= VERSION {authority!r}"
        )

    rs = rust_version()
    if rs != authority:
        errors.append(
            f"rust/Cargo.toml version={rs!r} != VERSION {authority!r}"
        )

    tag = tag or detect_ci_tag()
    if tag:
        lang, tag_ver = parse_release_tag(tag)
        if tag_ver != authority:
            errors.append(
                f"tag {tag!r} version={tag_ver!r} != VERSION {authority!r}"
            )
        # Language-specific file must also match (already covered by authority,
        # but keep an explicit message for the tagged language).
        if lang == "python" and py != tag_ver:
            errors.append(
                f"tag {tag!r} does not match python/pyproject.toml={py!r}"
            )
        if lang == "rust" and rs != tag_ver:
            errors.append(
                f"tag {tag!r} does not match rust/Cargo.toml={rs!r}"
            )

    if errors:
        print("version check FAILED:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        print(
            "fix: edit VERSION then run `make sync-version` "
            "(or `python tools/version.py sync`).",
            file=sys.stderr,
        )
        raise SystemExit(1)

    print(f"version check OK: {authority}")
    if tag:
        print(f"  tag {tag} matches VERSION")
    print(f"  python/pyproject.toml = {py}")
    print(f"  python/doris_parser/__init__.py = {py_init}")
    print(f"  rust/Cargo.toml       = {rs}")
    print(f"  go / python / rust tags: go/v{authority}, python/v{authority}, rust/v{authority}")


def bump(part: str) -> str:
    ver = read_version()
    major, minor, patch = (int(x) for x in ver.split("."))
    if part == "major":
        major, minor, patch = major + 1, 0, 0
    elif part == "minor":
        minor, patch = minor + 1, 0
    elif part == "patch":
        patch += 1
    else:
        raise SystemExit(f"unknown bump part: {part!r}")
    new = f"{major}.{minor}.{patch}"
    write_version(new)
    sync(new)
    return new


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="verify VERSION vs package files / tag")
    p_check.add_argument(
        "--tag",
        default=None,
        help="release tag to validate (go/vX.Y.Z | python/vX.Y.Z | rust/vX.Y.Z); "
        "also auto-detected from GITHUB_REF* in CI",
    )

    sub.add_parser(
        "sync",
        help="write VERSION into pyproject.toml, __init__.__version__, and Cargo.toml",
    )

    p_bump = sub.add_parser("bump", help="bump VERSION then sync package files")
    p_bump.add_argument(
        "part",
        choices=("major", "minor", "patch"),
        help="which semver component to increment",
    )
    p_bump.add_argument(
        "--dry-run",
        action="store_true",
        help="print the new version without writing files",
    )

    sub.add_parser("show", help="print the authority VERSION")

    args = parser.parse_args(argv)

    if args.cmd == "show":
        print(read_version())
        return 0
    if args.cmd == "check":
        check(tag=args.tag)
        return 0
    if args.cmd == "sync":
        ver = read_version()
        changed = sync(ver)
        if changed:
            print(f"synced {ver} → {', '.join(changed)}")
        else:
            print(f"already in sync: {ver}")
        return 0
    if args.cmd == "bump":
        old = read_version()
        if args.dry_run:
            major, minor, patch = (int(x) for x in old.split("."))
            if args.part == "major":
                major, minor, patch = major + 1, 0, 0
            elif args.part == "minor":
                minor, patch = minor + 1, 0
            else:
                patch += 1
            print(f"{major}.{minor}.{patch}")
            return 0
        new = bump(args.part)
        print(f"bumped {old} → {new}")
        return 0

    raise SystemExit(f"unknown command: {args.cmd}")


if __name__ == "__main__":
    raise SystemExit(main())
