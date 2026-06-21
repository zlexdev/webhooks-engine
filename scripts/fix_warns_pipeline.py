"""Level-2 pipeline harness for cleanup §7 — the deterministic, AI-free parts.

The expensive (AI) step is isolated to one shape: per file, an agent returns
`{"edits": [{"old": ..., "new": ...}]}`. Everything else — parsing linter
output, grouping by file, applying edits, re-running to verify — is here and
costs zero tokens.

CLI:
  python scripts/fix_warns_pipeline.py parse  [path]          # mypy → grouped summary
  python scripts/fix_warns_pipeline.py apply  edits.json      # apply {file:[edits]} + reverify

`edits.json` shape:  {"path/to/file.py": [{"old": "...", "new": "..."}, ...]}
In production the Workflow tool fills `edits.json` from Haiku/Sonnet agents,
one agent per file (see SKILL.md §7). This module is what runs before and after.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

# mypy output line —  file:line: error: msg  [code]   (col optional)
_MYPY = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?:(?P<col>\d+):)?\s*error:\s*"
    r"(?P<msg>.*?)(?:\s+\[(?P<code>[\w-]+)\])?$"
)
# ruff:  file:line:col: CODE msg
_RUFF = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+):\s+(?P<code>[A-Z]+\d+)\s+(?P<msg>.*)$"
)


# Codes a Haiku agent can fix mechanically; everything else routes to Sonnet.
_TRIVIAL_CODES = frozenset({
    "no-untyped-def", "var-annotated", "annotation-unchecked",
    "F401", "I001", "UP037", "UP017", "ANN201", "ANN202", "ANN204",
})


def tier_for(code: str) -> str:
    return "trivial" if code in _TRIVIAL_CODES else "semantic"


@dataclass(frozen=True)
class Issue:
    file: str
    line: int
    code: str
    msg: str


def parse_linter_output(text: str) -> list[Issue]:
    out: list[Issue] = []
    for line in text.splitlines():
        match = _MYPY.match(line) or _RUFF.match(line)
        if match is None:
            continue
        gd = match.groupdict()
        out.append(
            Issue(
                file=gd["file"].replace("\\", "/"),
                line=int(gd["line"]),
                code=gd.get("code") or "",
                msg=gd["msg"].strip(),
            )
        )
    return out


def group_by_file(issues: list[Issue]) -> dict[str, list[Issue]]:
    grouped: dict[str, list[Issue]] = defaultdict(list)
    for issue in issues:
        grouped[issue.file].append(issue)
    return dict(grouped)


def apply_edits(path: Path, edits: list[dict[str, str]]) -> int:
    """Apply unique-match string replacements; skip ambiguous/absent `old`."""
    src = path.read_text(encoding="utf-8")
    applied = 0
    for edit in edits:
        old, new = edit.get("old", ""), edit.get("new", "")
        if old and src.count(old) == 1:
            src = src.replace(old, new, 1)
            applied += 1
        else:
            print(f"  ! skipped (not unique/absent): {old!r}", file=sys.stderr)
    path.write_text(src, encoding="utf-8")
    return applied


def run_mypy(path: str = ".") -> tuple[int, str]:
    proc = subprocess.run(
        ["mypy", "--strict", path], capture_output=True, text=True
    )
    return proc.returncode, proc.stdout + proc.stderr


def run_ruff(path: str = ".") -> tuple[int, str]:
    proc = subprocess.run(["ruff", "check", path], capture_output=True, text=True)
    return proc.returncode, proc.stdout + proc.stderr


def _cmd_parse(path: str, as_json: bool) -> int:
    _, mypy_out = run_mypy(path)
    _, ruff_out = run_ruff(path)
    grouped = group_by_file(
        parse_linter_output(mypy_out) + parse_linter_output(ruff_out)
    )
    if as_json:
        payload = {
            file: {
                "tier": "semantic"
                if any(tier_for(i.code) == "semantic" for i in issues)
                else "trivial",
                "issues": [
                    {"line": i.line, "code": i.code, "msg": i.msg} for i in issues
                ],
            }
            for file, issues in grouped.items()
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    if not grouped:
        print("clean — no issues parsed.")
        return 0
    total = sum(len(v) for v in grouped.values())
    print(f"{total} issue(s) across {len(grouped)} file(s):")
    for file, issues in sorted(grouped.items(), key=lambda kv: -len(kv[1])):
        codes = ", ".join(sorted({i.code for i in issues if i.code}))
        print(f"  {len(issues):>3}  {file}  [{codes}]")
    return 0


def _cmd_apply(edits_path: str) -> int:
    plan: dict[str, list[dict[str, str]]] = json.loads(
        Path(edits_path).read_text(encoding="utf-8")
    )
    total = 0
    for file, edits in plan.items():
        applied = apply_edits(Path(file), edits)
        total += applied
        print(f"{applied}/{len(edits)} applied → {file}")
    print(f"\n{total} edit(s) applied. Re-running mypy…")
    rc, output = run_mypy(".")
    tail = output.strip().splitlines()[-1:] or ["(no output)"]
    print(tail[0])
    return 0 if rc == 0 else 1


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in {"parse", "apply"}:
        print(__doc__)
        return 2
    if sys.argv[1] == "parse":
        args = sys.argv[2:]
        as_json = "--json" in args
        paths = [a for a in args if not a.startswith("-")]
        return _cmd_parse(paths[0] if paths else ".", as_json)
    return _cmd_apply(sys.argv[2])


if __name__ == "__main__":
    raise SystemExit(main())
