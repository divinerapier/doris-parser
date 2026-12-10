"""The staged rewrite builder: one parse, many rewrites, one splice.

The three functions ``rewrite_limit``, ``rewrite_select`` and ``rewrite_where``
each parse their input, so calling them one after another parses the same SQL
three times and re-reads the result twice.  The builder parses once, collects
every edit against that single tree, and applies them in one go::

    sql.rewrite(text).select().allow("a", "b").where().allow("org = 9").sql()

The stage type enforces the order the SQL grammar enforces — you cannot call
``allow`` before choosing a target, and ``limit`` is reachable from any stage.
"""

from __future__ import annotations

from typing import Optional

from ..errors import DorisError
from .internal import _normalize_column, _unquote
from .options import Options
from .rewrite import (
    Edit,
    RewriteError,
    _plan_limit,
    _plan_select,
    _plan_where,
    apply_edits,
    _single_statement,
)


class _Plan:
    """Edits collected against one parsed statement."""

    def __init__(self, text: str, options: Options) -> None:
        self.text = text
        self.options = options
        self.statement = _single_statement(text, options)
        self.edits: list[Edit] = []
        self._select_done = False
        self._where_done = False

    def _check_select(self) -> None:
        if self._select_done:
            raise RewriteError("the select list has already been configured")
        self._select_done = True

    def _check_where(self) -> None:
        if self._where_done:
            raise RewriteError("the where condition has already been configured")
        self._where_done = True

    def sql(self) -> str:
        return apply_edits(self.text, self.edits)


class LimitStage:
    """The ``LIMIT`` of a statement; :meth:`set` and :meth:`min` pick the mode."""

    __slots__ = ("_plan", "_value")

    def __init__(self, plan: _Plan, value: int) -> None:
        self._plan = plan
        self._value = value

    def set(self, offset: Optional[int] = None) -> "Rewriter":
        """Replace the limit with the stage value (and ``offset`` when given)."""
        return self._apply(offset, "set")

    def min(self) -> "Rewriter":
        """Keep the smaller of the existing limit and the stage value."""
        return self._apply(None, "min")

    def _apply(self, offset: Optional[int], mode: str) -> "Rewriter":
        plan = self._plan
        plan.edits.extend(
            _plan_limit(
                plan.text,
                plan.options,
                plan.statement.node,
                self._value,
                offset,
                mode,
                False,
            )
        )
        return Rewriter(plan)

    def sql(self) -> str:
        return self._plan.sql()

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return "LimitStage()"


class _ColumnStage:
    """Shared ``allow``/``deny`` surface for the select and where stages."""

    __slots__ = ("_plan",)

    def __init__(self, plan: _Plan) -> None:
        self._plan = plan

    def _emit(self, allow: Optional[list[str]], deny: Optional[list[str]]) -> "Rewriter":
        raise NotImplementedError

    def allow(self, *columns: str) -> "Rewriter":
        """Keep only what references one of ``columns``."""
        return self._emit(list(columns), None)

    def deny(self, *columns: str) -> "Rewriter":
        """Drop everything referencing one of ``columns``."""
        return self._emit(None, list(columns))

    def sql(self) -> str:
        return self._plan.sql()


class SelectStage(_ColumnStage):
    """The select list of a statement."""

    def _emit(self, allow: Optional[list[str]], deny: Optional[list[str]]) -> "Rewriter":
        plan = self._plan
        plan._check_select()
        plan.edits.extend(
            _plan_select(plan.text, plan.statement.node, allow, deny, False)
        )
        return Rewriter(plan)

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return "SelectStage()"


class WhereStage(_ColumnStage):
    """The ``WHERE`` of a statement.  ``allow`` and ``deny`` may be combined."""

    def _emit(self, allow: Optional[list[str]], deny: Optional[list[str]]) -> "Rewriter":
        plan = self._plan
        plan._check_where()
        plan.edits.extend(
            _plan_where(plan.text, plan.options, plan.statement.node, allow, deny, False)
        )
        return Rewriter(plan)

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return "WhereStage()"


class Rewriter:
    """A parsed statement with collected edits; see :func:`rewrite`."""

    __slots__ = ("_plan",)

    def __init__(self, plan: _Plan) -> None:
        self._plan = plan

    def select(self) -> SelectStage:
        return SelectStage(self._plan)

    def where(self) -> WhereStage:
        return WhereStage(self._plan)

    def limit(self, limit: int) -> LimitStage:
        """Choose the ``LIMIT`` as the next target; ``set``/``min`` pick the mode."""
        return LimitStage(self._plan, limit)

    def sql(self) -> str:
        """The rewritten SQL."""
        return self._plan.sql()

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"Rewriter({len(self._plan.edits)} edits)"


def rewrite(text: str, options: Optional[Options] = None) -> Rewriter:
    """Parse ``text`` once and start a staged rewrite.

    ::

        sql.rewrite("select * from t").select().allow("a", "b").where().allow("a > 0").sql()
    """
    return Rewriter(_Plan(text, options or Options()))
