#!/usr/bin/env python3
"""PreToolUse hook: suggest a FlowCheck query when an agent searches app/ by hand.

It only ever adds context for the agent; it never blocks, denies or approves a
call, and any error is swallowed (exit 0, no output). Each suggestion is made
once per session, so repeated searches are not nagged.

Recognised (Bash grep/rg/ag/git grep and the Grep tool, scoped to app/):
  def NAME / class NAME            -> flowcheck query locate NAME
  NAME( (a call)                   -> flowcheck query callers NAME
  a bare identifier                -> flowcheck query locate / callers NAME
  def|class over one .py file      -> flowcheck query outline FILE
  from app.x import / import app.x -> flowcheck query consumers app/x.py
Also: `uv run ... flowcheck` -> plain `flowcheck`; radon/complexipy -> FlowCheck's metrics.
"""

import json
import os
import re
import shlex
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

SEARCHERS = {"grep", "egrep", "rg", "ag"}
# Options that take a value as the next argument (grep, rg, ag).
VALUED = {
    "-e",
    "-f",
    "-g",
    "-t",
    "-T",
    "-A",
    "-B",
    "-C",
    "-m",
    "-d",
    "-D",
    "-j",
    "-M",
    "--regexp",
    "--file",
    "--glob",
    "--iglob",
    "--type",
    "--type-not",
    "--include",
    "--exclude",
    "--exclude-dir",
    "--max-count",
    "--context",
    "--after-context",
    "--before-context",
    "--max-depth",
    "--threads",
    "--max-columns",
    "--color",
    "--colors",
    "--sort",
    "--sortr",
}
OUTSIDE_APP = ("tests", "docs", "packages", ".claude", ".venv", "alembic", "migrations")
NON_PYTHON = re.compile(r"\.(md|toml|txt|json|ya?ml|html|sql|ini|cfg|lock|rs|js|ts|css|sh)\b|^(md|toml|json|yaml|html|sql|rust|js|ts|sh)$")
IDENTIFIER = re.compile(r"[A-Za-z_]\w*")
KEYWORDS = {"def", "class", "async", "import", "from", "return", "self", "None", "True", "False", "await", "TODO", "FIXME"}


def normalise(pattern: str) -> str:
    """Reduce a regex to plain text: `def\\s+foo\\(` -> `def foo(`."""
    text = re.sub(r"\\[sb]\+?\*?|\[ \\t\]\+?|\\ ", " ", pattern)
    text = text.replace("\\(", "(").replace("\\.", ".").replace("\\|", "|")
    return re.sub(r"[\^$]", "", text).strip()


def interesting_identifier(name: str) -> bool:
    # Words like "user" or "error" are as likely to be text as a symbol.
    return name not in KEYWORDS and len(name) >= 4 and ("_" in name.strip("_") or re.search(r"[a-z][A-Z]", name) is not None or name[0].isupper())


def module_path(dotted: str, root: Path) -> str:
    parts = dotted.split(".")
    for candidate in (Path(*parts).with_suffix(".py"), Path(*parts) / "__init__.py"):
        if (root / candidate).is_file():
            return candidate.as_posix()
    return Path(*parts).with_suffix(".py").as_posix()


def checkout_root(start: Path) -> Path | None:
    """The FlowForm checkout containing ``start``, as the flowcheck launcher finds it."""
    for directory in (start.resolve(), *start.resolve().parents):
        if (directory / "tools/flowcheck/pyproject.toml").is_file() and (directory / "backend/app/__init__.py").is_file():
            return directory / "backend"
        if (directory / "../tools/flowcheck/pyproject.toml").is_file() and (directory / "app/__init__.py").is_file():
            return directory
    return None


def repo_relative(paths: list[str], cwd: Path, root: Path) -> list[str]:
    """Search paths (relative to the shell's directory) as repository-relative
    paths; none given means the directory itself. Paths outside the repository
    are dropped."""
    found = []
    for raw in paths or ["."]:
        try:
            found.append((cwd / Path(raw).expanduser()).resolve().relative_to(root.resolve()).as_posix())
        except (ValueError, OSError):
            continue
    return found


def in_scope(paths: list[str], filters: list[str]) -> bool:
    """True when the search covers app/ Python source."""
    if any(NON_PYTHON.search(f) for f in filters):
        return False
    if not paths:
        return True
    for raw in paths:
        path = raw
        while path.startswith("./"):
            path = path[2:]
        path = path.rstrip("/")
        if path in {"", "."}:
            return True  # the whole repository, app/ included
        if any(path == prefix or path.startswith(prefix + "/") for prefix in OUTSIDE_APP):
            continue
        if path == "app" or path.startswith("app/") or path.startswith("app*"):
            return True
    return False


def suggestions_for(pattern: str, paths: list[str], root: Path) -> list[tuple[str, str]]:
    """(dedupe key, message) pairs for one search."""
    text = normalise(pattern)
    out: list[tuple[str, str]] = []
    if m := re.search(r"\b(?:from|import) (app(?:\.\w+)+)", text):
        file = module_path(m.group(1), root)
        out.append((f"consumers:{file}", f"`flowcheck query consumers {file}` lists every app file importing it, with the import line."))
        return out
    defines = re.search(r"\b(?:def|class)\s+([A-Za-z_]\w*)", text)
    if defines and len(defines.group(1)) >= 3:
        name = defines.group(1)
        out.append((f"locate:{name}", f"`flowcheck query locate {name}` gives its file, lines, signature and docstring."))
        return out
    py_files = [p for p in paths if p.endswith(".py")]
    if re.search(r"\b(def|class)\b", text) and len(py_files) == 1:
        file = py_files[0].removeprefix("./")
        out.append((f"outline:{file}", f"`flowcheck query outline {file}` lists its classes and functions with lines, role and domain."))
        return out
    if m := re.fullmatch(r"\.?([A-Za-z_]\w*)\(", text):
        name = m.group(1)
        if name not in KEYWORDS and len(name) >= 3:
            out.append(
                (f"callers:{name}", f"`flowcheck query callers {name}` lists what calls it, with call-site lines (and `callees` the reverse).")
            )
        return out
    if IDENTIFIER.fullmatch(text) and interesting_identifier(text):
        out.append(
            (
                f"symbol:{text}",
                f"If `{text}` is a symbol in app/: `flowcheck query locate {text}` (definition) or "
                f"`flowcheck query callers {text}` (uses, with lines). Plain grep is still right for text.",
            )
        )
    return out


def parse_search(argv: list[str]) -> tuple[str | None, list[str], list[str]]:
    """Pattern, paths and file filters of one grep/rg/ag invocation (argv without the program)."""
    pattern: str | None = None
    positional: list[str] = []
    filters: list[str] = []
    it = iter(argv)
    for arg in it:
        if arg == "--":
            positional.extend(it)
            break
        if arg.startswith("--") and "=" in arg:
            key, value = arg.split("=", 1)
            if key in {"--regexp"}:
                pattern = value
            elif key in {"--include", "--glob", "--iglob", "--type"}:
                filters.append(value)
            continue
        if arg in VALUED:
            value = next(it, "")
            if arg in {"-e", "--regexp"}:
                pattern = value
            elif arg in {"-g", "-t", "--glob", "--iglob", "--type", "--include"}:
                filters.append(value)
            continue
        if arg.startswith("-") and len(arg) > 1:
            # Combined short options with a value, e.g. -A3, -tpy, -e'foo'.
            if arg[:2] in {"-t", "-g"} and len(arg) > 2:
                filters.append(arg[2:])
            elif arg[:2] == "-e" and len(arg) > 2:
                pattern = arg[2:]
            continue
        positional.append(arg)
    if pattern is None and positional:
        pattern, positional = positional[0], positional[1:]
    return pattern, positional, filters


def simple_commands(command: str) -> list[list[str]]:
    """Split a shell line on |, &&, ;, ... outside quotes, into argv lists."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    commands: list[list[str]] = [[]]
    try:
        for token in lexer:
            if token and set(token) <= set("|&;()<>"):
                commands.append([])
            else:
                commands[-1].append(token)
    except ValueError:
        pass  # unbalanced quotes: use what was read
    return [words for words in commands if words]


# `uv run` options that take a value as the next argument.
UV_VALUED = {"--group", "--with", "--with-editable", "--python", "-p", "--project", "--directory", "--extra", "--package", "--env-file", "--index"}


def unwrap(words: list[str]) -> tuple[str, list[str], bool]:
    """The program a command runs and its arguments, looking through env
    assignments and `uv run [options]`; and whether `uv run` was used."""
    while words and "=" in words[0] and not words[0].startswith("-"):
        words = words[1:]
    via_uv = False
    if len(words) >= 2 and os.path.basename(words[0]) == "uv" and words[1] == "run":
        via_uv = True
        rest = iter(words[2:])
        words = []
        for word in rest:
            if word.startswith("-"):
                if word in UV_VALUED:
                    next(rest, None)
                continue
            words = [word, *rest]
            break
    if len(words) >= 3 and os.path.basename(words[0]).startswith("python") and words[1] == "-m":
        words = words[2:]
    if not words:
        return "", [], via_uv
    return words[0], words[1:], via_uv


def bash_suggestions(command: str, root: Path, cwd: Path | None = None) -> list[tuple[str, str]]:
    cwd = cwd or root
    out: list[tuple[str, str]] = []
    for words in simple_commands(command):
        program, argv, via_uv = unwrap(words)
        if program == "cd" and len(argv) == 1:
            cwd = (cwd / argv[0]).resolve()
            continue
        name = os.path.basename(program)
        if name == "flowcheck" and (via_uv or ".venv/bin/" in program):
            out.append(("launcher", "Use the repository launcher just flowcheck from any checkout directory."))
            continue
        if name in {"radon", "complexipy"}:
            out.append(
                (
                    "metrics",
                    "FlowCheck already measures complexity against the project's limits: `flowcheck hotspots`, "
                    "`flowcheck query metrics NAME`, `flowcheck dimensions FILE`.",
                )
            )
            continue
        if name == "git" and argv[:1] == ["grep"]:
            argv = argv[1:]
        elif name not in SEARCHERS:
            continue
        pattern, paths, filters = parse_search(argv)
        paths = repo_relative(paths, cwd, root)
        if pattern and paths and in_scope(paths, filters):
            out.extend(suggestions_for(pattern, paths, root))
    return out


def grep_tool_suggestions(tool_input: dict, root: Path, cwd: Path | None = None) -> list[tuple[str, str]]:
    pattern = tool_input.get("pattern") or ""
    path = tool_input.get("path")
    rel = repo_relative([path] if path else [], cwd or root, root)
    filters = [f for f in (tool_input.get("glob"), tool_input.get("type")) if f]
    if not pattern or not rel or not in_scope(rel, filters):
        return []
    return suggestions_for(pattern, rel, root)


def already_shown(session: str, keys: list[str]) -> set[str]:
    """Record keys for this session; return those shown before."""
    if not session:
        return set()
    directory = Path(tempfile.gettempdir()) / f"flowcheck-suggest-{os.getuid()}"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        return set()
    state = directory / (sha256(session.encode()).hexdigest() + ".json")
    try:
        seen = set(json.loads(state.read_text()))
    except (OSError, ValueError):
        seen = set()
    try:
        state.write_text(json.dumps(sorted(seen | set(keys))))
    except OSError:
        pass
    return seen


def main() -> None:
    event = json.load(sys.stdin)
    cwd = Path(event.get("cwd") or ".")
    root = checkout_root(cwd)
    if not root:
        return
    tool = event.get("tool_name")
    tool_input = event.get("tool_input") or {}
    if tool in {"Bash", "Shell", "exec_command"}:
        found = bash_suggestions(tool_input.get("command") or tool_input.get("cmd") or "", root, cwd)
    elif tool == "Grep":
        found = grep_tool_suggestions(tool_input, root, cwd)
    else:
        return
    found = list(dict(found).items())  # dedupe within the call, keep order
    if not found:
        return

    found = [(key, message.replace("`flowcheck ", "`just flowcheck ")) for key, message in found]
    seen = already_shown(event.get("session_id") or "", [key for key, _ in found])
    fresh = [message for key, message in found if key not in seen]
    if not fresh:
        return
    context = "FlowCheck suggestion (optional; carry on if plain search fits better): " + " ".join(fresh)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": context}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: S110 - a suggestion hook must never get in the way
        pass
    sys.exit(0)
