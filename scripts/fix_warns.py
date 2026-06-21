"""Level-1 AST transforms for cleanup §7 — deterministic mypy-warn fixers.

Copy into a project as `scripts/fix_warns.py` and extend `TRANSFORMS` with the
patterns that dominate its mypy output. Each transform is a libcst transformer;
they run in order over every `.py` file and rewrite in place.

Transforms ship enabled (correct-by-construction, safe to run repeatedly):
  - AddReturnNone        : `def f(...):` with no `return <value>`/`yield` -> `-> None`
  - RemoveObviousDocstring: 1-line docstring that only restates the def name -> drop
  - HoistDunderAll       : module-level `__all__` -> moved right after the imports

Extension points (implement per project, then add to TRANSFORMS):
  - HoistLocalImports    : import inside a function body -> module top
  - StrToEnumCompare     : `x == "VALUE"` -> `x is SomeEnum.VALUE` (needs enum map)
  - NarrowUnionReturn    : wrap a `T | U` return to the declared single type
  - AddTypeIgnoreMisc    : append `# type: ignore[misc]` on known-stub call sites

Run:  python scripts/fix_warns.py [path ...]   (default: ".")
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

try:
    import libcst as cst
    from libcst import matchers as m
except ImportError:
    sys.exit("libcst not installed — `pip install libcst` then rerun.")


class _ReturnsAValue(cst.CSTVisitor):
    """True if the function body returns a value or yields (so not `-> None`).

    Visit the function's *body block* (not the FunctionDef), so depth 0 is our
    own level; nested defs/lambdas raise it and their returns are ignored.
    """

    def __init__(self) -> None:
        self.found = False
        self._nested = 0

    def visit_FunctionDef(self, node: cst.FunctionDef) -> None:
        self._nested += 1

    def leave_FunctionDef(self, node: cst.FunctionDef) -> None:
        self._nested -= 1

    def visit_Lambda(self, node: cst.Lambda) -> bool:
        self._nested += 1
        return False  # a lambda's expression is not our return

    def leave_Lambda(self, node: cst.Lambda) -> None:
        self._nested -= 1

    def visit_Return(self, node: cst.Return) -> None:
        if self._nested == 0 and node.value is not None:
            self.found = True

    def visit_Yield(self, node: cst.Yield) -> None:
        if self._nested == 0:
            self.found = True


class AddReturnNone(cst.CSTTransformer):
    """Add `-> None` to functions that have no annotated return and return nothing."""

    def leave_FunctionDef(
        self, original: cst.FunctionDef, updated: cst.FunctionDef
    ) -> cst.FunctionDef:
        if updated.returns is not None:
            return updated
        checker = _ReturnsAValue()
        original.body.visit(checker)
        if checker.found:
            return updated
        return updated.with_changes(
            returns=cst.Annotation(annotation=cst.Name("None"))
        )


_ARTICLES = {"a", "an", "the"}


class RemoveObviousDocstring(cst.CSTTransformer):
    """Drop a 1-line docstring ONLY when it restates the name and adds nothing.

    Strict: the docstring's content words (minus articles) must equal the
    name's tokens. `get_user` + `Get user.` -> removed. `mark_failed` +
    `Park event_id as FAILED with error detail.` -> KEPT (extra words).
    Word-overlap is deliberately NOT used — it nukes informative docstrings.
    """

    def leave_FunctionDef(
        self, original: cst.FunctionDef, updated: cst.FunctionDef
    ) -> cst.FunctionDef:
        body = updated.body
        if not isinstance(body, cst.IndentedBlock) or len(body.body) < 2:
            return updated  # never empty a body
        first = body.body[0]
        if not m.matches(first, m.SimpleStatementLine(body=[m.Expr(m.SimpleString())])):
            return updated
        expr = cst.ensure_type(first, cst.SimpleStatementLine).body[0]
        raw = cst.ensure_type(
            cst.ensure_type(expr, cst.Expr).value, cst.SimpleString
        ).evaluated_value
        if not isinstance(raw, str) or "\n" in raw:
            return updated
        name_tokens = [t for t in updated.name.value.lower().split("_") if t]
        doc_tokens = [
            w for w in raw.lower().strip().rstrip(".").replace("*", "").split()
            if w not in _ARTICLES
        ]
        if not name_tokens or doc_tokens != name_tokens:
            return updated
        return updated.with_changes(body=body.with_changes(body=body.body[1:]))


def _small_stmts(stmt: cst.BaseStatement) -> list[cst.BaseSmallStatement]:
    return list(stmt.body) if isinstance(stmt, cst.SimpleStatementLine) else []


def _is_import_line(stmt: cst.BaseStatement) -> bool:
    return any(
        isinstance(s, cst.Import | cst.ImportFrom) for s in _small_stmts(stmt)
    )


def _is_dunder_all(stmt: cst.BaseStatement) -> bool:
    for s in _small_stmts(stmt):
        if isinstance(s, cst.Assign):
            if any(
                isinstance(t.target, cst.Name) and t.target.value == "__all__"
                for t in s.targets
            ):
                return True
        if (
            isinstance(s, cst.AnnAssign)
            and isinstance(s.target, cst.Name)
            and s.target.value == "__all__"
        ):
            return True
    return False


class HoistDunderAll(cst.CSTTransformer):
    """Move a module-level `__all__` to sit right after the import block.

    No-op when there is no `__all__`, no imports, or it is already in place.
    Placed after ALL top-level imports (incl. `from __future__`); a TYPE_CHECKING
    block, being compound, is not treated as an import line.
    """

    def leave_Module(
        self, original: cst.Module, updated: cst.Module
    ) -> cst.Module:
        body = list(updated.body)
        all_idx = next(
            (i for i, s in enumerate(body) if _is_dunder_all(s)), None
        )
        if all_idx is None:
            return updated
        last_import = max(
            (i for i, s in enumerate(body) if _is_import_line(s)), default=-1
        )
        if last_import == -1 or all_idx == last_import + 1:
            return updated
        stmt = body.pop(all_idx)
        last_import = max(
            (i for i, s in enumerate(body) if _is_import_line(s)), default=-1
        )
        stmt = stmt.with_changes(leading_lines=[cst.EmptyLine()])
        body.insert(last_import + 1, stmt)
        return updated.with_changes(body=body)


# typing names that moved to collections.abc with the SAME name (UP035).
# Renames (AbstractSet->Set) and deprecated (ByteString) are excluded — left to ruff.
_ABC_NAMES = frozenset({
    "Callable", "Iterable", "Iterator", "Mapping", "MutableMapping", "Sequence",
    "MutableSequence", "Collection", "Container", "Hashable", "Sized", "Reversible",
    "Awaitable", "Coroutine", "AsyncIterable", "AsyncIterator", "AsyncGenerator",
    "Generator", "MappingView", "KeysView", "ValuesView", "ItemsView", "MutableSet",
})


def _module_name(mod: cst.BaseExpression | None) -> str | None:
    if isinstance(mod, cst.Name):
        return mod.value
    if isinstance(mod, cst.Attribute):
        base = _module_name(mod.value)
        return f"{base}.{mod.attr.value}" if base else None
    return None


def _import_from(stmt: cst.BaseStatement, module: str) -> cst.ImportFrom | None:
    body = _small_stmts(stmt)
    if len(body) != 1 or not isinstance(body[0], cst.ImportFrom):
        return None
    imp = body[0]
    return imp if _module_name(imp.module) == module else None


def _alias_names(imp: cst.ImportFrom) -> list[str] | None:
    """Plain member names, or None if any has an asname or is a star import."""
    if isinstance(imp.names, cst.ImportStar):
        return None
    out: list[str] = []
    for alias in imp.names:
        if alias.asname is not None or not isinstance(alias.name, cst.Name):
            return None
        out.append(alias.name.value)
    return out


class TypingToCollectionsAbc(cst.CSTTransformer):
    """Move `from typing import Callable, Sequence, …` to `collections.abc` (UP035).

    Skips lines with aliases / star imports (left to ruff). Splits mixed imports
    (keeps non-abc names in typing), merges into an existing collections.abc line
    when present, else inserts a new one in the import block.
    """

    def leave_Module(
        self, original: cst.Module, updated: cst.Module
    ) -> cst.Module:
        moved: list[str] = []
        out: list[cst.BaseStatement] = []
        for stmt in updated.body:
            imp = _import_from(stmt, "typing")
            names = _alias_names(imp) if imp is not None else None
            if names is None:
                out.append(stmt)
                continue
            move = [n for n in names if n in _ABC_NAMES]
            keep = [n for n in names if n not in _ABC_NAMES]
            if not move:
                out.append(stmt)
                continue
            moved.extend(move)
            if keep:
                line = cst.parse_statement(f"from typing import {', '.join(keep)}")
                out.append(
                    cst.ensure_type(line, cst.SimpleStatementLine).with_changes(
                        leading_lines=stmt.leading_lines
                    )
                )
            # keep empty → drop the typing line (its slot collapses)
        if not moved:
            return updated
        return updated.with_changes(body=self._place_abc(out, moved))

    def _place_abc(
        self, out: list[cst.BaseStatement], moved: list[str]
    ) -> list[cst.BaseStatement]:
        existing_idx = next(
            (
                i
                for i, s in enumerate(out)
                if (imp := _import_from(s, "collections.abc")) is not None
                and _alias_names(imp) is not None
            ),
            None,
        )
        if existing_idx is not None:
            prev = cst.ensure_type(out[existing_idx], cst.SimpleStatementLine)
            imp = _import_from(prev, "collections.abc")
            current = (_alias_names(imp) if imp is not None else None) or []
            merged = sorted(set(current) | set(moved))
            line = cst.parse_statement(f"from collections.abc import {', '.join(merged)}")
            out[existing_idx] = cst.ensure_type(
                line, cst.SimpleStatementLine
            ).with_changes(leading_lines=prev.leading_lines)
            return out
        names = ", ".join(sorted(set(moved)))
        new_line = cst.parse_statement(f"from collections.abc import {names}")
        last_import = max(
            (i for i, s in enumerate(out) if _is_import_line(s)), default=-1
        )
        out.insert(last_import + 1, new_line)
        return out


TRANSFORMS: list[cst.CSTTransformer] = [
    AddReturnNone(),
    RemoveObviousDocstring(),
    HoistDunderAll(),
    TypingToCollectionsAbc(),
]


def _iter_py(roots: list[str]) -> Iterator[Path]:
    skip = {".venv", "venv", "node_modules", "__pycache__", "migrations"}
    for root in roots:
        for path in Path(root).rglob("*.py"):
            if skip & set(path.parts):
                continue
            yield path


def main() -> int:
    roots = sys.argv[1:] or ["."]
    changed = 0
    for path in _iter_py(roots):
        src = path.read_text(encoding="utf-8")
        try:
            tree = cst.parse_module(src)
        except cst.ParserSyntaxError:
            continue
        new = tree
        for transform in TRANSFORMS:
            new = new.visit(transform)
        if new.code != src:
            path.write_text(new.code, encoding="utf-8")
            changed += 1
            print(path)
    print(f"\n{changed} file(s) rewritten by {len(TRANSFORMS)} transform(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
