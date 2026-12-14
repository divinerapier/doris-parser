# 发布指南

本仓库三语言共享同一份 Nereids 语法表。至少一门语言具备可重复的正式发布路径即满足
DoD；当前落地的是 **Go module**（`github.com/divinerapier/doris-parser/go`）。

Python（PyPI）与 Rust（crates.io）的上架步骤留作可选增强，不在本文件强制执行；
但 **版本号由单一权威源统一管理**（见下节），避免 pyproject / Cargo / git tag 互相漂移。

## 版本号（单一源）

**权威文件**：仓库根目录 [`VERSION`](../VERSION)（一行 semver，例如 `0.1.0`）。

| 消费方 | 如何拿到版本 |
| --- | --- |
| Python | `python/pyproject.toml` 的 `version`（由 `make sync-version` 从 `VERSION` 写入） |
| Rust | `rust/Cargo.toml` 的 `version`（同上） |
| Go | 无包内版本字段；正式版本来自 Git tag **`go/vX.Y.Z`** |
| Git tag | `go/vX.Y.Z`、`python/vX.Y.Z`、`rust/vX.Y.Z` —— 后缀必须等于 `VERSION` |

约定：

1. **三语言版本号始终相同**（都等于 `VERSION`）。允许只打某一语言的前缀 tag（例如只推 `go/v0.1.0`），但不得出现「文件里是 0.1.1、tag 却是 0.1.0」这类不一致。
2. 改版本时只改 `VERSION`（或 `make bump-version`），再 `make sync-version`，最后打对应前缀 tag。
3. `make check-version` / CI `version` job 失败即表示不一致，不得发版。

### 日常命令

```bash
make show-version                 # 打印 VERSION
make check-version                # 校验 pyproject / Cargo 与 VERSION 一致
make sync-version                 # 把 VERSION 写回 pyproject.toml + Cargo.toml
make bump-version PART=patch      # 0.1.0 → 0.1.1 并 sync（也支持 minor / major）

# 打 tag 前额外校验 tag 后缀：
make check-version TAG=go/v0.1.0
make check-version TAG=python/v0.1.0
make check-version TAG=rust/v0.1.0
```

底层脚本：`python tools/version.py {show,check,sync,bump}`。

消费方（当前 `VERSION` = `0.1.0`）：

```bash
go get github.com/divinerapier/doris-parser/go@v0.1.0
# 高层 API：
go get github.com/divinerapier/doris-parser/go/sql@v0.1.0
```

伪版本（`go get` 不带 tag）仍可用；正式发布以 **semver 前缀 tag** 为准。

## 发布前门禁（强制）

**在打 tag / 上架之前，必须跑通版本一致性 + Tier 1 + Tier 2 全量官方验收，且全绿。**

```bash
# 若尚无 Tier 2 基线，先从 Doris checkout 生成（需 java + ANTLR jar）：
DORIS_ROOT=/path/to/doris make official-baseline

# 发布门禁入口（= check-version + make test-official-all）：
DORIS_ROOT=/path/to/doris make release-check
```

`make release-check` 会：

1. `make check-version`（`VERSION` ↔ `python/pyproject.toml` ↔ `rust/Cargo.toml`）
2. 跑 Tier 1（入库 `testdata/official/`，三语言）
3. 跑 `tools/official_runner.py` 对 FE + regression 做跨语言 / oracle 对拍

Tier 2 依赖本机 Doris 源码与 Java oracle，**不**进入每个 PR 的默认 CI；它是
**tag / 上架前的发布门禁**，不是日常 PR 门禁。详见
[official-corpus.md](official-corpus.md)。

日常 PR CI 会跑 `make check-version`（见 `.github/workflows/ci.yml` 的 `version` job）。
门禁未绿不得打 `go/vX.Y.Z` / `python/vX.Y.Z` / `rust/vX.Y.Z`。

## Go 发布 checklist

本地可验证准备（本仓库约定：**不**在未明确要求时 push tag 或改远端）：

1. **确认 / 提升版本**  
   `make show-version`；若需发新版：`make bump-version PART=patch`（或 minor/major）
2. **门禁全绿**  
   `DORIS_ROOT=… make release-check`
3. **确认 module 路径**  
   `go/go.mod` 首行：`module github.com/divinerapier/doris-parser/go`
4. **确认工作区干净且待发布提交已在目标分支**  
   `git status` / `git log -1`（`VERSION` 与 sync 后的 toml 变更应已提交）
5. **打 annotated tag（仅本地，除非维护者明确要求 push）**

   ```bash
   VER=$(make -s show-version)
   make check-version TAG=go/v$VER
   git tag -a "go/v${VER}" -m "go: release v${VER}"
   # 验证 tag 指向预期提交：
   git show "go/v${VER}" --stat
   ```

6. **（维护者）推送 tag 后验证消费**

   ```bash
   VER=$(make -s show-version)
   git push origin "go/v${VER}"
   # 新目录中：
   go get "github.com/divinerapier/doris-parser/go@v${VER}"
   ```

后续版本：`make bump-version` → 提交 → 门禁 → 前缀 tag。

## Python / Rust 发布（可选增强）

上架步骤本身仍为可选；若要发，版本流程与 Go 相同：

1. `make bump-version PART=…`（或手改 `VERSION` + `make sync-version`）
2. `DORIS_ROOT=… make release-check`
3. `make check-version TAG=python/v$VER` 或 `TAG=rust/v$VER`
4. 打 `python/vX.Y.Z` / `rust/vX.Y.Z`（CI 发布 workflow 可按此前缀过滤；`tools/version.py check` 在 `GITHUB_REF*` 为前缀 tag 时会自动校验）

## 与 Makefile 的对应关系

| 目标 | 作用 |
| --- | --- |
| `make show-version` | 打印根目录 `VERSION` |
| `make check-version` | 校验包文件（及可选 `TAG=`）与 `VERSION` 一致 |
| `make sync-version` | 把 `VERSION` 同步进 pyproject / Cargo |
| `make bump-version PART=…` | 递增 `VERSION` 并 sync |
| `make test-official` | 仅 Tier 1（离线） |
| `make test-official-all` | Tier 1 + Tier 2 runner |
| `make release-check` | **发布门禁**；`check-version` + `test-official-all` |

## 刻意不做（本 DoD 范围外）

- 本次不 push tag、不上 PyPI / crates.io（除非维护者另行要求）
- 不把 Tier 2 塞进每个 PR 的默认 CI
- 不强制同一时刻上传三门语言（可只打 `go/v*`）；但 **版本号本身必须与 `VERSION` 对齐**
