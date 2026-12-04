"""Visual Studio's code metrics, for Python: maintainability index, depth of
inheritance and class coupling.

maintainability (functions)
    Visual Studio's maintainability index, 0-100, higher is better:

        max(0, (171 - 5.2 ln(V) - 0.23 G - 16.2 ln(L)) * 100 / 171)

    V is the Halstead volume (how much vocabulary the code uses, and how
    often), G the cyclomatic complexity and L the source lines, all measured
    by Radon on the function's own source. Visual Studio rates 20 or more as
    maintainable, 10-19 as moderate and below 10 as poor.

depth (classes)
    Levels of inheritance above a class: one for each app class on the
    longest chain up, plus one for the library class it ends in.
    ``SurveyNotFoundError(NotFoundError(ApplicationError(Exception)))`` is 3.

coupling (classes)
    Distinct classes a class refers to (bases, annotations, constructions,
    isinstance checks), the app's and libraries' alike, builtins and typing
    constructs excluded:
    how many other types a reader must know to understand it.

    Names are resolved through imports only. Library code is a boundary that
    is never inferred into: a library name is a class when it is capitalised
    (``BigInteger``, ``JSONB``), except the names in
    ``vocabulary.LIBRARY_NOT_CLASSES``. Names imports do not resolve
    (attributes of local values) are not counted; inferring them added no
    coupling to any class and cost seconds per analysis.
"""

import math
import textwrap
from dataclasses import dataclass

from astroid import nodes
from radon.complexity import cc_visit
from radon.metrics import h_visit
from radon.raw import analyze

from flowcheck import vocabulary as v
from flowcheck.syntax import FUNCTION

# Classes that are part of the language rather than types a reader must learn.
NOT_COUPLING = frozenset({"builtins", "typing", "typing_extensions"})


@dataclass(frozen=True)
class Maintainability:
    index: float
    volume: float  # Halstead
    difficulty: float  # Halstead
    cyclomatic: int
    lines: int


def source_of(project, function) -> str:
    lines = project.sources[function.root().name].splitlines()
    start = function.decorators.fromlineno if function.decorators else function.fromlineno
    return textwrap.dedent("\n".join(lines[(start or 1) - 1 : function.tolineno]))


def maintainability(project, function) -> Maintainability:
    source = source_of(project, function)
    try:
        halstead = h_visit(source).total
        cyclomatic = max((block.complexity for block in cc_visit(source)), default=1)
        lines = analyze(source).sloc
    except SyntaxError:
        return Maintainability(100.0, 0.0, 0.0, 1, 0)
    volume = halstead.volume or 0.0
    raw = 171 - 5.2 * math.log(max(volume, 1)) - 0.23 * cyclomatic - 16.2 * math.log(max(lines, 1))
    index = round(max(0.0, raw * 100 / 171), 1)
    return Maintainability(index, round(volume, 1), round(halstead.difficulty or 0.0, 1), cyclomatic, lines)


def depth(project, qualified: str, seen: frozenset[str] = frozenset()) -> tuple[int, list[str]]:
    """(levels of inheritance, the longest chain of base names)."""
    cls = project.classes.get(qualified)
    if cls is None or qualified in seen:
        return 0, []
    best: tuple[int, list[str]] = (0, [])
    for base in cls.bases:
        resolved = project.resolve(base)
        if resolved in project.classes:
            levels, chain = depth(project, resolved, seen | {qualified})
            found = (levels + 1, [resolved, *chain])
        else:
            found = (1, [resolved or base.as_string()])
        if found[0] > best[0]:
            best = found
    return best


def library_class(qualified: str) -> bool:
    """Whether a library symbol is a class, by its name: never inferred into."""
    if qualified.split(".", 1)[0] in NOT_COUPLING or qualified in v.LIBRARY_NOT_CLASSES:
        return False
    return qualified.rsplit(".", 1)[-1][:1].isupper()


def coupled(project, cls) -> list[str]:
    found = set()
    own = cls.qname()
    for node in cls.nodes_of_class((nodes.Name, nodes.Attribute)):
        if isinstance(node, nodes.Name) and node.name in {"self", "cls"}:
            continue
        target = project.resolve(node)
        if not target or target == own:
            continue
        if target in project.classes or (not target.startswith("app.") and library_class(target)):
            found.add(target)
    return sorted(found)


def class_metrics(project) -> dict[str, dict[str, int]]:
    found = {}
    for name, cls in project.classes.items():
        found[name] = {
            "depth": depth(project, name)[0],
            "coupling": len(coupled(project, cls)),
            "methods": sum(isinstance(item, FUNCTION) for item in cls.body),
            "lines": (cls.tolineno or 0) - (cls.lineno or 0) + 1,
        }
    return found
