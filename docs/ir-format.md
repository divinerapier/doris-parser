# Parse table & runtime specification

This document is the contract between the grammar compiler
(`tools/doris_grammar`) and the three language runtimes.  The Go and Rust
libraries are *ports* of the Python reference implementation
(`python/doris_parser`); they must produce byte identical
s-expressions for the same input.

Read this together with:

* `python/doris_parser/lexer.py` — lexer reference implementation
* `python/doris_parser/parser.py` — virtual machine reference implementation
* `python/doris_parser/tree.py` — tree model
* `python/doris_parser/tables.py` — table views / opcode constants
* `go/tables_gen.go`.`, `rust/src/tables_gen.rs` — generated tables

## 1. Pipeline

```
grammar/DorisLexer.g4   ─┐
grammar/DorisParser.g4  ─┴─► tools/doris_grammar ─► build/doris.ir.json
                                                   ├─ python/doris_parser/_tables.py
                                                   ├─ go/tables_gen.go
                                                   └─ rust/src/tables_gen.rs
```

The generated tables are checked in.  Regenerate with `make generate` (needs
Python 3 only).  Do not edit generated files by hand.

## 2. Tokens

Token kinds are `1..N` in **lexer rule declaration order** (fragment rules are
skipped).  Kind `0` is EOF.  `tokenNames[i-1]` is the symbolic name,
`tokenDisplay[i-1]` the display text used in error messages.

A token has: `kind`, `name`, `text`, `start` (**code point** offset),
`line` (1-based), `column` (1-based), `channel`.

Channels: `0` default, `1` hidden (whitespace and `--` comments), `2` block
comments.  The parser only sees channel `0` tokens; the token stream passed to
the parser always ends with an EOF token (kind `0`).

## 3. Lexer

### Tables

| Go | Rust | Contents |
| --- | --- | --- |
| `tokenNames` | `TOKEN_NAMES` | symbolic names, index = kind-1 |
| `tokenDisplay` | `TOKEN_DISPLAY` | display strings, index = kind-1 |
| `lexerRuleCommands` | `LEXER_RULE_COMMANDS` | per token rule command (index = kind-1) |
| `lexerRuleAcceptPred` | `LEXER_RULE_ACCEPT_PRED` | per token rule accept predicate name, `""`/empty when none |
| `lexerSpecial` | `LEXER_SPECIAL` | rules matched by hand written scanners |
| `lexerVariants` | `LEXER_VARIANTS` | one or two automata (see below) |

Command kinds (integer): `0` none, `1` skip, `2` channel, `3` type, `4` more.

Automaton:

```go
type automaton struct {
    accept  []int32 // per state: token kind or 0
    edgeOff []int32 // CSR offsets, len = states+1
    edgeLo  []int32 // inclusive code point range start
    edgeHi  []int32 // inclusive code point range end
    edgeTo  []int32 // target state
}
```

`lexerVariants[0]` is the default automaton; `lexerVariants[1]` (when present)
is the one for `no_backslash_escapes = true`.  Select the variant once at
lexer construction.

### Algorithm

```
pos = 0
while pos < len(src):
    kind, length = scanDfa(src, pos)          # longest accept, see below
    skind, slen  = scanSpecial(src, pos)      # each special rule matcher
    if slen > length or (slen == length and slen > 0 and skind < kind):
        kind, length = skind, slen
    if length == 0: error                    # cannot happen: UNRECOGNIZED catch-all
    text = src[pos:pos+length]
    cmd  = command for kind
    ... apply command, append token, advance line/column ...
    pos += length
append EOF token
```

`scanDfa`:

```
state = 0; bestKind = 0; bestLen = 0
p = pos
while p < len(src):
    cp = src[p]
    if caseInsensitive: cp = upper(cp)        # Character.toUpperCase semantics
    state = step(state, cp)                   # binary search in edge ranges
    if state < 0: break
    p += 1
    kind = accept[state]
    if kind != 0:
        pred = acceptPred[kind-1]
        if pred == "" or acceptPredicate(pred, src, p):
            bestKind = kind; bestLen = p - pos
return bestKind, bestLen
```

`acceptPredicate("is_valid_decimal", src, p)` mirrors
`DorisLexer.isValidDecimal()`: the code point at `p` (EOF when `p == len`) must
not be `A`–`Z`, `0`–`9` or `_`, **after the same case folding**.  (The original
Java predicate is case sensitive on the folded stream, so lowercase letters do
*not* invalidate a decimal.)

Special rules: `matcher` currently only has `"nested_block_comment"`.  It
reproduces the ANTLR semantics of
`COMMENT_START ( BRACKETED_COMMENT | . )*? '*/'` exactly, which is *not* plain
depth counting:

* the lazy loop exits at the first `*/` that is not consumed by a **complete**
  nested comment (`/* a */ b */` ends at the first `*/`);
* a complete nested comment is skipped as a unit
  (`/* a /* b */ c */` is one token);
* a nested comment that cannot be closed degrades to ordinary characters, so
  `/* a /* b */` ends at its only `*/` and `/* unterminated` does not match at
  all (the `COMMENT_START` token wins).

The reference implementation computes a right-to-left table
(`loop[j]` = end offset of the loop scanning from `j`), which keeps the scan
linear.

Command application: `skip` emits nothing; `channel` sets the token channel to
`value`; `type` replaces the kind with `value`; `more` is unused by this
grammar (emitting is fine).

Line/column: start at line 1, column 1.  For every code point of an emitted
(or skipped) token: `\n` → line++, column = 1; otherwise column++.

## 4. Parser tables

| Go | Rust | Contents |
| --- | --- | --- |
| `parserRuleNames` | `PARSER_RULE_NAMES` | rule names, index = rule id |
| `parserRuleKinds` | `PARSER_RULE_KINDS` | `0` normal, `1` left recursive |
| `parserAltLabels` | `PARSER_ALT_LABELS` | alternative labels, index 0 = "" |
| `parserPredicates` | `PARSER_PREDICATES` | predicate names |
| `parserProgram` | `PARSER_PROGRAM` | flat program: `[op, a, b]` triples |
| `parserRuleAlts` | `PARSER_RULES` | per rule alternatives / LR metadata |
| `parserSets` | `PARSER_SETS` | token kind sets |
| `parserChoiceTables` | `PARSER_CHOICE_TABLES` | FIRST-dispatched choice tables |

```
altEntry { label:int32, pc:int32, prec:int32, firstSet:int32, nullable:bool }
ruleMeta { lr:bool, primaries:[]altEntry, suffixes:[]altEntry,
           suffixHeadLabel:[]int32, alts:[]altEntry }
choiceEntry { pc:int32, set:int32, nullable:bool }
```

`firstSet` / `set` values are indexes into the sets table; `label` indexes
`altLabels` (`0` = no label); `suffixHeadLabel[i]` is the label attached to the
left operand of suffix alternative `i` (`0` = none).

### Opcodes

| op | name | a | b |
| --- | --- | --- | --- |
| 1 | TOKEN | token kind | – |
| 2 | SET | set id | – |
| 3 | NOTSET | set id | – |
| 4 | ANY | – | – |
| 5 | EOF | – | – |
| 6 | RULE | rule id | – |
| 7 | RULE_PREC | rule id | minimum precedence |
| 8 | SPLIT | target pc | – (legacy, unused) |
| 9 | JMP | target pc | – |
| 10 | STAR | body pc | pc after body |
| 11 | PLUS | body pc | pc after body |
| 12 | OPT | body pc | pc after body |
| 13 | BLOCK_END | – | – |
| 14 | LABEL_MARK | label id | – |
| 15 | LABEL_ATTACH | label id | – |
| 16 | PRED | predicate id | – |
| 17 | ALT_END | – | – |
| 18 | CHOICE | choice table id | pc after choice |
| 19 | CHECK_FOLLOW | set id | – |

## 5. Virtual machine

Execute `run(pc, node)` until an `ALT_END`/`BLOCK_END` terminator; return the
terminator pc, or failure.  State to save/restore at choice points:

```
pos, len(node.children), len(node.labelEvents), len(marks)
```

`marks` is a stack of `(node, childrenLength)` used by `LABEL_MARK` /
`LABEL_ATTACH`.

* `TOKEN`/`SET`/`NOTSET`/`ANY`/`EOF`: compare the current token, append it to
  `node.children`, advance.  On mismatch record the expectation and fail.
* `RULE` / `RULE_PREC`: parse a child rule (precedence 0 / b) and append it.
* `SPLIT`: try `pc + 3`; on failure restore and jump to `a` (legacy path).
* `JMP`: `pc = a`.
* `STAR a b`: repeat `run(a, node)` while it succeeds and consumes input;
  on failure restore the iteration.  Then `pc = b`.
* `PLUS a b`: as STAR but the first iteration must succeed.
* `OPT a b`: try `run(a, node)`, restore on failure; `pc = b`.
* `BLOCK_END`/`ALT_END`: return this pc.
* `LABEL_MARK a`: push `(node, len(node.children))`.
* `LABEL_ATTACH a`: pop the mark, append `(labelName, childIndex)` events for
  every child matched since the mark.
* `PRED a`: fail when the predicate is false.  Values: `ansi_sql` =
  option, `not_ansi_sql` = !option (constant for a parse).
* `CHOICE a b`: FIRST-guided ordered choice, see below.  `b` is the pc after
  the choice block.
* `CHECK_FOLLOW a`: fail when the next token kind is not in set `a`, unless
  the next token is EOF (skip the check at end of input).  It is emitted at the
  end of every rule alternative, of every sub-alternative, **and after the body
  of an optional** (`(X)?`): an optional whose body succeeds but leaves a token
  that cannot follow the optional has taken the wrong branch (ANTLR's adaptive
  prediction would have skipped it).  This is what stops `tableAlias` from
  swallowing `QUALIFY` in `... FROM t QUALIFY ...`.

### Alternative prediction

`prefer(alts, tokenKind)` returns alternatives in this order:

1. alternatives whose `firstSet` contains the token and that are **not**
   nullable (grammar order),
2. alternatives whose `firstSet` contains the token and that **are** nullable,
3. every remaining alternative in grammar order.

A normal rule tries `prefer(alts)` in order, restoring the full state between
attempts.  A left recursive rule (kind 1) first tries `prefer(primaries)` with a
fresh node per primary, then loops:

```
while true:
    candidates = suffixes with prec >= minPrec
    ordered    = prefer(candidates, lookahead)
    for sf in ordered:
        try: node = new node(alt label of sf); append current left node;
             if sf has a head label, attach it to child 0;
             run(sf.pc, node) with this node as the current node
             on success: current = node, continue outer loop
        on failure: restore
    break
```

The recursive call inside a suffix is compiled as `RULE_PREC` with
`prec+1`, so higher precedence operators bind tighter (left associative).

### CHOICE

```
table = choiceTables[a]
tok   = current token kind
order = [entries whose set contains tok, non-nullable first]
      + [entries whose set contains tok, nullable]
      + [remaining entries]
for entry in order:               # each tried at most once
    save; r = run(entry.pc, node)
    if success: return r
    restore
fail
```

### Rule parsing

```
parseRule(ruleId, minPrec):
    depth guard (default 2500)
    if rule kind == 0:
        for alt in prefer(rule.alts, lookahead):
            node = new Node(ruleName, altLabel, startChar)
            if run(alt.pc, node) succeeds: set span; return node
        fail
    else: parseLr(rule, minPrec)
```

`parse()` (entry point) must additionally require that after the entry rule
only EOF remains; otherwise the result is an `extraneous input` error.

Failure tracking for diagnostics: keep `maxPos` (furthest failure token index),
the set of expected token kinds at that position, and (optionally) the rule
stack.  `ParseError` carries message, line, column, code point offset, expected
token display names.

### Node spans

`node.start` = code point offset of the first consumed token, `node.end` =
exclusive end offset of the last consumed token.  Empty matches use the current
token start.  For a left-recursive suffix node the span starts at the **left
operand's** start (`min(node.start, token start)`), not at the operator.

## 6. Tree and canonical output

```
Node  { rule: string, alt: string|None,
        children: [Node|Token], labels: map<string, []int>,
        start: int, end: int }
Token { kind, name, text, line, column, channel, start }
```

`labels` maps element labels (`x=`, `x+=`) to indexes into `children`; the
runtime collects ordered `(label, childIndex)` events and turns them into the
map after a successful parse ("finalize").

`find_all(name)` matches **rule names and alternative labels** (so both
`find_all("valueExpression")` and `find_all("arithmeticBinary")` work) and
returns nodes in document order.

Canonical s-expression (must be identical in all three languages):

```
sexpr(node, include_alt) =
    "(" + rule + (":" + alt if include_alt and alt) + " " + children joined by " ") + ")"
sexpr(token) = token.name
```

`include_alt = false` prints rule names only, matching ANTLR's `toStringTree`
and used by the tree parity checker (`tools/tree_parity.py`).

Example:

```
(selectClause SELECT (selectColumnClause (namedExpressionSeq ...)))
```

## 7. Options

| option | default | meaning |
| --- | --- | --- |
| entry | `"multiStatements"` | parser rule to start from |
| `ansi_sql_syntax` | false | value of the `ansiSQLSyntax` predicate |
| `no_backslash_escapes` | false | selects lexer variant 1 |
| case folding | enabled | English keywords are case insensitive, like Doris |
| max depth | 2500 | recursion guard |
| max steps | unlimited | optional instruction budget |

### Rust table inclusion

`rust/src/tables_gen.rs` refers to the table types by bare name.  The crate
includes it inside a small module that imports them::

    mod tables_gen {
        use crate::tables::{AltEntry, Automaton, ChoiceEntry, RuleMeta, SpecialRule, TokenCommand};
        include!("tables_gen.rs");
    }

so the generated file itself stays free of crate paths.

## 8. Conformance tests

Every language must run `testdata/statements.txt` (one escaped statement per
line, currently 2,007 statements, each verified to produce the same tree as the
ANTLR reference) through the default entry point and compare `sexpr` with the
matching line of `testdata/expected.txt`.  Escape decoding: `\\` → `\`, `\n` → newline,
`\t` → tab, `\r` → carriage return.

Additionally test: tokenization of a comment/whitespace stream, a syntax error
reporting line/column, `case_insensitive` behaviour and the
`no_backslash_escapes` string literal mode.
