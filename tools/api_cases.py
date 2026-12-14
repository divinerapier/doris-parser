#!/usr/bin/env python3
"""Build the high-level API conformance corpora.

The corpora live in ``testdata/api`` and are generated from the Python
reference implementation (``doris_parser.sql``); the Go and Rust tests must
reproduce every row byte for byte.  See ``docs/high-level-api.md`` §7.

Files
-----
``cases.txt`` / ``expected.tsv``
    Statement semantics: 12 fields (category, kind, tables, ctes, columns,
    flags, clauses, sql, formatted, inputs, outputs, hints).
``split.tsv``
    ``sql``, ``parts`` (``\\x1f``, empty field = empty list) for split_sql.
``hints.tsv``
    ``sql``, ``key``, ``value``, ``get``, ``after_set``, ``after_remove``,
    ``after_clear`` for the hint CRUD API.
``expressions.tsv``
    ``sql``, ``columns`` (``\\x1f``), ``sql`` text for parse_expression.
``tree.tsv``
    ``sql``, pre-order walk summary ``kind:alt:start:end`` joined by ``\\x1f``
    for the statement node (pins tree shape, labels and code point spans).
``format.tsv``
    ``sql``, ``indent``, ``formatted`` for format_sql.
``errors.tsv``
    ``sql``, ``line``, ``column`` for rejected statements.

Usage::

    python3 tools/api_cases.py                    # curated corpora only
    python3 tools/api_cases.py --official 100     # + sampled official cases
"""

from __future__ import annotations

import argparse
import collections
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "python"))
sys.path.insert(0, HERE)

from doris_grammar.encoding import escape, unescape  # noqa: E402

# ---------------------------------------------------------------------------
# statement corpus
# ---------------------------------------------------------------------------

CURATED = [
    # ---- queries: projections, aliases, literals ------------------------
    "select 1",
    "values (1, 2)",
    "values (1), (2, 3)",
    # first default-channel token (not whitespace split): glued parens / comments
    "values(1)",
    "select/**/1",
    "select/*+SET_VAR(query_timeout=100)*/1",
    "insert/**/into t values(1)",
    "select 1 from t",
    "select *",
    "select * from t",
    "select t.* from t",
    "select db.t.* from db.t",
    "select a, b, c from t",
    "select a as x, b y, c as `z z` from t",
    'select a as "quoted alias" from t',
    "select 1 + 2 * 3 / 4 % 5",
    "select -a, +b, ~c, not d",
    "select a and b or c xor d, a || b",
    "select a is null, a is not null, a = b, a <> b, a <=> b",
    "select a between 1 and 2, a not between 1 and 2",
    "select a in (1, 2), a not in (1, 2), a in (select k from u)",
    "select a like 'x%' escape '!', a not like 'x', a regexp 'x', a rlike 'y'",
    "select case when a > 1 then 'big' when a = 1 then 'one' else 'small' end as bucket from t",
    "select cast(a as varchar(10)), try_cast(b as int) from t",
    "select null, true, false",
    "select date '2024-01-01', timestamp '2024-01-01 00:00:00'",
    "select interval 1 day, a + interval 2 hour from t",
    "select array(1, 2, 3), m['k'], s[1:2], t.a.b.c from t",
    "select struct(1, 'a'), named_struct('a', 1)",
    "select date_trunc(k0, 'year'), current_date, current_timestamp, now() from t",
    "select json_extract(j, '$.a') from t",
    "select [1, 2, 3], array(1, 2) from t",
    "select count(*), count(distinct a), sum(b), avg(c), min(d), max(e) from t",
    "select group_concat(distinct a order by b separator ',') from t",
    "select percentile(a, 0.5), bitmap_union_count(b), hll_union(c) from t",
    "select array_map(x -> x + 1, arr) from t",
    "select f(a, g(b.c), 1 + 2), db.f(x) from t",
    "select match_phrase(k, 'a') from t where k match_any 'x'",
    "select * except (a, b) from t",
    "select /*+ SET_VAR(query_timeout=100) */ count(*) from t",
    "select (select max(x) from u) as mx from t",
    "select exists (select 1 from u) from t",
    "select 1 as x, 2 y",
    "select distinct a, b from t",
    "select all a from t",
    "select 'it''s', \"quoted\" from t",
    "select '中文', `中文列` from `中文表`",
    # ---- from / joins ---------------------------------------------------
    "select * from db.t",
    "select * from cat.db.t",
    "select * from t a",
    "select * from t as a",
    "select * from `db`.`tbl` a",
    "select * from t1, t2",
    "select * from t1 a, db.t2 b where a.k = b.k",
    "select * from t1 join t2 on t1.k = t2.k",
    "select * from t1 inner join t2 on t1.k = t2.k",
    "select * from t1 left join t2 on t1.k = t2.k",
    "select * from t1 left outer join t2 on t1.k = t2.k",
    "select * from t1 right join t2 on t1.k = t2.k",
    "select * from t1 full outer join t2 on t1.k = t2.k",
    "select * from t1 cross join t2",
    "select * from t1 left semi join t2 on t1.k = t2.k",
    "select * from t1 left anti join t2 on t1.k = t2.k",
    "select * from t1 asof join t2 on t1.k = t2.k",
    "select * from t1 join t2 using (k1, k2)",
    "select * from t1 join t2 on t1.k = t2.k join t3 on t2.k = t3.k",
    "select * from t1 join [broadcast] t2 on t1.k = t2.k",
    "select * from t1 join [shuffle] t2 on t1.k = t2.k",
    "select * from (select 1) x",
    "select * from (select a from t where x = 1) s join u on s.a = u.a",
    "select * from (select 1) x, (select 2) y",
    "select * from (t1, t2)",
    "select * from numbers('number' = '100')",
    "select * from numbers('number' = '100') n",
    "select * from mv_infos('database' = 'db') where Name = 'mv1'",
    "select * from unnest([1, 2, 3]) as x",
    "select * from t lateral view explode(a) tmp as b",
    "select * from t where k = 1 order by k limit 1",
    "select * from t where k between 1 and 2",
    "select * from t /*+ SHUFFLE */ where k = 1",
    # ---- clauses --------------------------------------------------------
    "select a from t where a > 1",
    "select a from t where a > 1 and b < 2 or c = 3",
    "select a from t where a in (1, 2) and b = 3",
    "select a from t where a = 1 and (b = 2 or c = 3)",
    "select k1, count(*) from t group by k1",
    "select k1, k2, count(*) from t group by k1, k2 having count(*) > 2",
    "select a, grouping(a) from t group by rollup(a, b)",
    "select a from t group by cube(a, b)",
    "select a from t group by grouping sets ((a), (b))",
    "select a from t order by a",
    "select a from t order by a asc nulls first",
    "select a from t order by a desc, b asc",
    "select a from t order by 1 desc",
    "select a from t limit 10",
    "select a from t limit 1, 2",
    "select a from t limit 10 offset 5",
    "select a from t order by a limit 3 offset 1",
    "select a, row_number() over (partition by b order by c) as rn from t",
    "select a, sum(b) over (partition by c order by d rows between 2 preceding and current row) from t",
    "select a, rank() over (order by b) from t qualify row_number() over (order by a) > 1",
    "select distinct year + 1, country from sales qualify row_number() over (order by profit + 1) > 1",
    # ---- set operations / CTEs ------------------------------------------
    "select 1 union select 2",
    "select 1 union all select 2",
    "select 1 union distinct select 2",
    "select * from t1 intersect select * from t2",
    "select * from t1 except select * from t2",
    "select 1 union all select 2 union select 3",
    "(select 1) union (select 2)",
    "select a from t union all select a from u order by a limit 5",
    "with c as (select 1 as a) select * from c",
    "with c as (select 1 as a), d as (select 2 as b) select * from c join d on c.a = d.b",
    "with recursive r as (select 1) select * from r",
    "with c (x, y) as (select 1, 2) select * from c",
    "with c as (select 1 as a) select (select max(a) from c) from c",
    "with c as (select 1 as a) delete from t where k in (select a from c)",
    "with c as (select 1 as a) update t set k = 1 where k in (select a from c)",
    "with c as (with d as (select 1) select * from d) select * from c",
    # ---- DML ------------------------------------------------------------
    "insert into t values (1)",
    "insert into t values (1, 'a'), (2, 'b')",
    "insert into t (k1, k2) values (1, 2)",
    "insert into t select * from u",
    "insert into t (k1, k2) select k1, k2 from u",
    "insert into t select * from u where k1 > 0",
    "insert into db.t select * from db.u",
    "insert overwrite table t select * from u",
    "insert into t partition (p1) select * from u",
    "insert into t partition (p1) (k1) select k1 from u",
    "insert into t with label my_label select * from u",
    "insert into t select /*+ SET_VAR(a=1) */ * from u",
    "with c as (select 1) insert into t select * from c",
    "update t set k1 = 1 where k2 = 2",
    "update t set k1 = 1, k2 = k2 + 1 where k3 is not null",
    "update t set k1 = default where k2 = 1",
    "update t a set a.k1 = 1 where a.k2 in (select k from u)",
    "update t a set a.k1 = 1 from u b where a.k = b.k",
    "delete from t",
    "delete from t where k1 = 1",
    "delete from t where k1 in (select k from u)",
    "delete from t using u where t.k = u.k",
    "delete from t partition (p1) where k = 1",
    "merge into t using u on t.k = u.k when matched then update set k1 = 1",
    "merge into t using u on t.k = u.k when matched then delete when not matched then insert (k) values (1)",
    "merge into db.t as target using (select 1 as k) as src on target.k = src.k when matched then delete",
    "copy into t from @stage1",
    "copy into t (k1, k2) from @stage1",
    "truncate table t",
    "truncate table db.t partition (p1)",
    "load label l1 (data infile('s3://b/f.csv') into table tgt2)",
    "load label l1 (data infile('s3://b/f.csv') into table tgt columns terminated by ',' format as 'csv')",
    "load label l1 (data from table src into table tgt)",
    "export table src to 'file:///tmp/out'",
    "export table db.src partition (p1) to 'file:///tmp/out' properties ('format' = 'csv')",
    # ---- DDL: create ----------------------------------------------------
    "create table t (k1 int)",
    "create table if not exists db.t (k1 int not null, k2 varchar(20) null comment 'c')",
    "create table t (k1 int) engine = olap duplicate key(k1) distributed by hash(k1) buckets 3",
    "create table t (k1 int) engine = olap duplicate key(k1) distributed by hash(k1) buckets 3 properties('replication_num' = '1')",
    "create table t (k1 bigint, k2 date) partition by range(k2) (partition p1 values less than ('2024-01-01')) distributed by hash(k1) buckets 1",
    "create table t (k0 datetime not null) auto partition by range (date_trunc(k0, 'day')) () distributed by hash(k0) buckets 1",
    "create table t (k1 int) aggregate key(k1) distributed by hash(k1) buckets 1 rollup (r1 (k1)) properties('replication_num' = '1')",
    "create table t (k1 int) unique key(k1) distributed by random buckets 1",
    "create table t (k1 int, index idx (k1) using inverted) engine = olap duplicate key(k1) distributed by hash(k1) buckets 1",
    "create table t like u",
    "create table t as select 1",
    "create table t (k1 int) as select * from u",
    "create or replace view v as select * from t",
    "create view v as select 1",
    "create view if not exists db.v (a, b) as select 1, 2",
    "create materialized view mv1 as select k1, count(*) from t group by k1",
    "create database if not exists db1",
    "create role r1",
    "create catalog c1 properties ('type' = 'hms')",
    "create storage policy p1 properties ('storage_medium' = 'ssd')",
    "create row policy rp1 on db.t as restrictive to user1 using (k1 = 1)",
    "create stream s1 on table db.t properties ('type' = 'append')",
    "create table t (k1 int) comment 'a table'",
    # ---- DDL: alter / drop ----------------------------------------------
    "alter table t add column k9 int default 0 after k1",
    "alter table t drop column k2",
    "alter table t modify column k2 varchar(40)",
    "alter table t rename column k1 k2",
    "alter table t add partition p2024 values less than ('2024-01-01')",
    "alter table t drop partition p1",
    "alter table t add rollup r2 (k1, k2)",
    "alter table t drop rollup r2",
    "alter table t set ('replication_num' = '2')",
    "alter table db.t add column c int",
    "alter database db1 set properties ('k' = 'v')",
    "alter view v as select 2",
    "drop table t",
    "drop table if exists db.t",
    "drop view if exists v",
    "drop database db1",
    "drop role r1",
    "drop materialized view mv1",
    # ---- metadata / admin ------------------------------------------------
    "show grants",
    "show grants for 'u'@'%'",
    "set global x = 1",
    "show tables",
    "show tables from db1",
    "show databases",
    "show table status",
    "show table status from db1",
    "show create table t",
    "show create materialized view mv1",
    "describe t",
    "desc db.tgt",
    "describe db.t",
    "explain select * from t",
    "explain graph select * from t",
    "explain select * from t where k = 1",
    "set enable_profile = true",
    "set @a = 1",
    "unset variable a",
    "use db1",
    "analyze table t with sync",
    "analyze table db.t",
    "refresh materialized view mv1 complete",
    "admin set frontend config ('k' = 'v')",
    "admin show replica status from db.t",
    "grant 'role1', 'role2' to 'jack'@'%'",
    "revoke 'role1' from 'jack'@'%'",
    "call procedure1(1, 'a')",
    "kill 12345",
    "grant admin_priv on *.*.* to 'user1'",
    "backup snapshot s1 to repo1",
    "restore snapshot s1 from repo1",
    "begin",
    "commit",
    "rollback",
    "show frontend config like '%max%'",
    "show variables like '%timeout%'",
    "help 'select'",
    # ---- statements with comments / layout -------------------------------
    "select 1 -- trailing comment",
    "-- leading comment\nselect 1",
    "select /* block comment */ 1",
    "select 1 /* multi\nline comment */",
    "select /*+ SET_VAR(a=1) */ 1, /*+ leading(t1) */ 2 from t",
    "SELECT 1 AS X FROM T",
    "SeLeCt 1 FrOm T",
    "select\n  a,\n  b\nfrom\n  t\nwhere\n  a = 1\nlimit 1",
    "SELECT 1 as a /* this is comment /* */, 1",
]

# ---------------------------------------------------------------------------
# expression corpus
# ---------------------------------------------------------------------------

EXPRESSIONS = [
    "1",
    "'a'",
    "a",
    "a.b",
    "a.b.c",
    "`a b`",
    "a + 1",
    "a + b * c - d / e % f",
    "a and b or c",
    "not a",
    "-a + b",
    "~a & b | c",
    "a || b",
    "a = b",
    "a between 1 and 2",
    "a in (1, 2, 3)",
    "a like 'x%'",
    "a is null",
    "a is not null",
    "case when a > 1 then 1 else 0 end",
    "cast(a as int)",
    "f(a)",
    "f(a, b, c)",
    "f(a) [1]",
    "f(g(h(a.b)))",
    "count(*)",
    "count(distinct a)",
    "a[1]",
    "a[1:2]",
    "m['k'].f",
    "x || 'a'",
    "x in (1, 2)",
    "interval 1 day",
    "current_date",
    "now()",
    "a + interval 1 day",
    "1 + f(b.c) * t.x.y",
    "array_map(x -> x + 1, arr)",
    "(a + b) * c",
    "exists (select 1 from u)",
    "(select max(x) from u)",
]

# ---------------------------------------------------------------------------
# split corpus
# ---------------------------------------------------------------------------

SPLIT_CASES = [
    "select 1; select 2; select 3",
    "select 1;select 2",
    "select 1 ; select 2 ; select 3 ;",
    "  select 1 ;  ",
    "  ;;  select 1 ;; select 2 ;; ",
    "",
    "   ",
    ";",
    ";;;",
    "-- only a comment",
    "/* only a comment */",
    "select 1; -- after the last one",
    "-- leading\nselect 1; select 2",
    "select ';' as s; select 2",
    "select 'a;b' as s, 'c;d' from t; select 2",
    "select 'it''s;' as s; select 2",
    'select "a;b"; select 2',
    "select `a;b` from t; select 2",
    "select $$a;b$$; select 2",
    "select x'3b'; select 2",
    "select 1 -- trailing ; comment\n; select 2",
    "select 1 /* block ; comment */; select 2",
    "select /* a; b */ 1; select 2",
    "select (select 1; )",
    "select (select 1); select (select 2)",
    "select f(a; b)",
    "select [1; 2]",
    "select 1;\n\nselect 2;\n\nselect 3",
    "select 1;\r\nselect 2;\r\n",
    "select '中；文' as s; select 2",
    "insert into t values (1); update t set k = 2; delete from t; create table t2 (k int)",
    "select 1; select 2 ;; select 3",
    "select 1",
    "SELECT 1;SELECT 2",
    "select 1 /*+ SET_VAR(a=1) */ from t; select 2",
    "select /*+ SET_VAR(a=';') */ 1; select 2",
    "select 1; /* trailing block */",
    "select 1 ; -- c1\n; select 2 ; -- c2",
]

# ---------------------------------------------------------------------------
# hint corpus
# ---------------------------------------------------------------------------

HINT_CASES = [
    ("select 1", "query_timeout", "100"),
    ("select 1", "SET_VAR", "query_timeout=100"),
    ("select /*+ SET_VAR(a=1) */ 1", "a", "99"),
    ("select /*+ SET_VAR(a=1) */ 1", "A", "99"),
    ("select /*+ SET_VAR(a=1) */ 1", "b", "2"),
    ("select /*+ SET_VAR(a=1, b=2) */ 1", "a", "5"),
    ("select /*+ SET_VAR(a=1, b=2) */ 1", "b", "5"),
    ("select /*+ SET_VAR(a=1 b=2) */ 1", "b", "5"),
    ("select /*+ SET_VAR(a = 1) */ 1", "a", "2"),
    ("select /*+ SET_VAR(a=) */ 1", "a", "2"),
    ("select /*+ SET_VAR() */ 1", "a", "2"),
    ("select /*+ SET_VAR */ 1", "SET_VAR", "a=1"),
    ("select /*+ SET_VAR(a='x,y') */ 1", "a", "'z'"),
    ("select /*+ SET_VAR(a='') */ 1", "a", "'STRICT'"),
    ("select /*+ SET_VAR(sql_mode='') */ 1", "sql_mode", "'STRICT'"),
    ("select /*+ leading(t1 t2) */ 1", "leading", "t3"),
    ("select /*+ leading(t1 {t2 t3}) */ 1", "leading", "t4"),
    (
        'select /*+ leading(tl shuffle [skew(tl.c("abc","def"))] tr) */ 1',
        "leading",
        "t2",
    ),
    ("select /*+ USE_MV(mv1) */ 1", "USE_MV", "mv2"),
    ("select /*+ NO_USE_MV(mv1, mv2) */ 1", "NO_USE_MV", "mv3"),
    ("select /*+ SET_VAR(a=1), leading(t1) */ 1", "SET_VAR", "x=1"),
    ("select /*+ SET_VAR(a=1), leading(t1) */ 1", "leading", "t2"),
    ("select /*+ SET_VAR(a=1) leading(t1) */ 1", "a", "2"),
    ("select /*+ SET_VAR(a=1), SET_VAR(b=2) */ 1", "b", "3"),
    ("select /*+ SET_VAR(a=1) */ /*+ SET_VAR(b=2) */ 1", "a", "3"),
    (
        "select /*+ SET_VAR(a=1), leading(t1) */ 1, /*+ leading(t2) */ 2 from t",
        "a",
        "9",
    ),
    ("insert into t /*+ SET_VAR(a=1) */ select 1", "a", "2"),
    ("with c as (select /*+ SET_VAR(a=1) */ 1) select * from c", "a", "2"),
    ("select /*+ */ 1", "a", "1"),
    ("select 1 /* not a hint */", "a", "1"),
    ("select /* normal comment */ 1", "a", "1"),
    ("select /*+ SET_VAR(a=1) */ 1 /* normal */", "a", "2"),
    ("select /*+ SET_VAR(a=1)", "a", "2"),
    ("select 1", "leading", "t1"),
    ("select /*+ SET_VAR(a=1, b=2, c=3) */ 1", "b", "9"),
    ("select /*+ SET_VAR(`quoted key`=1) */ 1", "quoted key", "2"),
    ("select /*+ SET_VAR(中文键=1) */ 1", "中文键", "2"),
    ("select /*+ SET_VAR(a=1, b=(2, 3)) */ 1", "a", "4"),
    ("select /*+ SET_VAR(a=1, b=f(x, y)) */ 1", "b", "g(z)"),
    ("select /*+ SET_VAR(a=1), BROADCAST(t2) */ 1", "BROADCAST", "t3"),
    ("select /*+ SET_VAR(a=1) */ 1; select /*+ SET_VAR(b=2) */ 2", "b", "3"),
    ("select /*+ SET_VAR(a=1,\n b=2) */ 1", "b", "3"),
    ("insert into t values (1)", "a", "1"),
    ("select /*+ SET_VAR(a=1) */ * from t where k = 1", "a", "2"),
]

# ---------------------------------------------------------------------------
# tree corpus (structure, labels, spans)
# ---------------------------------------------------------------------------

TREE_CASES = [
    "select 1",
    "select a, b from t where a = 1 order by b limit 1",
    "select t.a from db.t t",
    "select * from t1 join t2 on t1.k = t2.k",
    "select * from (select 1) x",
    "select count(*) from t group by a having count(*) > 1",
    "with c as (select 1) select * from c",
    "select 1 union all select 2",
    "insert into t (k) values (1)",
    "update t set k = 1 where j = 2",
    "delete from t where k = 1",
    "create table t (k1 int, k2 varchar(10)) engine = olap duplicate key(k1)",
    "create table t like u",
    "create view v as select 1",
    "alter table t add column k int",
    "drop table if exists t",
    "show grants",
    "show grants for 'u'@'%'",
    "set global x = 1",
    "show tables",
    "desc t",
    "set a = 1",
    "select /*+ SET_VAR(a=1) */ 1",
    "select '中' as s, `列` from `表`",
    "select\n  a\nfrom\n  t",
    "select a from t -- comment\n",
    "select 1",
    "select case when a then 1 else 2 end from t",
    "select a + b * c from t",
    "select not a and b or c from t",
    "select a in (1, 2) from t",
    "select f(a, b) from t",
    "select a[1:2] from t",
    "merge into t using u on t.k = u.k when matched then delete",
    "load label l (data infile('f') into table t)",
    "export table t to 'file:///tmp/x'",
    "truncate table t",
    "analyze table t",
    "select * from numbers('n' = '1')",
    "select * from unnest([1]) as x",
    "select 1 as x, 2 y from t",
]

# ---------------------------------------------------------------------------
# format corpus
# ---------------------------------------------------------------------------

FORMAT_CASES = [
    ("select a,b from t where x=1 limit 3", 2),
    ("select a,b from t where x=1 limit 3", 4),
    ("select a,b from t where x=1 limit 3", 0),
    ("select * from t", 2),
    ("select 1", 2),
    ("", 2),
    ("   ", 2),
    ("select a from (select b from t where c=1) x where d=2", 2),
    ("select 1 union all select 2", 2),
    ("with c as (select 1) select * from c", 2),
    ("insert into t values (1, 'a')", 2),
    ("create table t (k int)", 2),
    ("select 'a  b' as x from t", 2),
    ("SELECT A,B FROM T", 2),
    ("select a/* c */, b from t", 2),
    ("select a, -- c\n b from t", 2),
    ("select f(a,b) from t group by a order by b desc limit 1 offset 2", 2),
    ("select a from t1 join t2 on t1.k=t2.k where a=1", 2),
    ("select (a+b)*c from t", 2),
    ("select * from t where (a=1 and b=2) or c=3", 2),
    ("analyze table t with sync", 2),
    ("show create table t", 2),
    ("\tselect\t1\t", 2),
    ("select `a b`, 'c d' from `e f`", 2),
]

# ---------------------------------------------------------------------------
# error corpus
# ---------------------------------------------------------------------------

ERROR_CASES = [
    "select from",
    "select * from",
    "select * from t where",
    "select 1 +",
    "select (1",
    "selec 1",
    "create table",
    "create table t (",
    "insert into",
    "update t set",
    "delete from",
    "drop",
    "select 1 2",
    "select * from t group",
    "select * from t order by",
    "select * from t limit",
    "select case when 1 then 2",
    "with c as (select 1",
    "select * from t where a in",
    "select 1;\nselect * from",
    "select `unterminated",
    "select 'unterminated",
    "select * from 1",
    "values (1",
    "@@@",
]


# ---------------------------------------------------------------------------
# rewrite corpus
# ---------------------------------------------------------------------------

#: (op, sql, a, b, deep) -- a is the limit / the \x1f list, b the offset.
REWRITE_CASES = [
    # ---- limit ---------------------------------------------------------
    ("limit-set", "select * from t limit 10", "5", "-", "0"),
    ("limit-set", "select * from t limit 10 offset 3", "5", "-", "0"),
    ("limit-set", "select * from t limit 3, 10", "5", "-", "0"),
    ("limit-set", "select * from t", "5", "-", "0"),
    ("limit-set", "select a from t order by a", "1", "-", "0"),
    ("limit-set", "select 1 -- trailing", "5", "-", "0"),
    ("limit-set", "select * from t union all select * from u", "5", "-", "0"),
    ("limit-set", "select * from (select 1 limit 100) x", "5", "-", "0"),
    ("limit-set", "select * from (select 1 limit 100) x", "5", "-", "1"),
    ("limit-offset", "select * from t", "5", "3", "0"),
    ("limit-offset", "select * from t limit 10", "5", "3", "0"),
    ("limit-min", "select * from t limit 10", "5", "-", "0"),
    ("limit-min", "select * from t limit 3", "5", "-", "0"),
    ("limit-min", "select * from t limit 5", "5", "-", "0"),
    ("limit-min", "select * from t limit 2, 10", "5", "-", "0"),
    ("limit-min", "select * from t limit 10 offset 2", "4", "-", "0"),
    ("limit-min", "insert into t select * from u limit 10", "5", "-", "0"),
    ("limit-min", "select 1", "5", "-", "0"),
    ("limit-set", "show tables", "5", "-", "0"),
    ("limit-set", "select 1; select 2", "5", "-", "0"),
    # ---- select --------------------------------------------------------
    ("select-allow", "select a, b, c from t", "a\x1fb", "-", "0"),
    ("select-allow", "select a, b, c from t", "a\x1fb\x1fc", "-", "0"),
    ("select-allow", "select a as x, b from t", "x", "-", "0"),
    ("select-allow", "select a as x, b from t", "a", "-", "0"),
    ("select-allow", "select t.a, u.b from t join u on t.k = u.k", "a", "-", "0"),
    ("select-allow", "select a + b as s, c from t", "a\x1fb", "-", "0"),
    ("select-allow", "select count(*), a from t", "a", "-", "0"),
    ("select-allow", "select max(*), a from t", "a", "-", "0"),
    ("select-allow", "select sum(a)*2, b from t", "a", "-", "0"),
    ("select-deny", "select count(*), a from t", "b", "-", "0"),
    ("select-allow", "select 1, a from t", "a", "-", "0"),
    ("select-allow", "select * from t", "a\x1fb", "-", "0"),
    ("select-allow", "select t.* from t", "a\x1fb", "-", "0"),
    (
        "select-allow",
        "select * from t union all select a, b from u",
        "a\x1fb",
        "-",
        "0",
    ),
    ("select-allow", "select a from (select a, b from t) x", "a", "-", "0"),
    ("select-allow", "select a from (select a, b from t) x", "a", "-", "1"),
    ("select-deny", "select a, b, c from t", "c", "-", "0"),
    ("select-deny", "select a, b from t", "z", "-", "0"),
    ("select-deny", "select a as x, b from t", "x", "-", "0"),
    ("select-deny", "select a + b as s, c from t", "a", "-", "0"),
    ("select-deny", "select * from t", "a\x1fb", "-", "0"),
    ("select-deny", "select t.* from t", "b", "-", "0"),
    ("select-deny", "select * except (x) from t", "a", "-", "0"),
    ("select-deny", "select * replace (a + 1 as a) from t", "b", "-", "0"),
    ("select-deny", "select * from t union all select c, d from u", "c", "-", "0"),
    ("select-allow", "select a, b from t", "", "-", "0"),
    ("select-allow", "insert into t values (1)", "a", "-", "0"),
    # ---- where ---------------------------------------------------------
    ("where-allow", "select * from t", "region = 'cn'", "-", "0"),
    ("where-allow", "select * from t where k = 1", "region = 'cn'", "-", "0"),
    (
        "where-allow",
        "select * from t where k = 1",
        "region = 'cn'\x1fregion = 'us'",
        "-",
        "0",
    ),
    ("where-allow", "select a from t group by a", "k > 0", "-", "0"),
    ("where-allow", "select a from t order by a", "k > 0", "-", "0"),
    ("where-allow", "select a from t order by a limit 1", "k > 0", "-", "0"),
    ("where-deny", "select * from t", "k = 2", "-", "0"),
    ("where-deny", "select * from t where k = 1", "k = 2", "-", "0"),
    ("where-deny", "select * from t where k = 1", "k = 2\x1fk = 3", "-", "0"),
    ("where-deny", "select * from t where k = 1 and j = 2", "k = 3", "-", "0"),
    ("where-allow", "select a from t union all select a from u", "k > 0", "-", "0"),
    ("where-deny", "select a from (select 1) x", "k = 1", "-", "0"),
    ("where-deny", "select a from (select 1) x", "k = 1", "-", "1"),
    ("where-deny", "delete from t", "k = 1", "-", "0"),
    ("where-deny", "delete from t where x = 1", "k = 2", "-", "0"),
    ("where-allow", "update t set k = 1", "v = 1", "-", "0"),
    ("where-allow", "with c as (select 1) select * from c", "k > 0", "-", "0"),
    ("where-deny", "select 1", "k = 1", "-", "0"),
    ("where-allow", "show tables", "k > 0", "-", "0"),
    ("where-deny", "select * from t", "", "-", "0"),
]


# A generated statement x operation matrix.  It is deliberately exhaustive over
# a hand-picked set of shapes rather than a random sample: the shapes are chosen
# to cover every clause position a rewrite can touch, every statement kind that
# supports one, and every way a rewrite can refuse.  Each combination is stored
# with its expected output, and the tests additionally require every output to
# re-parse, so a rewrite that produces invalid SQL cannot be recorded as
# correct.
MATRIX_STATEMENTS = [
    # plain projections
    "select a from t",
    "select 1",
    "select a as x, b from t",
    "select a + b as s, c from t",
    "select case when a > 1 then 1 else 0 end as c from t",
    "select count(*), a from t",
    "select max(*), a from t",
    "select sum(a)*2, b from t",
    "select distinct a from t",
    # wildcards
    "select * from t",
    "select t.* from t",
    "select a.*, b from t",
    "select * except (a) from t",
    "select * replace (a + 1 as a) from t",
    "select id, t.id, *from t",
    # clause ladders
    "select a from t where k = 1",
    "select a from t group by a",
    "select a from t having count(*) > 1",
    "select a from t qualify row_number() over () = 1",
    "select a from t order by a",
    "select a from t order by a limit 3",
    "select a from t limit 3, 4",
    "select a from t limit 3 offset 4",
    "select a from t where k = 1 group by a having count(*) > 1 order by a limit 3",
    # set operations and parens
    "select a from t union all select b from u",
    "select a from t union all select b from u limit 9",
    "(select 1 union all select 1) limit 1",
    "select a from t except select b from u",
    # sources that open a scope
    "with c as (select 1) select * from c",
    "with c as (select a from t where k = 1) select c.a from c",
    "select * from (select a from t) x",
    "select * from (select a from t where k = 2) x",
    "select * from (select * from (select a from t limit 4) y) x",
    "select * from (select a from t) x where x.a > 0",
    # predicates that open a scope
    "select a from t where a in (select a from u)",
    "select a from t where a not in (select a from u)",
    "select a from t where exists (select 1 from u)",
    "select a from t where a = (select max(a) from u)",
    # joins and several tables
    "select a from t join u on t.k = u.k",
    "select a from t, u",
    # windows
    "select rank() over (partition by a order by b) as r from t",
    "select a from t order by row_number() over (partition by a order by b)",
    # DML and DDL
    "insert into t select a from u",
    "insert into t values (1, 2)",
    "insert overwrite table t select a from u",
    "update t set k = 1 where v = 2",
    "update t set k = 1 limit 3",
    "delete from t where k = 1",
    "delete from t order by c1 limit 10",
    "create table x as select a from t",
    # the outfile clause sits after every other clause, so LIMIT must precede it
    "select * from t into outfile 'f.csv' format as csv",
    "select * from t where k = 1 into outfile 'f.csv'",
    "select * from t order by a into outfile 'f.csv' format as csv",
    # shapes that support nothing
    "show tables",
    "explain select a from t",
    # text trivia a rewrite must not damage
    "select a from t;",
    "select a from t -- note",
    "select a from t /* block */",
]


def _matrix_ops():
    """The operations applied to every matrix statement.

    Four families, each meaning something different for the target cycle: set a
    value, shrink it, filter columns, add predicates.  The `deep` variants are
    a separate family because they reach into a subquery.
    """
    ops = []
    for n in (0, 1, 5, 100, 1000):
        ops.append((f"limit-set", str(n), "-", "0"))
    for n, offset in ((5, 0), (10, 3), (0, 7)):
        ops.append(("limit-offset", str(n), str(offset), "0"))
    for n in (1, 5, 10, 1000):
        ops.append(("limit-min", str(n), "-", "0"))
    for allow in ("a", "z", "a\x1fb", "t.a", "s"):
        ops.append(("select-allow", allow, "-", "0"))
    for deny in ("a", "z", "a\x1fb", "b"):
        ops.append(("select-deny", deny, "-", "0"))
    ops.append(("where-allow", "p = 1", "-", "0"))
    ops.append(("where-allow", "p = 1\x1fq = 2", "-", "0"))
    ops.append(("where-deny", "p = 1", "-", "0"))
    ops.append(("where-deny", "p = 1\x1fq = 2", "-", "0"))
    for n in (0, 5):
        ops.append(("limit-set", str(n), "-", "1"))
    ops.append(("limit-min", "5", "-", "1"))
    ops.append(("select-allow", "a", "-", "1"))
    ops.append(("select-deny", "b", "-", "1"))
    ops.append(("where-allow", "p = 1", "-", "1"))
    ops.append(("where-deny", "q = 2", "-", "1"))
    return ops


#: One row per matrix combination, in statement-major order.
MATRIX_CASES = [
    (op, text, a, b, deep)
    for text in MATRIX_STATEMENTS
    for op, a, b, deep in _matrix_ops()
]


def _rewrite_call(op: str, sql_text: str, a: str, b: str, deep: bool) -> str:
    from doris_parser import sql as api  # type: ignore

    values = [v for v in a.split("\x1f") if v != ""]
    if op == "limit-set":
        return api.rewrite_limit(sql_text, int(a), deep=deep)
    if op == "limit-offset":
        return api.rewrite_limit(sql_text, int(a), offset=int(b), deep=deep)
    if op == "limit-min":
        return api.rewrite_limit(sql_text, int(a), mode="min", deep=deep)
    if op == "select-allow":
        return api.rewrite_select(sql_text, allow=values, deep=deep)
    if op == "select-deny":
        return api.rewrite_select(sql_text, deny=values, deep=deep)
    if op == "where-allow":
        return api.rewrite_where(sql_text, allow=values, deep=deep)
    if op == "where-deny":
        return api.rewrite_where(sql_text, deny=values, deep=deep)
    raise ValueError(f"unknown rewrite op {op!r}")


def build_rewrite_row(op: str, sql_text: str, a: str, b: str, deep: str) -> str:
    from doris_parser import sql as api  # type: ignore

    try:
        expected = _rewrite_call(op, sql_text, a, b, deep == "1")
    except api.RewriteError as exc:
        expected = "!" + str(exc)
    fields = [op, sql_text, a, b, deep, expected]
    return "\t".join(escape(f) for f in fields)


# ---------------------------------------------------------------------------
# serialization helpers
# ---------------------------------------------------------------------------


def _serialize_tables(tables) -> str:
    return "\x1f".join(
        ":".join([
            t.kind,
            t.catalog or "-",
            t.database or "-",
            t.name or "-",
            t.alias or "-",
            t.text,
        ])
        for t in tables
    )


def build_row(statement) -> str:
    """Serialize one statement into the twelve fields of the corpus row."""
    tables = _serialize_tables(statement.tables)
    columns = "\x1f".join(
        ":".join([c.name, c.alias or "-", c.text]) for c in statement.columns
    )
    flags = ",".join(
        "1" if flag else "0"
        for flag in (
            statement.has_where,
            statement.has_group_by,
            statement.has_order_by,
            statement.has_having,
            statement.has_qualify,
            statement.has_limit,
            statement.has_join,
        )
    )
    clauses = [
        statement.where,
        statement.group_by,
        statement.having,
        statement.qualify,
        statement.limit,
        statement.order_by,
    ]
    fields = [
        statement.category,
        statement.kind,
        tables,
        "\x1f".join(statement.ctes),
        columns,
        flags,
        "\x1f".join("-" if c is None else c for c in clauses),
        statement.sql,
        statement.formatted,
        _serialize_tables(statement.input_tables),
        _serialize_tables(statement.output_tables),
        "\x1f".join(h.text for h in statement.hints),
    ]
    return "\t".join(escape(f) for f in fields)


def build_split_row(sql: str) -> str:
    from doris_parser import sql as api  # type: ignore

    parts = api.split_sql(sql)
    return "\t".join(escape(v) for v in (sql, "\x1f".join(parts)))


def build_hint_row(sql: str, key: str, value: str) -> str:
    from doris_parser import sql as api  # type: ignore

    get = api.hint_value(sql, key)
    after_set = api.set_hint_value(sql, key, value)
    after_remove = api.remove_hint(sql, key)
    after_clear = api.clear_hints(sql)
    fields = [
        sql,
        key,
        value,
        "-" if get is None else get,
        after_set,
        after_remove,
        after_clear,
    ]
    return "\t".join(escape(f) for f in fields)


def build_expression_row(sql: str) -> str:
    from doris_parser import sql as api  # type: ignore

    expr = api.parse_expression(sql)
    return "\t".join(escape(v) for v in (sql, "\x1f".join(expr.columns), expr.sql))


def build_tree_row(sql: str) -> str:
    from doris_parser import sql as api  # type: ignore

    statement = api.parse_one(sql)
    parts = []
    for node in statement.node.walk():
        parts.append(f"{node.kind}:{node.alt or '-'}:{node.start}:{node.end}")
    return "\t".join(escape(v) for v in (sql, "\x1f".join(parts)))


def build_format_row(sql: str, indent: int) -> str:
    from doris_parser import sql as api  # type: ignore

    return "\t".join(escape(v) for v in (sql, str(indent), api.format_sql(sql, indent)))


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--official", type=int, default=0, help="sample N official cases")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--outdir", default=os.path.join(ROOT, "testdata", "api"))
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    import doris_parser as dp  # type: ignore
    from doris_parser import sql  # type: ignore

    cases = list(CURATED)
    if args.official:
        official = os.path.join(ROOT, "testdata", "official", "fe-cases.txt")
        pool: list[str] = []
        if os.path.exists(official):
            with open(official, encoding="utf-8") as fh:
                for line in fh:
                    text = unescape(line.rstrip("\n"))
                    try:
                        sql.parse_one(text)
                    except dp.ParseError:
                        continue
                    pool.append(text)
        random.Random(args.seed).shuffle(pool)
        cases.extend(pool[: args.official])

    rows: list[str] = []
    kept: list[str] = []
    dropped: list[str] = []
    kinds: collections.Counter = collections.Counter()
    categories: collections.Counter = collections.Counter()
    for text in cases:
        try:
            statement = sql.parse_one(text)
        except dp.ParseError:
            if text in CURATED:
                dropped.append(text)
            continue
        kept.append(text)
        rows.append(build_row(statement))
        kinds[statement.kind] += 1
        categories[statement.category] += 1

    os.makedirs(args.outdir, exist_ok=True)
    with open(os.path.join(args.outdir, "cases.txt"), "w", encoding="utf-8") as fh:
        for text in kept:
            fh.write(escape(text) + "\n")
    with open(os.path.join(args.outdir, "expected.tsv"), "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(row + "\n")
    with open(os.path.join(args.outdir, "split.tsv"), "w", encoding="utf-8") as fh:
        for text in SPLIT_CASES:
            fh.write(build_split_row(text) + "\n")
    with open(os.path.join(args.outdir, "hints.tsv"), "w", encoding="utf-8") as fh:
        for text, key, value in HINT_CASES:
            fh.write(build_hint_row(text, key, value) + "\n")
    expression_rows: list[str] = []
    expression_dropped: list[str] = []
    for text in EXPRESSIONS:
        try:
            expression_rows.append(build_expression_row(text))
        except dp.ParseError:
            expression_dropped.append(text)
    with open(
        os.path.join(args.outdir, "expressions.tsv"), "w", encoding="utf-8"
    ) as fh:
        for row in expression_rows:
            fh.write(row + "\n")
    tree_rows: list[str] = []
    tree_dropped: list[str] = []
    for text in TREE_CASES:
        try:
            tree_rows.append(build_tree_row(text))
        except dp.ParseError:
            tree_dropped.append(text)
    with open(os.path.join(args.outdir, "tree.tsv"), "w", encoding="utf-8") as fh:
        for row in tree_rows:
            fh.write(row + "\n")
    with open(os.path.join(args.outdir, "format.tsv"), "w", encoding="utf-8") as fh:
        for text, indent in FORMAT_CASES:
            fh.write(build_format_row(text, indent) + "\n")
    with open(os.path.join(args.outdir, "rewrite.tsv"), "w", encoding="utf-8") as fh:
        for op, sql_text, a, b, deep in REWRITE_CASES:
            fh.write(build_rewrite_row(op, sql_text, a, b, deep) + "\n")
    matrix_rows: list[str] = []
    matrix_skipped: list[str] = []
    for op, sql_text, a, b, deep in MATRIX_CASES:
        try:
            sql.parse_one(sql_text)
        except dp.ParseError:
            # The matrix is written by hand, so a statement the grammar rejects
            # is a mistake in the matrix, not something to record.
            matrix_skipped.append(sql_text)
            continue
        row = build_rewrite_row(op, sql_text, a, b, deep)
        # The output of a successful rewrite has to be SQL again.  A row whose
        # expected value does not re-parse would pin broken output as correct.
        expected = row.split("\t")[-1]
        if not expected.startswith("!"):
            try:
                sql.parse_one(unescape(expected))
            except dp.ParseError as exc:
                raise SystemExit(
                    f"rewrite matrix produced invalid SQL\n"
                    f"  op   {op}\n  in   {sql_text}\n"
                    f"  out  {unescape(expected)}\n  err  {exc}"
                )
        matrix_rows.append(row)
    with open(
        os.path.join(args.outdir, "rewrite_matrix.tsv"), "w", encoding="utf-8"
    ) as fh:
        for row in matrix_rows:
            fh.write(row + "\n")
    with open(os.path.join(args.outdir, "errors.tsv"), "w", encoding="utf-8") as fh:
        for text in ERROR_CASES:
            try:
                sql.parse_one(text)
            except dp.ParseError as exc:
                fh.write(
                    "\t".join(escape(v) for v in (text, str(exc.line), str(exc.column)))
                    + "\n"
                )

    if not args.quiet:
        print(
            f"api corpus: {len(kept)} statements, {len(SPLIT_CASES)} split, "
            f"{len(HINT_CASES)} hint, {len(EXPRESSIONS)} expression, "
            f"{len(TREE_CASES)} tree, {len(FORMAT_CASES)} format, "
            f"{len(ERROR_CASES)} error, {len(REWRITE_CASES)} rewrite cases -> {args.outdir}"
        )
        print("categories:", dict(sorted(categories.items())))
        print(f"distinct kinds: {len(kinds)}")
        if expression_dropped:
            print(
                f"dropped {len(expression_dropped)} expressions: {expression_dropped}"
            )
        if tree_dropped:
            print(f"dropped {len(tree_dropped)} tree cases: {tree_dropped}")
        if dropped:
            print(f"dropped {len(dropped)} curated statements that do not parse:")
            for text in dropped:
                print("  -", text[:110])
    return 0


if __name__ == "__main__":
    sys.exit(main())
