"""Pick the test files a change can affect, from a per-test coverage map.

Usage: python scripts/select_tests.py MAP_DIR
MAP_DIR holds `.coverage` (a full run with --cov-context=test) and `sha` (the commit it ran on).
Prints the test files to run, one per line, or ALL. Prints nothing when no test is affected.

Rule: when in doubt, ALL. A change is narrowed down only when every changed line sits inside
a function body; then the tests that ran that function are picked. Code that runs at import
time (module level, class attributes, signatures) or once per session can affect every test,
so it means ALL.
"""

import ast
import re
import subprocess
import sys
from pathlib import Path

SAFE = re.compile(r"^docs/|\.md$|^\.env\.example$")
TEST_FILE = re.compile(r"^tests/(.+/)?test_[^/]+\.py$")
# Runs once per session (app factory, settings): the map credits it to the first test only.
GLOBAL = re.compile(r"^app/(__init__|extensions)\.py$|^app/core/")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? ", re.M)


def changed_old_lines(diff: str) -> list[float]:
    """Old-side lines a `git diff -U0` touches. A pure insertion after line n is n + 0.5."""
    lines: list[float] = []
    for start_text, count_text in HUNK.findall(diff):
        start = int(start_text)
        count = 1 if count_text == "" else int(count_text)
        if count == 0:
            lines.append(start + 0.5)
        else:
            lines.extend(range(start, start + count))
    return lines


def function_bodies(source: str) -> list[tuple[float, int]]:
    """(first, last) line of each function body; first - 0.5 lets a line go in right after `def`."""
    bodies: list[tuple[float, int]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            bodies.append((node.body[0].lineno - 0.5, node.end_lineno or node.lineno))
    return bodies


def tests_for_lines(lines: list[float], source: str, contexts: dict) -> set[str] | None:
    """Test files that ran the functions holding `lines`, or None for ALL."""
    bodies = function_bodies(source)
    picked: set[str] = set()
    for line in lines:
        # The outermost function holding the line: nested functions run as part of it.
        outer = None
        for first, last in bodies:
            if first <= line <= last and (outer is None or last - first > outer[1] - outer[0]):
                outer = (first, last)
        if outer is None:
            return None  # import-time code

        ran: set[str] = set()
        for lineno in range(int(outer[0] + 0.5), outer[1] + 1):
            ran.update(contexts.get(lineno, ()))
        if "" in ran:
            return None  # ran outside any test, e.g. at import
        if ran and not any(context.endswith("|run") for context in ran):
            return None  # ran only in fixture setup, which may be session-wide

        for context in ran:
            picked.add(context.split("::")[0])
    return picked


def pick(changes: dict, exists) -> set[str] | None:
    """changes: {path: (old_lines, old_source, contexts)}. old_source None means a new file,
    contexts None means the file is not in the map. Returns test files, or None for ALL."""
    picked: set[str] = set()
    for path, (lines, source, contexts) in changes.items():
        if SAFE.search(path):
            continue
        if TEST_FILE.match(path):
            if exists(path):
                picked.add(path)
            continue
        if not path.startswith("app/") or not path.endswith(".py") or GLOBAL.match(path):
            return None
        if source is None or contexts is None:
            return None
        found = tests_for_lines(lines, source, contexts)
        if found is None:
            return None
        picked.update(found)

    still_there: set[str] = set()
    for path in picked:
        if exists(path):
            still_there.add(path)
    return still_there


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def main(map_dir: str) -> set[str] | None:
    from coverage import CoverageData

    try:
        base = Path(map_dir, "sha").read_text().strip()
        files = git("diff", "--name-only", "--no-renames", base, "HEAD").split()
    except (OSError, subprocess.CalledProcessError):
        return None  # no map yet, or its commit is gone

    data = CoverageData(str(Path(map_dir, ".coverage")))
    data.read()
    # shortcut: map paths are matched relative to the checkout, so the map must come from the same
    # runner path; true on GitHub runners, upgrade to coverage [paths] remapping if that changes.
    root = Path.cwd()
    measured: dict[str, str] = {}
    for measured_file in data.measured_files():
        if Path(measured_file).is_relative_to(root):
            measured[str(Path(measured_file).relative_to(root))] = measured_file

    changes: dict = {}
    for path in files:
        if not (path.startswith("app/") and path.endswith(".py")):
            changes[path] = ([], None, None)
            continue
        try:
            source = git("show", f"{base}:{path}")
        except subprocess.CalledProcessError:
            source = None
        lines = changed_old_lines(git("diff", "-U0", "--no-renames", base, "HEAD", "--", path))
        contexts = data.contexts_by_lineno(measured[path]) if path in measured else None
        changes[path] = (lines, source, contexts)
    return pick(changes, lambda path: Path(path).exists())


if __name__ == "__main__":
    selected = main(sys.argv[1])
    print("ALL" if selected is None else "\n".join(sorted(selected)))
