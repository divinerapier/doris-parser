"""Parse tree model shared by the Python runtime.

The tree deliberately mirrors the tables' view of the grammar: every node
records the parser rule it came from, the alternative label (when the grammar
labels alternatives), its children (nodes and tokens, in source order) and the
maps from element labels (``foo=`` / ``foo+=``) to child positions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator, Optional, Union


@dataclass(slots=True)
class Token:
    """A lexed token."""

    kind: int
    name: str
    text: str
    line: int
    column: int
    channel: int
    start: int  # code point offset in the source

    @property
    def end(self) -> int:
        return self.start + len(self.text)

    @property
    def is_eof(self) -> bool:
        return self.kind == 0

    def __repr__(self) -> str:
        return f"Token({self.name!r}, {self.text!r})"


class Node:
    """A parse tree node."""

    __slots__ = ("rule", "alt", "children", "labels", "start", "end", "_events")

    def __init__(self, rule: str, alt: Optional[str], start: int) -> None:
        self.rule = rule
        self.alt = alt
        self.children: list[Union["Node", Token]] = []
        self._events: list[tuple[str, int]] = []
        self.labels: dict[str, list[int]] = {}
        self.start = start  # code point offset of the first token
        self.end = start  # exclusive code point offset of the last token

    # -- tree queries ----------------------------------------------------
    def child(self, label: str) -> Optional[Union["Node", Token]]:
        """Return the first child attached to an element label."""
        idx = self.labels.get(label)
        if not idx:
            return None
        return self.children[idx[0]]

    def children_of(self, label: str) -> list[Union["Node", Token]]:
        """Return every child attached to an element label (list labels)."""
        return [self.children[i] for i in self.labels.get(label, ())]

    def nodes(self) -> list["Node"]:
        return [c for c in self.children if isinstance(c, Node)]

    def tokens(self) -> list[Token]:
        return [c for c in self.children if isinstance(c, Token)]

    def find_all(self, name: str) -> list["Node"]:
        """Find every node of a rule or of a labelled alternative.

        ``find_all("valueExpression")`` matches the rule, and
        ``find_all("arithmeticBinary")`` matches the ``#arithmeticBinary``
        alternative label.  The result is in document order.
        """
        out: list[Node] = []
        stack = [self]
        while stack:
            n = stack.pop()
            if n.rule == name or n.alt == name:
                out.append(n)
            stack.extend(reversed(n.nodes()))
        return out

    def walk(self) -> Iterator[Union["Node", Token]]:
        """Pre-order traversal of the subtree."""
        stack: list[Union[Node, Token]] = [self]
        while stack:
            item = stack.pop()
            yield item
            if isinstance(item, Node):
                stack.extend(reversed(item.children))

    def text(self, source: str) -> str:
        """The exact source text covered by this node."""
        return source[self.start : self.end]

    # -- serialization ---------------------------------------------------
    def sexpr(self, include_alt: bool = True) -> str:
        """Canonical s-expression.

        ``include_alt=False`` prints rule names only, which is what ANTLR's
        ``toStringTree`` produces; it is used by the tree parity checker.
        """
        head = (
            self.rule
            if (not include_alt or not self.alt)
            else f"{self.rule}:{self.alt}"
        )
        parts = [head]
        for c in self.children:
            if isinstance(c, Token):
                parts.append(c.name)
            else:
                parts.append(c.sexpr(include_alt))
        return "(" + " ".join(parts) + ")"

    def to_dict(self, *, tokens: bool = True) -> dict:
        out: dict[str, Any] = {"rule": self.rule}
        if self.alt:
            out["alt"] = self.alt
        if self.labels:
            out["labels"] = {k: list(v) for k, v in self.labels.items()}
        kids = []
        for c in self.children:
            if isinstance(c, Token):
                if tokens:
                    kids.append({"token": c.name, "text": c.text})
            else:
                kids.append(c.to_dict(tokens=tokens))
        out["children"] = kids
        return out

    def __repr__(self) -> str:
        return self.sexpr()


def finalize(node: Node) -> Node:
    """Turn recorded label events into the public label map."""
    if node._events:
        for name, idx in node._events:
            node.labels.setdefault(name, []).append(idx)
        node._events = []
    for c in node.children:
        if isinstance(c, Node):
            finalize(c)
    return node
