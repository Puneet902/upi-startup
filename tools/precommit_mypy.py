"""pre-commit hook: run `mypy --strict` inside each touched project's own uv environment.

A shared mypy environment cannot see each service's dependencies, so this groups the changed files
by their nearest pyproject.toml and runs that project's pinned mypy with its own config.
"""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def project_root(path: Path) -> Path:
    for parent in path.resolve().parents:
        if (parent / "pyproject.toml").is_file():
            return parent
        if parent == REPO:
            break
    return REPO


def main(argv: list[str]) -> int:
    groups: dict[Path, list[str]] = {}
    for name in argv:
        if "{{" in name:  # unrendered template files: checked after rendering (make check-template)
            continue
        root = project_root(Path(name))
        groups.setdefault(root, []).append(str(Path(name).resolve()))
    status = 0
    for root, files in sorted(groups.items()):
        # Sub-projects list `files` in their [tool.mypy] config; the root checks the given files.
        cmd = ["uv", "run", "--frozen", "mypy", "--strict"] + (files if root == REPO else [])
        result = subprocess.run(cmd, cwd=root, check=False)  # noqa: S603 - fixed argv, no shell
        status = status or result.returncode
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
