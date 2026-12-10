"""Example 1 - the low-level layer: tokens, raw trees, any grammar rule.

    python3 examples/python/01_raw.py

``import doris_parser`` is the low-level layer: the lexer, the parser VM and the
raw parse tree.  It has no opinions about SQL.  You choose the entry rule and
get back exactly the tree the grammar describes.

The other two ports print the same text, so the three can be diffed:

    python3 examples/python/01_raw.py > /tmp/py.txt
    (cd examples/go && go run ./01_raw) > /tmp/go.txt
    (cd examples/rust && cargo run --quiet --bin 01_raw) > /tmp/rs.txt
    diff /tmp/py.txt /tmp/go.txt && diff /tmp/py.txt /tmp/rs.txt
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "python"))

import doris_parser  # noqa: E402


def section(title: str) -> None:
    print()
    print(f"## {title}")


def visible(text: str) -> str:
    """Render text on one line so that whitespace tokens stay readable."""
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")


SQL = "SELECT u.id, count(*) AS n\nFROM users u\nWHERE u.age > 18"


# ---------------------------------------------------------------------------
section("tokens: symbolic name, channel, position, text")

# Every token carries its symbolic name, its exact text, a 1-based line/column
# and a code point offset.  Channel 0 is the parser's stream; 1 is whitespace
# and "--" comments; 2 is block comments.
tokens = doris_parser.tokenize(SQL)
visible_tokens = [t for t in tokens if t.channel == 0]
print(f"total={len(tokens)} visible={len(visible_tokens)} hidden={len(tokens) - len(visible_tokens)}")
for token in visible_tokens[:6]:
    print(
        f"{token.name:<14} channel={token.channel} "
        f"line={token.line} col={token.column} start={token.start} "
        f'text="{visible(token.text)}"'
    )
print("...")
for token in tokens:
    if token.channel != 0:
        print(f'{token.name:<14} channel={token.channel} text="{visible(token.text)}"')
        break

# Only the default channel reaches the parser, and the stream always ends with
# an EOF token.
print(f"last token={visible_tokens[-1].name} eof={str(visible_tokens[-1].is_eof).lower()}")

# ---------------------------------------------------------------------------
section("the whole script: multiStatements")

tree = doris_parser.parse("SELECT 1; SELECT 2")
print(f"rule={tree.rule} children={len(tree.children)}")
print(f"statements={len(tree.find_all('statement'))}")
print(f"select keywords={len([x for x in tree.walk() if isinstance(x, doris_parser.Token) and x.name == 'SELECT'])}")

# ---------------------------------------------------------------------------
section("any grammar rule can be the entry point")

for entry, text in [
    ("singleStatement", "select 1"),
    ("expressionWithEof", "a + 1 * f(b)"),
    ("query", "select * from t"),
    ("statement", "insert into t values (1)"),
]:
    node = doris_parser.parse(text, entry)
    print(f"{entry:<18} rule={node.rule}")

# ---------------------------------------------------------------------------
section("the s-expression, as the ANTLR reference parser prints it")

expr = doris_parser.parse_expression("a + 1")
# sexpr() keeps the alternative labels; include_alt=False drops them, which is
# exactly ANTLR's toStringTree() and what the conformance corpus compares.
print(f"with alternatives: {expr.sexpr()}")
print(f"rule names only  : {expr.sexpr(include_alt=False)}")

# ---------------------------------------------------------------------------
section("walking and searching the tree")

# walk() yields nodes and tokens in document order; find_all() keeps the nodes
# of one rule, or of one labelled alternative.
items = list(tree.walk())
print(f"walk items={len(items)} nodes={len([x for x in items if isinstance(x, doris_parser.Node)])} "
      f"tokens={len([x for x in items if isinstance(x, doris_parser.Token)])}")
print(f"find_all('query')={len(tree.find_all('query'))}")
print(f"find_all('arithmeticBinary')={len(doris_parser.parse_expression('a + 1 * b').find_all('arithmeticBinary'))}")

# The raw tree knows its spans; text() slices the original source.
first = tree.find_all("statement")[0]
print(f"statement[0] span={first.start}..{first.end} text='{first.text('SELECT 1; SELECT 2')}'")

# ---------------------------------------------------------------------------
section("options")

# case_sensitive turns off the keyword folding Doris applies by default;
# no_backslash_escapes switches the string literal rules.
for flag in (False, True):
    outcome = "ok"
    try:
        doris_parser.parse("SeLeCt 1", case_sensitive=flag)
    except doris_parser.ParseError:
        outcome = "rejected"
    print(f"case_sensitive={str(flag).lower():<5} 'SeLeCt 1' -> {outcome}")

escaped = "select 'a\\'b'"
for flag in (False, True):
    names = [t.name for t in doris_parser.tokenize(escaped, no_backslash_escapes=flag) if t.channel == 0]
    print(f"no_backslash_escapes={str(flag).lower():<5} -> [{', '.join(names)}]")
