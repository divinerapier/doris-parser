# doris-parser (Rust)

零依赖 Rust 运行时，共享同一份 Nereids 解析表。完整说明见仓库根 [README](../README.md)。

```console
cargo add doris-parser            # 发版见 docs/release.md
# 或 path: doris-parser = { path = "rust" }
```

```rust
use doris_parser::{parse, parse_with, tokenize, Options, sql};

let tree = parse("SELECT a FROM t WHERE b > 1")?;
println!("{}", tree.sexpr());

let stmt = sql::parse_one("select a from db.t where b > 1", &sql::Options::default())?;
assert_eq!(stmt.category, "SELECT");

let opts = Options { entry: "singleStatement", ..Options::default() };
let _ = parse_with("select 1", &opts)?;
let _ = tokenize("select 1 -- comment");
```

公开 `parse` / `parse_with` 对过深合法输入返回 `ParseError`，不 abort 进程。  
高层契约：[docs/high-level-api.md](../docs/high-level-api.md)。

```console
cargo test
cargo run --example parse -- "select 1 + 2 from t"
```

示例：`examples/rust/`（`01_raw` / `02_high_level` / `03_rewrite`）。
