"""Edition boundary for the graph port: scope-only, no query language, no per-principal code.

Per-node, per-edge and permission-aware retrieval and organisation-level sharing are Enterprise. The
Community port is scoped by tenant and registration/owner only, so nothing in this package may take a
principal-shaped parameter, and no query language is part of it.
"""
from __future__ import annotations

import ast
import inspect
import pathlib
import sys

import runtime_contracts.graph as graph
from runtime_contracts.graph import PORT_FORBIDDEN_PARAMETERS, PORT_METHODS, TRANSACTION_METHODS, GraphProvider
from runtime_contracts.graph.provider import GraphTransaction

PKG = pathlib.Path(graph.__file__).parent


def test_no_function_in_the_graph_package_takes_a_principal_shaped_parameter():
    offenders = []
    for path in sorted(PKG.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = [a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)]
                bad = set(args) & PORT_FORBIDDEN_PARAMETERS
                if bad:
                    offenders.append(f"{path.name}:{node.name} {sorted(bad)}")
    assert offenders == []


def test_the_protocols_declare_exactly_the_documented_methods_and_no_principal():
    declared = {n for n, v in vars(GraphProvider).items() if callable(v) and not n.startswith("_")}
    assert declared == set(PORT_METHODS)
    tx = {n for n, v in vars(GraphTransaction).items() if callable(v) and not n.startswith("_")}
    assert tx == set(TRANSACTION_METHODS)
    for owner, names in ((GraphProvider, PORT_METHODS), (GraphTransaction, TRANSACTION_METHODS)):
        for name in names:
            params = set(inspect.signature(getattr(owner, name)).parameters)
            assert not params & PORT_FORBIDDEN_PARAMETERS, name


def test_every_read_and_write_takes_a_scope_not_a_caller():
    for name in ("traverse", "run_named_query", "explain", "get_edge", "get_node", "snapshot_id", "export_pack",
                 "import_pack", "begin", "activate", "drop", "expire", "stats", "open_scope"):
        first = list(inspect.signature(getattr(GraphProvider, name)).parameters)[1]
        assert first == "scope", name


def test_no_query_language_is_part_of_the_port():
    words = ("cypher", "gremlin", "sparql", "sql", "query_text", "statement", "raw_query", "execute")
    for name in (*PORT_METHODS, *TRANSACTION_METHODS, *graph.__all__):
        assert not any(w in name.lower() for w in words), name
    for name in PORT_METHODS:
        params = set(inspect.signature(getattr(GraphProvider, name)).parameters)
        assert not params & {"query", "cypher", "gremlin", "sql", "statement", "text"}, name


def test_the_package_is_additive_and_dependency_free():
    import runtime_contracts as rc
    assert not any(n.startswith(("Graph", "TraversalRe")) for n in rc.__all__), "top-level exports must not change"
    imports = set()
    for path in PKG.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                imports |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imports.add(node.module.split(".")[0])
    # Dependency-free means: nothing outside the standard library (the SQLite provider uses ``sqlite3``).
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    assert imports <= stdlib, imports - stdlib
