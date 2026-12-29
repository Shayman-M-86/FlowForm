"""Separate rejection checks from the branching that continues a workflow.

Only side-effect-free predicates whose body consists entirely of rejection
checks are discounted. Returns, else arms, calls in predicates and checks of
explicitly mutated local state remain behavioural. Raw totals are retained by
the reports; this is not a claim that validation needs no review.
"""

import ast
from dataclasses import dataclass

import astroid
from complexipy import code_complexity

from flowcheck.behaviour import paths
from flowcheck.cfg import build
from flowcheck.flows import MUTATORS


@dataclass(frozen=True)
class Profile:
    cognitive: int
    conditions: int
    validation: int
    paths: int


def names(node) -> set[str]:
    return {item.id for item in ast.walk(node) if isinstance(item, ast.Name)} if node is not None else set()


def own_nodes(function):
    """The function's syntax, excluding nested definitions."""
    for statement in function.body:
        yield statement
        if not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield from descend(statement)


def descend(node):
    for child in ast.iter_child_nodes(node):
        yield child
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield from descend(child)


def changed_targets(target, value):
    if isinstance(target, (ast.Tuple, ast.List)):
        return [changed for element in target.elts for changed in changed_targets(element, value)]
    if isinstance(target, ast.Name):
        return [target] if target.id in names(value) else []
    return [target]


def profile(function) -> Profile:
    tree = ast.parse(function.as_string())
    root = tree.body[0]
    mutations: dict[str, int] = {}
    for node in own_nodes(root):
        targets = []
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            line = node.lineno
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            targets = [changed for target in targets for changed in changed_targets(target, node.value)]
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in MUTATORS:
            line = node.lineno
            targets.append(node.func.value)
        else:
            continue
        for target in targets:
            for name in names(target):
                mutations[name] = min(mutations.get(name, line), line)

    def rejection(node) -> bool:
        if not isinstance(node, ast.If) or node.orelse:
            return False
        if any(isinstance(item, (ast.Call, ast.Await, ast.NamedExpr, ast.Yield, ast.YieldFrom)) for item in ast.walk(node.test)):
            return False
        if any(mutations.get(name, node.lineno) < node.lineno for name in names(node.test)):
            return False

        def raises_only(item):
            if not isinstance(item, ast.Raise):
                return rejection(item)
            # Constructing an exception is expected; computing its arguments
            # or awaiting a side effect is still work on the rejection path.
            payloads = [item.exc, item.cause]
            if isinstance(item.exc, ast.Call):
                payloads = [*item.exc.args, *(keyword.value for keyword in item.exc.keywords), item.cause]
            return not any(
                isinstance(child, (ast.Call, ast.Await, ast.NamedExpr, ast.Yield, ast.YieldFrom))
                for payload in payloads
                if payload is not None
                for child in ast.walk(payload)
            )

        return bool(node.body) and all(raises_only(item) for item in node.body)

    class Filter(ast.NodeTransformer):
        conditions = 0
        validation = 0

        def visit_FunctionDef(self, node):
            return node

        visit_AsyncFunctionDef = visit_FunctionDef
        visit_ClassDef = visit_FunctionDef

        def visit_If(self, node):
            if rejection(node):
                self.conditions += sum(isinstance(item, ast.If) for item in ast.walk(node))
                self.validation += sum(isinstance(item, ast.Raise) for item in ast.walk(node))
                return ast.copy_location(ast.Pass(), node)
            return self.generic_visit(node)

    filtered = Filter()
    root.body = [filtered.visit(statement) for statement in root.body]
    source = ast.unparse(tree)
    function_node = astroid.parse(source).body[0]
    complexity = code_complexity(source)
    own = next((item for item in complexity.functions if item.name == root.name), None)
    return Profile(own.complexity if own is not None else 0, filtered.conditions, filtered.validation, paths(build(function_node)))
