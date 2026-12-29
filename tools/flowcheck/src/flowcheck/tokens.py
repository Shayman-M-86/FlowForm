"""Semantic-token counts for any part of the source: a snapshot of code size.

A token is a name, keyword, operator or literal after ``size``'s
normalization, so layout, comments and docstrings never count, and the
numbers agree with the ``tokens`` metric everywhere else. Counts add up: a
directory is the sum of its files, a file the sum of its top-level statements,
a definition the sum of its nested definitions and its own body. Plain
``ast`` only: no symbol index, so a whole-repository snapshot takes a fraction
of a second.
"""

import ast
from dataclasses import asdict, dataclass
from pathlib import Path

from flowcheck.size import of_tree, strip_docstrings

SKIPPED = {".venv", "venv", "node_modules", "__pycache__", ".git", ".mypy_cache", ".pytest_cache", ".ruff_cache"}
DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True)
class Count:
    name: str  # a path, or Class.method inside a file; "(module level)" or "(own body)" for the rest
    kind: str  # directory, file, class, function, method, rest
    tokens: int
    files: int = 0  # python files counted, for directories and files
    line: int = 0  # definitions: first line (decorators included) and last line
    end_line: int = 0

    def to_dict(self) -> dict:
        return {key: value for key, value in asdict(self).items() if value or key == "tokens"}


def python_files(root: Path, directory: Path) -> list[Path]:
    return sorted(path for path in directory.rglob("*.py") if not path.is_symlink() and not SKIPPED.intersection(path.relative_to(root).parts))


def parse(root: Path, path: Path) -> ast.Module:
    try:
        return strip_docstrings(ast.parse(path.read_text(encoding="utf-8-sig")))
    except SyntaxError as error:
        raise ValueError(f"{path.relative_to(root).as_posix()}: {error}") from error


def directory(root: Path, relative: str, *, every_file: bool = False) -> tuple[Count, list[Count]]:
    """A directory's total, broken down by its immediate entries (or by file)."""
    base = root / relative
    files = {path.relative_to(root).as_posix(): of_tree(parse(root, path)).tokens for path in python_files(root, base)}
    total = Count(relative, "directory", sum(files.values()), len(files))
    if every_file:
        return total, sorted((Count(name, "file", tokens, 1) for name, tokens in files.items()), key=lambda c: (-c.tokens, c.name))
    groups: dict[str, list[int]] = {}
    prefix = f"{relative}/" if relative != "." else ""
    for name, tokens in files.items():
        head = name.removeprefix(prefix).split("/", 1)[0]
        groups.setdefault(prefix + head, []).append(tokens)
    rows = [
        Count(name, "file" if name.endswith(".py") and (root / name).is_file() else "directory", sum(counts), len(counts))
        for name, counts in groups.items()
    ]
    return total, sorted(rows, key=lambda c: (-c.tokens, c.name))


def start(node) -> int:
    return min([node.lineno, *(decorator.lineno for decorator in getattr(node, "decorator_list", ()))])


def breakdown(parent: ast.AST, body: list[ast.stmt], prefix: str, total: int, rest: str) -> list[Count]:
    """The definitions directly in ``body`` (in source order), then whatever remains."""
    rows = []
    for node in body:
        if isinstance(node, DEFINITIONS):
            kind = "class" if isinstance(node, ast.ClassDef) else "method" if isinstance(parent, ast.ClassDef) else "function"
            rows.append(Count(prefix + node.name, kind, of_tree(node).tokens, line=start(node), end_line=node.end_lineno or node.lineno))
    remainder = total - sum(row.tokens for row in rows)
    return [*rows, Count(rest, "rest", remainder)] if remainder and rows else rows


def file(root: Path, relative: str) -> tuple[Count, list[Count]]:
    """A file's total and its top-level classes and functions."""
    tree = parse(root, root / relative)
    tokens = of_tree(tree).tokens
    return Count(relative, "file", tokens, 1), breakdown(tree, tree.body, "", tokens, "(module level)")


def definition(root: Path, relative: str, line: int) -> tuple[Count, list[Count]] | None:
    """The innermost class or function around ``line``, with its nested definitions."""
    tree = parse(root, root / relative)
    path: list[ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef] = []
    scope: ast.AST = tree
    while True:
        inner = next((n for n in ast.iter_child_nodes(scope) if isinstance(n, DEFINITIONS) and start(n) <= line <= (n.end_lineno or n.lineno)), None)
        if inner is None:
            break
        path.append(inner)
        scope = inner
    if not path:
        return None
    node = path[-1]
    name = ".".join(n.name for n in path)
    parent = path[-2] if len(path) > 1 else tree
    kind = "class" if isinstance(node, ast.ClassDef) else "method" if isinstance(parent, ast.ClassDef) else "function"
    tokens = of_tree(node).tokens
    total = Count(f"{relative}:{name}", kind, tokens, line=start(node), end_line=node.end_lineno or node.lineno)
    return total, breakdown(node, node.body, f"{name}.", tokens, "(own body)")
