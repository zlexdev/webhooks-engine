"""One-shot import rewrite: drop the monorepo alias `webhook_engine`.

The package used to be imported as ``webhook_engine.*`` (a setuptools
``package-dir`` remap of the hyphenated ``webhook-engine/`` directory). That
alias does not resolve standalone and fights every type checker. This script
makes the package self-named:

    directory  webhook-engine/  ->  webhook_engine/
    imports    webhook_engine.*  ->  webhook_engine.*

`libs.shared.*` (the logging/time shims) is left untouched — it already
resolves as a normal top-level package.

Run from the repo root:  python scripts/fix_imports.py
Idempotent: re-running after the rename is a no-op.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

OLD_IMPORT = "webhook_engine"
NEW_IMPORT = "webhook_engine"
OLD_DIR = "webhook-engine"
NEW_DIR = "webhook_engine"

# Files whose text references the old import path. pyproject.toml is handled
# by hand (its package-dir block needs structural edits, not a string swap).
SUFFIXES = {".py", ".md", ".yml", ".yaml"}
EXTRA_FILES = {"Dockerfile"}
SKIP_DIRS = {".git", ".venv", "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache"}


def _iter_files(root: Path) -> Iterator[Path]:
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.name == "pyproject.toml":
            continue
        if path.suffix in SUFFIXES or path.name in EXTRA_FILES:
            yield path


def rewrite_text(root: Path) -> int:
    changed = 0
    for path in _iter_files(root):
        text = path.read_text(encoding="utf-8")
        if OLD_IMPORT not in text:
            continue
        path.write_text(text.replace(OLD_IMPORT, NEW_IMPORT), encoding="utf-8")
        changed += 1
        print(f"  rewrote {path.relative_to(root)}")
    return changed


def rename_package_dir(root: Path) -> bool:
    old = root / OLD_DIR
    new = root / NEW_DIR
    if new.exists():
        print(f"  {NEW_DIR}/ already exists — skipping rename")
        return False
    if not old.exists():
        print(f"  {OLD_DIR}/ not found — skipping rename")
        return False
    old.rename(new)
    print(f"  renamed {OLD_DIR}/ -> {NEW_DIR}/")
    return True


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    print(f"repo root: {root}")
    print("rewriting import references:")
    n = rewrite_text(root)
    print(f"  ({n} files touched)")
    print("renaming package directory:")
    rename_package_dir(root)
    print("done. Remember: pyproject.toml package config is updated separately.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
