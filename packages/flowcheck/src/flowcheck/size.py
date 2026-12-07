"""Layout-independent source size. Names and literals each cost one token.

Normalize syntax before tokenizing so wrapping, optional parentheses, blank
lines, comments and docstrings cannot change a size judgment. Characters are
retained for inspection only; scoring uses tokens, not identifier length.
"""

import ast
import io
import textwrap
import tokenize
from dataclasses import dataclass

IGNORED = {tokenize.ENCODING, tokenize.ENDMARKER, tokenize.NEWLINE, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.COMMENT}


@dataclass(frozen=True)
class Size:
    characters: int
    tokens: int


def measure(source: str) -> Size:
    tree = ast.parse(textwrap.dedent(source))
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) or not node.body:
            continue
        first = node.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
            node.body.pop(0)
            if not node.body and not isinstance(node, ast.Module):
                node.body.append(ast.Pass())
    tokens = [token for token in tokenize.generate_tokens(io.StringIO(ast.unparse(tree)).readline) if token.type not in IGNORED]
    return Size(sum(len(token.string) for token in tokens), len(tokens))
