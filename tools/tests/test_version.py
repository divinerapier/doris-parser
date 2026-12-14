"""Tests for tools/version.py (single-source version management)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import version as version_mgr  # noqa: E402

_CI_TAG_ENV = ("GITHUB_REF", "GITHUB_REF_TYPE", "GITHUB_REF_NAME")


def _clear_ci_tag_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate fixture-based checks from Actions tag env (python/v* | rust/v*)."""
    for key in _CI_TAG_ENV:
        monkeypatch.delenv(key, raising=False)


def test_repo_files_are_in_sync() -> None:
    """Live repository must already pass check (CI gate)."""
    version_mgr.check()


def test_parse_release_tag() -> None:
    assert version_mgr.parse_release_tag("go/v0.1.0") == ("go", "0.1.0")
    assert version_mgr.parse_release_tag("python/v1.2.3") == ("python", "1.2.3")
    assert version_mgr.parse_release_tag("rust/v0.0.1") == ("rust", "0.0.1")
    with pytest.raises(SystemExit):
        version_mgr.parse_release_tag("v0.1.0")
    with pytest.raises(SystemExit):
        version_mgr.parse_release_tag("go/0.1.0")


def test_sync_and_check_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Simulate language-tag CI (e.g. python/v0.1.1), then clear so fixture
    # VERSION 1.2.3 is not compared against ambient GITHUB_REF*.
    monkeypatch.setenv("GITHUB_REF", "refs/tags/python/v0.1.1")
    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    monkeypatch.setenv("GITHUB_REF_NAME", "python/v0.1.1")
    _clear_ci_tag_env(monkeypatch)

    version_file = tmp_path / "VERSION"
    pyproject = tmp_path / "pyproject.toml"
    py_init = tmp_path / "__init__.py"
    cargo = tmp_path / "Cargo.toml"
    version_file.write_text("1.2.3\n", encoding="utf-8")
    pyproject.write_text('[project]\nname = "x"\nversion = "0.0.0"\n', encoding="utf-8")
    py_init.write_text('__version__ = "0.0.0"\n', encoding="utf-8")
    cargo.write_text('[package]\nname = "x"\nversion = "9.9.9"\n', encoding="utf-8")

    monkeypatch.setattr(version_mgr, "VERSION_FILE", version_file)
    monkeypatch.setattr(version_mgr, "PYPROJECT", pyproject)
    monkeypatch.setattr(version_mgr, "PY_INIT", py_init)
    monkeypatch.setattr(version_mgr, "CARGO", cargo)

    with pytest.raises(SystemExit) as exc:
        version_mgr.check()
    assert exc.value.code == 1

    changed = version_mgr.sync()
    assert changed  # package files were out of date
    version_mgr.check()
    assert 'version = "1.2.3"' in pyproject.read_text(encoding="utf-8")
    assert '__version__ = "1.2.3"' in py_init.read_text(encoding="utf-8")
    assert 'version = "1.2.3"' in cargo.read_text(encoding="utf-8")

    version_mgr.check(tag="python/v1.2.3")
    with pytest.raises(SystemExit):
        version_mgr.check(tag="python/v9.9.9")


def test_bump_patch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    version_file = tmp_path / "VERSION"
    pyproject = tmp_path / "pyproject.toml"
    py_init = tmp_path / "__init__.py"
    cargo = tmp_path / "Cargo.toml"
    version_file.write_text("0.1.0\n", encoding="utf-8")
    pyproject.write_text('version = "0.1.0"\n', encoding="utf-8")
    py_init.write_text('__version__ = "0.1.0"\n', encoding="utf-8")
    cargo.write_text('version = "0.1.0"\n', encoding="utf-8")

    monkeypatch.setattr(version_mgr, "VERSION_FILE", version_file)
    monkeypatch.setattr(version_mgr, "PYPROJECT", pyproject)
    monkeypatch.setattr(version_mgr, "PY_INIT", py_init)
    monkeypatch.setattr(version_mgr, "CARGO", cargo)

    assert version_mgr.bump("patch") == "0.1.1"
    assert version_file.read_text(encoding="utf-8").strip() == "0.1.1"
    assert 'version = "0.1.1"' in pyproject.read_text(encoding="utf-8")
    assert '__version__ = "0.1.1"' in py_init.read_text(encoding="utf-8")
    assert 'version = "0.1.1"' in cargo.read_text(encoding="utf-8")


def test_check_fails_when_only_init_mismatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: pyproject/Cargo alone matching VERSION must not silence __init__."""
    _clear_ci_tag_env(monkeypatch)
    version_file = tmp_path / "VERSION"
    pyproject = tmp_path / "pyproject.toml"
    py_init = tmp_path / "__init__.py"
    cargo = tmp_path / "Cargo.toml"
    version_file.write_text("0.1.1\n", encoding="utf-8")
    pyproject.write_text('version = "0.1.1"\n', encoding="utf-8")
    py_init.write_text('__version__ = "0.1.0"\n', encoding="utf-8")
    cargo.write_text('version = "0.1.1"\n', encoding="utf-8")

    monkeypatch.setattr(version_mgr, "VERSION_FILE", version_file)
    monkeypatch.setattr(version_mgr, "PYPROJECT", pyproject)
    monkeypatch.setattr(version_mgr, "PY_INIT", py_init)
    monkeypatch.setattr(version_mgr, "CARGO", cargo)

    with pytest.raises(SystemExit) as exc:
        version_mgr.check()
    assert exc.value.code == 1

    changed = version_mgr.sync()
    assert changed == ["python/doris_parser/__init__.py"]
    assert '__version__ = "0.1.1"' in py_init.read_text(encoding="utf-8")
    version_mgr.check()


def test_detect_ci_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_REF_TYPE", raising=False)
    monkeypatch.delenv("GITHUB_REF_NAME", raising=False)
    monkeypatch.delenv("GITHUB_REF", raising=False)
    assert version_mgr.detect_ci_tag() is None

    monkeypatch.setenv("GITHUB_REF_TYPE", "tag")
    monkeypatch.setenv("GITHUB_REF_NAME", "python/v0.1.0")
    assert version_mgr.detect_ci_tag() == "python/v0.1.0"

    monkeypatch.delenv("GITHUB_REF_TYPE", raising=False)
    monkeypatch.delenv("GITHUB_REF_NAME", raising=False)
    monkeypatch.setenv("GITHUB_REF", "refs/tags/rust/v0.2.0")
    assert version_mgr.detect_ci_tag() == "rust/v0.2.0"


def test_cli_show(capsys: pytest.CaptureFixture[str]) -> None:
    assert version_mgr.main(["show"]) == 0
    out = capsys.readouterr().out.strip()
    assert out == version_mgr.read_version()


def test_githooks_invoke_version_py() -> None:
    """Shared .githooks must call tools/version.py (no undeclared globals)."""
    hooks = ROOT / ".githooks"
    pre_commit = hooks / "pre-commit"
    pre_push = hooks / "pre-push"
    assert pre_commit.is_file() and pre_push.is_file()
    assert pre_commit.stat().st_mode & 0o111
    assert pre_push.stat().st_mode & 0o111
    commit_text = pre_commit.read_text(encoding="utf-8")
    push_text = pre_push.read_text(encoding="utf-8")
    assert "tools/version.py check" in commit_text
    assert "tools/version.py check" in push_text
    assert "--tag" in push_text
