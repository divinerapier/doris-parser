# Updating the grammar

The parse tables are generated from `grammar/DorisLexer.g4` and
`grammar/DorisParser.g4`, which are vendored from Apache Doris.

## Refresh from a newer Doris

```bash
DORIS=~/code/github.com/apache/doris

cp "$DORIS/fe/fe-core/src/main/antlr4/org/apache/doris/nereids/DorisLexer.g4" grammar/
cp "$DORIS/fe/fe-core/src/main/antlr4/org/apache/doris/nereids/DorisParser.g4" grammar/
git -C "$DORIS" rev-parse HEAD        # record the commit in NOTICE and tools/generate.py

python3 tools/generate.py             # rebuild every table
make test                             # Python + Go + Rust suites
```

If the compiler rejects a construct, it fails loudly with a precise message
instead of emitting a silently wrong parser.  The three places that may need a
small extension are:

| construct | where |
| --- | --- |
| a new semantic predicate (`{...}?`) | `PREDICATES` in `tools/doris_grammar/parser_gen.py`, `FLAG_PREDICATES` / `ACCEPT_PREDICATES` in `lexer_gen.py`, plus a runtime implementation of the predicate in Python, Go and Rust |
| a new lexer command (`skip`, `channel`, `type`, `more`, `mode`) | `tools/doris_grammar/lexer_gen.py`, runtimes |
| a non-regular lexer rule | add a matcher name to `SPECIAL_RULES` and implement it in all three runtimes |

## How to verify a change

1. `python3 tools/generate.py` — compilation report (tokens, rules, DFA states).
2. `make test-py` — 721 unit/behaviour tests plus the shared fixture corpus.
3. `make test` — the Go and Rust suites run the same 2007 fixtures and must
   produce byte-identical s-expressions.
4. `make parity DORIS_ROOT=$DORIS` — acceptance matrix against the ANTLR
   reference parser over real Doris SQL (needs java).

A grammar change is only safe when `docs/coverage.md` still reports zero
disagreements with the reference parser.
