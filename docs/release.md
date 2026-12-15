# 发布指南

三语言共享同一份 Nereids 语法表。

| 语言 | 渠道 | Tag | 自动化 |
| --- | --- | --- | --- |
| Go | Go module proxy | `go/vX.Y.Z` | 推 tag 即可 |
| Python | PyPI | `python/vX.Y.Z` | [`.github/workflows/publish.yml`](../.github/workflows/publish.yml) |
| Rust | crates.io | `rust/vX.Y.Z` | 同上 |

打 tag / 上架前必须本地跑通 `make release-check`（含 Tier 2）。默认 PR CI 与 `publish.yml` **不**跑 Tier 2。

## 版本号

权威源：根目录 [`VERSION`](../VERSION)（一行 semver）。

| 消费方 | 来源 |
| --- | --- |
| Python | `pyproject.toml` + `__version__`（`make sync-version` 写入） |
| Rust | `Cargo.toml`（同上） |
| Go / Git tag | `go\|python\|rust/vX.Y.Z`，后缀 ≡ `VERSION` |

```bash
make show-version
make check-version                 # 也可 TAG=go/v0.1.0
make sync-version
make bump-version PART=patch       # 或 minor / major
```

脚本：`tools/version.py`。可选 hooks：`make hooks-install`（`.githooks/`，commit/push 时校验 VERSION）。

## 发布门禁

```bash
DORIS_ROOT=/path/to/doris make official-baseline   # 若尚无 Tier 2 基线
DORIS_ROOT=/path/to/doris make release-check       # = check-version + test-official-all
```

语料说明见 [official-corpus.md](official-corpus.md)。

## CI 发布（`publish.yml`）

| 触发 | gate | 上架 |
| --- | --- | --- |
| `python/v*` | `check-version` + Tier 1 | Environment `pypi`，OIDC → PyPI |
| `rust/v*` | 同上 | Environment `crates-io`，OIDC → crates.io |

`go/v*` 不触发此 workflow。

### 一次性配置

1. GitHub Environments：`pypi`、`crates-io`（可开 Required reviewers；无需放 PyPI 密码）。
2. PyPI Trusted Publisher：Owner `divinerapier`，Repo `doris-parser`，Workflow `publish.yml`，Environment `pypi`。
3. crates.io Trusted Publishing：Repo `divinerapier/doris-parser`，Workflow `publish.yml`，Environment `crates-io`。

备选：Environment `crates-io` 的 secret `CARGO_REGISTRY_TOKEN`（优先仍用 OIDC）。

## 发版步骤

```bash
make bump-version PART=patch
git add VERSION python/pyproject.toml python/doris_parser/__init__.py rust/Cargo.toml
git commit -m "release: $(make -s show-version)"

DORIS_ROOT=/path/to/doris make release-check

VER=$(make -s show-version)
make check-version TAG=go/v$VER          # 按需
make check-version TAG=python/v$VER
make check-version TAG=rust/v$VER
git tag -a "go/v${VER}" -m "go: release v${VER}"
git tag -a "python/v${VER}" -m "python: release v${VER}"
git tag -a "rust/v${VER}" -m "rust: release v${VER}"
git push origin "go/v${VER}" "python/v${VER}" "rust/v${VER}"   # 维护者
```

推送后看 Actions **Publish**：gate → Environment 批准（若启用）→ 上架。失败需新版本号（已上传版本不可覆盖）。

消费验证：

```bash
go get github.com/divinerapier/doris-parser/go@v$VER
pip install doris-parser==$VER
cargo add doris-parser@$VER
```

## Makefile 对照

| 目标 | 作用 |
| --- | --- |
| `show-version` / `check-version` / `sync-version` / `bump-version` | 版本 |
| `hooks-install` | 启用 `.githooks/` |
| `test-official` | Tier 1（亦用于 publish gate） |
| `test-official-all` / `release-check` | Tier 1 + Tier 2 发布门禁 |
