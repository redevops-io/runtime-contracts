"""The ``x-contracts`` domain: how contractual documents, their facts and the changes made to them are represented
in the graph contracts.

Everything is ordinary ``aos.graph/v1`` nodes and edges in a scope. This module adds, additively:

* the ``x-contracts`` relation vocabulary, as an ``aos.graph-vocabulary/v1`` document
  (:data:`VOCABULARY_DOCUMENT`; open a provider with :func:`contracts_vocabulary`);
* a closed set of node types (:data:`NODE_TYPES`) with the :class:`~.typed_value.TypedValue` each may carry;
* the endpoint rule of every relation (:data:`EDGE_RULES`) and the provenance rule that family membership is
  grounded in the instrument's own text (:func:`check_edge`);
* ref conventions (:func:`instrument_ref`, :func:`family_ref`, :func:`slot_ref`, ...);
* the membership evidence kinds, of which a register listing corroborates and never establishes
  (:data:`ESTABLISHING_EVIDENCE`, :func:`membership_established`);
* :class:`ReaderScope` and :class:`CrossScopeRelation`: a relation between items of two scopes names the scopes it
  spans, and exists for a reader only when the reader may read every one of them.

Nothing here extracts, links or resolves. A rule extractor, a verifier and a resolver live in a runtime and write
or read these items; the checks here are structural and never claim that a relation is true.
"""
from __future__ import annotations

import enum
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Iterable, Mapping, Optional, Tuple

from ..canonical import content_hash
from ._util import only_keys, req_str
from .errors import GraphContractError
from .models import Edge, ExtractorKind, Node, ScopeRef
from .typed_value import TypedValue, ValueKind
from .vocabulary import Vocabulary

DOMAIN = "contracts"
PREFIX = "x-contracts."
READER_SCOPE_SCHEMA = "aos.reader-scope/v1"
CROSS_SCOPE_SCHEMA = "aos.graph-cross-scope-relation/v1"


class XContractsError(GraphContractError):
    """A node, edge or ref breaks an ``x-contracts`` rule."""


# ---------------------------------------------------------------------------------------------- relation types
INSTRUMENT_OF = "x-contracts.instrument_of"
PARTY_TO = "x-contracts.party_to"
PART_OF = "x-contracts.part_of"
ASSERTS = "x-contracts.asserts"
MADE_BY = "x-contracts.made_by"
CHANGES = "x-contracts.changes"
REFERS_TO = "x-contracts.refers_to"
EFFECTIVE = "x-contracts.effective"
COUNTS_FROM = "x-contracts.counts_from"
SATISFIES = "x-contracts.satisfies"
RANKS_HIGHER = "x-contracts.ranks_higher"
RANKS_LOWER = "x-contracts.ranks_lower"
GOVERNS = "x-contracts.governs"
LISTED_IN_REGISTER = "x-contracts.listed_in_register"


def _t(name: str, closure: bool, description: str) -> Dict[str, Any]:
    return {"name": name, "directionality": "directed", "transitive": False, "closure": closure,
            "description": description}


#: The ``x-contracts`` vocabulary document. ``closure`` marks the relations a context planner follows to be
#: dependency-complete for a slot; identity relations (membership, parties, parts, register listings) are not.
VOCABULARY_DOCUMENT: Mapping[str, Any] = {
    "schema": "aos.graph-vocabulary/v1",
    "domain": DOMAIN,
    "description": "Contract instruments, families, provisions, fact slots, assertions, changes, effects, "
                   "conditions and precedence rules.",
    "types": [
        _t(INSTRUMENT_OF, False, "instrument -> family: the instrument belongs to the contract family; grounded in "
                                 "the instrument's own text or a person's confirmation"),
        _t(PARTY_TO, False, "party -> family or instrument: the party is a contracting party"),
        _t(PART_OF, False, "provision -> instrument: the provision is part of the instrument"),
        _t(ASSERTS, True, "assertion -> slot: the assertion states the slot's value (its node value)"),
        _t(MADE_BY, True, "assertion or change -> provision: the provision makes the statement or the change"),
        _t(CHANGES, True, "change -> slot (set, relative, delete, setref), change (patch) or instrument "
                          "(revoke, restate)"),
        _t(REFERS_TO, True, "change (setref) -> slot: the changed slot takes its value from the referenced slot"),
        _t(EFFECTIVE, True, "effect -> change or instrument: when the change or instrument takes effect"),
        _t(COUNTS_FROM, True, "effect (after) -> condition or instrument: the event a period counts from"),
        _t(SATISFIES, True, "provision -> condition: the provision states that the condition was satisfied"),
        _t(RANKS_HIGHER, True, "precedence (ranked) -> instrument: the instrument that prevails"),
        _t(RANKS_LOWER, True, "precedence (ranked) -> instrument: the instrument that yields"),
        _t(GOVERNS, True, "precedence -> family: the family the precedence rule applies to"),
        _t(LISTED_IN_REGISTER, False, "provision of a register -> instrument: the register lists the instrument; "
                                      "corroborates membership, never establishes it"),
    ],
}

RELATION_TYPES: Tuple[str, ...] = tuple(t["name"] for t in VOCABULARY_DOCUMENT["types"])


def contracts_vocabulary(base: Optional[Vocabulary] = None) -> Vocabulary:
    """``base`` (default: the core vocabulary) extended with the ``x-contracts`` document."""
    return (base or Vocabulary.core()).extended(VOCABULARY_DOCUMENT)


def vocabulary_document_digest() -> str:
    """Digest of the vocabulary document alone; a consumer pins it."""
    return content_hash(VOCABULARY_DOCUMENT)


# ---------------------------------------------------------------------------------------------- node types
class ValueRule(str, enum.Enum):
    REQUIRED = "required"
    OPTIONAL = "optional"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class NodeTypeRule:
    """What a node of one type may carry. ``signed``: a negative quantity is allowed (only a relative change's
    delta is signed)."""

    node_type: str
    value: ValueRule
    kinds: FrozenSet[ValueKind] = frozenset(ValueKind)
    signed: bool = False

    @property
    def base(self) -> str:
        return self.node_type[len(PREFIX):].split(".", 1)[0]

    @property
    def subtype(self) -> str:
        parts = self.node_type[len(PREFIX):].split(".", 1)
        return parts[1] if len(parts) > 1 else ""

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"node_type": self.node_type, "value": self.value.value}
        if self.value is not ValueRule.FORBIDDEN:
            d["kinds"] = sorted(k.value for k in self.kinds)
            d["signed"] = self.signed
        return d


_ANY = frozenset(ValueKind)
_NUMERIC_DELTA = frozenset({ValueKind.MONEY, ValueKind.PERCENT, ValueKind.DURATION, ValueKind.COUNT})
INSTRUMENT_KINDS = ("base", "amendment", "restatement", "exhibit", "register", "notice", "other")
CHANGE_OPS = ("set", "relative", "delete", "setref", "patch", "revoke", "restate")
EFFECT_KINDS = ("on_signature", "on_date", "after", "later_of", "until", "retroactive")
PRECEDENCE_KINDS = ("ranked", "later_prevails", "earlier_prevails")


def _rules() -> Tuple[NodeTypeRule, ...]:
    f = ValueRule.FORBIDDEN
    out = [NodeTypeRule(f"{PREFIX}instrument.{k}", f) for k in INSTRUMENT_KINDS]
    out += [NodeTypeRule(f"{PREFIX}{b}", f) for b in ("family", "party", "provision", "term", "slot")]
    out.append(NodeTypeRule(f"{PREFIX}assertion", ValueRule.REQUIRED, _ANY))
    out += [
        NodeTypeRule(f"{PREFIX}change.set", ValueRule.REQUIRED, _ANY),
        NodeTypeRule(f"{PREFIX}change.relative", ValueRule.REQUIRED, _NUMERIC_DELTA, signed=True),
        NodeTypeRule(f"{PREFIX}change.delete", f),
        NodeTypeRule(f"{PREFIX}change.setref", ValueRule.OPTIONAL, frozenset({ValueKind.PERCENT})),
        NodeTypeRule(f"{PREFIX}change.patch", ValueRule.OPTIONAL, _ANY),
        NodeTypeRule(f"{PREFIX}change.revoke", f),
        NodeTypeRule(f"{PREFIX}change.restate", f),
    ]
    date_only = frozenset({ValueKind.DATE})
    out += [
        NodeTypeRule(f"{PREFIX}effect.on_signature", f),
        NodeTypeRule(f"{PREFIX}effect.on_date", ValueRule.REQUIRED, date_only),
        NodeTypeRule(f"{PREFIX}effect.after", ValueRule.REQUIRED, frozenset({ValueKind.DURATION})),
        NodeTypeRule(f"{PREFIX}effect.later_of", f),
        NodeTypeRule(f"{PREFIX}effect.until", ValueRule.REQUIRED, date_only),
        NodeTypeRule(f"{PREFIX}effect.retroactive", ValueRule.REQUIRED, date_only),
        NodeTypeRule(f"{PREFIX}condition", ValueRule.OPTIONAL, date_only),
    ]
    out += [NodeTypeRule(f"{PREFIX}precedence.{k}", f) for k in PRECEDENCE_KINDS]
    return tuple(out)


#: Every node type of the domain, closed. A node of another ``x-contracts.*`` type is refused by
#: :func:`check_node`.
NODE_TYPES: Mapping[str, NodeTypeRule] = {r.node_type: r for r in _rules()}


def base_type(node_type: str) -> str:
    """``x-contracts.change.set`` -> ``change``. Raises for a type that is not in :data:`NODE_TYPES`."""
    rule = NODE_TYPES.get(node_type)
    if rule is None:
        raise XContractsError(f"{node_type!r} is not an x-contracts node type")
    return rule.base


def _negative(v: TypedValue) -> bool:
    if v.kind is ValueKind.MONEY:
        return v.amount_minor < 0
    if v.kind in (ValueKind.DURATION, ValueKind.PERCENT):
        return v.amount.startswith("-")
    if v.kind is ValueKind.COUNT:
        return v.n < 0
    if v.kind is ValueKind.RATE:
        return _negative(v.quantity)
    return False


def check_node(node: Node) -> NodeTypeRule:
    """Refuse a node whose type is not declared, or whose value breaks its type's rule. Returns the rule."""
    if not isinstance(node, Node):
        raise XContractsError("check_node takes a Node")
    rule = NODE_TYPES.get(node.node_type)
    if rule is None:
        raise XContractsError(f"{node.node_type!r} is not an x-contracts node type")
    v = node.value
    if rule.value is ValueRule.FORBIDDEN and v is not None:
        raise XContractsError(f"a {node.node_type} node carries no value")
    if rule.value is ValueRule.REQUIRED and v is None:
        raise XContractsError(f"a {node.node_type} node needs a value (an unparsed value is a 'text' value)")
    if v is not None:
        if v.kind not in rule.kinds:
            raise XContractsError(f"a {node.node_type} node cannot carry a {v.kind.value} value")
        if not rule.signed and _negative(v):
            raise XContractsError(f"a {node.node_type} node carries a non-negative value; only a relative "
                                  "change states a signed delta")
    return rule


# ---------------------------------------------------------------------------------------------- edge rules
@dataclass(frozen=True)
class EdgeRule:
    """Which node types a relation may connect, by base type and, where it matters, by subtype."""

    relation_type: str
    src: FrozenSet[str]
    dst: FrozenSet[str]
    src_subtypes: FrozenSet[str] = frozenset()   # empty: any subtype of the allowed bases
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"relation_type": self.relation_type, "src": sorted(self.src), "dst": sorted(self.dst)}
        if self.src_subtypes:
            d["src_subtypes"] = sorted(self.src_subtypes)
        return d


def _r(rel: str, src: Iterable[str], dst: Iterable[str], subtypes: Iterable[str] = ()) -> EdgeRule:
    return EdgeRule(rel, frozenset(src), frozenset(dst), frozenset(subtypes))


#: The endpoint rule of every ``x-contracts`` relation and of the core relations used with ``x-contracts`` nodes.
#: ``core.supersedes`` and ``core.conflicts_with`` are written by a resolver for a materialized view, never by an
#: extractor; ``core.unknown`` records an ambiguous target and is never part of a closure.
EDGE_RULES: Mapping[str, EdgeRule] = {r.relation_type: r for r in (
    _r(INSTRUMENT_OF, ["instrument"], ["family"]),
    _r(PARTY_TO, ["party"], ["family", "instrument"]),
    _r(PART_OF, ["provision"], ["instrument"]),
    _r(ASSERTS, ["assertion"], ["slot"]),
    _r(MADE_BY, ["assertion", "change"], ["provision"]),
    _r(CHANGES, ["change"], ["slot", "change", "instrument"]),
    _r(REFERS_TO, ["change"], ["slot"], ["setref"]),
    _r(EFFECTIVE, ["effect"], ["change", "instrument"]),
    _r(COUNTS_FROM, ["effect"], ["condition", "instrument"], ["after"]),
    _r(SATISFIES, ["provision"], ["condition"]),
    _r(RANKS_HIGHER, ["precedence"], ["instrument"], ["ranked"]),
    _r(RANKS_LOWER, ["precedence"], ["instrument"], ["ranked"]),
    _r(GOVERNS, ["precedence"], ["family"]),
    _r(LISTED_IN_REGISTER, ["provision"], ["instrument"]),
    _r("core.defines", ["provision"], ["term"]),
    _r("core.derived_from", ["slot"], ["slot"]),
    _r("core.uses_defined_term", ["provision", "assertion", "change"], ["term"]),
    _r("core.condition_of", ["condition"], ["change", "effect", "instrument"]),
    _r("core.supersedes", ["assertion", "change"], ["assertion", "change"]),
    _r("core.conflicts_with", ["change", "assertion"], ["change", "assertion"]),
    _r("core.unknown", ["change", "instrument", "assertion"], ["slot", "family", "provision", "change", "instrument"]),
)}

#: The orientation of every relation a closure over ``x-contracts`` follows, for a dependency map ("forward": the source
#: depends on the target; "reverse": the target depends on the source). A slot needs its statements, its changes and what
#: they refer to, when they take effect and the events they count from, the precedence rules ranking its instruments, and the
#: slots it is derived from: a change to an input of a derived figure reaches the figure through ``core.derived_from``.
CLOSURE_ORIENTATION: Mapping[str, str] = {
    ASSERTS: "reverse",            # the slot needs the assertion that states it
    MADE_BY: "forward",            # the assertion or change needs the provision that makes it
    CHANGES: "reverse",            # the changed slot, change or instrument needs the change
    REFERS_TO: "forward",          # a set-by-reference change needs the slot it takes its value from
    EFFECTIVE: "reverse",          # the change or instrument needs the effect that says when it applies
    COUNTS_FROM: "forward",        # an effect needs the event it counts from
    SATISFIES: "reverse",          # a condition needs the provision that states it was satisfied
    RANKS_HIGHER: "reverse",       # the ranked instrument needs the precedence rule
    RANKS_LOWER: "reverse",
    GOVERNS: "reverse",            # the family needs its precedence rules
    "core.derived_from": "forward",  # a derived slot needs the slots it is computed from
}

#: Relations whose endpoints are unordered (stored with sorted endpoints by the vocabulary).
SYMMETRIC_RELATIONS: FrozenSet[str] = frozenset({"core.conflicts_with"})

#: The target base type each change operation must point ``x-contracts.changes`` at.
CHANGE_TARGETS: Mapping[str, str] = {"set": "slot", "relative": "slot", "delete": "slot", "setref": "slot",
                                     "patch": "change", "revoke": "instrument", "restate": "instrument"}


def check_edge(edge: Edge, src: Node, dst: Node) -> EdgeRule:
    """Refuse an edge that connects the wrong node types, or a membership claim that is not grounded in the
    instrument's own text.

    Membership (``x-contracts.instrument_of``) is grounded by a span of the instrument itself: its
    ``provenance.source_id`` and ``source_version`` must be the registration and content digest the instrument
    ref names (:func:`instrument_ref`), unless a person confirmed it (``extractor.kind == human``). A register
    document is a different document, so it can only write ``x-contracts.listed_in_register``, which
    corroborates and never establishes membership."""
    if not isinstance(edge, Edge) or not isinstance(src, Node) or not isinstance(dst, Node):
        raise XContractsError("check_edge takes an Edge and its two Nodes")
    rule = EDGE_RULES.get(edge.relation_type)
    if rule is None:
        raise XContractsError(f"{edge.relation_type!r} is not used with x-contracts nodes")
    if (edge.src, edge.dst) != (src.ref, dst.ref):
        if edge.relation_type in SYMMETRIC_RELATIONS and (edge.src, edge.dst) == (dst.ref, src.ref):
            src, dst = dst, src
        else:
            raise XContractsError("src and dst must be the edge's source and destination nodes, in that order")
    s_rule, d_rule = check_node(src), check_node(dst)
    if s_rule.base not in rule.src or d_rule.base not in rule.dst:
        raise XContractsError(f"{edge.relation_type} connects {sorted(rule.src)} -> {sorted(rule.dst)}, "
                              f"not {s_rule.base} -> {d_rule.base}")
    if rule.src_subtypes and s_rule.subtype not in rule.src_subtypes:
        raise XContractsError(f"{edge.relation_type} starts at a {sorted(rule.src_subtypes)} "
                              f"{s_rule.base}, not {s_rule.subtype}")
    if edge.relation_type == CHANGES and CHANGE_TARGETS[s_rule.subtype] != d_rule.base:
        raise XContractsError(f"a {s_rule.subtype} change points at a {CHANGE_TARGETS[s_rule.subtype]}, "
                              f"not a {d_rule.base}")
    if edge.relation_type == INSTRUMENT_OF and edge.provenance.extractor.kind is not ExtractorKind.HUMAN:
        reg, _path, sha = parse_instrument_ref(src.ref)
        p = edge.provenance
        if p.source_id != reg or p.source_version != sha:
            raise XContractsError(
                "family membership must be grounded in the instrument's own text (or confirmed by a person); a "
                "register or any other document corroborates with x-contracts.listed_in_register and never "
                "establishes membership")
    return rule


# ---------------------------------------------------------------------------------------------- membership
class MembershipEvidence(str, enum.Enum):
    RECITAL = "recital"                        # a recital names the base: title and date, or a reference resolving to exactly one base
    HEADING = "heading"                        # the heading names the base ("AMENDMENT No. 1 TO …"): resolving to exactly one base
    CONTRACT_ID = "contract_id"                # the instrument carries the base's contract identifier
    HUMAN_CONFIRMATION = "human_confirmation"  # a person confirmed the membership
    REGISTER_LISTING = "register_listing"      # a register document lists the instrument


#: Evidence kinds that can establish membership on their own (with consistent parties).
ESTABLISHING_EVIDENCE: FrozenSet[MembershipEvidence] = frozenset({
    MembershipEvidence.RECITAL, MembershipEvidence.HEADING, MembershipEvidence.CONTRACT_ID,
    MembershipEvidence.HUMAN_CONFIRMATION})
#: Evidence kinds that may only corroborate.
CORROBORATING_ONLY_EVIDENCE: FrozenSet[MembershipEvidence] = frozenset({MembershipEvidence.REGISTER_LISTING})


def membership_established(kinds: Iterable[Any]) -> bool:
    """True iff at least one evidence kind can establish membership. A register listing alone never does."""
    return any(MembershipEvidence(k) in ESTABLISHING_EVIDENCE for k in kinds)


# ---------------------------------------------------------------------------------------------- refs
_INSTRUMENT_REF = re.compile(r"^reg:(?P<reg>[^/\s]+)/(?P<path>[^\s@][^@]*)@(?P<sha>[0-9a-f]{64})$")


def normalize_key(text: str) -> str:
    """A slot key or term as matched: NFC, case-folded, quotes dropped, whitespace collapsed to one space."""
    if not isinstance(text, str):
        raise XContractsError("a key must be a string")
    t = unicodedata.normalize("NFC", text).casefold()
    t = re.sub(r"[\"'‘’“”]", "", t)
    t = " ".join(t.split())
    if not t:
        raise XContractsError("a key must not be empty")
    return t


def instrument_ref(registration_id: str, path: str, content_sha256: str) -> str:
    """``reg:<registration_id>/<path>@<content_sha256>``: one version of one document. A new version is a new ref."""
    ref = f"reg:{registration_id}/{path}@{content_sha256}"
    parse_instrument_ref(ref)
    return req_str(ref, "instrument ref")


def parse_instrument_ref(ref: str) -> Tuple[str, str, str]:
    """``(registration_id, path, content_sha256)`` of an instrument ref; raises for anything else."""
    m = _INSTRUMENT_REF.match(ref) if isinstance(ref, str) else None
    if not m:
        raise XContractsError(f"{ref!r} is not an instrument ref 'reg:<registration>/<path>@<sha256 hex>'")
    return m.group("reg"), m.group("path"), m.group("sha")


def family_ref(base_instrument: str, parties: Iterable[str], base_date: str) -> str:
    """``fam:<digest>`` of the base instrument, its normalised parties and its date. Two families with equal values
    but different bases or parties are different families."""
    parse_instrument_ref(base_instrument)
    ps = sorted({normalize_key(p) for p in parties})
    if not ps:
        raise XContractsError("a family names at least one party")
    TypedValue.of_date(base_date, raw=base_date)   # validates YYYY-MM-DD
    digest = content_hash({"base": base_instrument, "parties": ps, "date": base_date})
    return f"fam:{digest.split(':', 1)[1]}"


def party_ref(legal_name: str) -> str:
    return f"party:{normalize_key(legal_name)}"


def slot_ref(family: str, key: str) -> str:
    """``<family>#slot:<key>``: slot identity is the family plus the term or caption, never the value."""
    return f"{family}#slot:{normalize_key(key)}"


def term_ref(family: str, term: str) -> str:
    return f"{family}#term:{normalize_key(term)}"


def provision_ref(instrument: str, clause: str) -> str:
    parse_instrument_ref(instrument)
    return f"{instrument}#{req_str(clause, 'clause', max_len=100)}"


# ---------------------------------------------------------------------------------------------- scopes
@dataclass(frozen=True)
class ReaderScope:
    """The set of scopes one reader (a person, or an agent) may read. Facts are resolved over exactly this set;
    ``digest`` names it."""

    scopes: Tuple[ScopeRef, ...]

    def __post_init__(self) -> None:
        if isinstance(self.scopes, ScopeRef) or not all(isinstance(s, ScopeRef) for s in self.scopes):
            raise XContractsError("a reader scope is a sequence of ScopeRef")
        uniq = {s.key(): s for s in self.scopes}
        if not uniq:
            raise XContractsError("a reader scope names at least one scope")
        if len({s.tenant for s in uniq.values()}) != 1:
            raise XContractsError("a reader scope never spans tenants")
        object.__setattr__(self, "scopes", tuple(uniq[k] for k in sorted(uniq)))

    def canonical_form(self) -> Dict[str, Any]:
        return {"schema": READER_SCOPE_SCHEMA, "scopes": [s.canonical_form() for s in self.scopes]}

    @property
    def digest(self) -> str:
        return content_hash(self.canonical_form())

    def contains(self, scope: ScopeRef) -> bool:
        """Membership by scope identity (the NFC-normalised key), the same rule that deduplicates the scopes."""
        if not isinstance(scope, ScopeRef):
            return False
        key = scope.key()
        return any(s.key() == key for s in self.scopes)

    def to_dict(self) -> Dict[str, Any]:
        return {"digest": self.digest, "scopes": [s.to_dict() for s in self.scopes]}

    @classmethod
    def from_dict(cls, data: Any) -> "ReaderScope":
        d = only_keys(data, required=("digest", "scopes"), ctx="reader scope")
        rs = cls(tuple(ScopeRef.from_dict(s) for s in d["scopes"]))
        if rs.digest != d["digest"]:
            raise XContractsError("reader scope digest does not match its scopes")
        return rs


@dataclass(frozen=True)
class CrossScopeRelation:
    """A relation whose endpoints live in different scopes (an amendment registered in one folder of a contract
    registered in another). It names every scope it spans; it exists for a reader only if the reader may read
    all of them and the scope the edge itself was recorded in (:meth:`admissible_for`). Its id covers the spans, so the same edge spanning other scopes is a
    different relation."""

    edge: Edge
    spans: Tuple[ScopeRef, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.edge, Edge):
            raise XContractsError("a cross-scope relation wraps an Edge")
        if isinstance(self.spans, ScopeRef) or not all(isinstance(s, ScopeRef) for s in self.spans):
            raise XContractsError("spans is a sequence of ScopeRef")
        uniq = {s.key(): s for s in self.spans}
        if len(uniq) < 2:
            raise XContractsError("a cross-scope relation spans at least two distinct scopes")
        if len({s.tenant for s in uniq.values()}) != 1:
            raise XContractsError("a relation never spans tenants")
        object.__setattr__(self, "spans", tuple(uniq[k] for k in sorted(uniq)))

    def canonical_form(self) -> Dict[str, Any]:
        return {"schema": CROSS_SCOPE_SCHEMA, "edge": self.edge.id,
                "spans": [s.canonical_form() for s in self.spans]}

    @property
    def id(self) -> str:
        return content_hash(self.canonical_form())

    @property
    def recorded_in(self) -> ScopeRef:
        """The scope the edge (and its provenance: source, span, quote digest) was recorded in."""
        return self.edge.provenance.scope

    def admissible_for(self, reader: ReaderScope) -> bool:
        """True only if the reader may read every spanned scope **and** the scope the edge was recorded in."""
        return reader.contains(self.recorded_in) and all(reader.contains(s) for s in self.spans)

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "edge": self.edge.to_dict(), "spans": [s.to_dict() for s in self.spans]}

    @classmethod
    def from_dict(cls, data: Any) -> "CrossScopeRelation":
        d = only_keys(data, required=("id", "edge", "spans"), ctx="cross-scope relation")
        rel = cls(Edge.from_dict(d["edge"]), tuple(ScopeRef.from_dict(s) for s in d["spans"]))
        if rel.id != d["id"]:
            raise XContractsError("cross-scope relation id does not match its content")
        return rel
