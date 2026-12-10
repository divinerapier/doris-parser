"""Standalone expression view built on :class:`~doris_parser.sql.nodes.SqlNode`."""

from __future__ import annotations

from typing import Iterable, Optional

from ..tree import Node
from .nodes import SqlNode


class Expression:
    """Semantic view of a standalone expression."""

    def __init__(self, raw: Node, source: str) -> None:
        self._raw = raw
        self._source = source
        self.node = SqlNode(raw, source)
        self.sql = source[raw.start : raw.end]
        self.columns = self._collect_columns()

    def _collect_columns(self) -> list[str]:
        """Outermost column references, in document order.

        The grammar represents ``a.k`` as ``primaryExpression:dereference``
        around ``primaryExpression:columnReference`` nodes, so only the
        outermost dereference/columnReference of a chain is reported.
        """
        out: list[str] = []
        for node in self.node.walk():
            if node.kind != "primaryExpression" or node.alt not in ("columnReference", "dereference"):
                continue
            parent = node.parent
            if (
                parent is not None
                and parent.kind == "primaryExpression"
                and parent.alt in ("columnReference", "dereference")
            ):
                continue
            out.append(node.text)
        return out

    def find_all(self, name: str) -> list[SqlNode]:
        return self.node.find_all(name)

    def find(self, name: str) -> Optional[SqlNode]:
        return self.node.find(name)

    def walk(self) -> Iterable[SqlNode]:
        return self.node.walk()

    def to_dict(self) -> dict:
        return {"columns": list(self.columns), "node": self.node.to_dict()}

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"Expression({self.sql!r})"
