"""Level-1 AST transforms for cleanup §7 — deterministic mypy-warn fixers.

Copy into a project as `scripts/fix_warns.py` and extend `TRANSFORMS` with the
patterns that dominate its mypy output. Each transform is a libcst transformer;
they run in order over every `.py` file and rewrite in place.

Two transforms ship enabled (correct-by-construction, safe to run repeatedly):
  - AddReturnNone        : `def f(...):` with no `return <value>`/`yield` -> `-> None`
  - RemoveObviousDocstring: 1-line docstring that only restates the def name -> drop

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


TRANSFORMS: list[cst.CSTTransformer] = [
    AddReturnNone(),
    RemoveObviousDocstring(),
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
