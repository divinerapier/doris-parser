# 发布指南

本仓库三语言共享同一份 Nereids 语法表。正式发布路径：

| 语言 | 分发渠道 | 触发 tag | 自动化 |
| --- | --- | --- | --- |
| Go | Go module proxy | `go/vX.Y.Z` | 推送 tag 即可；无上架 workflow |
| Python | [PyPI](https://pypi.org/) | `python/vX.Y.Z` | [`.github/workflows/publish.yml`](../.github/workflows/publish.yml) |
| Rust | [crates.io](https://crates.io/) | `rust/vX.Y.Z` | 同上 |

版本号由单一权威源统一管理（见下节）。**打 tag / 上架前**必须本地跑通
`make release-check`（含 Tier 2）；CI 默认与 tag workflow **不**跑 Tier 2。

## 版本号（单一源）

**权威文件**：仓库根目录 [`VERSION`](../VERSION)（一行 semver，例如 `0.1.0`）。

| 消费方 | 如何拿到版本 |
| --- | --- |
| Python | `python/pyproject.toml` 的 `version`，以及 `python/doris_parser/__init__.py` 的 `__version__`（由 `make sync-version` 从 `VERSION` 写入） |
| Rust | `rust/Cargo.toml` 的 `version`（同上） |
| Go | 无包内版本字段；正式版本来自 Git tag **`go/vX.Y.Z`** |
| Git tag | `go/vX.Y.Z`、`python/vX.Y.Z`、`rust/vX.Y.Z` —— 后缀必须等于 `VERSION` |

约定：

1. **三语言版本号始终相同**（都等于 `VERSION`）。允许只打某一语言的前缀 tag（例如只推 `go/v0.1.0`），但不得出现「文件里是 0.1.1、tag 却是 0.1.0」这类不一致。
2. 改版本时只改 `VERSION`（或 `make bump-version`），再 `make sync-version`，最后打对应前缀 tag。
3. `make check-version` / CI `version` job / `publish.yml` gate 失败即表示不一致，不得发版。

### 日常命令

```bash
make show-version                 # 打印 VERSION
make check-version                # 校验 pyproject / __version__ / Cargo 与 VERSION 一致
make sync-version                 # 把 VERSION 写回 pyproject.toml + __init__.py + Cargo.toml
make bump-version PART=patch      # 0.1.0 → 0.1.1 并 sync（也支持 minor / major）

# 打 tag 前额外校验 tag 后缀：
make check-version TAG=go/v0.1.0
make check-version TAG=python/v0.1.0
make check-version TAG=rust/v0.1.0
```

底层脚本：`python tools/version.py {show,check,sync,bump}`。

### Git hooks（可选，推荐维护者启用）

仓库内共享 hooks 在 [`.githooks/`](../.githooks/)（不依赖全局工具，只调用 `tools/version.py`）：

| Hook | 行为 |
| --- | --- |
| `pre-commit` | 等价 `make check-version`：校验 `VERSION` ↔ `pyproject.toml` / `__version__` ↔ `Cargo.toml` |
| `pre-push` | 普通分支 push：同样做一次一致性检查；若 push 含 `refs/tags/go\|python\|rust/v*`，对每个相关 tag 再校验后缀 ≡ `VERSION`（删除 tag 跳过） |

启用（每个 clone 一次，只改本机 `core.hooksPath`）：

```bash
make hooks-install
# 等价于：git config core.hooksPath .githooks
```

本地 dry-run（不必真的 commit / push）：

```bash
.githooks/pre-commit
# 模拟推送一个 release tag（stdin 四列：local_ref local_sha remote_ref remote_sha）：
printf 'refs/tags/go/v%s %s refs/tags/go/v%s %s\n' \
  "$(make -s show-version)" "$(git rev-parse HEAD)" \
  "$(make -s show-version)" "$(printf '0%.0s' {1..40})" \
  | .githooks/pre-push origin unused
```

消费方（版本以根目录 `VERSION` 为准，可用 `make show-version` 查看）：

```bash
go get github.com/divinerapier/doris-parser/go@v0.1.0
# 高层 API：
go get github.com/divinerapier/doris-parser/go/sql@v0.1.0

pip install doris-parser==0.1.0
cargo add doris-parser@0.1.0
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

1. `make check-version`（`VERSION` ↔ `pyproject.toml` / `__version__` ↔ `Cargo.toml`）
2. 跑 Tier 1（入库 `testdata/official/`，三语言）
3. 跑 `tools/official_runner.py` 对 FE + regression 做跨语言 / oracle 对拍

Tier 2 依赖本机 Doris 源码与 Java oracle，**不**进入每个 PR 的默认 CI，也**不**进入
`publish.yml`；它是 **tag / 上架前的本地发布门禁**。详见
[official-corpus.md](official-corpus.md)。

日常 PR CI 会跑 `make check-version`（见 `.github/workflows/ci.yml` 的 `version` job）。
门禁未绿不得打 `go/vX.Y.Z` / `python/vX.Y.Z` / `rust/vX.Y.Z`。

## CI 发布流水线（`publish.yml`）

文件名固定为 **`publish.yml`**（PyPI / crates.io Trusted Publishing 表单要填此名）。

| 触发 | gate | 发布 job |
| --- | --- | --- |
| `refs/tags/python/v*` | `make check-version`（自动校验 tag ≡ `VERSION`）+ `make test-official` | `publish-pypi`：`python -m build` → `pypa/gh-action-pypi-publish`，Environment **`pypi`**，`id-token: write` |
| `refs/tags/rust/v*` | 同上 | `publish-crates`：OIDC → `cargo publish --dry-run` → `cargo publish`，Environment **`crates-io`**，`id-token: write` |

`go/v*` **不**触发此 workflow。

### 一次性配置（维护者）

按下列顺序配置；字段必须与 workflow 一致。

#### 1. GitHub Environments

仓库 → **Settings → Environments**，新建：

| Environment 名 | 用途 | 建议保护规则 |
| --- | --- | --- |
| `pypi` | Python 上架 | 可选 **Required reviewers**（推荐至少 1 人） |
| `crates-io` | Rust 上架 | 同上 |

- 无需在 Environment 里放 PyPI 密码（走 OIDC）。
- crates.io 优先 OIDC；仅在无法用 Trusted Publishing 时，在 `crates-io` Environment 添加 secret **`CARGO_REGISTRY_TOKEN`**，并按下文「备选」改 workflow。
- Workflow 权限：仓库 **Settings → Actions → General → Workflow permissions** 保持可读即可；job 已声明 `id-token: write`。
- 若组织限制 OIDC，确认 Actions 允许向 `pypi.org` / `crates.io` 签发 ID token。

#### 2. PyPI Trusted Publisher

1. 登录 [pypi.org](https://pypi.org/) → 发布项目 **`doris-parser`**（若尚未创建：Publishing → **Trusted Publishers** → **Add a new pending publisher**，首次成功上传后项目自动落地）。
2. 添加 GitHub publisher，字段填：

| 字段 | 值 |
| --- | --- |
| Owner | `divinerapier` |
| Repository name | `doris-parser` |
| Workflow name | `publish.yml` |
| Environment name | `pypi` |

3. 不要把长期 API token 写进仓库；本流水线只用 OIDC。

#### 3. crates.io Trusted Publishing

1. 登录 [crates.io](https://crates.io/)（GitHub 账号）。
2. 若 crate **`doris-parser`** 已存在：进入 crate → **Settings → Trusted Publishing**，添加 GitHub：

| 字段 | 值 |
| --- | --- |
| Repository | `divinerapier/doris-parser` |
| Workflow filename | `publish.yml` |
| Environment | `crates-io` |

3. 若尚未发布过该 crate：在 crates.io 先配置 **pending / new crate** 的 Trusted Publisher（与上表相同），或用一次短期 `cargo login` token 做首次 `cargo publish`，之后改走 OIDC。
4. Workflow 使用 `rust-lang/crates-io-auth-action` 换短时 token，再 `cargo publish`。

**备选（API token）**：在 GitHub Environment `crates-io` 创建 secret `CARGO_REGISTRY_TOKEN`（crates.io → Account → API Tokens，scope 含 publish）。删除或注释 `publish.yml` 里的 `Authenticate to crates.io (OIDC)` step，使 `CARGO_REGISTRY_TOKEN` 仅来自该 secret。优先仍建议 OIDC。

#### 4. 发版操作顺序

```text
bump VERSION → commit → 本地 make release-check → 打前缀 tag → push tag → 看 publish.yml
```

具体命令：

```bash
# 1) 升版本并写入 pyproject / __init__.__version__ / Cargo
make bump-version PART=patch   # 或 minor / major
git add VERSION python/pyproject.toml python/doris_parser/__init__.py rust/Cargo.toml
git commit -m "release: $(make -s show-version)"

# 2) 本地发布门禁（含 Tier 2；CI 不会替你跑）
DORIS_ROOT=/path/to/doris make release-check

# 3) 按需打 tag（可只发一门语言）
VER=$(make -s show-version)
make check-version TAG=python/v$VER
make check-version TAG=rust/v$VER
git tag -a "python/v${VER}" -m "python: release v${VER}"
git tag -a "rust/v${VER}" -m "rust: release v${VER}"
# Go 同理：go/v${VER}（不触发 publish.yml）

# 4) 推送 tag（维护者）
git push origin "python/v${VER}"
git push origin "rust/v${VER}"
```

推送后 GitHub Actions **Publish** 会：

1. **gate**：`check-version` + Tier 1（`make test-official`）
2. 对应 tag 进入 **`pypi` / `crates-io` Environment**（若配置了 reviewer，需批准）
3. 构建并上传；失败不会自动重试上架——修问题后需新 commit + 新版本号（已上传的版本不可覆盖）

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

## Python / Rust 发布 checklist

与 Go 相同的版本与门禁，额外依赖上文 **Environments + Trusted Publishing** 已配好：

1. `make bump-version PART=…`（或手改 `VERSION` + `make sync-version`）并提交
2. `DORIS_ROOT=… make release-check`
3. `make check-version TAG=python/v$VER` 或 `TAG=rust/v$VER`
4. 打并推送 `python/vX.Y.Z` / `rust/vX.Y.Z`
5. 在 Actions 中确认 **Publish** → gate 绿 → Environment 批准（若启用）→ 上架成功
6. 验证：`pip install doris-parser==$VER` / `cargo info doris-parser`

## 与 Makefile 的对应关系

| 目标 | 作用 |
| --- | --- |
| `make show-version` | 打印根目录 `VERSION` |
| `make check-version` | 校验包文件（及可选 `TAG=`）与 `VERSION` 一致 |
| `make sync-version` | 把 `VERSION` 同步进 pyproject / `__init__.__version__` / Cargo |
| `make bump-version PART=…` | 递增 `VERSION` 并 sync |
| `make hooks-install` | 本 clone 启用 `.githooks/`（`core.hooksPath`） |
| `make test-official` | 仅 Tier 1（离线；亦用于 `publish.yml` gate） |
| `make test-official-all` | Tier 1 + Tier 2 runner |
| `make release-check` | **本地发布门禁**；`check-version` + `test-official-all` |

## 刻意不做（本 DoD 范围外）

- 不在文档/流水线中自动 push tag 或代你上传（由维护者推 tag 触发 CI）
- 不把 Tier 2 塞进每个 PR 的默认 CI，也不塞进 `publish.yml`
- 不强制同一时刻上传三门语言（可只打某一前缀 tag）；但 **版本号本身必须与 `VERSION` 对齐**
