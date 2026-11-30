"""The graph port: ``GraphProvider`` and ``GraphTransaction``.

Everything crosses this port as a typed, parameterised value: no query string, no statement text. The
Community port is deliberately **scope-only**: operations take a :class:`GraphScope` (tenant plus session
registration or owner) and nothing about *who* is asking. Per-node, per-edge and per-principal visibility,
shared graphs and organisation-level sharing are Enterprise concerns and implement this same port in the
Enterprise tree with their own parameters. A guard (``PORT_FORBIDDEN_PARAMETERS``) lets a test fail if a
principal-shaped parameter ever appears here.

A provider MUST:

* refuse an edge without provenance, with an undeclared relation type, or whose scope is not the scope of its
  transaction;
* make ``upsert`` idempotent by content-hash id, and a transaction all-or-nothing;
* enforce ``MAX_DEPTH_HARD_CAP`` / ``MAX_NODES_HARD_CAP`` / ``MAX_TIMEOUT_MS_HARD_CAP`` / ``MAX_EDGES_HARD_CAP``
  whatever the request says, and report truncation;
* derive ``complete`` from coverage as specified in :class:`~runtime_contracts.graph.models.Completeness`;
* keep scopes isolated and make ``drop`` remove every node, edge, coverage record, id and hash it holds for
  the scope;
* treat ``DISABLED`` items as absent from traversal, and never activate an imported item by itself.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional, Protocol, Sequence, Tuple, runtime_checkable

from .models import (ActivationResult, CommitResult, CoverageRecord, DeletionResult, Edge, Explanation, GraphHit,
                     GraphScope, ImportResult, Node, ScopeInfo, ScopeStats, TraversalRequest, TraversalResult)
from .pack import GraphPack
from .queries import NamedQuerySpec
from .vocabulary import Vocabulary

#: Parameter names that would turn the Community port into a per-principal one. The conformance suite and the
#: repository's own tests assert that no port method has any of them.
PORT_FORBIDDEN_PARAMETERS = frozenset({
    "principal", "user", "user_id", "actor", "caller", "subject_id", "roles", "role", "permissions", "grants",
    "identity", "claims", "credential", "credentials", "token", "session_token", "acl", "viewer", "requester",
})


@runtime_checkable
class GraphTransaction(Protocol):
    """A batch of writes that becomes visible together or not at all. Use as a context manager: leaving the
    block without ``commit()`` (or by an exception) rolls back."""

    def upsert_nodes(self, nodes: Iterable[Node]) -> None: ...

    def upsert_edges(self, edges: Iterable[Edge]) -> None: ...

    def record_coverage(self, records: Iterable[CoverageRecord]) -> None: ...

    def commit(self) -> CommitResult: ...

    def rollback(self) -> None: ...

    def __enter__(self) -> "GraphTransaction": ...

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Optional[bool]: ...


@runtime_checkable
class GraphProvider(Protocol):
    """A scoped, provenance-carrying, bounded-traversal graph store."""

    def vocabulary(self) -> Vocabulary:
        """The relation vocabulary this provider validates against."""
        ...

    # -- scopes ---------------------------------------------------------------------------------------
    def open_scope(self, scope: GraphScope) -> ScopeInfo:
        """Create the scope's store if absent (idempotent). Opening an existing scope with a different
        retention raises :class:`~runtime_contracts.graph.errors.ScopeError`."""
        ...

    def stats(self, scope: GraphScope) -> ScopeStats: ...

    def drop(self, scope: GraphScope) -> DeletionResult:
        """Revocation: remove every node, edge, coverage record, tombstone and id held for the scope."""
        ...

    def expire(self, scope: GraphScope) -> DeletionResult:
        """Retention: remove what has outlived the scope's retention (a no-op for scopes without one), with
        the scope's deletion semantics. Expired items are already invisible to reads before this runs."""
        ...

    # -- writes ---------------------------------------------------------------------------------------
    def begin(self, scope: GraphScope) -> GraphTransaction: ...

    def activate(self, scope: GraphScope, ids: Sequence[str], *, reason: str) -> ActivationResult:
        """Review: turn ``DISABLED`` nodes/edges (by id) into ``ACTIVE``. The only way an imported claim
        becomes visible. ``reason`` is required and recorded by the caller's audit log."""
        ...

    # -- reads ----------------------------------------------------------------------------------------
    def traverse(self, scope: GraphScope, request: TraversalRequest) -> TraversalResult: ...

    def named_queries(self) -> Tuple[NamedQuerySpec, ...]: ...

    def run_named_query(self, scope: GraphScope, name: str, params: Mapping[str, Any]) -> TraversalResult: ...

    def explain(self, scope: GraphScope, hit: GraphHit) -> Explanation: ...

    def get_edge(self, scope: GraphScope, edge_id: str) -> Optional[Edge]: ...

    def get_node(self, scope: GraphScope, ref: str) -> Optional[Node]: ...

    def snapshot_id(self, scope: GraphScope) -> str: ...

    # -- portability ----------------------------------------------------------------------------------
    def export_pack(self, scope: GraphScope) -> GraphPack: ...

    def import_pack(self, scope: GraphScope, pack: GraphPack) -> ImportResult:
        """Review-first import: verifies the pack, rebases it onto ``scope`` and stores every node and edge
        ``DISABLED`` with ``imported_from`` set. Nothing is activated; coverage is not transferred."""
        ...


#: The methods that make up the port, for signature guards.
PORT_METHODS: Tuple[str, ...] = (
    "vocabulary", "open_scope", "stats", "drop", "expire", "begin", "activate", "traverse", "named_queries",
    "run_named_query", "explain", "get_edge", "get_node", "snapshot_id", "export_pack", "import_pack",
)
TRANSACTION_METHODS: Tuple[str, ...] = ("upsert_nodes", "upsert_edges", "record_coverage", "commit", "rollback")
