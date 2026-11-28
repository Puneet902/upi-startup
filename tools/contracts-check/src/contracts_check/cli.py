"""`python -m contracts_check [--root DIR] [--base REF]`: validate contracts, then compare with the
git base.

Exit code 1 on any validation problem or breaking change. If the base ref doesn't exist (first
commit, shallow clone), the compatibility step is skipped and says so. The only subprocess is `git`,
run with a fixed argv and no shell.
"""

import argparse
import json
import os
import subprocess  # nosec B404
import sys
from pathlib import Path, PurePosixPath

from contracts_check.compat import breaking_changes, openapi_breaking_changes
from contracts_check.validate import (
    EVENTS_DIR,
    OPENAPI_FILES,
    event_schema_files,
    load_yaml,
    validate_contracts,
)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    argv = ["git", *args]  # git from PATH, as on every developer machine and CI runner
    return subprocess.run(argv, cwd=root, capture_output=True, text=True, check=False)  # noqa: S603  # nosec


def _ref_exists(root: Path, ref: str) -> bool:
    return _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode == 0


def _base_files(root: Path, ref: str, prefix: Path) -> list[str]:
    result = _git(root, "ls-tree", "-r", "--name-only", ref, "--", prefix.as_posix())
    return [line for line in result.stdout.splitlines() if line]


def _base_text(root: Path, ref: str, rel: str) -> str | None:
    result = _git(root, "show", f"{ref}:{rel}")
    return result.stdout if result.returncode == 0 else None


def compatibility_problems(root: Path, ref: str) -> list[str]:
    problems: list[str] = []
    current = {p.as_posix() for p in event_schema_files(root)}
    for rel in _base_files(root, ref, EVENTS_DIR):
        if PurePosixPath(rel).name == "envelope.json" or not rel.endswith(".json"):
            continue
        if PurePosixPath(rel).parent.parent != PurePosixPath(EVENTS_DIR.as_posix()):
            continue
        if rel not in current:
            problems.append(f"{rel}: published version deleted (consumers on N-1 still read it)")
            continue
        old_text = _base_text(root, ref, rel)
        if old_text is None:
            continue
        old = json.loads(old_text)
        new = json.loads((root / rel).read_text(encoding="utf-8"))
        problems.extend(f"{rel}: {p}" for p in breaking_changes(old, new))

    envelope = (EVENTS_DIR / "envelope.json").as_posix()
    old_env = _base_text(root, ref, envelope)
    if old_env is not None and (root / envelope).is_file():
        new_env = json.loads((root / envelope).read_text(encoding="utf-8"))
        problems.extend(f"{envelope}: {p}" for p in breaking_changes(json.loads(old_env), new_env))

    for rel_path in OPENAPI_FILES:
        rel = rel_path.as_posix()
        old_text = _base_text(root, ref, rel)
        if old_text is None or not (root / rel).is_file():
            continue
        new_doc = load_yaml((root / rel).read_text(encoding="utf-8"))
        problems.extend(
            f"{rel}: {p}" for p in openapi_breaking_changes(load_yaml(old_text), new_doc)
        )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="contracts_check", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root")
    parser.add_argument(
        "--base",
        default=os.environ.get("CONTRACTS_BASE", "origin/main"),
        help="git ref to compare against (default: $CONTRACTS_BASE or origin/main)",
    )
    args = parser.parse_args(argv)
    root: Path = args.root.resolve()

    problems = validate_contracts(root)
    if _ref_exists(root, args.base):
        problems += compatibility_problems(root, args.base)
        compat_note = f"compared with {args.base}"
    else:
        compat_note = f"compatibility check skipped: base ref {args.base!r} not found"

    out = sys.stdout
    for problem in problems:
        out.write(f"FAIL {problem}\n")
    out.write(
        f"contracts: {'OK' if not problems else f'{len(problems)} problem(s)'} ({compat_note})\n"
    )
    return 1 if problems else 0
