"""Conformance suite for :class:`runtime_contracts.graph.GraphProvider`.

Any provider -- a SQLite or DuckDB edge table, an embedded graph engine, an Enterprise authorised graph --
proves it honours the contract by passing these checks. Two ways to run them:

pytest (a base class whose ``test_*`` methods are generated from the checks)::

    from runtime_contracts.testing.graph_conformance import GraphProviderConformance

    class TestMyProvider(GraphProviderConformance):
        def make_provider(self, *, clock, monotonic, vocabulary):
            return MyProvider(clock=clock, monotonic=monotonic, vocabulary=vocabulary)

Without pytest::

    from runtime_contracts.testing.graph_conformance import run_conformance
    report = run_conformance(factory)       # factory(clock=, monotonic=, vocabulary=) -> GraphProvider
    assert report.passed, report.failures

The factory receives an injected wall clock (``clock() -> aware UTC datetime``), an injected monotonic clock
(``monotonic() -> float`` seconds) and a ``vocabulary`` (``None`` means ``Vocabulary.core()``). A provider must
honour all three: retention and timeouts cannot be tested against the real clock. The suite never touches a
network and creates only synthetic data.

Each check states the contract rule it protects; none of them asserts anything about performance.
"""
from __future__ import annotations

import inspect
import traceback
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..graph import (MAX_DEPTH_HARD_CAP, MAX_NODES_HARD_CAP, MAX_TIMEOUT_MS_HARD_CAP, NOT_CLAIMED,
                     PORT_FORBIDDEN_PARAMETERS, PORT_METHODS, TRANSACTION_METHODS, Completeness, CoverageRecord,
                     CoverageStatus, DeletionSemantics, Direction, DropStatus, Edge, ExplainError, ExtractorKind,
                     Extractor, GraphContractError, GraphHit, GraphPack, GraphProvider, GraphScope, ItemStatus, Node,
                     PackError, ParamType, Provenance, EvidenceSpan, RequestError, Retention, ScopeError, ScopeKind,
                     ScopeNotFound, TraversalRequest, TraversalResult, TransactionError, TruncationReason,
                     UndeclaredRelationType, UnknownNamedQuery, Vocabulary, compute_snapshot_id, quote_hash)
from ..graph.typed_value import TypedValue
from ..protocol.lineage import RelationKind

ProviderFactory = Callable[..., GraphProvider]

T0 = "2026-01-01T00:00:00Z"
DOMAIN_DOC = {
    "schema": "aos.graph-vocabulary/v1", "domain": "conformance",
    "types": [
        {"name": "x-conformance.related", "directionality": "symmetric", "transitive": False, "closure": False},
        {"name": "x-conformance.step_of", "directionality": "directed", "transitive": True, "closure": True},
    ],
}


class ConformanceFailure(AssertionError):
    """A provider broke a contract rule."""


def _require(cond: Any, message: str) -> None:
    if not cond:
        raise ConformanceFailure(message)


def _raises(exc: "type | tuple", fn: Callable[[], Any], message: str) -> Any:
    try:
        fn()
    except exc as caught:  # type: ignore[misc]
        return caught
    except Exception as other:  # a different refusal is still a failure of *this* rule
        raise ConformanceFailure(f"{message}: raised {type(other).__name__}: {other}") from other
    raise ConformanceFailure(f"{message}: nothing was raised")


class FakeClock:
    def __init__(self, start: str = T0) -> None:
        self._now = datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)

    def iso(self) -> str:
        return self._now.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeMonotonic:
    """Returns the same instant until ``step`` is set; then every reading is ``step`` seconds later."""

    def __init__(self) -> None:
        self.value, self.step = 0.0, 0.0

    def __call__(self) -> float:
        self.value += self.step
        return self.value


@dataclass
class Env:
    factory: ProviderFactory
    clock: FakeClock = field(default_factory=FakeClock)
    mono: FakeMonotonic = field(default_factory=FakeMonotonic)

    def provider(self, vocabulary: Optional[Vocabulary] = None) -> GraphProvider:
        return self.factory(clock=self.clock.now, monotonic=self.mono, vocabulary=vocabulary)

    def domain_vocabulary(self) -> Vocabulary:
        return Vocabulary.core().extended(DOMAIN_DOC)


# ------------------------------------------------------------------------------------------ builders
def session(tenant: str = "t1", reg: str = "r1") -> GraphScope:
    return GraphScope(tenant, ScopeKind.SESSION_DOCUMENT, registration_id=reg)


def memory(tenant: str = "t1", owner: str = "alice", days: int = 30,
           deletion: DeletionSemantics = DeletionSemantics.PURGE) -> GraphScope:
    return GraphScope(tenant, ScopeKind.USER_MEMORY, owner=owner, retention=Retention.days(days, deletion))


def prov(scope: GraphScope, *, source: str = "doc1", version: str = "v1", locator: str = "p1",
         quote: str = "A depends on B.", confidence: str = "0.9", at: str = T0, valid_from: str = "",
         valid_to: str = "", extractor: Optional[Extractor] = None) -> Provenance:
    return Provenance(source, version, "rcv1:" + "a" * 64, EvidenceSpan.of_quote(locator, quote),
                      extractor or Extractor(ExtractorKind.RULE, "conformance-rules", "1"), confidence, at,
                      scope.ref, valid_from, valid_to)


def edge(scope: GraphScope, rel: Any, src: str, dst: str, **kw: Any) -> Edge:
    kw.setdefault("locator", f"{src}>{dst}")
    return Edge(rel if isinstance(rel, str) else rel.value, src, dst, prov(scope, **kw))


def node(scope: GraphScope, ref: str, at: str = T0, node_type: str = "entity") -> Node:
    return Node(ref, node_type, scope.ref, at, label=ref)


def commit(p: GraphProvider, scope: GraphScope, nodes: Sequence[Node] = (), edges: Sequence[Edge] = (),
           coverage: Sequence[CoverageRecord] = ()) -> Any:
    with p.begin(scope) as tx:
        tx.upsert_nodes(nodes)
        tx.upsert_edges(edges)
        tx.record_coverage(coverage)
        return tx.commit()


def complete(source: str, version: str, *rels: str, status: CoverageStatus = CoverageStatus.COMPLETE
             ) -> List[CoverageRecord]:
    return [CoverageRecord(source, version, r, status) for r in rels]


def req(seeds: Any, types: Any = ("core.depends_on",), *, direction: str = "out", depth: int = 4,
        nodes: int = 100, timeout: int = 1000, **kw: Any) -> TraversalRequest:
    seeds = (seeds,) if isinstance(seeds, str) else tuple(seeds)
    types = (types,) if isinstance(types, str) else tuple(types)
    return TraversalRequest(seeds=seeds, relation_types=types, direction=Direction(direction), max_depth=depth,
                            max_nodes=nodes, timeout_ms=timeout, **kw)


def chain(p: GraphProvider, scope: GraphScope, refs: Sequence[str], rel: str = "core.depends_on",
          **kw: Any) -> List[Edge]:
    p.open_scope(scope)
    edges = [edge(scope, rel, a, b, **kw) for a, b in zip(refs, refs[1:])]
    commit(p, scope, [node(scope, r) for r in refs], edges)
    return edges


def covered_chain(env: Env, refs: Sequence[str] = ("a", "b", "c", "d"), scope: Optional[GraphScope] = None
                  ) -> Tuple[GraphProvider, GraphScope, List[Edge]]:
    scope = scope or session()
    p = env.provider()
    edges = chain(p, scope, refs)
    commit(p, scope, coverage=complete("doc1", "v1", "core.depends_on"))
    return p, scope, edges


# ------------------------------------------------------------------------------------------ checks
def check_provenance_required(env: Env) -> None:
    """Edges carry required provenance; an unprovenanced or malformed edge is refused, never stored."""
    s = session()
    _raises(GraphContractError, lambda: Edge("core.depends_on", "a", "b", None), "an edge without provenance")  # type: ignore[arg-type]
    good = prov(s)
    for label, mutate in {
        "blank source_id": lambda: replace(good, source_id=" "),
        "missing source_version": lambda: replace(good, source_version=""),
        "malformed content_hash": lambda: replace(good, content_hash="sha256:zz"),
        "float confidence": lambda: replace(good, confidence=0.5),
        "confidence above 1": lambda: replace(good, confidence="1.5"),
        "no evidence span": lambda: replace(good, evidence_span=None),
        "no extractor": lambda: replace(good, extractor=None),
        "naive timestamp": lambda: replace(good, recorded_at="2026-01-01T00:00:00"),
        "empty validity window": lambda: replace(good, valid_from="2026-02-01T00:00:00Z", valid_to="2026-01-01T00:00:00Z"),
    }.items():
        _raises(GraphContractError, mutate, label)
    _raises(GraphContractError, lambda: Extractor("magic", "x", "1"), "an unknown extractor kind")  # type: ignore[arg-type]
    p = env.provider()
    p.open_scope(s)
    with p.begin(s) as tx:
        tx.upsert_nodes([node(s, "a"), node(s, "b")])
        _raises(ScopeError, lambda: tx.upsert_edges([edge(session(reg="other"), "core.depends_on", "a", "b")]),
                "an edge whose provenance names another scope")
        _raises(GraphContractError, lambda: tx.upsert_edges(
            [replace(edge(s, "core.depends_on", "a", "b"), imported_from="rcv1:" + "b" * 64)]),
                "an imported claim written active")
        _raises(GraphContractError, lambda: tx.upsert_edges(["not an edge"]), "a non-Edge")  # type: ignore[list-item]
        tx.rollback()
    _require(p.stats(s).edges == 0, "refused edges left something behind")


def check_idempotent_upsert(env: Env) -> None:
    """Edge and node ids are content hashes; upserting the same claim twice stores it once."""
    s = session()
    p = env.provider()
    p.open_scope(s)
    e = edge(s, "core.depends_on", "a", "b")
    r1 = commit(p, s, [node(s, "a"), node(s, "b")], [e])
    snap = p.snapshot_id(s)
    r2 = commit(p, s, [node(s, "a"), node(s, "b")], [e, e])
    st = p.stats(s)
    _require((r1.edges_added, r1.nodes_added) == (1, 2), "first commit counts")
    _require((r2.edges_added, r2.nodes_added, r2.edges_unchanged) == (0, 0, 2) and r2.nodes_unchanged == 2,
             "a repeated claim must be reported unchanged, not added")
    _require(st.edges == 1 and st.nodes == 2, "a repeated claim was stored twice")
    _require(p.snapshot_id(s) == snap, "an idempotent upsert changed the snapshot")
    lower = replace(e, provenance=replace(e.provenance, confidence="0.1", recorded_at="2026-02-01T00:00:00Z"))
    _require(lower.id == e.id, "confidence and recorded_at must not be part of edge identity")
    commit(p, s, edges=[lower])
    _require(p.get_edge(s, e.id).provenance.confidence == "0.9", "a re-upsert replaced the first-recorded custody")
    other = edge(s, "core.depends_on", "a", "b", quote="A depends on B, per section 2.")
    _require(other.id != e.id, "a different evidence span must be a different claim")
    _require(edge(s, "core.depends_on", "a", "b", version="v2").id != e.id, "a new source version is a new claim")


def check_transactions(env: Env) -> None:
    """Commit publishes a batch atomically; rollback, an exception, or a failed commit leave nothing."""
    s = session()
    p = env.provider()
    p.open_scope(s)
    snap0 = p.snapshot_id(s)
    tx = p.begin(s)
    tx.upsert_nodes([node(s, "a"), node(s, "b")])
    tx.upsert_edges([edge(s, "core.depends_on", "a", "b")])
    _require(p.stats(s).nodes == 0, "staged writes were visible before commit")
    tx.rollback()
    _raises(TransactionError, lambda: tx.upsert_nodes([node(s, "c")]), "use after rollback")
    _require(p.stats(s).nodes == 0 and p.snapshot_id(s) == snap0, "rollback left data behind")

    def boom() -> None:
        with p.begin(s) as t:
            t.upsert_nodes([node(s, "a")])
            raise RuntimeError("extractor failed mid-batch")
    _raises(RuntimeError, boom, "an exception inside the with-block")
    _require(p.stats(s).nodes == 0, "an exception inside the block did not roll back")

    t = p.begin(s)
    t.upsert_nodes([node(s, "a")])
    t.upsert_edges([edge(s, "core.depends_on", "a", "ghost")])   # endpoint 'ghost' is not a node
    _raises(TransactionError, t.commit, "a commit with a dangling endpoint")
    st = p.stats(s)
    _require(st.nodes == 0 and st.edges == 0 and p.snapshot_id(s) == snap0,
             "a failed commit left a partial batch (node 'a' or the edge) behind")
    _raises(TransactionError, t.commit, "a second commit")
    t2 = p.begin(s)
    t2.upsert_nodes([node(s, "a"), node(s, "b")])
    t2.upsert_edges([edge(s, "core.depends_on", "a", "b")])
    t2.commit()
    _require(p.stats(s).edges == 1, "a good commit did not publish")
    t3 = p.begin(s)
    t3.upsert_nodes([node(s, "a", node_type="document")])   # same ref, different type
    _raises(TransactionError, t3.commit, "redefining a node's type")
    _raises(ScopeNotFound, lambda: p.begin(session(reg="never-opened")), "a transaction on an unopened scope")


def check_vocabulary_enforced(env: Env) -> None:
    """Only declared relation types are stored; legacy names are aliases; domain types need a declaration."""
    s = session()
    p = env.provider()
    p.open_scope(s)
    commit(p, s, [node(s, r) for r in "abc"])
    with p.begin(s) as tx:
        _raises(UndeclaredRelationType, lambda: tx.upsert_edges([edge(s, "x-conformance.related", "a", "b")]),
                "an undeclared domain type")
        _raises(UndeclaredRelationType, lambda: tx.upsert_edges([edge(s, "core.invented", "a", "b")]),
                "an undeclared core name")
        _raises(UndeclaredRelationType, lambda: tx.record_coverage(complete("d", "1", "nonsense")),
                "coverage for an undeclared type")
        tx.rollback()
    # Legacy spellings resolve to the same claim as the canonical name.
    commit(p, s, edges=[edge(s, "DEPENDS_ON", "a", "b"), edge(s, RelationKind.DEPENDS_ON, "a", "b")])
    canonical = edge(s, "core.depends_on", "a", "b")
    _require(p.stats(s).edges == 1 and p.get_edge(s, canonical.id) is not None,
             "the legacy alias and the canonical name must be one claim")
    r = p.traverse(s, req("a", "DEPENDS_ON"))
    _require(len(r.edges) == 1 and r.edges[0].relation_type == "core.depends_on", "alias not resolved in a request")
    _raises(UndeclaredRelationType, lambda: p.traverse(s, req("a", "core.nope")), "a request for an undeclared type")
    # A declared domain type works, and a symmetric type is one claim in either orientation.
    d = env.provider(env.domain_vocabulary())
    d.open_scope(s)
    commit(d, s, [node(s, r) for r in "abc"])
    commit(d, s, edges=[edge(s, "x-conformance.related", "a", "b", locator="L1"),
                        edge(s, "x-conformance.related", "b", "a", locator="L1"),
                        edge(s, "core.conflicts_with", "b", "c", locator="L2"),
                        edge(s, "CONFLICTS_WITH", "c", "b", locator="L2")])
    _require(d.stats(s).edges == 2, "a symmetric relation was stored once per orientation")
    out = d.traverse(s, req("b", ["x-conformance.related", "core.conflicts_with"], direction="out"))
    _require({h.node_ref for h in out.hits} == {"a", "b", "c"}, "a symmetric relation must be followed both ways")
    _require(not p.vocabulary().is_declared("x-conformance.related"), "the core provider leaked a domain type")


def check_traversal_semantics(env: Env) -> None:
    """Direction, relation-type filtering, depth, cycles and paths."""
    s = session()
    p = env.provider()
    p.open_scope(s)
    refs = "abcdef"
    es = [edge(s, "core.depends_on", "a", "b"), edge(s, "core.depends_on", "b", "c"),
          edge(s, "core.depends_on", "c", "a"),                      # a cycle
          edge(s, "core.calls", "a", "d"), edge(s, "core.depends_on", "e", "a"),
          edge(s, "core.depends_on", "c", "f")]
    commit(p, s, [node(s, r) for r in refs], es)
    out = p.traverse(s, req("a", "core.depends_on", depth=1))
    _require({h.node_ref: h.depth for h in out.hits} == {"a": 0, "b": 1}, f"depth 1 out of a: {out.hits}")
    out = p.traverse(s, req("a", "core.depends_on", depth=3))
    _require({h.node_ref: h.depth for h in out.hits} == {"a": 0, "b": 1, "c": 2, "f": 3}, "depth 3, with a cycle")
    _require(len(out.edges) == len({e.id for e in out.edges}), "an edge was returned twice")
    inn = p.traverse(s, req("a", "core.depends_on", direction="in", depth=1))
    _require({h.node_ref for h in inn.hits} == {"a", "c", "e"}, "direction 'in'")
    both = p.traverse(s, req("a", "core.depends_on", direction="both", depth=1))
    _require({h.node_ref for h in both.hits} == {"a", "b", "c", "e"}, "direction 'both'")
    calls = p.traverse(s, req("a", ["core.calls", "core.depends_on"], depth=1))
    _require({h.node_ref for h in calls.hits} == {"a", "b", "d"}, "relation types are a filter, not a hint")
    only_calls = p.traverse(s, req("a", "core.calls", depth=2))
    _require({h.node_ref for h in only_calls.hits} == {"a", "d"}, "an edge of an unrequested type was followed")
    multi = p.traverse(s, req(["e", "d"], "core.depends_on", depth=1))
    _require({h.node_ref: h.seed for h in multi.hits} == {"e": "e", "a": "e", "d": "d"}, "multiple seeds")
    hit = {h.node_ref: h for h in out.hits}["f"]
    _require(len(hit.path) == 3 and hit.seed == "a", "a hit carries the edge chain from its seed")
    _require(out.hits == p.traverse(s, req("a", "core.depends_on", depth=3)).hits, "traversal is not deterministic")
    _require(out.snapshot_id == p.snapshot_id(s), "the result must name the snapshot it read")
    _require(all(n.ref in {h.node_ref for h in out.hits} for n in out.nodes) and len(out.nodes) == len(out.hits),
             "nodes must correspond to hits")
    _raises(RequestError, lambda: req([], "core.calls"), "a request with no seeds")
    _raises(RequestError, lambda: req("a", []), "a request with no relation types")
    _raises(TypeError, lambda: TraversalRequest(seeds=("a",), relation_types=("core.calls",),  # type: ignore[call-arg]
                                                direction=Direction.OUT, max_nodes=5, timeout_ms=5),
            "a request without max_depth")
    for bad in ({"depth": 0}, {"nodes": 0}, {"timeout": -1}):
        _raises(RequestError, lambda bad=bad: req("a", **bad), f"bound {bad}")


def check_hard_caps_and_truncation(env: Env) -> None:
    """Hard caps hold whatever the request says; every cut is reported, and a cut is never 'exact'."""
    s = session()
    p = env.provider()
    p.open_scope(s)
    long = [f"n{i:02d}" for i in range(MAX_DEPTH_HARD_CAP + 4)]
    chain(p, s, long)
    deep = p.traverse(s, req("n00", depth=10 * MAX_DEPTH_HARD_CAP, nodes=MAX_NODES_HARD_CAP))
    _require(deep.effective.max_depth == MAX_DEPTH_HARD_CAP and "max_depth" in deep.clamped,
             "a depth beyond the hard cap must be clamped and reported")
    _require(max(h.depth for h in deep.hits) == MAX_DEPTH_HARD_CAP, "a traversal went beyond the hard depth cap")
    _require(deep.truncated and not deep.exact and TruncationReason.MAX_DEPTH in deep.truncation_reasons,
             "stopping at the depth bound with edges left unfollowed must be reported as truncation")
    _require(not deep.complete, "a truncated traversal cannot be complete")
    huge = p.traverse(s, req("n00", depth=3, nodes=MAX_NODES_HARD_CAP * 5, timeout=MAX_TIMEOUT_MS_HARD_CAP * 5))
    _require(huge.effective.max_nodes == MAX_NODES_HARD_CAP and huge.effective.timeout_ms == MAX_TIMEOUT_MS_HARD_CAP
             and set(huge.clamped) == {"max_nodes", "timeout_ms"}, "node and timeout caps must clamp and be reported")
    # a bound that is not hit is not truncation
    ok = p.traverse(s, req("n10", depth=MAX_DEPTH_HARD_CAP))
    _require(ok.exact and not ok.truncated and not ok.truncation_reasons, "an exhaustive traversal was marked truncated")
    # max_nodes
    star = session(reg="star")
    p.open_scope(star)
    leaves = [f"leaf{i:02d}" for i in range(30)]
    commit(p, star, [node(star, r) for r in ["root", *leaves]], [edge(star, "core.depends_on", "root", x) for x in leaves])
    cut = p.traverse(star, req("root", depth=2, nodes=10))
    _require(len(cut.hits) <= 10 and TruncationReason.MAX_NODES in cut.truncation_reasons and not cut.exact,
             "max_nodes must stop the traversal and say so")
    _require(all(e.src in {h.node_ref for h in cut.hits} and e.dst in {h.node_ref for h in cut.hits} for e in cut.edges),
             "an edge to a node that was cut off was returned")
    # token budget
    budget = p.traverse(star, req("root", depth=2, token_budget=30))
    _require(TruncationReason.TOKEN_BUDGET in budget.truncation_reasons and len(budget.hits) < 31, "token_budget")
    # timeout, against an injected monotonic clock
    env.mono.step = 0.05
    try:
        slow = p.traverse(s, req("n00", depth=6, timeout=10))
    finally:
        env.mono.step = 0.0
    _require(TruncationReason.TIMEOUT in slow.truncation_reasons and not slow.exact and not slow.complete,
             "a traversal that outlived its timeout must stop and report 'timeout'")
    # the result is internally consistent after a round trip through its wire form
    _require(TraversalResult.from_dict(cut.to_dict()).to_dict() == cut.to_dict(), "a result must survive its wire form")


def check_completeness_semantics(env: Env) -> None:
    """exact is not complete; complete needs every contributing source to report complete coverage."""
    s = session()
    p = env.provider()
    chain(p, s, ["a", "b", "c"])                                   # edges from doc1@v1, NO coverage recorded
    r = p.traverse(s, req("a", depth=3))
    _require(r.exact and not r.truncated, "a small traversal should be exact")
    _require(not r.complete and not r.completeness.complete, "no coverage recorded must mean complete=False")
    _require([c.status for c in r.completeness.coverage] == [CoverageStatus.UNKNOWN]
             and r.completeness.coverage[0].source_id == "doc1", "missing coverage must be reported as unknown")
    _require(r.semantic_verification == NOT_CLAIMED == "not_claimed", "semantic_verification must be 'not_claimed'")
    commit(p, s, coverage=complete("doc1", "v1", "core.depends_on", status=CoverageStatus.PARTIAL))
    _require(not p.traverse(s, req("a", depth=3)).complete, "partial coverage must not be complete")
    snap_partial = p.snapshot_id(s)
    commit(p, s, coverage=complete("doc1", "v1", "core.depends_on"))
    good = p.traverse(s, req("a", depth=3))
    _require(good.complete and good.exact and good.completeness.gaps == (), "complete coverage, exhaustive traversal")
    _require(p.snapshot_id(s) != snap_partial, "a coverage change must change the snapshot")
    _require(not p.traverse(s, req("a", ["core.depends_on", "core.calls"], depth=3)).complete,
             "coverage is per relation type: calls was never recorded")
    commit(p, s, [node(s, "z")], [edge(s, "core.depends_on", "c", "z", source="doc1", version="v2")])
    v2 = p.traverse(s, req("a", depth=3))
    _require(not v2.complete and any(c.source_version == "v2" and c.status is CoverageStatus.UNKNOWN
                                     for c in v2.completeness.coverage), "a new source version has no coverage yet")
    commit(p, s, coverage=complete("doc1", "v2", "core.depends_on"))
    _require(p.traverse(s, req("a", depth=3)).complete, "all contributing sources complete")
    commit(p, s, [node(s, "y")], [edge(s, "core.depends_on", "z", "y", source="doc2", version="v1")])
    _require(not p.traverse(s, req("a", depth=3)).complete, "another source with no coverage must break completeness")
    commit(p, s, coverage=complete("doc2", "v1", "core.depends_on"))
    trunc = p.traverse(s, req("a", depth=3, nodes=2))
    _require(trunc.truncated and not trunc.complete and not trunc.exact,
             "complete coverage cannot make a truncated traversal complete")
    miss = p.traverse(s, req(["a", "ghost"], depth=3))
    _require(not miss.complete and miss.completeness.unresolved_seeds == ("ghost",), "an unknown seed is a gap")
    commit(p, s, coverage=complete("doc1", "v1", "core.depends_on", status=CoverageStatus.UNKNOWN))
    _require(not p.traverse(s, req("a", depth=3)).complete, "coverage downgraded after the fact must be honoured")
    empty = session(reg="empty")
    p.open_scope(empty)
    _require(not p.traverse(empty, req("a")).complete, "an empty graph with no coverage is not a complete answer")
    # the type system refuses to say more than the contract does
    _raises(GraphContractError, lambda: replace(good, semantic_verification="verified"), "semantic_verification")
    forged = good.to_dict()
    forged["completeness"] = {**forged["completeness"], "complete": not good.completeness.complete}
    _raises(GraphContractError, lambda: TraversalResult.from_dict(forged), "a forged complete flag")
    forged2 = good.to_dict()
    forged2["semantic_verification"] = "verified"
    _raises(GraphContractError, lambda: TraversalResult.from_dict(forged2), "a forged semantic_verification")
    _require(Completeness((), True).complete is False, "no coverage records at all is never complete")


def check_snapshot_identity(env: Env) -> None:
    """snapshot_id is the digest of the edge set plus coverage, and changes iff either does."""
    s = session()
    p = env.provider()
    p.open_scope(s)
    empty = compute_snapshot_id(s.ref, [], [])
    _require(p.snapshot_id(s) == empty, "an empty scope must have the contract's empty snapshot id")
    es = [edge(s, "core.depends_on", "a", "b"), edge(s, "core.depends_on", "b", "c")]
    commit(p, s, [node(s, r) for r in "abc"], es[:1])
    one = p.snapshot_id(s)
    _require(one != empty, "adding an edge must change the snapshot")
    commit(p, s, [node(s, "a")], es[:1])
    _require(p.snapshot_id(s) == one, "re-upserting the same claim changed the snapshot")
    commit(p, s, [node(s, "lonely")])
    _require(p.snapshot_id(s) == one, "adding an isolated node must not change the edge-set snapshot")
    commit(p, s, edges=[replace(es[0], provenance=replace(es[0].provenance, confidence="0.2"))])
    _require(p.snapshot_id(s) == one, "custody (confidence) must not change the snapshot")
    commit(p, s, edges=es[1:])
    two = p.snapshot_id(s)
    _require(two not in (empty, one), "a second edge")
    cov = complete("doc1", "v1", "core.depends_on")
    commit(p, s, coverage=cov)
    three = p.snapshot_id(s)
    _require(three != two, "recording coverage must change the snapshot")
    commit(p, s, coverage=cov)
    _require(p.snapshot_id(s) == three, "re-recording identical coverage changed the snapshot")
    commit(p, s, coverage=complete("doc1", "v1", "core.depends_on", status=CoverageStatus.PARTIAL))
    _require(p.snapshot_id(s) not in (three, two), "a coverage status change must change the snapshot")
    # determinism: same claims, other insertion order, other provider -> same id; and it is the contract's function
    q = env.provider()
    q.open_scope(s)
    commit(q, s, [node(s, r) for r in "cba"], list(reversed(es)))
    commit(q, s, coverage=complete("doc1", "v1", "core.depends_on", status=CoverageStatus.PARTIAL))
    _require(q.snapshot_id(s) == p.snapshot_id(s), "the snapshot depends on insertion order or provider identity")
    _require(q.snapshot_id(s) == compute_snapshot_id(s.ref, es, complete(
        "doc1", "v1", "core.depends_on", status=CoverageStatus.PARTIAL)), "not the contract's snapshot function")
    # a snapshot never crosses scopes
    other = session(reg="other")
    q.open_scope(other)
    _require(q.snapshot_id(other) != q.snapshot_id(s) and q.snapshot_id(other) == compute_snapshot_id(other.ref, [], []),
             "snapshots of two scopes must differ")


def check_scope_isolation(env: Env) -> None:
    """Scopes (tenant x kind x registration/owner) never see each other, even with identical names."""
    scopes = {"doc_t1_r1": session("t1", "r1"), "doc_t1_r2": session("t1", "r2"), "doc_t2_r1": session("t2", "r1"),
              "mem_t1_r1": memory("t1", "r1"), "mem_t2_r1": memory("t2", "r1"), "mem_t1_bob": memory("t1", "bob")}
    keys = {s.key() for s in scopes.values()}
    _require(len(keys) == len(scopes), "two distinct scopes share one key")
    p = env.provider()
    for s in scopes.values():
        chain(p, s, ["a", "b", "c"])
    first = scopes["doc_t1_r1"]
    commit(p, first, [node(first, "secret"), node(first, "other-secret")],
           [edge(first, "core.depends_on", "secret", "other-secret")])
    before = {n: p.snapshot_id(s) for n, s in scopes.items()}
    for name, s in scopes.items():
        r = p.traverse(s, req("a", depth=3))
        _require(all(e.provenance.scope == s.ref for e in r.edges) and all(n.scope == s.ref for n in r.nodes),
                 f"{name}: a traversal returned another scope's items")
        _require(len(r.edges) == 2, f"{name}: expected exactly its own two edges")
        if s is not first:
            ghost = p.traverse(s, req("secret", depth=3))
            _require(not ghost.hits and ghost.completeness.unresolved_seeds == ("secret",),
                     f"{name} can see the node 'secret' of another scope")
    leaked = edge(first, "core.depends_on", "secret", "other-secret")
    _require(all(p.get_edge(s, leaked.id) is None for n, s in scopes.items() if s is not first), "get_edge crossed scopes")
    for n, s in scopes.items():
        if s is not first:
            _require(p.activate(s, [leaked.id], reason="isolation probe").unknown == (leaked.id,), "activate crossed scopes")
            with p.begin(s) as tx:
                _raises(ScopeError, lambda tx=tx: tx.upsert_edges([leaked]), f"{n}: writing another scope's edge")
                tx.rollback()
    _require(len({edge(s, "core.depends_on", "a", "b").id for s in scopes.values()}) == len(scopes),
             "the same claim in two scopes must have two ids")
    # a drop touches only its own scope
    p.drop(first)
    for n, s in scopes.items():
        if s is not first:
            _require(p.snapshot_id(s) == before[n], f"{n}: dropping another scope changed this one")
    _raises(ScopeNotFound, lambda: p.traverse(first, req("a")), "reading a dropped scope")


def check_drop_removes_everything(env: Env) -> None:
    """drop(scope) is revocation: nodes, edges, coverage, tombstones, ids and snapshot all go."""
    s = memory(deletion=DeletionSemantics.TOMBSTONE, days=1)
    p = env.provider()
    chain(p, s, ["a", "b", "c"])
    commit(p, s, coverage=complete("doc1", "v1", "core.depends_on"))
    ids = [e.id for e in [edge(s, "core.depends_on", "a", "b"), edge(s, "core.depends_on", "b", "c")]]
    pack = p.export_pack(s)
    _require(pack.manifest["counts"]["edges"] == 2, "export before drop")
    env.clock.advance(3 * 86_400)
    exp = p.expire(s)
    _require(exp.status is DropStatus.DROPPED and exp.tombstones_kept == 5 and p.stats(s).tombstones == 5,
             "tombstone retention keeps ids and drops content")
    # fresh data in the same scope, then revoke
    env.clock.advance(1)
    commit(p, s, [node(s, "a", env.clock.iso()), node(s, "b", env.clock.iso())],
           [edge(s, "core.depends_on", "a", "b", at=env.clock.iso())])
    live = p.stats(s)
    _require(live.nodes == 2 and live.edges == 1 and live.tombstones == 5, "stats before drop")
    res = p.drop(s)
    _require(res.status is DropStatus.DROPPED and res.edges_removed >= 1 and res.nodes_removed >= 2,
             "drop must report what it removed")
    st = p.stats(s)
    _require(not st.exists and (st.nodes, st.edges, st.coverage_records, st.tombstones) == (0, 0, 0, 0),
             "drop left derived data behind")
    for what, fn in {"traverse": lambda: p.traverse(s, req("a")), "snapshot_id": lambda: p.snapshot_id(s),
                     "get_edge": lambda: p.get_edge(s, ids[0]), "get_node": lambda: p.get_node(s, "a"),
                     "export_pack": lambda: p.export_pack(s), "begin": lambda: p.begin(s)}.items():
        _raises(ScopeNotFound, fn, f"{what} on a dropped scope")
    _require(p.drop(s).status is DropStatus.NONE, "dropping an absent scope must say 'none'")
    # re-opening yields a genuinely empty graph: no node, edge, id, tombstone or coverage survives
    p.open_scope(s)
    after = p.stats(s)
    _require((after.nodes, after.edges, after.coverage_records, after.tombstones) == (0, 0, 0, 0),
             "a re-opened scope was not empty")
    _require(p.snapshot_id(s) == compute_snapshot_id(s.ref, [], []), "residual snapshot state after drop")
    _require(all(p.get_edge(s, i) is None for i in ids) and all(p.get_node(s, r) is None for r in "abc"),
             "ids from before the drop resolve after it")


def check_retention(env: Env) -> None:
    """user_memory expires with its explicit retention; expired items are invisible before and gone after."""
    day = 86_400
    _raises(ScopeError, lambda: GraphScope("t1", ScopeKind.USER_MEMORY, owner="alice"), "user_memory without retention")
    _raises(ScopeError, lambda: GraphScope("t1", ScopeKind.SESSION_DOCUMENT, registration_id="r",
                                           retention=Retention.days(1)), "session_document with retention")
    _raises(GraphContractError, lambda: Retention(0), "zero retention")
    s = memory(days=7)
    p = env.provider()
    p.open_scope(s)
    t0 = env.clock.iso()
    commit(p, s, [node(s, "plan", t0), node(s, "failure", t0)],
           [edge(s, "core.caused_failure", "plan", "failure", at=t0, source="run1")],
           complete("run1", "v1", "core.caused_failure"))
    _raises(ScopeError, lambda: p.open_scope(memory(days=8)), "reopening a scope with different retention")
    _require(p.open_scope(s).created is False, "open_scope must be idempotent")
    live = p.traverse(s, req("plan", "core.caused_failure", depth=2))
    _require(len(live.hits) == 2 and live.complete, "memory is readable within retention")
    snap = p.snapshot_id(s)
    env.clock.advance(6 * day)
    _require(len(p.traverse(s, req("plan", "core.caused_failure", depth=2)).hits) == 2, "expired too early")
    _require(p.expire(s).status is DropStatus.NONE, "nothing had expired yet")
    env.clock.advance(2 * day)
    gone = p.traverse(s, req("plan", "core.caused_failure", depth=2))
    _require(not gone.hits and gone.completeness.unresolved_seeds == ("plan",),
             "an expired item must be invisible even before expire() runs")
    _require(p.get_edge(s, edge(s, "core.caused_failure", "plan", "failure").id) is None, "get_edge on an expired edge")
    _require(p.stats(s).edges == 0 and p.snapshot_id(s) != snap, "an expired edge still counts in stats or snapshot")
    r = p.expire(s)
    _require(r.status is DropStatus.DROPPED and (r.nodes_removed, r.edges_removed) == (2, 1) and r.tombstones_kept == 0,
             "purge semantics remove content and keep no tombstone")
    _require(p.stats(s).tombstones == 0 and p.expire(s).status is DropStatus.NONE, "expire is idempotent")
    # items recorded later survive, earlier ones do not
    t1 = env.clock.iso()
    commit(p, s, [node(s, "x", t1), node(s, "y", t1)], [edge(s, "core.prefers", "x", "y", at=t1)])
    env.clock.advance(3 * day)
    commit(p, s, [node(s, "z", env.clock.iso())])
    env.clock.advance(5 * day)
    p.expire(s)
    _require(p.get_node(s, "z") is not None and p.get_node(s, "x") is None, "retention is counted per item")
    # a session_document scope has no retention: expire is a no-op there
    d = session()
    chain(p, d, ["a", "b"])
    env.clock.advance(3650 * day)
    _require(p.expire(d).status is DropStatus.NONE and p.stats(d).edges == 1, "a session scope was expired by age")
    # tombstone semantics keep a record of absence, not the content
    t = memory(owner="carol", days=1, deletion=DeletionSemantics.TOMBSTONE)
    p.open_scope(t)
    now = env.clock.iso()
    commit(p, t, [node(t, "a", now), node(t, "b", now)], [edge(t, "core.preceded", "a", "b", at=now)])
    env.clock.advance(2 * day)
    res = p.expire(t)
    _require(res.tombstones_kept == 3 and p.stats(t).tombstones == 3 and p.stats(t).edges == 0, "tombstone retention")


def check_pack_round_trip(env: Env) -> None:
    """Export/import: portable, tamper-evident, and review-first (everything arrives disabled)."""
    src = session(reg="src")
    p = env.provider()
    chain(p, src, ["a", "b", "c"])
    commit(p, src, [node(src, "d")], [edge(src, "core.exception_to", "d", "a", quote="Except as provided in a.")],
           complete("doc1", "v1", "core.depends_on", "core.exception_to"))
    pack = p.export_pack(src)
    again = p.export_pack(src)
    _require(pack.digest == again.digest and pack.node_lines == again.node_lines, "export is not deterministic")
    _require(pack.manifest["schema"] == "aos.graph-pack/v1" and pack.manifest["counts"] == {"nodes": 4, "edges": 3},
             "manifest schema and counts")
    _require(pack.manifest["coverage"] == "not_transferred" and pack.manifest["trust"] == "untrusted_claims", "manifest")
    nodes_, edges_ = pack.verify()
    _require(len(nodes_) == 4 and len(edges_) == 3 and all(e.provenance.source_id == "doc1" for e in edges_),
             "a pack carries provenance")
    # an independent provider exports the same bytes for the same claims
    other = env.provider()
    chain(other, src, ["a", "b", "c"])
    commit(other, src, [node(src, "d")], [edge(src, "core.exception_to", "d", "a", quote="Except as provided in a.")])
    _require(other.export_pack(src).digest == pack.digest, "pack digest depends on the provider or on coverage")
    # import into a different scope of the same kind
    dst = session("t9", "dst")
    p.open_scope(dst)
    res = p.import_pack(dst, pack)
    _require(res.arrived_as == "disabled" and res.edges_imported == 3 and res.nodes_imported == 4 and not res.rejected,
             f"import result: {res}")
    st = p.stats(dst)
    _require(st.edges == 0 and st.disabled_edges == 3 and st.nodes == 0 and st.disabled_nodes == 4,
             "an import must arrive disabled, never active")
    seen = p.traverse(dst, req("a", ["core.depends_on", "core.exception_to"], direction="both", depth=4))
    _require(not seen.hits and not seen.edges and not seen.complete, "a disabled claim answered a query")
    _require(all(p.get_edge(dst, i).status is ItemStatus.DISABLED and p.get_edge(dst, i).imported_from == pack.digest
                 and p.get_edge(dst, i).provenance.scope == dst.ref for i in res.edge_ids), "import markers and rebasing")
    _require(p.traverse(dst, req("a")).completeness.coverage == (), "coverage must not be transferred by an import")
    again_res = p.import_pack(dst, pack)
    _require(again_res.edges_imported == 0 and again_res.already_present == 7 and p.stats(dst).disabled_edges == 3,
             "re-importing a pack must find everything already present, not add it twice")
    snap_disabled = p.snapshot_id(dst)
    # review: activation is the only way in
    act = p.activate(dst, [*res.edge_ids, *res.node_ids], reason="reviewed against source text")
    _require(len(act.activated) + len(act.already_active) == 7 and not act.unknown and p.stats(dst).disabled_edges == 0
             and p.stats(dst).disabled_nodes == 0, f"activation: {act}")
    _raises(GraphContractError, lambda: p.activate(dst, [], reason=" "), "activation without a reason")
    _require(p.snapshot_id(dst) != snap_disabled, "activation must change the snapshot")
    back = p.export_pack(dst)
    claims = lambda pk: sorted((e.relation_type, e.src, e.dst, e.provenance.source_id, e.provenance.evidence_span.quote_hash)
                               for e in pk.verify()[1])
    _require(claims(back) == claims(pack), "an export/import/activate round trip changed the claims")
    after = p.traverse(dst, req("a", "core.depends_on", depth=3))
    _require({h.node_ref for h in after.hits} == {"a", "b", "c"}, "an activated claim was not queryable")
    _require(not after.complete, "an imported graph is not complete until its new owner records coverage")
    # the other side of review: refused packs
    tampered = GraphPack(pack.manifest, pack.node_lines, (pack.edge_lines[0].replace('"confidence":"0.9"', '"confidence":"0.1"'), *pack.edge_lines[1:]))
    _raises(PackError, tampered.verify, "a pack whose edge line was edited")
    _raises(PackError, lambda: p.import_pack(dst, tampered), "importing a tampered pack")
    _raises(PackError, lambda: GraphPack({**pack.manifest, "digest": "rcv1:" + "0" * 64}, pack.node_lines,
                                         pack.edge_lines).verify(), "a wrong digest")
    _raises(PackError, lambda: GraphPack({**pack.manifest, "schema": "aos.graph-pack/v2"}, pack.node_lines,
                                         pack.edge_lines).verify(), "an unknown pack major")
    _raises(PackError, lambda: GraphPack({**pack.manifest, "trust": "trusted"}, pack.node_lines,
                                         pack.edge_lines).verify(), "a pack that claims trust")
    mem = memory(owner="m")
    p.open_scope(mem)
    _raises(PackError, lambda: p.import_pack(mem, pack), "importing document claims into user memory")
    # a pack using a type this provider does not declare is rejected per edge, not stored
    d = env.provider(env.domain_vocabulary())
    dsrc = session(reg="dsrc")
    d.open_scope(dsrc)
    commit(d, dsrc, [node(dsrc, "a"), node(dsrc, "b")], [edge(dsrc, "x-conformance.step_of", "a", "b")])
    foreign = d.export_pack(dsrc)
    p.open_scope(dsrc)
    r2 = p.import_pack(dsrc, foreign)
    _require(r2.edges_imported == 0 and len(r2.rejected) == 1 and p.stats(dsrc).disabled_edges == 0,
             "an undeclared relation type in a pack must be refused")


def check_named_queries(env: Env) -> None:
    """Named queries are declared, bounded, read-only, and parameters are bound, never interpolated."""
    s = session()
    p = env.provider()
    specs = p.named_queries()
    _raises(UnknownNamedQuery, lambda: p.run_named_query(_opened(p, s), "no_such_query", {}),
            "an unknown query name")
    vocab = p.vocabulary()
    exercised = 0
    payloads = ["x'; DROP TABLE edges; --", 'a" OR 1=1 --', "MATCH (n) DETACH DELETE n", "$seed", "{seed}", "%", "*",
                "a OR b", "../../etc/passwd", "a\\'); CALL db.drop()", "a" * 600]
    for spec in specs:
        _require(spec.read_only is True and 1 <= spec.max_depth <= MAX_DEPTH_HARD_CAP and spec.max_nodes <= MAX_NODES_HARD_CAP,
                 f"{spec.name}: a named query is read-only and within the hard caps")
        _require(isinstance(spec.parameters_schema(), dict) and isinstance(spec.declares_exact, bool), spec.name)
        if not all(vocab.is_declared(t) for t in spec.relation_types):
            continue
        scope = session(reg=f"q-{spec.name}")
        p.open_scope(scope)
        types = [vocab.resolve(t).name for t in spec.relation_types]
        refs = ["n0", "n1", "n2"]
        commit(p, scope, [node(scope, r) for r in refs],
               [edge(scope, t, a, b, locator=f"{t}{a}{b}") for t in types for a, b in zip(refs, refs[1:])])
        params = {sp.name: ("2026-06-01T00:00:00Z" if sp.type is ParamType.TIMESTAMP else "n0")
                  for sp in spec.parameters if sp.required}
        seed_param = next(sp for sp in spec.parameters if sp.name == spec.seeds_param)
        seed = {"out": "n0", "in": "n2", "both": "n1"}[spec.direction.value]
        params[spec.seeds_param] = [seed] if seed_param.type is ParamType.STRING_LIST else seed
        r = p.run_named_query(scope, spec.name, params)
        _require(r.query_name == spec.name and r.parameters_digest.startswith("rcv1:"), f"{spec.name}: receipt fields")
        _require(seed not in r.parameters_digest and len(r.hits) >= 2, f"{spec.name}: expected a closure")
        _require(r.exact == (not r.truncated) and (r.exact or not spec.declares_exact or r.truncated), spec.name)
        _require(r.semantic_verification == "not_claimed", spec.name)
        # parameter discipline
        _raises(RequestError, lambda: p.run_named_query(scope, spec.name, {**params, "unexpected": "x"}),
                f"{spec.name}: an undeclared parameter")
        _raises(RequestError, lambda: p.run_named_query(scope, spec.name, {k: v for k, v in params.items() if k != spec.seeds_param}),
                f"{spec.name}: a missing parameter")
        _raises(RequestError, lambda: p.run_named_query(scope, spec.name, {**params, spec.seeds_param: 7}),
                f"{spec.name}: a non-string seed")
        _raises(RequestError, lambda: p.run_named_query(scope, spec.name, "not an object"),  # type: ignore[arg-type]
                f"{spec.name}: non-object parameters")
        # injection: payloads are opaque names that match nothing; nothing is executed or written
        snap, st = p.snapshot_id(scope), p.stats(scope)
        for payload in payloads:
            value = [payload] if seed_param.type is ParamType.STRING_LIST else payload
            try:
                out = p.run_named_query(scope, spec.name, {**params, spec.seeds_param: value})
            except RequestError:
                continue    # refused outright (for example by a length limit) is also safe
            _require(not out.hits and not out.complete and out.completeness.unresolved_seeds == (payload,),
                     f"{spec.name}: payload {payload!r} was interpreted, not matched as a name")
        _require(p.snapshot_id(scope) == snap and p.stats(scope) == st, f"{spec.name}: a parameter changed the graph")
        exercised += 1
    _require(exercised > 0 or not specs, "no named query could be exercised against the conformance vocabulary")


def _opened(p: GraphProvider, scope: GraphScope) -> GraphScope:
    p.open_scope(scope)
    return scope


def check_explain(env: Env) -> None:
    """explain(hit) returns the connected edge chain with full provenance, and refuses a broken chain."""
    p, s, _ = covered_chain(env, ("a", "b", "c", "d"))
    r = p.traverse(s, req("a", depth=3))
    hit = {h.node_ref: h for h in r.hits}["d"]
    ex = p.explain(s, hit)
    _require([st.edge.id for st in ex.steps] == list(hit.path) and len(ex.steps) == 3, "the chain must be the hit's path")
    _require(ex.steps[0].from_ref == "a" and ex.steps[-1].to_ref == "d"
             and all(a.to_ref == b.from_ref for a, b in zip(ex.steps, ex.steps[1:])), "the chain must be connected")
    for step in ex.steps:
        pr = step.edge.provenance
        _require(pr.source_id == "doc1" and pr.source_version == "v1" and pr.evidence_span.quote_hash.startswith("rcv1:")
                 and pr.extractor.id and pr.confidence and pr.scope == s.ref, "every step carries its provenance")
    _require(pr.evidence_span.matches("A depends on B.") and not pr.evidence_span.matches("A depends on C."),
             "the span must re-ground against the verbatim quote")
    _require(not p.explain(s, [h for h in r.hits if h.node_ref == "a"][0]).steps, "a seed has an empty chain")
    _raises(ExplainError, lambda: p.explain(s, GraphHit("d", "a", 3, tuple(reversed(hit.path)))), "a reordered chain")
    _raises(ExplainError, lambda: p.explain(s, GraphHit("c", "a", 3, hit.path)), "a chain ending elsewhere")
    _raises(ExplainError, lambda: p.explain(s, GraphHit("d", "a", 1, ("rcv1:" + "0" * 64,))), "an unknown edge")
    other = session(reg="other")
    p.open_scope(other)
    _raises(ExplainError, lambda: p.explain(other, hit), "explaining a hit in another scope")
    _require(quote_hash("x") == quote_hash("x") and quote_hash("x") != quote_hash("y"), "quote hashes")


def check_valid_time(env: Env) -> None:
    """as_of selects edges whose validity window contains the instant (end exclusive)."""
    s = session()
    p = env.provider()
    p.open_scope(s)
    commit(p, s, [node(s, "old"), node(s, "new")],
           [edge(s, "core.supersedes", "new", "old", valid_from="2026-03-01T00:00:00Z", valid_to="2026-06-01T00:00:00Z")])
    q = lambda at: p.traverse(s, req("new", "core.supersedes", depth=1, as_of=at)).hits
    _require(len(q("2026-02-28T23:59:59Z")) == 1 and len(q("2026-03-01T00:00:00Z")) == 2
             and len(q("2026-05-31T23:59:59Z")) == 2 and len(q("2026-06-01T00:00:00Z")) == 1,
             "validity window boundaries (start inclusive, end exclusive)")
    _require(len(p.traverse(s, req("new", "core.supersedes", depth=1)).hits) == 2, "no as_of means no valid-time filter")


def check_port_is_scope_only(env: Env) -> None:
    """The Community port takes a scope and nothing about who is asking."""
    p = env.provider()
    _require(isinstance(p, GraphProvider), "the provider does not satisfy the GraphProvider protocol")
    for name in PORT_METHODS:
        _require(callable(getattr(p, name, None)), f"missing port method {name}")
        names = set(inspect.signature(getattr(p, name)).parameters)
        bad = names & PORT_FORBIDDEN_PARAMETERS
        _require(not bad, f"{name} takes principal-shaped parameter(s) {sorted(bad)}: per-principal visibility is "
                          "Enterprise and must not appear on the Community port")
    tx = p.begin(_opened(p, session()))
    for name in TRANSACTION_METHODS:
        _require(callable(getattr(tx, name, None)), f"missing transaction method {name}")
        bad = set(inspect.signature(getattr(tx, name)).parameters) & PORT_FORBIDDEN_PARAMETERS
        _require(not bad, f"{name} takes principal-shaped parameter(s)")
    tx.rollback()
    vocab = p.vocabulary()
    for kind in RelationKind:
        _require(vocab.resolve(kind).name == f"core.{kind.value.lower()}", f"RelationKind.{kind.name} must resolve")


def check_node_values(env: Env) -> None:
    """``Node.value`` is stored, returned, exported and imported unchanged; a ref cannot change its value; the
    snapshot covers values and is unchanged for scopes without them."""
    s = session(reg="values")
    p = env.provider()
    p.open_scope(s)
    fee = TypedValue.money("13600", "USD", raw="USD 13,600")
    a = Node("fam#slot:monthly fee#a1", "entity", s.ref, T0, "a1", value=fee)
    b = node(s, "fam#slot:monthly fee")
    commit(p, s, [b])
    plain = p.snapshot_id(s)
    _require(plain == compute_snapshot_id(s.ref, [], [], [b]), "a valueless node must not enter the snapshot")
    commit(p, s, [a], [edge(s, "core.derived_from", a.ref, b.ref)])
    got = p.get_node(s, a.ref)
    _require(got is not None and got.value == fee and got.id == a.id, f"the stored value did not round-trip: {got}")
    hit_nodes = p.traverse(s, req(a.ref, "core.derived_from", depth=2)).nodes
    _require(any(n.ref == a.ref and n.value == fee for n in hit_nodes), "a traversal must return the node's value")
    e1 = edge(s, "core.derived_from", a.ref, b.ref)
    _require(p.snapshot_id(s) == compute_snapshot_id(s.ref, [e1], [], [a, b]), "not the contract's snapshot function")
    before = p.snapshot_id(s)
    res = commit(p, s, [a])
    _require(res.nodes_unchanged == 1 and p.snapshot_id(s) == before, "re-upserting the same valued node changed it")
    other = Node(a.ref, "entity", s.ref, T0, "a1", value=TypedValue.money("5600", "USD", raw="USD 5,600"))
    _raises(TransactionError, lambda: commit(p, s, [other]), "a ref must not change its value in place")
    _require(p.get_node(s, a.ref).value == fee, "a refused commit changed the stored value")
    lone = Node("lone", "entity", s.ref, T0, value=TypedValue.none(raw="no fee"))
    commit(p, s, [lone])
    _require(p.snapshot_id(s) != before, "adding a valued node must change the snapshot")
    pack = p.export_pack(s)
    _require(any(n.value == fee for n in pack.verify()[0]), "an export must carry node values")
    dst = session("t9", "values-dst")
    q = env.provider()
    q.open_scope(dst)
    q.import_pack(dst, pack)
    imported = q.get_node(dst, a.ref)
    _require(imported is not None and imported.value == fee and imported.status is ItemStatus.DISABLED,
             "an import must carry node values and arrive disabled")
    _require(p.drop(s).status is DropStatus.DROPPED, "drop")


CHECKS: Dict[str, Callable[[Env], None]] = {
    "provenance_required": check_provenance_required,
    "idempotent_upsert": check_idempotent_upsert,
    "transactions": check_transactions,
    "vocabulary_enforced": check_vocabulary_enforced,
    "traversal_semantics": check_traversal_semantics,
    "hard_caps_and_truncation": check_hard_caps_and_truncation,
    "completeness_semantics": check_completeness_semantics,
    "snapshot_identity": check_snapshot_identity,
    "scope_isolation": check_scope_isolation,
    "drop_removes_everything": check_drop_removes_everything,
    "retention": check_retention,
    "pack_round_trip": check_pack_round_trip,
    "named_queries": check_named_queries,
    "explain": check_explain,
    "valid_time": check_valid_time,
    "port_is_scope_only": check_port_is_scope_only,
    "node_values": check_node_values,
}


@dataclass
class ConformanceReport:
    passed_checks: List[str] = field(default_factory=list)
    failures: Dict[str, str] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not self.failures


def run_conformance(factory: ProviderFactory, *, only: Optional[Sequence[str]] = None) -> ConformanceReport:
    """Run every check (or the named subset) against fresh providers built by ``factory``."""
    report = ConformanceReport()
    for name, fn in CHECKS.items():
        if only is not None and name not in only:
            continue
        try:
            fn(Env(factory))
            report.passed_checks.append(name)
        except Exception:   # a provider crash is a failure of that check, not of the run
            report.failures[name] = traceback.format_exc(limit=6)
    return report


class GraphProviderConformance:
    """Subclass and implement :meth:`make_provider`; every check becomes a ``test_<name>`` method."""

    def make_provider(self, *, clock: Callable[[], datetime], monotonic: Callable[[], float],
                      vocabulary: Optional[Vocabulary]) -> GraphProvider:
        raise NotImplementedError("implement make_provider(clock=, monotonic=, vocabulary=)")


def _install() -> None:
    for _name, _fn in CHECKS.items():
        def test(self: GraphProviderConformance, _fn: Callable[[Env], None] = _fn) -> None:
            _fn(Env(lambda **kw: self.make_provider(**kw)))
        test.__name__ = f"test_{_name}"
        test.__doc__ = _fn.__doc__
        setattr(GraphProviderConformance, f"test_{_name}", test)


_install()
