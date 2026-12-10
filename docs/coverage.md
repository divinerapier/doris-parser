# Grammar coverage

Measured against 20000 unique statements extracted from the Apache Doris
regression suite (`regression-test/suites`) with `tools/coverage.py`.

| outcome | count | share |
| --- | ---: | ---: |
| accepted by this parser **and** the ANTLR reference | 19384 | 96.92% |
| rejected by both | 616 | 3.08% |
| accepted here, rejected by the reference | 0 | 0.00% |
| accepted by the reference, rejected here | 0 | 0.00% |

Statements rejected by both are outside the Nereids grammar: legacy FE
commands (`ALTER SYSTEM`, `WARM UP`, `kill`, ...) and the regression
framework's plan modifiers (`verbose`, `memo plan`, `physical plan`,
`shape plan`, `analyzed plan`).  They are rejected identically by the
reference ANTLR parser, so the table below documents grammar gaps rather
than parser defects.  Grouped by leading keyword:

| leading keyword | statements |
| --- | ---: |
| `VERBOSE` | 335 |
| `ALTER` | 52 |
| `CREATE` | 51 |
| `PHYSICAL` | 42 |
| `INSERT` | 40 |
| `SHAPE` | 24 |
| `DROP` | 23 |
| `MEMO` | 11 |
| `SELECT` | 11 |
| `SHOW` | 7 |
| `ANALYZED` | 5 |
| `WARM` | 4 |
| `LOAD` | 2 |
| `EXPLAIN` | 2 |
| `"SHOW` | 2 |
| `_SUB` | 1 |
| `COMMAND` | 1 |
| `CANCEL` | 1 |
| `KILL` | 1 |
| `SQLFILE.TEXT` | 1 |
