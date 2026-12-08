"""Data models of the graph contracts: scopes, nodes, edges with required provenance, traversal request and
result, coverage and completeness, snapshot identity.

Identity follows ``docs/canonicalization.md`` (``rcv1``): an edge is identified by *what it claims and where
the claim comes from* (type, endpoints, scope, source, source version, source content hash, evidence span,
extractor, validity window). Confidence, recording time, review status and import marker are chain of custody
and are excluded, so re-extracting the same claim is idempotent.

Two statements are kept apart on purpose, and the types enforce it:

* ``exact`` — the traversal was exhaustive within its bounds over the edges *stored*.
* ``complete`` — additionally, every contributing source reports complete extraction for every requested
  relation type. A small, exact traversal over an incompletely extracted graph is exact and **not** complete.
* ``semantic_verification`` is fixed to ``"not_claimed"``. Nothing here says an edge is *true*.
"""
from __future__ import annotations

import enum
import math
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..canonical import canonical_json, content_hash
from ._util import (confidence_str, only_keys, normalize_ts, req_hash, req_pos_int, req_str)
from .errors import GraphContractError, ProvenanceError, RequestError, ScopeError
from .typed_value import TypedValue

# ---------------------------------------------------------------- identifiers and hard caps
SCOPE_SCHEMA = "aos.graph-scope/v1"
NODE_SCHEMA = "aos.graph-node/v1"
EDGE_SCHEMA = "aos.graph-edge/v1"
SNAPSHOT_SCHEMA = "aos.graph-snapshot/v1"

#: Hard caps. A provider enforces these **whatever the request says**: a request above a cap is clamped to it
#: and the result lists what was clamped. They are contract constants, not defaults.
MAX_DEPTH_HARD_CAP = 8
MAX_NODES_HARD_CAP = 10_000
MAX_TIMEOUT_MS_HARD_CAP = 10_000
MAX_SEEDS = 100
MAX_EDGES_HARD_CAP = 50_000

#: The only value ``TraversalResult.semantic_verification`` can take.
NOT_CLAIMED = "not_claimed"

_NODE_TYPE = __import__("re").compile(r"^[a-z][a-z0-9_.-]{0,63}$")


def _enum(cls, value, name):
    try:
        return cls(value)
    except ValueError:
        raise GraphContractError(f"{name} must be one of {[m.value for m in cls]}, got {value!r}") from None


# ---------------------------------------------------------------- scope
class ScopeKind(str, enum.Enum):
    SESSION_DOCUMENT = "session_document"  # derived from documents authorised for one session/registration
    USER_MEMORY = "user_memory"            # a person's own relationship memory, with explicit retention


class DeletionSemantics(str, enum.Enum):
    PURGE = "purge"          # expired items are removed; nothing about them is kept
    TOMBSTONE = "tombstone"  # content is removed; the item id and deletion time are kept as a record of absence


@dataclass(frozen=True)
class Retention:
    """Explicit retention of a ``user_memory`` scope. Counted from each item's ``recorded_at``."""

    period_seconds: int
    deletion: DeletionSemantics = DeletionSemantics.PURGE

    def __post_init__(self) -> None:
        req_pos_int(self.period_seconds, "retention.period_seconds")
        object.__setattr__(self, "deletion", _enum(DeletionSemantics, self.deletion, "retention.deletion"))

    @classmethod
    def days(cls, n: int, deletion: DeletionSemantics = DeletionSemantics.PURGE) -> "Retention":
        return cls(n * 86_400, deletion)

    def to_dict(self) -> Dict[str, Any]:
        return {"period_seconds": self.period_seconds, "deletion": self.deletion.value}


@dataclass(frozen=True)
class ScopeRef:
    """The identity of a scope as carried on every node and edge: tenant, kind and subject only."""

    tenant: str
    kind: ScopeKind
    subject: str  # registration_id for session_document, owner for user_memory

    def __post_init__(self) -> None:
        req_str(self.tenant, "scope.tenant")
        object.__setattr__(self, "kind", _enum(ScopeKind, self.kind, "scope.kind"))
        req_str(self.subject, "scope.subject")

    def canonical_form(self) -> Dict[str, Any]:
        return {"schema": SCOPE_SCHEMA, "tenant": self.tenant, "kind": self.kind.value, "subject": self.subject}

    def key(self) -> str:
        return content_hash(self.canonical_form())

    def to_dict(self) -> Dict[str, Any]:
        return {"tenant": self.tenant, "kind": self.kind.value, "subject": self.subject}

    @classmethod
    def from_dict(cls, data: Any) -> "ScopeRef":
        d = only_keys(data, required=("tenant", "kind", "subject"), ctx="scope")
        return cls(d["tenant"], d["kind"], d["subject"])


@dataclass(frozen=True)
class GraphScope:
    """What a graph belongs to. The Community port takes a scope and nothing else about *who* is asking:
    per-principal visibility is an Enterprise concern and deliberately has no parameter here.

    * ``session_document``: needs ``registration_id`` (the source authorisation it derives from); no
      retention (it lives and dies with the registration).
    * ``user_memory``: needs ``owner`` and an explicit :class:`Retention`.
    """

    tenant: str
    kind: ScopeKind
    registration_id: str = ""
    owner: str = ""
    retention: Optional[Retention] = None

    def __post_init__(self) -> None:
        req_str(self.tenant, "scope.tenant")
        kind = _enum(ScopeKind, self.kind, "scope.kind")
        object.__setattr__(self, "kind", kind)
        if kind is ScopeKind.SESSION_DOCUMENT:
            if not self.registration_id:
                raise ScopeError("a session_document scope requires registration_id")
            if self.owner or self.retention is not None:
                raise ScopeError("a session_document scope has no owner or retention; it ends with its registration")
            req_str(self.registration_id, "scope.registration_id")
        else:
            if not self.owner:
                raise ScopeError("a user_memory scope requires owner")
            if self.registration_id:
                raise ScopeError("a user_memory scope is not tied to a registration")
            if not isinstance(self.retention, Retention):
                raise ScopeError("a user_memory scope requires an explicit Retention (period and deletion semantics)")
            req_str(self.owner, "scope.owner")

    @property
    def subject(self) -> str:
        return self.registration_id or self.owner

    @property
    def ref(self) -> ScopeRef:
        return ScopeRef(self.tenant, self.kind, self.subject)

    def key(self) -> str:
        return self.ref.key()


# ---------------------------------------------------------------- provenance
class ExtractorKind(str, enum.Enum):
    RULE = "rule"
    MODEL = "model"
    HUMAN = "human"
    IMPORT = "import"


@dataclass(frozen=True)
class Extractor:
    kind: ExtractorKind
    id: str
    version: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", _enum(ExtractorKind, self.kind, "extractor.kind"))
        for n in ("id", "version"):
            try:
                req_str(getattr(self, n), f"extractor.{n}", max_len=200)
            except GraphContractError as exc:
                raise ProvenanceError(str(exc)) from None

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind.value, "id": self.id, "version": self.version}

    @classmethod
    def from_dict(cls, data: Any) -> "Extractor":
        d = only_keys(data, required=("kind", "id", "version"), ctx="extractor")
        return cls(d["kind"], d["id"], d["version"])


@dataclass(frozen=True)
class EvidenceSpan:
    """Where in the source the claim is grounded: an opaque ``locator`` and the digest of the verbatim quote."""

    locator: str
    quote_hash: str

    def __post_init__(self) -> None:
        try:
            req_str(self.locator, "evidence_span.locator", max_len=1000)
            req_hash(self.quote_hash, "evidence_span.quote_hash")
        except GraphContractError as exc:
            raise ProvenanceError(str(exc)) from None

    def to_dict(self) -> Dict[str, Any]:
        return {"locator": self.locator, "quote_hash": self.quote_hash}

    @classmethod
    def from_dict(cls, data: Any) -> "EvidenceSpan":
        d = only_keys(data, required=("locator", "quote_hash"), ctx="evidence_span")
        return cls(d["locator"], d["quote_hash"])

    @classmethod
    def of_quote(cls, locator: str, quote: str) -> "EvidenceSpan":
        return cls(locator, quote_hash(quote))

    def matches(self, quote: str) -> bool:
        """True iff ``quote`` is the verbatim text this span was grounded on (the re-grounding check)."""
        return quote_hash(quote) == self.quote_hash


def quote_hash(quote: str) -> str:
    """Digest of a verbatim quote (NFC-normalised by canonicalisation, otherwise byte-exact)."""
    if not isinstance(quote, str) or not quote:
        raise ProvenanceError("a quote must be a non-empty string")
    return content_hash({"quote": quote})


@dataclass(frozen=True)
class Provenance:
    """Required on every edge. ``source_id``/``source_version``/``content_hash`` name the document version the
    claim was read from; ``evidence_span`` grounds it in that text; ``extractor`` says who or what asserted it.
    ``confidence`` (decimal string in [0, 1]) and ``recorded_at`` are custody, not identity."""

    source_id: str
    source_version: str
    content_hash: str
    evidence_span: EvidenceSpan
    extractor: Extractor
    confidence: str
    recorded_at: str
    scope: ScopeRef
    valid_from: str = ""
    valid_to: str = ""

    def __post_init__(self) -> None:
        try:
            req_str(self.source_id, "provenance.source_id")
            req_str(self.source_version, "provenance.source_version", max_len=200)
            req_hash(self.content_hash, "provenance.content_hash")
            if not isinstance(self.evidence_span, EvidenceSpan):
                raise GraphContractError("provenance.evidence_span is required")
            if not isinstance(self.extractor, Extractor):
                raise GraphContractError("provenance.extractor is required")
            if not isinstance(self.scope, ScopeRef):
                raise GraphContractError("provenance.scope is required")
            object.__setattr__(self, "confidence", confidence_str(self.confidence))
            object.__setattr__(self, "recorded_at", normalize_ts(self.recorded_at, "provenance.recorded_at"))
            object.__setattr__(self, "valid_from",
                               normalize_ts(self.valid_from, "provenance.valid_from", allow_empty=True))
            object.__setattr__(self, "valid_to", normalize_ts(self.valid_to, "provenance.valid_to", allow_empty=True))
            if self.valid_from and self.valid_to and self.valid_to <= self.valid_from:
                raise GraphContractError("provenance.valid_to must be after valid_from")
        except ProvenanceError:
            raise
        except GraphContractError as exc:
            raise ProvenanceError(str(exc)) from None

    def identity_form(self) -> Dict[str, Any]:
        return {"source_id": self.source_id, "source_version": self.source_version,
                "content_hash": self.content_hash, "evidence_span": self.evidence_span.to_dict(),
                "extractor": self.extractor.to_dict(), "valid_from": self.valid_from or None,
                "valid_to": self.valid_to or None}

    def to_dict(self) -> Dict[str, Any]:
        d = {"source_id": self.source_id, "source_version": self.source_version, "content_hash": self.content_hash,
             "evidence_span": self.evidence_span.to_dict(), "extractor": self.extractor.to_dict(),
             "confidence": self.confidence, "recorded_at": self.recorded_at, "scope": self.scope.to_dict()}
        if self.valid_from:
            d["valid_from"] = self.valid_from
        if self.valid_to:
            d["valid_to"] = self.valid_to
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "Provenance":
        d = only_keys(data, required=("source_id", "source_version", "content_hash", "evidence_span", "extractor",
                                      "confidence", "recorded_at", "scope"),
                      optional=("valid_from", "valid_to"), ctx="provenance")
        return cls(d["source_id"], d["source_version"], d["content_hash"], EvidenceSpan.from_dict(d["evidence_span"]),
                   Extractor.from_dict(d["extractor"]), d["confidence"], d["recorded_at"],
                   ScopeRef.from_dict(d["scope"]), d.get("valid_from", ""), d.get("valid_to", ""))


# ---------------------------------------------------------------- nodes and edges
class ItemStatus(str, enum.Enum):
    ACTIVE = "active"      # visible to traversal
    DISABLED = "disabled"  # an untrusted claim awaiting review (everything arriving from a pack)


@dataclass(frozen=True)
class Node:
    """An entity. ``ref`` is the stable name within the scope (``doc-7#s3``, ``decision/42``); nodes carry no
    free-form properties, so a node can never hold claims that escape provenance. ``label`` is display text.

    ``value`` (optional, closed :class:`~runtime_contracts.graph.typed_value.TypedValue`) is the value a node
    states, for example the amount an assertion of a contract slot gives. It is part of the node's identity
    when present, so a stored node cannot change its value under the same ref (a provider refuses that), and
    it is absent from the identity, the wire form and every digest when it is ``None``: nodes without a value
    have the ids they had before the field existed. A value is a claim like any other: it is grounded by the
    provenance of the edge that connects the node (see ``docs/graph-contract-facts.md``)."""

    ref: str
    node_type: str
    scope: ScopeRef
    recorded_at: str
    label: str = ""
    status: ItemStatus = ItemStatus.ACTIVE
    value: Optional[TypedValue] = None

    def __post_init__(self) -> None:
        req_str(self.ref, "node.ref")
        if not isinstance(self.node_type, str) or not _NODE_TYPE.match(self.node_type):
            raise GraphContractError(f"node.node_type must match {_NODE_TYPE.pattern}, got {self.node_type!r}")
        if not isinstance(self.scope, ScopeRef):
            raise GraphContractError("node.scope is required")
        object.__setattr__(self, "recorded_at", normalize_ts(self.recorded_at, "node.recorded_at"))
        req_str(self.label, "node.label", max_len=500, allow_empty=True)
        object.__setattr__(self, "status", _enum(ItemStatus, self.status, "node.status"))
        if self.value is not None and not isinstance(self.value, TypedValue):
            raise GraphContractError("node.value must be a TypedValue or None")

    def canonical_form(self) -> Dict[str, Any]:
        form = {"schema": NODE_SCHEMA, "scope": self.scope.canonical_form(), "node_type": self.node_type,
                "ref": self.ref}
        if self.value is not None:
            form["value"] = self.value.canonical_form()
        return form

    @property
    def id(self) -> str:
        return content_hash(self.canonical_form())

    def to_dict(self) -> Dict[str, Any]:
        d = {"id": self.id, "ref": self.ref, "node_type": self.node_type, "scope": self.scope.to_dict(),
             "recorded_at": self.recorded_at}
        if self.label:
            d["label"] = self.label
        if self.value is not None:
            d["value"] = self.value.to_dict()
        return d

    @classmethod
    def from_dict(cls, data: Any, *, status: ItemStatus = ItemStatus.ACTIVE) -> "Node":
        d = only_keys(data, required=("id", "ref", "node_type", "scope", "recorded_at"), optional=("label", "value"),
                      ctx="node")
        if "value" in d and d["value"] is None:
            raise GraphContractError("node.value is omitted when absent, never null")
        value = TypedValue.from_dict(d["value"]) if "value" in d else None
        node = cls(d["ref"], d["node_type"], ScopeRef.from_dict(d["scope"]), d["recorded_at"],
                   d.get("label", ""), status, value)
        if node.id != d["id"]:
            raise GraphContractError(f"node id {d['id']!r} does not match its content ({node.id})")
        return node


@dataclass(frozen=True)
class Edge:
    """``src --relation_type--> dst`` with required provenance. ``relation_type`` is a canonical name (a
    provider resolves aliases and orders the endpoints of symmetric types before computing :attr:`id`; use
    :meth:`Vocabulary.normalize_edge` or :func:`runtime_contracts.graph.make_edge`)."""

    relation_type: str
    src: str
    dst: str
    provenance: Provenance
    status: ItemStatus = ItemStatus.ACTIVE
    imported_from: str = ""  # digest of the pack this claim arrived in; empty for locally extracted edges

    def __post_init__(self) -> None:
        req_str(self.relation_type, "edge.relation_type", max_len=200)
        req_str(self.src, "edge.src")
        req_str(self.dst, "edge.dst")
        if not isinstance(self.provenance, Provenance):
            raise ProvenanceError("an edge requires provenance; unprovenanced edges are refused")
        object.__setattr__(self, "status", _enum(ItemStatus, self.status, "edge.status"))
        if self.imported_from:
            req_hash(self.imported_from, "edge.imported_from")

    def canonical_form(self) -> Dict[str, Any]:
        return {"schema": EDGE_SCHEMA, "scope": self.provenance.scope.canonical_form(),
                "relation_type": self.relation_type, "src": self.src, "dst": self.dst,
                "provenance": self.provenance.identity_form()}

    @property
    def id(self) -> str:
        return content_hash(self.canonical_form())

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "relation_type": self.relation_type, "src": self.src, "dst": self.dst,
                "provenance": self.provenance.to_dict()}

    @classmethod
    def from_dict(cls, data: Any, *, status: ItemStatus = ItemStatus.ACTIVE, imported_from: str = "") -> "Edge":
        d = only_keys(data, required=("id", "relation_type", "src", "dst", "provenance"), ctx="edge")
        edge = cls(d["relation_type"], d["src"], d["dst"], Provenance.from_dict(d["provenance"]), status,
                   imported_from)
        if edge.id != d["id"]:
            raise GraphContractError(f"edge id {d['id']!r} does not match its content ({edge.id})")
        return edge

    def with_status(self, status: ItemStatus) -> "Edge":
        return replace(self, status=status)


class CoverageStatus(str, enum.Enum):
    COMPLETE = "complete"  # the extractor ran over the whole source version for this relation type
    PARTIAL = "partial"    # it ran over part of it (sampling, token limits, a failed batch)
    UNKNOWN = "unknown"    # nobody recorded anything


@dataclass(frozen=True)
class CoverageRecord:
    """How fully a relation type was extracted from one version of one source. The absence of a record is
    ``unknown``, never ``complete``. The record is the extractor's claim; it is not verified here."""

    source_id: str
    source_version: str
    relation_type: str
    status: CoverageStatus

    def __post_init__(self) -> None:
        req_str(self.source_id, "coverage.source_id")
        req_str(self.source_version, "coverage.source_version", max_len=200)
        req_str(self.relation_type, "coverage.relation_type", max_len=200)
        object.__setattr__(self, "status", _enum(CoverageStatus, self.status, "coverage.status"))

    @property
    def key(self) -> Tuple[str, str, str]:
        return (self.source_id, self.source_version, self.relation_type)

    def canonical_form(self) -> Dict[str, Any]:
        return self.to_dict()

    def to_dict(self) -> Dict[str, Any]:
        return {"source_id": self.source_id, "source_version": self.source_version,
                "relation_type": self.relation_type, "status": self.status.value}

    @classmethod
    def from_dict(cls, data: Any) -> "CoverageRecord":
        d = only_keys(data, required=("source_id", "source_version", "relation_type", "status"), ctx="coverage")
        return cls(d["source_id"], d["source_version"], d["relation_type"], d["status"])


def compute_snapshot_id(scope: ScopeRef, edges: Iterable[Edge], coverage: Iterable[CoverageRecord],
                        nodes: Iterable[Node] = ()) -> str:
    """Content digest of the committed edge set plus the coverage records of one scope.

    It changes **iff** an edge (or its review status), a coverage record, or a stored node value changes. Node
    labels, confidences and recording times do not enter it: they cannot change what a traversal returns. Two
    providers holding the same claims compute the same id, in any insertion order. A plan cache may key on it.

    ``nodes``: the live nodes of the scope. Only nodes that carry a ``value`` contribute (their ids, which cover
    the value, with their review status), under a ``values`` key that is left out when there are none, so a
    scope without valued nodes has exactly the snapshot id it had before ``Node.value`` existed."""
    values = sorted([n.id, n.status.value] for n in nodes if n.value is not None)
    return content_hash({
        "schema": SNAPSHOT_SCHEMA, "scope": scope.canonical_form(),
        "edges": sorted([e.id, e.status.value] for e in edges),
        "coverage": sorted(([*c.key, c.status.value] for c in coverage)),
        "values": values or None,
    })


# ---------------------------------------------------------------- traversal
class Direction(str, enum.Enum):
    OUT = "out"    # follow src -> dst
    IN = "in"      # follow dst -> src
    BOTH = "both"


class TruncationReason(str, enum.Enum):
    MAX_DEPTH = "max_depth"          # eligible edges beyond the depth bound were not followed
    MAX_NODES = "max_nodes"
    MAX_EDGES = "max_edges"
    TIMEOUT = "timeout"
    TOKEN_BUDGET = "token_budget"


def estimate_node_tokens(node: Node) -> int:
    """The token cost a provider charges against ``token_budget`` for returning a node: ``ceil(utf-8 bytes of
    its canonical form and label / 4)``. A deliberately simple, reproducible estimate, not a tokenizer."""
    return max(1, math.ceil(len((canonical_json(node.canonical_form()) + node.label).encode("utf-8")) / 4))


@dataclass(frozen=True, kw_only=True)
class TraversalRequest:
    """A bounded closure request. ``max_depth``, ``max_nodes`` and ``timeout_ms`` have **no defaults**: a
    caller states its bounds. A provider clamps each to its hard cap (see ``MAX_*_HARD_CAP``)."""

    seeds: Tuple[str, ...]
    relation_types: Tuple[str, ...]
    direction: Direction
    max_depth: int
    max_nodes: int
    timeout_ms: int
    token_budget: Optional[int] = None
    as_of: str = ""   # valid-time filter: only edges whose validity window contains this instant

    def __post_init__(self) -> None:
        seeds = tuple(self.seeds) if not isinstance(self.seeds, str) else (self.seeds,)
        if not seeds:
            raise RequestError("a traversal needs at least one seed")
        for s in seeds:
            req_str(s, "seed")
        seeds = tuple(sorted(set(seeds)))
        if len(seeds) > MAX_SEEDS:
            raise RequestError(f"at most {MAX_SEEDS} seeds per traversal")
        types = tuple(self.relation_types) if not isinstance(self.relation_types, str) else (self.relation_types,)
        if not types:
            raise RequestError("a traversal names its relation types; none means nothing to be complete about")
        for t in types:
            req_str(t, "relation type", max_len=200)
        object.__setattr__(self, "seeds", seeds)
        object.__setattr__(self, "relation_types", tuple(dict.fromkeys(types)))
        try:
            object.__setattr__(self, "direction", Direction(self.direction))
            req_pos_int(self.max_depth, "max_depth")
            req_pos_int(self.max_nodes, "max_nodes")
            req_pos_int(self.timeout_ms, "timeout_ms")
            if self.token_budget is not None:
                req_pos_int(self.token_budget, "token_budget")
            object.__setattr__(self, "as_of", normalize_ts(self.as_of, "as_of", allow_empty=True))
        except ValueError as exc:
            raise RequestError(str(exc)) from None


@dataclass(frozen=True)
class GraphHit:
    """A node reached by a traversal: the seed it was reached from, its depth and the edge ids of one
    shortest path (ties broken by edge id, so the path is deterministic). ``explain`` turns the ids into
    edges with provenance."""

    node_ref: str
    seed: str
    depth: int
    path: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {"node_ref": self.node_ref, "seed": self.seed, "depth": self.depth, "path": list(self.path)}

    @classmethod
    def from_dict(cls, data: Any) -> "GraphHit":
        d = only_keys(data, required=("node_ref", "seed", "depth", "path"), ctx="hit")
        return cls(d["node_ref"], d["seed"], d["depth"], tuple(d["path"]))


@dataclass(frozen=True)
class Completeness:
    """What the traversal can and cannot say about dependency completeness.

    ``coverage`` has one record per (contributing source version, requested relation type): the recorded
    status, or ``unknown`` where nothing was recorded. ``complete`` is **derived** and is False when the
    traversal was not exhaustive, when a seed is unknown to the graph, when there are no contributing
    sources at all, or when any record is not ``complete``."""

    coverage: Tuple[CoverageRecord, ...]
    exhaustive: bool
    unresolved_seeds: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "coverage", tuple(sorted(self.coverage, key=lambda c: c.key)))
        object.__setattr__(self, "unresolved_seeds", tuple(sorted(self.unresolved_seeds)))

    @property
    def complete(self) -> bool:
        return (self.exhaustive and not self.unresolved_seeds and bool(self.coverage)
                and all(c.status is CoverageStatus.COMPLETE for c in self.coverage))

    @property
    def gaps(self) -> Tuple[str, ...]:
        """Human-readable reasons ``complete`` is False (empty when it is True)."""
        out: List[str] = []
        if not self.exhaustive:
            out.append("traversal truncated")
        out.extend(f"seed not in graph: {s}" for s in self.unresolved_seeds)
        if not self.coverage:
            out.append("no source has recorded coverage")
        out.extend(f"{c.relation_type} {c.status.value} for {c.source_id}@{c.source_version}"
                   for c in self.coverage if c.status is not CoverageStatus.COMPLETE)
        return tuple(out)

    def to_dict(self) -> Dict[str, Any]:
        return {"coverage": [c.to_dict() for c in self.coverage], "exhaustive": self.exhaustive,
                "unresolved_seeds": list(self.unresolved_seeds), "complete": self.complete}

    @classmethod
    def from_dict(cls, data: Any) -> "Completeness":
        d = only_keys(data, required=("coverage", "exhaustive", "unresolved_seeds", "complete"), ctx="completeness")
        obj = cls(tuple(CoverageRecord.from_dict(c) for c in d["coverage"]), d["exhaustive"],
                  tuple(d["unresolved_seeds"]))
        if d["complete"] != obj.complete:
            raise GraphContractError("completeness.complete does not follow from its coverage records")
        return obj


@dataclass(frozen=True)
class EffectiveBounds:
    max_depth: int
    max_nodes: int
    timeout_ms: int


@dataclass(frozen=True)
class TraversalResult:
    scope: ScopeRef
    snapshot_id: str
    hits: Tuple[GraphHit, ...]
    nodes: Tuple[Node, ...]
    edges: Tuple[Edge, ...]
    truncation_reasons: Tuple[TruncationReason, ...]
    completeness: Completeness
    effective: EffectiveBounds
    clamped: Tuple[str, ...] = ()           # which of max_depth/max_nodes/timeout_ms were lowered to a hard cap
    query_name: str = ""                    # set for named queries
    parameters_digest: str = ""             # digest of the bound parameters (never the parameters)
    semantic_verification: str = NOT_CLAIMED

    def __post_init__(self) -> None:
        if self.semantic_verification != NOT_CLAIMED:
            raise GraphContractError("semantic_verification is fixed to 'not_claimed': exact traversal is "
                                     "not semantic correctness")
        object.__setattr__(self, "truncation_reasons",
                           tuple(sorted({_enum(TruncationReason, r, 'truncation reason') for r in self.truncation_reasons},
                                  key=lambda r: r.value)))
        if self.completeness.exhaustive == self.truncated:
            raise GraphContractError("completeness.exhaustive must be the negation of truncated")

    @property
    def truncated(self) -> bool:
        return bool(self.truncation_reasons)

    @property
    def exact(self) -> bool:
        """The traversal was exhaustive within its (effective) bounds over the stored edges."""
        return not self.truncated

    @property
    def complete(self) -> bool:
        """The only flag that may back a statement of complete evidence. See :class:`Completeness`."""
        return self.completeness.complete

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "scope": self.scope.to_dict(), "snapshot_id": self.snapshot_id,
            "hits": [h.to_dict() for h in self.hits], "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges], "truncated": self.truncated,
            "truncation_reasons": [r.value for r in self.truncation_reasons], "exact": self.exact,
            "completeness": self.completeness.to_dict(),
            "effective": {"max_depth": self.effective.max_depth, "max_nodes": self.effective.max_nodes,
                          "timeout_ms": self.effective.timeout_ms},
            "clamped": list(self.clamped), "semantic_verification": self.semantic_verification,
        }
        if self.query_name:
            d["query_name"] = self.query_name
            d["parameters_digest"] = self.parameters_digest
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "TraversalResult":
        d = only_keys(data, required=("scope", "snapshot_id", "hits", "nodes", "edges", "truncated",
                                      "truncation_reasons", "exact", "completeness", "effective", "clamped",
                                      "semantic_verification"),
                      optional=("query_name", "parameters_digest"), ctx="traversal result")
        eff = only_keys(d["effective"], required=("max_depth", "max_nodes", "timeout_ms"), ctx="effective")
        scope = ScopeRef.from_dict(d["scope"])
        res = cls(scope, d["snapshot_id"], tuple(GraphHit.from_dict(h) for h in d["hits"]),
                  tuple(Node.from_dict(n) for n in d["nodes"]), tuple(Edge.from_dict(e) for e in d["edges"]),
                  tuple(d["truncation_reasons"]), Completeness.from_dict(d["completeness"]),
                  EffectiveBounds(eff["max_depth"], eff["max_nodes"], eff["timeout_ms"]), tuple(d["clamped"]),
                  d.get("query_name", ""), d.get("parameters_digest", ""), d["semantic_verification"])
        if d["truncated"] != res.truncated or d["exact"] != res.exact:
            raise GraphContractError("truncated/exact do not follow from truncation_reasons")
        return res


@dataclass(frozen=True)
class ExplainStep:
    edge: Edge
    from_ref: str
    to_ref: str


@dataclass(frozen=True)
class Explanation:
    """The edge chain behind a hit, each edge with its full provenance (source, version, span, extractor)."""

    hit: GraphHit
    steps: Tuple[ExplainStep, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {"hit": self.hit.to_dict(),
                "steps": [{"edge": s.edge.to_dict(), "from": s.from_ref, "to": s.to_ref} for s in self.steps]}


# ---------------------------------------------------------------- operation results
class DropStatus(str, enum.Enum):
    DROPPED = "dropped"
    DROP_FAILED = "drop_failed"
    SHARED = "shared"      # the underlying store is shared with another scope and was not removed
    NONE = "none"          # nothing existed


@dataclass(frozen=True)
class DeletionResult:
    """Outcome of ``drop`` (revocation) or ``expire`` (retention). Counts are of what was removed."""

    scope: ScopeRef
    status: DropStatus
    nodes_removed: int = 0
    edges_removed: int = 0
    coverage_removed: int = 0
    tombstones_kept: int = 0
    reason: str = ""


@dataclass(frozen=True)
class ScopeInfo:
    scope: ScopeRef
    created: bool
    retention: Optional[Retention] = None


@dataclass(frozen=True)
class ScopeStats:
    exists: bool
    nodes: int = 0
    disabled_nodes: int = 0
    edges: int = 0
    disabled_edges: int = 0
    coverage_records: int = 0
    tombstones: int = 0


@dataclass(frozen=True)
class CommitResult:
    nodes_added: int
    nodes_unchanged: int
    edges_added: int
    edges_unchanged: int
    coverage_changed: int
    snapshot_id: str


@dataclass(frozen=True)
class ActivationResult:
    activated: Tuple[str, ...]
    already_active: Tuple[str, ...]
    unknown: Tuple[str, ...]
    snapshot_id: str


@dataclass(frozen=True)
class ImportResult:
    pack_digest: str
    nodes_imported: int
    edges_imported: int
    already_present: int
    rejected: Tuple[Tuple[str, str], ...]   # (item id, reason)
    snapshot_id: str
    #: Ids (in the target scope) of every node and edge the pack contributed, for the review step.
    node_ids: Tuple[str, ...] = ()
    edge_ids: Tuple[str, ...] = ()
    #: Always ``"disabled"``: an import never activates anything.
    arrived_as: str = "disabled"


def traversable(edge: "Edge") -> bool:
    """An edge a query may follow: active, and not extracted by a model. A model's relationship becomes part of the graph only
    as the edge of the person who confirmed it (extractor kind ``human``); an active edge with a model extractor (a writer
    that bypassed this rule) is never walked by a closure, a neighbourhood, a snapshot or an export."""
    return edge.status is ItemStatus.ACTIVE and edge.provenance.extractor.kind is not ExtractorKind.MODEL
