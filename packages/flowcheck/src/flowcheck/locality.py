"""Import locality: how far apart, in the directory tree, code that imports
each other lives. A measurement of structural complexity, never a target.

The distance of one import is the number of directory steps between the
importing file's directory and the imported file's directory: up to their
nearest common directory, then down. Same directory is 0, a parent 1, a
sibling directory 2, ``app/api/routers.py`` importing
``app/features/surveys/routes.py`` 3.

The composition distance of a module is the shortest total distance of an
import chain from the composition root (the app factory's module) to it: how
far from where the app is assembled its code sits, for example
``core/app.py -> api/routers.py -> features/surveys/routes.py`` = 2 + 3 = 5.

Locality is reported, compared against the base revision by ``diff``, and
broken down by ``flowcheck locality``. It deliberately raises no findings:
flattening directories to improve the numbers would destroy meaningful
separation.
"""

from dataclasses import asdict, dataclass
from pathlib import PurePosixPath

import networkx as nx

from flowcheck import architecture as a


@dataclass(frozen=True)
class Import:
    importer: str  # repository-relative paths
    imported: str
    distance: int
    cross_domain: bool


def distance(importer: str, imported: str) -> int:
    """Directory steps between two files' directories."""
    source = PurePosixPath(importer).parent.parts
    target = PurePosixPath(imported).parent.parts
    common = 0
    while common < min(len(source), len(target)) and source[common] == target[common]:
        common += 1
    return (len(source) - common) + (len(target) - common)


def imports(project, graph: nx.DiGraph) -> list[Import]:
    """Every runtime import between app modules, with its distance."""
    found = []
    for importer, imported in sorted(graph.edges):
        source, target = project.paths[importer], project.paths[imported]
        found.append(
            Import(
                source,
                target,
                distance(source, target),
                a.domain(source) != a.domain(target),
            )
        )
    return found


def composition(project, graph: nx.DiGraph) -> dict[str, tuple[int, list[str]]]:
    """Module path -> (composition distance, import chain from the root)."""
    root = a.APP_FACTORY.rpartition(".")[0]
    if root not in graph:
        return {}
    weighted = nx.DiGraph()
    for importer, imported in graph.edges:
        weighted.add_edge(
            importer,
            imported,
            weight=distance(project.paths[importer], project.paths[imported]),
        )
    lengths = nx.single_source_dijkstra_path_length(weighted, root)
    chains = nx.single_source_dijkstra_path(weighted, root)
    return {
        project.paths[module]: (
            int(lengths[module]),
            [project.paths[m] for m in chains[module]],
        )
        for module in lengths
    }


def metrics(project, graph: nx.DiGraph, paths: set[str]) -> dict[str, int]:
    """Locality metrics for imports made by, and modules in, ``paths``."""
    scoped = [item for item in imports(project, graph) if item.importer in paths]
    distances = composition(project, graph)
    return {
        "internal_imports": len(scoped),
        "import_distance_total": sum(item.distance for item in scoped),
        "import_distance_max": max((item.distance for item in scoped), default=0),
        "cross_domain_imports": sum(item.cross_domain for item in scoped),
        "composition_distance_max": max(
            (distances[path][0] for path in paths if path in distances), default=0
        ),
    }


def report(project, graph: nx.DiGraph) -> dict:
    """The full breakdown for ``flowcheck locality``."""
    found = imports(project, graph)
    domains: dict[str, dict[str, int]] = {}
    consumers: dict[str, set[str]] = {}
    for item in found:
        stats = domains.setdefault(
            a.domain(item.importer),
            {"imports": 0, "distance_total": 0, "distance_max": 0, "cross_domain": 0},
        )
        stats["imports"] += 1
        stats["distance_total"] += item.distance
        stats["distance_max"] = max(stats["distance_max"], item.distance)
        stats["cross_domain"] += item.cross_domain
        consumers.setdefault(item.imported, set()).add(item.importer)
    return {
        "metrics": metrics(project, graph, set(project.paths.values())),
        "imports": [
            asdict(item)
            for item in sorted(found, key=lambda i: (-i.distance, i.importer))
        ],
        "domains": dict(sorted(domains.items())),
        "composition": {
            path: {"distance": length, "chain": chain}
            for path, (length, chain) in sorted(
                composition(project, graph).items(), key=lambda item: -item[1][0]
            )
        },
        "consumers": {path: sorted(users) for path, users in sorted(consumers.items())},
    }
