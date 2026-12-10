"""Generate the cross-language test fixtures.

Produces two line aligned files under ``testdata/``:

``statements.txt``
    One SQL statement per line, with ``\\n``/``\\t``/``\\\\`` escaped so files stay
    line oriented (the same encoding the reference oracle uses).

``expected.txt``
    The canonical s-expression for that statement, produced by the Python
    implementation.  Go and Rust tests parse ``statements.txt`` and must
    produce byte identical output.

Sampled statements are only kept when both this implementation and the ANTLR
reference parser accept them, so the fixtures are known-good Doris SQL.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from doris_grammar.corpus import iter_doris_corpus  # noqa: E402
from doris_grammar.encoding import escape  # noqa: E402

#: Hand written statements covering the interesting corners of the dialect.
CURATED = [
    "SELECT 1",
    "select 1 + 2 * 3 - 4 / 5 % 6",
    "select -a, +b, ~c, not d, a and b or c xor d, a || b",
    "select a = b, a != b, a <> b, a <=> b, a is null, a is not null",
    "select a between 1 and 2, a not between 1 and 2, a in (1, 2), a not in (1, 2)",
    "select a like 'x%' escape '!', a not like 'x', a regexp 'x', a rlike 'y'",
    "select count(*), count(distinct a), sum(b), avg(c), min(d), max(e) from t",
    "select k1, sum(k2) from t group by k1 having sum(k2) > 10 order by 2 desc limit 10 offset 5",
    "select * from t where k1 in (select k1 from u) and exists (select 1 from v)",
    "select a, row_number() over (partition by b order by c) as rn from t",
    "select a, sum(b) over (partition by c order by d rows between 2 preceding and current row) from t",
    "select a from t union all select a from u union select a from v intersect select a from w",
    "with cte as (select 1 as a) select * from cte",
    "select t1.*, t2.k from t1 left join t2 on t1.id = t2.id",
    "select * from t1 full outer join t2 using (k1, k2)",
    "select * from t cross join lateral (select 1) x",
    "select case when a > 1 then 'big' when a = 1 then 'one' else 'small' end from t",
    "select cast(a as varchar(10)), try_cast(b as int) from t",
    "select array(1, 2, 3), array<int>[1, 2], m['k'], s[1:2]",
    "select date_trunc(k0, 'year'), current_date, current_timestamp, now()",
    "select * from numbers(\"number\" = \"100\")",
    "select * from mv_infos(\"database\" = \"db\") where Name = 'mv1'",
    "select /*+ SET_VAR(query_timeout=100) */ count(*) from t",
    "SELECT `a b` , `select` FROM `db`.`tbl`",
    "select 'it''s', \"quoted\", $$dollar quoted$$, x'0a'",
    "select * from t where k1 = 1 -- trailing comment",
    "select * from t /* block comment */ where k1 = 1",
    "insert into t values (1, 'a'), (2, 'b')",
    "insert into t (k1, k2) select k1, k2 from u",
    "insert into t select * from u where k1 > 0",
    "update t set k1 = 1, k2 = k2 + 1 where k3 is not null",
    "delete from t where k1 = 1",
    "create table t (k1 int not null, k2 varchar(20) null comment 'c') engine=olap duplicate key(k1) "
    "distributed by hash(k1) buckets 3 properties('replication_num' = '1')",
    "create table if not exists db.t (k1 bigint, k2 date) "
    "partition by range(k2) (partition p1 values less than ('2024-01-01')) "
    "distributed by hash(k1) buckets 1 properties('replication_num'='1')",
    "create table t (k0 datetime not null) auto partition by range (date_trunc(k0, 'day')) () "
    "distributed by hash(k0) buckets 1 properties('replication_num'='1')",
    "create table t (k1 int) aggregate key(k1) distributed by hash(k1) buckets 1 "
    "rollup (r1 (k1)) properties('replication_num'='1')",
    "create table t like u",
    "create table t (k1 int) as select 1",
    "create view v as select 1",
    "create or replace view v as select * from t",
    "alter table t add column k9 int default 0 after k1",
    "alter table t drop column k2",
    "alter table t modify column k2 varchar(40)",
    "alter table t add partition p2024 values less than ('2024-01-01')",
    "alter table t add rollup r2 (k1, k2)",
    "alter table t set ('replication_num' = '2')",
    "drop table if exists t",
    "truncate table t",
    "drop view if exists v",
    "use db",
    "show tables",
    "show databases",
    "show table status",
    "describe t",
    "explain select * from t",
    "explain graph select * from t",
    "analyze table t with sync",
    "set enable_profile = true",
    "set session variables ('a' = 'b')",
    "select * from t tablesample (bernoulli(10))",
    "select unnest([1, 2, 3]) as x",
    "select f(a)(b) from t",
    "select 1 where 1 = 1",
    "select (select 1) as x",
    "select a from t order by a asc nulls first",
    "select a from t qualify row_number() over (partition by b) = 1",
    "select a, grouping(a) from t group by rollup(a, b)",
    "select bitmap_union_count(bitmap_col), hll_union(hll_col) from t",
    "select match_phrase(k, 'a'), k match_any 'x' from t",
    "select json_extract(j, '$.a'), j -> 'a' from t",
    "select * from t1 where (a, b) in ((1, 2), (3, 4))",
    "select * from t where a = 1 and (b = 2 or c = 3)",
    "select timestampdiff(day, a, b), date_add(a, interval 1 day) from t",
    "SELECT * FROM t1 JOIN t2 ON t1.k = t2.k JOIN t3 ON t2.k = t3.k",
    "SELECT DISTINCT a, b FROM t",
    "SELECT ALL a FROM t",
    "select a from t limit 1, 2",
    "select * from t1 where k1 > 0 and k2 < 0 or k3 = 1",
]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--doris-root", default=os.environ.get("DORIS_ROOT", ""))
    ap.add_argument("--sample", type=int, default=200)
    ap.add_argument("--out", default="testdata")
    args = ap.parse_args(argv)

    sys.path.insert(0, "python")
    import doris_parser as dp  # type: ignore

    curated = list(CURATED)
    sampled: list[str] = []
    if args.doris_root and args.sample:
        seen = set(curated)
        step = max(1, 6000 // max(1, args.sample))
        for i, st in enumerate(iter_doris_corpus(args.doris_root)):
            if i % step != 0 or st.sql in seen:
                continue
            seen.add(st.sql)
            sampled.append(st.sql)
            if len(sampled) >= args.sample * 4:
                break

    # keep only statements the reference parser accepts as well
    candidates = curated + sampled
    ok_oracle: list[str] = []
    if args.doris_root:
        here = os.path.dirname(os.path.abspath(__file__))
        path = "/tmp/fixtures_candidates.txt"
        with open(path, "w") as fh:
            for s in candidates:
                fh.write(escape(s) + "\n")
        res = subprocess.run(
            ["bash", os.path.join(here, "oracle", "run.sh"), path, "accept"],
            capture_output=True,
            text=True,
        )
        lines = res.stdout.splitlines()
        for s, line in zip(candidates, lines):
            if line.startswith("OK"):
                ok_oracle.append(s)
    else:
        ok_oracle = candidates

    # keep only statements whose tree matches the ANTLR reference exactly
    trees_antlr: list[str] = []
    if args.doris_root and ok_oracle:
        path = "/tmp/fixtures_trees.txt"
        with open(path, "w") as fh:
            for s in ok_oracle:
                fh.write(escape(s) + "\n")
        res = subprocess.run(
            ["bash", os.path.join(HERE, "oracle", "run.sh"), path, "tree"],
            capture_output=True,
            text=True,
        )
        trees_antlr = [
            line[3:] if line.startswith("OK\t") else "" for line in res.stdout.splitlines()
        ]

    statements: list[str] = []
    expected: list[str] = []
    checked = 0
    for index, sql in enumerate(ok_oracle):
        try:
            tree = dp.parse(sql)
        except dp.ParseError:
            continue
        if trees_antlr:
            reference = trees_antlr[index] if index < len(trees_antlr) else ""
            if not reference:
                continue
            if tree.sexpr(include_alt=False) != reference:
                continue
            checked += 1
        statements.append(sql)
        expected.append(tree.sexpr())

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "statements.txt"), "w", encoding="utf-8") as fh:
        for s in statements:
            fh.write(escape(s) + "\n")
    with open(os.path.join(args.out, "expected.txt"), "w", encoding="utf-8") as fh:
        for e in expected:
            fh.write(e + "\n")
    print(
        f"fixtures: {len(statements)} statements "
        f"({checked} tree-verified against the ANTLR reference) -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
