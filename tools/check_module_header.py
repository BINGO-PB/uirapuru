"""tools/check_module_header.py

Pre-commit hook: validate that every Python module's docstring starts with
its own repo-relative path and ends with the collaboration marker lines
required by AGENTS.md (`# BINGO Collaboration` / `# @BINGO-PB`).

# BINGO Collaboration
# @BINGO-PB
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REQUIRED_TAIL = ("# BINGO Collaboration", "# @BINGO-PB")


def _relative_path(path: Path) -> str:
    return path.resolve().relative_to(REPO_ROOT).as_posix()


def _check_file(path: Path) -> list[str]:
    errors: list[str] = []
    expected_path = _relative_path(path)
    source = path.read_text()
    tree = ast.parse(source, filename=str(path))
    docstring = ast.get_docstring(tree, clean=False)

    if docstring is None:
        errors.append(f"{expected_path}: missing module docstring")
        return errors

    lines = docstring.splitlines()
    first_line = lines[0].strip() if lines else ""
    if first_line != expected_path:
        errors.append(
            f"{expected_path}: docstring's first line must be the file's own "
            f"path ({expected_path!r}), found {first_line!r}"
        )

    tail = tuple(line.strip() for line in lines[-2:])
    if tail != REQUIRED_TAIL:
        errors.append(f"{expected_path}: docstring must end with {REQUIRED_TAIL!r}, found {tail!r}")

    return errors


def main(argv: list[str]) -> int:
    all_errors: list[str] = []
    for arg in argv:
        path = Path(arg)
        if path.suffix != ".py":
            continue
        all_errors.extend(_check_file(path))

    for error in all_errors:
        print(error, file=sys.stderr)

    return 1 if all_errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
