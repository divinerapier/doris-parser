"""The navigable node wrapper shared by statements and expressions."""

from __future__ import annotations

import json
from typing import Iterable, Optional, Union

from ..tree import Node, Token


class SqlNode:
    """A navigable view of one raw parse-tree node (with parent links)."""

    __slots__ = ("_raw", "_source", "_parent", "children")

    def __init__(self, raw: Node, source: str, parent: Optional["SqlNode"] = None) -> None:
        self._raw = raw
        self._source = source
        self._parent = parent
        self.children: list[Union["SqlNode", Token]] = [
            SqlNode(child, source, self) if isinstance(child, Node) else child
            for child in raw.children
        ]

    # -- identity --------------------------------------------------------
    @property
    def kind(self) -> str:
        return self._raw.rule

    @property
    def alt(self) -> Optional[str]:
        return self._raw.alt

    def is_kind(self, name: str) -> bool:
        return self._raw.rule == name or self._raw.alt == name

    @property
    def parent(self) -> Optional["SqlNode"]:
        return self._parent

    # -- geometry --------------------------------------------------------
    @property
    def start(self) -> int:
        return self._raw.start

    @property
    def end(self) -> int:
        return self._raw.end

    @property
    def text(self) -> str:
        return self._source[self._raw.start : self._raw.end]

    #: alias of :attr:`text`, mirroring sqlglot's ``Expression.sql()``.
    @property
    def sql(self) -> str:
        return self.text

    @property
    def line(self) -> int:
        return self._source.count("\n", 0, self._raw.start) + 1

    @property
    def column(self) -> int:
        return self._raw.start - self._source.rfind("\n", 0, self._raw.start)

    # -- navigation ------------------------------------------------------
    def nodes(self) -> list["SqlNode"]:
        return [c for c in self.children if isinstance(c, SqlNode)]

    def tokens(self) -> list[Token]:
        return [c for c in self.children if isinstance(c, Token)]

    def find_all(self, name: str) -> list["SqlNode"]:
        """Every node matching a rule name or an alternative label (self included)."""
        out: list[SqlNode] = []
        stack: list[SqlNode] = [self]
        while stack:
            node = stack.pop()
            if node.is_kind(name):
                out.append(node)
            stack.extend(reversed(node.nodes()))
        return out

    def find(self, name: str) -> Optional["SqlNode"]:
        found = self.find_all(name)
        return found[0] if found else None

    def walk(self) -> Iterable["SqlNode"]:
        """Pre-order traversal (self first)."""
        stack: list[SqlNode] = [self]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(node.nodes()))

    #: sqlglot spells this ``dfs``; keep both names for familiarity.
    def dfs(self) -> Iterable["SqlNode"]:
        return self.walk()

    def ancestors(self) -> list["SqlNode"]:
        out: list[SqlNode] = []
        node = self._parent
        while node is not None:
            out.append(node)
            node = node._parent
        return out

    def arg(self, label: str) -> Optional[Union["SqlNode", Token]]:
        indices = self._raw.labels.get(label) or ()
        if not indices:
            return None
        return self.children[indices[0]]

    def args(self, label: str) -> list[Union["SqlNode", Token]]:
        return [self.children[i] for i in self._raw.labels.get(label, ())]

    # -- serialization ---------------------------------------------------
    def to_dict(self) -> dict:
        children = []
        for child in self.children:
            if isinstance(child, SqlNode):
                children.append(child.to_dict())
            else:
                children.append({"kind": "token", "token": child.name, "text": child.text})
        return {
            "kind": self.kind,
            "alt": self.alt,
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "children": children,
        }

    def to_json(self, indent: Optional[int] = None) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        head = self.kind if not self.alt else f"{self.kind}:{self.alt}"
        return f"SqlNode({head})"
