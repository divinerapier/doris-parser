"""A parser for ANTLR4 grammar files (``.g4``).

The Doris SQL grammar ships as ANTLR4 grammars.  The Doris Parser Toolkit
consumes those files directly, so this module is the front end of the
toolchain: it turns ``DorisLexer.g4`` / ``DorisParser.g4`` into a small,
language neutral AST that later stages compile into parse tables.

Supported notation (everything the Doris grammars actually use, plus the
common neighbours):

* ``lexer grammar`` / ``parser grammar`` / ``grammar`` headers
* ``options``, ``import``, ``tokens``, ``channels`` blocks
* ``@members`` / ``@lexer::members`` / ``@parser::members`` actions
* ``mode`` declarations
* rules, ``fragment`` rules, alternative labels (``#label``), element labels
  (``x=``, ``x+=``), element options (``<...>``), subrule suffixes
  (``?``, ``*``, ``+`` and their non-greedy forms), groups, char sets,
  negated atoms and lexer commands (``-> skip``, ``-> channel(x)``, ...)
* ``{...}`` actions and ``{...}?`` semantic predicates, including the
  Java snippets the Doris lexer/parser grammars embed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


class GrammarSyntaxError(Exception):
    """Raised when a ``.g4`` file cannot be parsed."""


# --------------------------------------------------------------------------
# AST
# --------------------------------------------------------------------------


@dataclass
class Lit:
    """A string literal, e.g. ``'SELECT'``."""

    value: str
    raw: str


@dataclass
class CharSet:
    """A lexer char set such as ``[a-zA-Z$_]``.

    ``items`` holds ``("c", codepoint)`` and ``("r", lo, hi)`` tuples.
    """

    items: list[tuple]
    negated: bool = False
    raw: str = ""


@dataclass
class Neg:
    """``~atom`` -- complement of ``sub`` over the whole code point range."""

    sub: Any


@dataclass
class Wildcard:
    """``.`` -- any single code point."""


@dataclass
class Ref:
    """Reference to another rule or to a token."""

    name: str
    is_token: bool


@dataclass
class Group:
    alts: list["Alt"]


@dataclass
class Quant:
    sub: Any
    kind: str  # "?", "*", "+"
    greedy: bool = True


@dataclass
class Labeled:
    label: str
    sub: Any
    append: bool = False  # ``+=`` instead of ``=``


@dataclass
class Predicate:
    code: str


@dataclass
class Action:
    code: str


@dataclass
class Alt:
    elements: list = field(default_factory=list)
    label: Optional[str] = None
    commands: list[tuple[str, Any]] = field(default_factory=list)


@dataclass
class Rule:
    name: str
    alts: list[Alt] = field(default_factory=list)
    fragment: bool = False
    is_lexer: bool = False
    options: dict = field(default_factory=dict)
    line: int = 0


@dataclass
class Grammar:
    kind: str  # "lexer" | "parser" | "combined"
    name: str
    options: dict = field(default_factory=dict)
    imports: list[str] = field(default_factory=list)
    members: dict[str, str] = field(default_factory=dict)
    channels: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    modes: list[str] = field(default_factory=list)
    source: str = ""

    def rule_map(self) -> dict[str, Rule]:
        return {r.name: r for r in self.rules}


# --------------------------------------------------------------------------
# Tokenizer
# --------------------------------------------------------------------------

_PUNCT3 = ("...",)
_PUNCT2 = ("->", "::", "+=", "..", "=>")


@dataclass
class Tok:
    kind: str  # ID | STR | SET | ACTION | PUNCT
    text: str
    pos: int
    line: int

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"Tok({self.kind},{self.text!r}@{self.line})"


_SIMPLE_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "0": "\0",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "]": "]",
    "-": "-",
    "/": "/",
    " ": " ",
}


def _decode_escape(text: str, i: int) -> tuple[str, int]:
    """Decode one escape sequence starting at ``text[i] == '\\'``."""
    if i + 1 >= len(text):
        raise GrammarSyntaxError("dangling backslash in escape sequence")
    c = text[i + 1]
    if c == "u":
        if i + 2 < len(text) and text[i + 2] == "{":
            end = text.find("}", i + 3)
            if end < 0:
                raise GrammarSyntaxError("unterminated \\u{...} escape")
            return chr(int(text[i + 3 : end], 16)), end + 1
        hexs = text[i + 2 : i + 6]
        return chr(int(hexs, 16)), i + 6
    if c == "x":
        j = i + 2
        hexs = ""
        while j < len(text) and len(hexs) < 2 and text[j] in "0123456789abcdefABCDEF":
            hexs += text[j]
            j += 1
        if not hexs:
            raise GrammarSyntaxError("empty \\x escape")
        return chr(int(hexs, 16)), j
    if c in _SIMPLE_ESCAPES:
        return _SIMPLE_ESCAPES[c], i + 2
    # ANTLR rejects unknown escapes; be lenient and treat the char literally.
    return c, i + 2


def tokenize(text: str, source: str = "<grammar>") -> list[Tok]:
    toks: list[Tok] = []
    i = 0
    n = len(text)
    line = 1

    def bump_lines(chunk: str) -> None:
        nonlocal line
        line += chunk.count("\n")

    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if c in " \t\r\f\v":
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise GrammarSyntaxError(f"{source}: unterminated block comment")
            bump_lines(text[i : j + 2])
            i = j + 2
            continue
        start_line = line
        if c == "'":
            j = i + 1
            raw = ["'"]
            out = []
            while True:
                if j >= n:
                    raise GrammarSyntaxError(f"{source}:{line}: unterminated string literal")
                if text[j] == "\\":
                    val, j = _decode_escape(text, j)
                    raw.append(text[i + len("".join(raw)) : j])
                    out.append(val)
                    continue
                if text[j] == "'":
                    j += 1
                    break
                out.append(text[j])
                if text[j] == "\n":
                    line += 1
                j += 1
            raw.append("'")
            toks.append(Tok("STR", "".join(out), i, start_line))
            i = j
            continue
        if c == "[":
            j = i + 1
            items: list[tuple] = []
            while True:
                if j >= n:
                    raise GrammarSyntaxError(f"{source}:{line}: unterminated char set")
                ch = text[j]
                if ch == "]":
                    j += 1
                    break
                if ch == "\\":
                    val, j = _decode_escape(text, j)
                    ch = val
                else:
                    j += 1
                if j < n and text[j] == "-" and j + 1 < n and text[j + 1] != "]":
                    j += 1
                    hi = text[j]
                    if hi == "\\":
                        hi, j = _decode_escape(text, j)
                    else:
                        j += 1
                    items.append(("r", ord(ch), ord(hi)))
                else:
                    items.append(("c", ord(ch)))
            toks.append(Tok("SET", _encode_set(items), i, start_line))
            i = j
            continue
        if c == "{":
            depth = 1
            j = i + 1
            body_start = j
            while j < n and depth:
                ch = text[j]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        break
                elif ch == "'" or ch == '"':
                    quote = ch
                    j += 1
                    while j < n and text[j] != quote:
                        if text[j] == "\\":
                            j += 1
                        if text[j] == "\n":
                            line += 1
                        j += 1
                elif ch == "/" and j + 1 < n and text[j + 1] in "/*":
                    if text[j + 1] == "/":
                        k = text.find("\n", j)
                        j = n if k < 0 else k
                    else:
                        k = text.find("*/", j + 2)
                        j = n if k < 0 else k + 1
                        line += text.count("\n", j, k)
                elif ch == "\n":
                    line += 1
                j += 1
            if j >= n:
                raise GrammarSyntaxError(f"{source}:{start_line}: unterminated action block")
            toks.append(Tok("ACTION", text[body_start:j], i, start_line))
            i = j + 1
            continue
        if c.isalpha() or c == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            toks.append(Tok("ID", text[i:j], i, start_line))
            i = j
            continue
        if c.isdigit():
            j = i
            while j < n and text[j].isdigit():
                j += 1
            toks.append(Tok("ID", text[i:j], i, start_line))
            i = j
            continue
        for p in _PUNCT3:
            if text.startswith(p, i):
                toks.append(Tok("PUNCT", p, i, start_line))
                i += len(p)
                break
        else:
            for p in _PUNCT2:
                if text.startswith(p, i):
                    toks.append(Tok("PUNCT", p, i, start_line))
                    i += len(p)
                    break
            else:
                toks.append(Tok("PUNCT", c, i, start_line))
                i += 1
            continue
    toks.append(Tok("EOF", "", n, line))
    return toks


def _encode_set(items: list[tuple]) -> str:
    """Pack a char-set item list into a compact string for the token stream."""
    import json

    return json.dumps(items)


def _decode_set(packed: str) -> list[tuple]:
    import json

    return [tuple(x) for x in json.loads(packed)]


# --------------------------------------------------------------------------
# Grammar parser
# --------------------------------------------------------------------------


class G4Parser:
    def __init__(self, text: str, source: str = "<grammar>") -> None:
        self.text = text
        self.source = source
        self.toks = tokenize(text, source)
        self.i = 0

    # -- helpers ---------------------------------------------------------
    def peek(self, off: int = 0) -> Tok:
        return self.toks[min(self.i + off, len(self.toks) - 1)]

    def at(self, kind: str, text: Optional[str] = None) -> bool:
        t = self.peek()
        return t.kind == kind and (text is None or t.text == text)

    def at_punct(self, text: str) -> bool:
        return self.at("PUNCT", text)

    def next(self) -> Tok:
        t = self.toks[self.i]
        if t.kind != "EOF":
            self.i += 1
        return t

    def expect(self, kind: str, text: Optional[str] = None) -> Tok:
        t = self.peek()
        if not (t.kind == kind and (text is None or t.text == text)):
            raise GrammarSyntaxError(
                f"{self.source}:{t.line}: expected {text or kind}, found {t.kind} {t.text!r}"
            )
        return self.next()

    def error(self, msg: str) -> GrammarSyntaxError:
        t = self.peek()
        return GrammarSyntaxError(f"{self.source}:{t.line}: {msg} (found {t.text!r})")

    # -- top level -------------------------------------------------------
    def parse(self) -> Grammar:
        kind = "combined"
        if self.at("ID", "lexer") and self.peek(1).kind == "ID" and self.peek(1).text == "grammar":
            self.next()
            kind = "lexer"
        elif self.at("ID", "parser") and self.peek(1).kind == "ID" and self.peek(1).text == "grammar":
            self.next()
            kind = "parser"
        self.expect("ID", "grammar")
        name = self.expect("ID").text
        self.expect("PUNCT", ";")
        g = Grammar(kind=kind, name=name, source=self.source)

        while not self.at("EOF"):
            t = self.peek()
            if t.kind == "ID" and t.text == "options":
                self.next()
                g.options.update(_parse_kv(self.parse_body_block()))
                continue
            if t.kind == "ID" and t.text == "import":
                self.next()
                while not self.at_punct(";"):
                    if self.at("EOF"):
                        raise self.error("unterminated import")
                    g.imports.append(self.next().text)
                self.expect("PUNCT", ";")
                continue
            if t.kind == "ID" and t.text == "tokens":
                self.next()
                body = self.parse_body_block()
                for part in body.replace(";", "\n").split("\n"):
                    name = part.strip()
                    if name:
                        g.options.setdefault("tokens", [])
                        if isinstance(g.options["tokens"], list):
                            g.options["tokens"].append(name)
                continue
            if t.kind == "ID" and t.text == "channels":
                self.next()
                body = self.parse_body_block()
                g.channels.extend([c.strip() for c in body.split(",") if c.strip()])
                continue
            if t.kind == "ID" and t.text == "mode":
                self.next()
                g.modes.append(self.expect("ID").text)
                self.expect("PUNCT", ";")
                continue
            if t.kind == "PUNCT" and t.text == "@":
                self.next()
                scope = None
                name_tok = self.expect("ID")
                if self.at_punct("::"):
                    self.next()
                    scope = name_tok.text
                    name_tok = self.expect("ID")
                body = self.expect("ACTION")
                key = f"{scope}::{name_tok.text}" if scope else name_tok.text
                g.members[key] = body.text
                continue
            # rule definition
            g.rules.append(self.parse_rule(is_lexer=(kind != "parser")))
        return g


    def parse_body_block(self) -> str:
        """Parse ``{ ... }`` in a declaration position and return its raw text."""
        if self.at("ACTION"):
            return self.next().text
        self.expect("PUNCT", "{")
        depth = 1
        parts: list[str] = []
        while depth:
            t = self.next()
            if t.kind == "EOF":
                raise self.error("unterminated block")
            if t.kind == "PUNCT" and t.text == "{":
                depth += 1
            elif t.kind == "PUNCT" and t.text == "}":
                depth -= 1
                if depth == 0:
                    break
            parts.append(t.text)
        return " ".join(parts)

    def parse_rule(self, is_lexer: bool) -> Rule:
        line = self.peek().line
        fragment = False
        if self.at("ID", "fragment"):
            self.next()
            fragment = True
        name = self.expect("ID").text
        options: dict = {}
        if self.at("ID", "options"):
            self.next()
            options.update(_parse_kv(self.parse_body_block()))
        # rule argument/return declarations (rare, tolerated)
        if self.at_punct("["):
            self.skip_balanced("[", "]")
        if self.at("ID", "returns"):
            self.next()
            if self.at_punct("["):
                self.skip_balanced("[", "]")
        self.expect("PUNCT", ":")
        rule = Rule(name=name, fragment=fragment, is_lexer=is_lexer, options=options, line=line)
        rule.alts = self.parse_alts(stop_at_semi=True)
        self.expect("PUNCT", ";")
        return rule

    def skip_balanced(self, open_c: str, close_c: str) -> None:
        assert self.at_punct(open_c)
        depth = 0
        while True:
            t = self.next()
            if t.kind == "EOF":
                raise self.error("unterminated bracketed section")
            if t.kind == "PUNCT" and t.text == open_c:
                depth += 1
            elif t.kind == "PUNCT" and t.text == close_c:
                depth -= 1
                if depth == 0:
                    return

    def parse_alts(self, stop_at_semi: bool = False) -> list[Alt]:
        alts: list[Alt] = []
        while True:
            alts.append(self.parse_alt(stop_at_semi))
            if self.at_punct("|"):
                self.next()
                continue
            break
        return alts

    def parse_alt(self, stop_at_semi: bool) -> Alt:
        alt = Alt()
        while True:
            t = self.peek()
            if t.kind == "EOF":
                break
            if t.kind == "PUNCT" and t.text in ("|", ";", ")"):
                break
            if t.kind == "PUNCT" and t.text == "#":
                self.next()
                alt.label = self.expect("ID").text
                continue
            if t.kind == "PUNCT" and t.text == "->":
                self.next()
                alt.commands.extend(self.parse_commands())
                continue
            alt.elements.append(self.parse_element())
        return alt

    def parse_commands(self) -> list[tuple[str, Any]]:
        cmds: list[tuple[str, Any]] = []
        while True:
            name = self.expect("ID").text
            arg: Any = None
            if self.at_punct("("):
                self.next()
                if self.peek().kind == "ID":
                    arg = self.next().text
                elif self.peek().kind == "STR" and name == "type":
                    arg = self.next().text
                elif self.peek().kind == "ID" and name == "channel":
                    arg = self.next().text
                # channels may be named or numeric (already an ID token)
                if isinstance(arg, str) and arg.isdigit():
                    arg = int(arg)
                self.expect("PUNCT", ")")
            cmds.append((name, arg))
            if self.at_punct(","):
                self.next()
                continue
            break
        return cmds

    def parse_element(self) -> Any:
        t = self.peek()
        # labelled element: ID '=' atom | ID '+=' atom
        if t.kind == "ID" and self.peek(1).kind == "PUNCT" and self.peek(1).text in ("=", "+="):
            label = self.next().text
            append = self.next().text == "+="
            sub = self.parse_atom()
            sub = self.wrap_quant(sub)
            return Labeled(label=label, sub=sub, append=append)
        atom = self.parse_atom()
        return self.wrap_quant(atom)

    def wrap_quant(self, atom: Any) -> Any:
        t = self.peek()
        if t.kind == "PUNCT" and t.text in ("?", "*", "+"):
            self.next()
            greedy = True
            if self.at_punct("?"):
                self.next()
                greedy = False
            atom = Quant(sub=atom, kind=t.text, greedy=greedy)
        return atom

    def parse_atom(self) -> Any:
        t = self.peek()
        if t.kind == "STR":
            self.next()
            return Lit(value=t.text, raw=t.text)
        if t.kind == "SET":
            self.next()
            return CharSet(items=_decode_set(t.text), raw="")
        if t.kind == "ACTION":
            self.next()
            if self.at_punct("?"):
                self.next()
                return Predicate(code=t.text)
            return Action(code=t.text)
        if t.kind == "PUNCT":
            if t.text == ".":
                self.next()
                return Wildcard()
            if t.text == "~":
                self.next()
                return Neg(self.parse_atom())
            if t.text == "(":
                self.next()
                alts = self.parse_alts()
                self.expect("PUNCT", ")")
                return Group(alts=alts)
            if t.text == "<":
                # element options, e.g. <assoc=right>
                self.skip_balanced("<", ">")
                return self.parse_atom()
            if t.text == "$":
                self.next()
                return Ref(name="$", is_token=True)
        if t.kind == "ID":
            self.next()
            name = t.text
            is_token = name == "EOF" or (name[:1].isupper() and name != "EOF" or name.isupper())
            # element options on a reference, e.g. ID<assoc=right>
            if self.at_punct("<"):
                self.skip_balanced("<", ">")
            return Ref(name=name, is_token=name[:1].isupper())
        raise self.error("unexpected token in rule body")


def _parse_kv(text: str) -> dict:
    out: dict = {}
    for part in text.split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip().strip("'")
    return out


def parse_grammar_file(path: str) -> Grammar:
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    return G4Parser(text, source=path).parse()
