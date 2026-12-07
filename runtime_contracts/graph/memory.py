"""``InMemoryGraphProvider``: the pure-Python reference implementation of :class:`GraphProvider`.

Dependency-free, process-local, thread-safe (one lock), deterministic. It exists to define behaviour, to be
the oracle other providers are compared against, and to run the shared conformance suite
(``runtime_contracts.testing.graph_conformance``). It is not a performance or durability story: nothing is
persisted, and ``drop`` simply discards the scope's dictionaries.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from time import monotonic as _monotonic
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from ._util import format_ts, parse_ts, req_str
from .errors import (ExplainError, GraphContractError, PackError, ProvenanceError, ScopeError,
                     ScopeNotFound, TransactionError, UnknownNamedQuery, UndeclaredRelationType)
from .models import ExtractorKind, traversable
from .models import (MAX_DEPTH_HARD_CAP, MAX_EDGES_HARD_CAP, MAX_NODES_HARD_CAP, MAX_TIMEOUT_MS_HARD_CAP,
                     ActivationResult, CommitResult, Completeness, CoverageRecord, CoverageStatus, DeletionResult,
                     DeletionSemantics, Direction, DropStatus, Edge, EffectiveBounds, Explanation, ExplainStep,
                     GraphHit, GraphScope, ImportResult, ItemStatus, Node, ScopeInfo,
                     ScopeStats, TraversalRequest, TraversalResult, TruncationReason,
                     compute_snapshot_id, estimate_node_tokens)
from .pack import GraphPack
from .queries import NamedQuerySpec, ParamSpec, ParamType, parameters_digest
from .vocabulary import Vocabulary

Clock = Callable[[], datetime]


def _default_clock() -> datetime:
    return datetime.now(timezone.utc)


def default_named_queries() -> Tuple[NamedQuerySpec, ...]:
    seed = (ParamSpec("seed", ParamType.STRING),)
    return (
        NamedQuerySpec(name="dependencies_of", description="Everything the seed depends on, transitively.",
                       parameters=seed, relation_types=("core.depends_on",), direction=Direction.OUT,
                       max_depth=MAX_DEPTH_HARD_CAP, seeds_param="seed", declares_exact=True),
        NamedQuerySpec(name="dependents_of", description="Everything that depends on the seed, transitively.",
                       parameters=seed, relation_types=("core.depends_on",), direction=Direction.IN,
                       max_depth=MAX_DEPTH_HARD_CAP, seeds_param="seed", declares_exact=True),
        NamedQuerySpec(name="derivation_chain", description="What the seed was derived from, transitively.",
                       parameters=seed, relation_types=("core.derived_from",), direction=Direction.OUT,
                       max_depth=MAX_DEPTH_HARD_CAP, seeds_param="seed", declares_exact=True),
        NamedQuerySpec(name="supersession_as_of",
                       description="What the seed supersedes, over the edges valid at an instant.",
                       parameters=(*seed, ParamSpec("as_of", ParamType.TIMESTAMP)),
                       relation_types=("core.supersedes",), direction=Direction.OUT, max_depth=MAX_DEPTH_HARD_CAP,
                       seeds_param="seed", as_of_param="as_of", declares_exact=True),
    )


@dataclass
class _Plan:
    nodes: Dict[str, Node]
    edges: Dict[str, Edge]
    nodes_unchanged: int
    edges_unchanged: int
    coverage_changed: int
    rejected: List[Tuple[str, str]]


@dataclass
class _State:
    scope: GraphScope
    nodes: Dict[str, Node] = field(default_factory=dict)            # ref -> node
    node_ids: Dict[str, str] = field(default_factory=dict)          # node id -> ref
    edges: Dict[str, Edge] = field(default_factory=dict)            # edge id -> edge
    out_idx: Dict[str, List[str]] = field(default_factory=dict)     # ref -> edge ids
    in_idx: Dict[str, List[str]] = field(default_factory=dict)
    coverage: Dict[Tuple[str, str, str], CoverageRecord] = field(default_factory=dict)
    tombstones: Dict[str, Tuple[str, str]] = field(default_factory=dict)  # id -> (kind, deleted_at)

    def add_edge(self, edge_id: str, edge: Edge) -> None:
        self.edges[edge_id] = edge
        self.out_idx.setdefault(edge.src, []).append(edge_id)
        self.in_idx.setdefault(edge.dst, []).append(edge_id)

    def remove_edge(self, edge_id: str) -> None:
        edge = self.edges.pop(edge_id)
        self.out_idx[edge.src].remove(edge_id)
        self.in_idx[edge.dst].remove(edge_id)


class _Transaction:
    def __init__(self, provider: "InMemoryGraphProvider", scope: GraphScope) -> None:
        self._p, self._scope = provider, scope
        self._nodes: List[Node] = []
        self._edges: List[Edge] = []
        self._coverage: List[CoverageRecord] = []
        self._open = True

    def _check(self) -> None:
        if not self._open:
            raise TransactionError("the transaction has ended")

    def upsert_nodes(self, nodes: Iterable[Node]) -> None:
        self._check()
        staged = []
        for n in nodes:
            if not isinstance(n, Node):
                raise GraphContractError("upsert_nodes takes Node values")
            if n.scope != self._scope.ref:
                raise ScopeError("a node belongs to a different scope than the transaction")
            staged.append(n)
        self._nodes.extend(staged)

    def upsert_edges(self, edges: Iterable[Edge]) -> None:
        self._check()
        staged = []
        for e in edges:
            if not isinstance(e, Edge):
                raise ProvenanceError("upsert_edges takes Edge values, and every Edge carries provenance")
            if e.provenance.scope != self._scope.ref:
                raise ScopeError("an edge's provenance names a different scope than the transaction")
            if e.imported_from and e.status is ItemStatus.ACTIVE:
                raise GraphContractError("an imported claim cannot be written active; import it and review it")
            if e.status is ItemStatus.ACTIVE and not traversable(e):
                raise GraphContractError("a model-extracted edge is never active by itself: a person's confirmed "
                                         "relationship is written as the confirming person's edge")
            staged.append(self._p._vocab.normalize_edge(e))
        self._edges.extend(staged)

    def record_coverage(self, records: Iterable[CoverageRecord]) -> None:
        self._check()
        staged = []
        for r in records:
            if not isinstance(r, CoverageRecord):
                raise GraphContractError("record_coverage takes CoverageRecord values")
            staged.append(replace(r, relation_type=self._p._vocab.resolve(r.relation_type).name))
        self._coverage.extend(staged)

    def commit(self) -> CommitResult:
        self._check()
        self._open = False
        return self._p._commit(self._scope, self._nodes, self._edges, self._coverage)

    def rollback(self) -> None:
        self._open = False
        self._nodes, self._edges, self._coverage = [], [], []

    def __enter__(self) -> "_Transaction":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Optional[bool]:
        if self._open:
            self.rollback()
        return None


class InMemoryGraphProvider:
    provider_id = "memory"

    def __init__(self, *, vocabulary: Optional[Vocabulary] = None, clock: Optional[Clock] = None,
                 monotonic: Optional[Callable[[], float]] = None,
                 queries: Optional[Iterable[NamedQuerySpec]] = None) -> None:
        self._vocab = vocabulary or Vocabulary.core()
        self._clock = clock or _default_clock
        self._mono = monotonic or _monotonic
        self._lock = threading.RLock()
        self._scopes: Dict[str, _State] = {}
        self._queries: Dict[str, NamedQuerySpec] = {}
        for q in (default_named_queries() if queries is None else queries):
            self.register_named_query(q)

    # ------------------------------------------------------------------ vocabulary and queries
    def vocabulary(self) -> Vocabulary:
        return self._vocab

    def register_named_query(self, spec: NamedQuerySpec) -> None:
        """Reference-provider extension (not part of the port): add a declarative query."""
        spec = replace(spec, relation_types=tuple(self._vocab.resolve(t).name for t in spec.relation_types))
        self._queries[spec.name] = spec

    def named_queries(self) -> Tuple[NamedQuerySpec, ...]:
        return tuple(self._queries[k] for k in sorted(self._queries))

    # ------------------------------------------------------------------ scopes
    def _state(self, scope: GraphScope) -> _State:
        st = self._scopes.get(scope.key())
        if st is None:
            raise ScopeNotFound("the scope is not open on this provider (never opened, or dropped)")
        return st

    def open_scope(self, scope: GraphScope) -> ScopeInfo:
        with self._lock:
            st = self._scopes.get(scope.key())
            if st is None:
                self._scopes[scope.key()] = _State(scope)
                return ScopeInfo(scope.ref, True, scope.retention)
            if st.scope.retention != scope.retention:
                raise ScopeError("the scope is already open with a different retention")
            return ScopeInfo(scope.ref, False, scope.retention)

    def stats(self, scope: GraphScope) -> ScopeStats:
        with self._lock:
            st = self._scopes.get(scope.key())
            if st is None:
                return ScopeStats(False)
            now = self._clock()
            nodes = [n for n in st.nodes.values() if not self._expired(st, n.recorded_at, now)]
            edges = [e for e in st.edges.values() if not self._expired(st, e.provenance.recorded_at, now)]
            return ScopeStats(True, sum(n.status is ItemStatus.ACTIVE for n in nodes),
                              sum(n.status is ItemStatus.DISABLED for n in nodes),
                              sum(e.status is ItemStatus.ACTIVE for e in edges),
                              sum(e.status is ItemStatus.DISABLED for e in edges),
                              len(st.coverage), len(st.tombstones))

    def drop(self, scope: GraphScope) -> DeletionResult:
        with self._lock:
            st = self._scopes.pop(scope.key(), None)
            if st is None:
                return DeletionResult(scope.ref, DropStatus.NONE)
            return DeletionResult(scope.ref, DropStatus.DROPPED, len(st.nodes), len(st.edges), len(st.coverage))

    # ------------------------------------------------------------------ retention
    @staticmethod
    def _expired(st: _State, recorded_at: str, now: datetime) -> bool:
        r = st.scope.retention
        return r is not None and parse_ts(recorded_at) + timedelta(seconds=r.period_seconds) <= now

    def expire(self, scope: GraphScope) -> DeletionResult:
        with self._lock:
            st = self._scopes.get(scope.key())
            r = scope.retention
            if st is None or r is None:
                return DeletionResult(scope.ref, DropStatus.NONE)
            now = self._clock()
            dead_nodes = {ref for ref, n in st.nodes.items() if self._expired(st, n.recorded_at, now)}
            dead_edges = [i for i, e in st.edges.items()
                          if self._expired(st, e.provenance.recorded_at, now) or e.src in dead_nodes
                          or e.dst in dead_nodes]
            stamp = format_ts(now)
            kept = 0
            for i in dead_edges:
                st.remove_edge(i)
                if r.deletion is DeletionSemantics.TOMBSTONE:
                    st.tombstones[i] = ("edge", stamp)
                    kept += 1
            for ref in dead_nodes:
                node = st.nodes.pop(ref)
                st.node_ids.pop(node.id, None)
                if r.deletion is DeletionSemantics.TOMBSTONE:
                    st.tombstones[node.id] = ("node", stamp)
                    kept += 1
            status = DropStatus.DROPPED if (dead_nodes or dead_edges) else DropStatus.NONE
            return DeletionResult(scope.ref, status, len(dead_nodes), len(dead_edges), 0, kept)

    # ------------------------------------------------------------------ writes
    def begin(self, scope: GraphScope) -> _Transaction:
        with self._lock:
            self._state(scope)
        return _Transaction(self, scope)

    def _apply(self, st: _State, nodes: Sequence[Node], edges: Sequence[Edge],
               coverage: Sequence[CoverageRecord]) -> _Plan:
        """Validate everything without mutating. Per-item rejections are fatal for a commit and reported
        for an import."""
        new_nodes: Dict[str, Node] = {}
        node_unchanged = 0
        rejected: List[Tuple[str, str]] = []
        for n in nodes:
            have = st.nodes.get(n.ref) or new_nodes.get(n.ref)
            if have is None:
                new_nodes[n.ref] = n
            elif have.node_type != n.node_type:
                rejected.append((n.id, f"node {n.ref!r} already exists with type {have.node_type!r}"))
            elif have.id != n.id:
                rejected.append((n.id, f"node {n.ref!r} already exists with a different value"))
            else:
                node_unchanged += 1
        refs = set(st.nodes) | set(new_nodes)
        new_edges: Dict[str, Edge] = {}
        edge_unchanged = 0
        for e in edges:
            eid = e.id
            if eid in st.edges or eid in new_edges:
                edge_unchanged += 1
            elif e.src not in refs or e.dst not in refs:
                rejected.append((eid, "an endpoint is not a node of this scope"))
            else:
                new_edges[eid] = e
        cov_changed = sum(1 for c in coverage if st.coverage.get(c.key) != c)
        return _Plan(new_nodes, new_edges, node_unchanged, edge_unchanged, cov_changed, rejected)

    def _mutate(self, st: _State, plan: _Plan, coverage: Sequence[CoverageRecord]) -> None:
        for n in plan.nodes.values():
            st.nodes[n.ref] = n
            st.node_ids[n.id] = n.ref
        for eid, e in plan.edges.items():
            st.add_edge(eid, e)
        for c in coverage:
            st.coverage[c.key] = c

    def _commit(self, scope: GraphScope, nodes: List[Node], edges: List[Edge],
                coverage: List[CoverageRecord]) -> CommitResult:
        with self._lock:
            st = self._state(scope)
            plan = self._apply(st, nodes, edges, coverage)
            if plan.rejected:
                raise TransactionError("commit refused, nothing was written: "
                                       + "; ".join(f"{i[:19]}...: {why}" for i, why in plan.rejected))
            self._mutate(st, plan, coverage)
            return CommitResult(len(plan.nodes), plan.nodes_unchanged, len(plan.edges), plan.edges_unchanged,
                                plan.coverage_changed, self._snapshot(st))

    def activate(self, scope: GraphScope, ids: Sequence[str], *, reason: str) -> ActivationResult:
        req_str(reason, "reason", max_len=1000)
        with self._lock:
            st = self._state(scope)
            done: List[str] = []
            already: List[str] = []
            unknown: List[str] = []
            for i in ids:
                if i in st.edges:
                    e = st.edges[i]
                    if e.status is ItemStatus.ACTIVE:
                        already.append(i)
                        continue
                    if e.provenance.extractor.kind is ExtractorKind.MODEL:
                        raise GraphContractError("a model-extracted edge is never activated by review alone; a person's "
                                                 "confirmed relationship is written as the confirming person's edge")
                    st.edges[i] = e.with_status(ItemStatus.ACTIVE)
                    for ref in (e.src, e.dst):
                        self._enable_node(st, ref)
                    done.append(i)
                elif i in st.node_ids:
                    node = st.nodes[st.node_ids[i]]
                    if node.status is ItemStatus.ACTIVE:
                        already.append(i)
                    else:
                        st.nodes[node.ref] = replace(node, status=ItemStatus.ACTIVE)
                        done.append(i)
                else:
                    unknown.append(i)
            return ActivationResult(tuple(done), tuple(already), tuple(unknown), self._snapshot(st))

    @staticmethod
    def _enable_node(st: _State, ref: str) -> None:
        node = st.nodes[ref]
        if node.status is not ItemStatus.ACTIVE:
            st.nodes[ref] = replace(node, status=ItemStatus.ACTIVE)

    # ------------------------------------------------------------------ reads
    def get_edge(self, scope: GraphScope, edge_id: str) -> Optional[Edge]:
        with self._lock:
            st = self._state(scope)
            e = st.edges.get(edge_id)
            if e is None or self._expired(st, e.provenance.recorded_at, self._clock()):
                return None
            return e

    def get_node(self, scope: GraphScope, ref: str) -> Optional[Node]:
        with self._lock:
            st = self._state(scope)
            n = st.nodes.get(ref)
            if n is None or self._expired(st, n.recorded_at, self._clock()):
                return None
            return n

    def _live_edges(self, st: _State, now: datetime) -> List[Edge]:
        return [e for e in st.edges.values() if not self._expired(st, e.provenance.recorded_at, now)]

    def _snapshot(self, st: _State) -> str:
        now = self._clock()
        return compute_snapshot_id(st.scope.ref, self._live_edges(st, now), st.coverage.values(),
                                   [n for n in st.nodes.values() if not self._expired(st, n.recorded_at, now)])

    def snapshot_id(self, scope: GraphScope) -> str:
        with self._lock:
            return self._snapshot(self._state(scope))

    def traverse(self, scope: GraphScope, request: TraversalRequest) -> TraversalResult:
        with self._lock:
            return self._traverse(self._state(scope), request)

    def _traverse(self, st: _State, req: TraversalRequest) -> TraversalResult:
        started = self._mono()
        now = self._clock()
        types = {}
        for t in req.relation_types:
            d = self._vocab.resolve(t)
            types[d.name] = d
        clamped = [n for n, asked, cap in (("max_depth", req.max_depth, MAX_DEPTH_HARD_CAP),
                                           ("max_nodes", req.max_nodes, MAX_NODES_HARD_CAP),
                                           ("timeout_ms", req.timeout_ms, MAX_TIMEOUT_MS_HARD_CAP)) if asked > cap]
        eff = EffectiveBounds(min(req.max_depth, MAX_DEPTH_HARD_CAP), min(req.max_nodes, MAX_NODES_HARD_CAP),
                              min(req.timeout_ms, MAX_TIMEOUT_MS_HARD_CAP))
        deadline = started + eff.timeout_ms / 1000.0
        live_nodes = {r: n for r, n in st.nodes.items()
                      if n.status is ItemStatus.ACTIVE and not self._expired(st, n.recorded_at, now)}

        def valid_at(e: Edge) -> bool:
            p = e.provenance
            return not req.as_of or ((not p.valid_from or p.valid_from <= req.as_of)
                                     and (not p.valid_to or req.as_of < p.valid_to))

        def neighbours(ref: str) -> List[Tuple[Edge, str]]:
            out: List[Tuple[Edge, str]] = []
            for eid in sorted(set(st.out_idx.get(ref, ())) | set(st.in_idx.get(ref, ()))):
                e = st.edges[eid]
                if (not traversable(e) or e.relation_type not in types
                        or self._expired(st, e.provenance.recorded_at, now) or not valid_at(e)
                        or e.src not in live_nodes or e.dst not in live_nodes):
                    continue
                sym = types[e.relation_type].symmetric
                if e.src == ref and (sym or req.direction in (Direction.OUT, Direction.BOTH)):
                    out.append((e, e.dst))
                elif e.dst == ref and (sym or req.direction in (Direction.IN, Direction.BOTH)):
                    out.append((e, e.src))
            return out

        reasons: Set[TruncationReason] = set()
        visited: Dict[str, Tuple[int, str, Tuple[str, ...]]] = {}
        spent = 0

        def admit(ref: str, depth: int, seed: str, path: Tuple[str, ...]) -> bool:
            nonlocal spent
            if len(visited) >= eff.max_nodes:
                reasons.add(TruncationReason.MAX_NODES)
                return False
            cost = estimate_node_tokens(live_nodes[ref])
            if req.token_budget is not None and spent + cost > req.token_budget:
                reasons.add(TruncationReason.TOKEN_BUDGET)
                return False
            visited[ref] = (depth, seed, path)
            spent += cost
            return True

        unresolved = [s for s in req.seeds if s not in live_nodes]
        frontier = [s for s in req.seeds if s in live_nodes and admit(s, 0, s, ())]
        level = 0
        while frontier:
            nxt: List[str] = []
            for ref in frontier:
                if self._mono() >= deadline:
                    reasons.add(TruncationReason.TIMEOUT)
                    break
                _, seed, path = visited[ref]
                for e, nb in neighbours(ref):
                    if nb in visited:
                        continue
                    if level >= eff.max_depth:
                        reasons.add(TruncationReason.MAX_DEPTH)
                    elif admit(nb, level + 1, seed, path + (e.id,)):
                        nxt.append(nb)
            if TruncationReason.TIMEOUT in reasons:
                break
            frontier = sorted(set(nxt))
            level += 1

        edge_ids = sorted({e.id for ref in visited for e, nb in neighbours(ref) if nb in visited})
        if len(edge_ids) > MAX_EDGES_HARD_CAP:
            edge_ids = edge_ids[:MAX_EDGES_HARD_CAP]
            reasons.add(TruncationReason.MAX_EDGES)
        ordered = sorted(visited, key=lambda r: (visited[r][0], r))

        sources = {(e.provenance.source_id, e.provenance.source_version)
                   for e in self._live_edges(st, now) if traversable(e)}
        sources |= {(c.source_id, c.source_version) for c in st.coverage.values()}
        coverage = tuple(st.coverage.get((sid, ver, t)) or CoverageRecord(sid, ver, t, CoverageStatus.UNKNOWN)
                         for sid, ver in sorted(sources) for t in sorted(types))
        return TraversalResult(
            scope=st.scope.ref, snapshot_id=self._snapshot(st),
            hits=tuple(GraphHit(r, visited[r][1], visited[r][0], visited[r][2]) for r in ordered),
            nodes=tuple(live_nodes[r] for r in ordered), edges=tuple(st.edges[i] for i in edge_ids),
            truncation_reasons=tuple(reasons),
            completeness=Completeness(coverage, not reasons, tuple(unresolved)),
            effective=eff, clamped=tuple(clamped))

    def run_named_query(self, scope: GraphScope, name: str, params: Mapping[str, Any]) -> TraversalResult:
        spec = self._queries.get(name) if isinstance(name, str) else None
        if spec is None:
            raise UnknownNamedQuery(f"no named query {name!r}; registered: {sorted(self._queries)}")
        request = spec.bind(params)
        with self._lock:
            result = self._traverse(self._state(scope), request)
        return replace(result, query_name=spec.name, parameters_digest=parameters_digest(spec.validate_params(params)))

    def explain(self, scope: GraphScope, hit: GraphHit) -> Explanation:
        with self._lock:
            st = self._state(scope)
            now = self._clock()
            here, steps = hit.seed, []
            for eid in hit.path:
                e = st.edges.get(eid)
                if e is None or self._expired(st, e.provenance.recorded_at, now) or not traversable(e):
                    raise ExplainError(f"edge {eid} is no longer in the graph")
                if e.id != eid or e.src != here and e.dst != here:
                    raise ExplainError("the edge chain is not connected")
                nxt = e.dst if e.src == here else e.src
                steps.append(ExplainStep(e, here, nxt))
                here = nxt
            if here != hit.node_ref:
                raise ExplainError("the edge chain does not end at the hit")
            return Explanation(hit, tuple(steps))

    # ------------------------------------------------------------------ portability
    def export_pack(self, scope: GraphScope) -> GraphPack:
        with self._lock:
            st = self._state(scope)
            now = self._clock()
            nodes = tuple(n for n in st.nodes.values()
                          if n.status is ItemStatus.ACTIVE and not self._expired(st, n.recorded_at, now))
            edges = tuple(e for e in self._live_edges(st, now) if traversable(e))
            return GraphPack.build(scope.ref, nodes, edges, snapshot_id=self._snapshot(st))

    def import_pack(self, scope: GraphScope, pack: GraphPack) -> ImportResult:
        p_nodes, p_edges = pack.verify()
        if pack.scope.kind is not scope.kind:
            raise PackError("a pack of one scope kind cannot be imported into another")
        with self._lock:
            st = self._state(scope)
            stamp = format_ts(self._clock())
            nodes = [Node(n.ref, n.node_type, scope.ref, stamp, n.label, ItemStatus.DISABLED, n.value)
                     for n in p_nodes]
            edges: List[Edge] = []
            rejected: List[Tuple[str, str]] = []
            for e in p_edges:
                try:
                    prov = replace(e.provenance, scope=scope.ref, recorded_at=stamp)
                    edges.append(self._vocab.normalize_edge(
                        Edge(e.relation_type, e.src, e.dst, prov, ItemStatus.DISABLED, pack.digest)))
                except UndeclaredRelationType as exc:
                    rejected.append((e.id, str(exc)))
            plan = self._apply(st, nodes, edges, ())
            self._mutate(st, plan, ())
            return ImportResult(pack.digest, len(plan.nodes), len(plan.edges),
                                plan.nodes_unchanged + plan.edges_unchanged, tuple(rejected + plan.rejected),
                                self._snapshot(st), tuple(sorted(n.id for n in nodes)),
                                tuple(sorted(e.id for e in edges if e.id not in dict(plan.rejected))))
