# dorisparser (Go)

零依赖 Go 运行时，与 Python 参考实现对拍（字节级一致的 s-expression）。完整说明见仓库根 [README](../README.md)。

```sh
go get github.com/divinerapier/doris-parser/go@v0.1.0
```

发版门禁与 tag：`make release-check`，见 [docs/release.md](../docs/release.md)。

```go
import dorisparser "github.com/divinerapier/doris-parser/go"
import "github.com/divinerapier/doris-parser/go/sql"

tree, err := dorisparser.Parse("SELECT a FROM t WHERE b > 1")
stmt, err := sql.ParseOne("select a from db.t limit 10", nil)

tree, err = dorisparser.ParseWith("select 1;", dorisparser.Options{
	Entry:         "singleStatement",
	CaseSensitive: false,
})
```

常用入口规则：`multiStatements`（默认）、`singleStatement`、`statement`、`query`、`expressionWithEof`。  
高层契约：[docs/high-level-api.md](../docs/high-level-api.md)。

```sh
go run ./cmd/dorisparser -rule query "select 1 + 2"
go test ./...
```

示例：`examples/go/`（`01_raw` / `02_high_level` / `03_rewrite`）。
