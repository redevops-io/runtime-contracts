"""``ResolvedFact`` and ``ResolvedContext``: what a resolver says about a contract fact, and the one contract every
answer-producing consumer renders from.

A *fact* is the value of one slot (family + defined term or caption) as of one date, over one reader's scopes and
one graph snapshot. Its :class:`FactStatus` decides what may be shown:

=============  ==========================  ======================================================================
status         value presented as current  what is shown
=============  ==========================  ======================================================================
``in_force``   yes                         the value, with its controlling evidence and chain
``deleted``    yes ("none")                the deleting evidence; no value applies
``superseded`` no                          labelled evidence: what was replaced, by what, from when
``conditional`` no                         the candidate values and the condition whose state is not stated
``conflicted`` no                          the candidate values; nothing stated decides between them
``unresolved`` no                          labelled evidence of a change whose target cannot be told
``not_stated`` no                          plain evidence, labelled as not a checked answer
``incomplete`` no                          nothing of the slot: its lines are withheld, with the reason
=============  ==========================  ======================================================================

Only ``in_force`` (and ``deleted``, whose value is ``none``) carries a value. ``conditional``, ``conflicted`` and
``unresolved`` withhold the value and expose the evidence with its status. An explicit order-of-precedence clause
may resolve a conflict, and only when the clause is deterministically verified (``verified_rule`` or
``verified_human``); the fact then names it in ``basis``.

The constructors enforce these rules: a fact that would present a value it may not present cannot be built.
Every evidence item carries its provenance (scope, source, version, content hash, span, extractor) and its
verification state; a ``proposed`` item never controls an in-force value, and a ``refuted`` item is never part of
a fact. Everything is bound to one ``snapshot_id`` and one :class:`~.x_contracts.ReaderScope`.
"""
from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from datetime import date as _date
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

from ..canonical import content_hash
from ._util import only_keys, req_hash, req_str
from .errors import GraphContractError
from .models import Completeness, EvidenceSpan, Extractor, ExtractorKind, ScopeRef
from .typed_value import Comparison, TypedValue, ValueKind, compare
from .x_contracts import CHANGE_OPS, ESTABLISHING_EVIDENCE, MembershipEvidence, ReaderScope, normalize_key

FACT_SCHEMA = "aos.resolved-fact/v1"
CONTEXT_SCHEMA = "aos.resolved-context/v1"


class ResolvedFactError(GraphContractError):
    """A resolved fact or context breaks a status, provenance or scope rule."""


class FactStatus(str, enum.Enum):
    IN_FORCE = "in_force"
    SUPERSEDED = "superseded"
    CONDITIONAL = "conditional"
    CONFLICTED = "conflicted"
    UNRESOLVED = "unresolved"
    DELETED = "deleted"
    INCOMPLETE = "incomplete"
    NOT_STATED = "not_stated"


class VerificationState(str, enum.Enum):
    VERIFIED_RULE = "verified_rule"    # a rule extractor's item that passed the deterministic verifier
    VERIFIED_HUMAN = "verified_human"  # confirmed by a person
    PROPOSED = "proposed"              # a model or heuristic item the verifier has not passed
    REFUTED = "refuted"                # the verifier failed; never part of a fact


VERIFIED: FrozenSet[VerificationState] = frozenset({VerificationState.VERIFIED_RULE, VerificationState.VERIFIED_HUMAN})


class EvidenceRole(str, enum.Enum):
    CONTROLLING = "controlling"    # makes the fact what it is (in_force or deleted)
    SUPERSEDED = "superseded"      # an earlier statement or change the controlling evidence replaced
    CANDIDATE = "candidate"        # one side of a conditional, conflicted or unresolved fact
    CONDITION = "condition"        # a condition, or a statement that it was satisfied
    EFFECT = "effect"              # when a change applies
    PRECEDENCE = "precedence"      # an order-of-precedence clause
    DEFINITION = "definition"      # the definition of a term the slot uses
    MEMBERSHIP = "membership"      # evidence that an instrument belongs to the family
    CONTEXT = "context"            # a passage about the slot with no parsed statement


class EvidenceKind(str, enum.Enum):
    DEFINITION = "definition"
    CLAUSE = "clause"
    RESTATEMENT = "restatement"            # order form, schedule, summary, recital restating a value
    CHANGE = "change"
    EFFECT = "effect"
    CONDITION = "condition"
    SATISFACTION = "satisfaction"
    PRECEDENCE_CLAUSE = "precedence_clause"
    RECITAL = "recital"
    HEADING = "heading"
    CONTRACT_ID = "contract_id"
    REGISTER_LISTING = "register_listing"
    HUMAN_CONFIRMATION = "human_confirmation"
    PASSAGE = "passage"


#: Membership evidence kinds, by evidence kind (a register listing corroborates only).
_MEMBERSHIP_KIND: Mapping[EvidenceKind, MembershipEvidence] = {
    EvidenceKind.RECITAL: MembershipEvidence.RECITAL, EvidenceKind.HEADING: MembershipEvidence.HEADING,
    EvidenceKind.CONTRACT_ID: MembershipEvidence.CONTRACT_ID,
    EvidenceKind.HUMAN_CONFIRMATION: MembershipEvidence.HUMAN_CONFIRMATION,
    EvidenceKind.REGISTER_LISTING: MembershipEvidence.REGISTER_LISTING,
}


class ConditionState(str, enum.Enum):
    MET = "met"
    UNMET = "unmet"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "n/a"


class BasisKind(str, enum.Enum):
    SOLE_STATEMENT = "sole_statement"            # one verified statement and no change
    LATER_EFFECTIVE = "later_effective"          # the change effective later replaces the earlier
    PRECEDENCE_CLAUSE = "precedence_clause"      # a verified order-of-precedence clause decides (ref names it)
    PATCH = "patch"                              # a change of a change
    RELATIVE_CHANGE = "relative_change"          # a +/- change applied to the earlier value
    SETREF = "setref"                            # the value is taken from another slot
    RESTATEMENT = "restatement"                  # an instrument restates the family
    REVOCATION = "revocation"                    # an instrument was revoked
    DELETION = "deletion"                        # the provision was deleted
    CONDITION_MET = "condition_met"
    CONDITION_UNMET = "condition_unmet"
    CONDITION_UNKNOWN = "condition_unknown"
    SAME_DAY_CONFLICT = "same_day_conflict"
    AMBIGUOUS_TARGET = "ambiguous_target"
    PROPOSED_ONLY = "proposed_only"
    PARTIAL_COVERAGE = "partial_coverage"
    MEMBERSHIP_NOT_ESTABLISHED = "membership_not_established"
    REPLACED_WITHOUT_VALUE = "replaced_without_value"
    NO_STATEMENT = "no_statement"


class Uncertainty(str, enum.Enum):
    CONDITION_STATE_UNKNOWN = "condition_state_unknown"
    CONFLICTING_CHANGES = "conflicting_changes"
    AMBIGUOUS_TARGET = "ambiguous_target"
    PROPOSED_ONLY = "proposed_only"
    PARTIAL_COVERAGE = "partial_coverage"
    INSTRUMENT_NAMED_NOT_PRESENT = "instrument_named_not_present"
    UNPARSED_VALUE = "unparsed_value"
    MEMBERSHIP_CORROBORATED_ONLY = "membership_corroborated_only"
    OUTSIDE_READER_SCOPE = "outside_reader_scope"


_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def _req_date(value: Any, name: str, *, allow_empty: bool = False) -> str:
    if value == "" and allow_empty:
        return ""
    m = _DATE.match(value) if isinstance(value, str) else None
    if not m:
        raise ResolvedFactError(f"{name} must be a date YYYY-MM-DD, got {value!r}")
    try:
        _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise ResolvedFactError(f"{name} is not a calendar date: {value!r}") from None
    return value


def _enum(cls: Any, value: Any, name: str) -> Any:
    try:
        return cls(value)
    except ValueError:
        raise ResolvedFactError(f"{name} must be one of {[m.value for m in cls]}, got {value!r}") from None


def _value_dict(v: Optional[TypedValue]) -> Optional[Dict[str, Any]]:
    return None if v is None else v.to_dict()


def _value_from(d: Any) -> Optional[TypedValue]:
    return None if d is None else TypedValue.from_dict(d)


# ---------------------------------------------------------------------------------------------- parts
@dataclass(frozen=True)
class SlotRef:
    """The fact being resolved: a family and a slot key (defined term or caption), never a value."""

    family: str
    key: str
    label: str
    term: str = ""

    def __post_init__(self) -> None:
        req_str(self.family, "slot.family")
        object.__setattr__(self, "key", normalize_key(req_str(self.key, "slot.key")))
        req_str(self.label, "slot.label", max_len=500)
        req_str(self.term, "slot.term", allow_empty=True)

    @property
    def ref(self) -> str:
        return f"{self.family}#slot:{self.key}"

    def to_dict(self) -> Dict[str, Any]:
        d = {"family": self.family, "key": self.key, "label": self.label}
        if self.term:
            d["term"] = self.term
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "SlotRef":
        d = only_keys(data, required=("family", "key", "label"), optional=("term",), ctx="slot")
        return cls(d["family"], d["key"], d["label"], d.get("term", ""))


@dataclass(frozen=True)
class EvidenceItem:
    """One labelled piece of evidence: a graph item (``ref``) with its provenance, its role in the fact, the status
    it is rendered with, and its verification state. ``value`` is the value stated at this span (shown labelled,
    never as current unless the item controls an in-force fact)."""

    ref: str
    role: EvidenceRole
    status: FactStatus
    kind: EvidenceKind
    scope: ScopeRef
    source_id: str
    source_version: str
    content_hash: str
    span: EvidenceSpan
    extractor: Extractor
    verification: VerificationState
    value: Optional[TypedValue] = None
    effective_from: str = ""
    superseded_by: str = ""

    def __post_init__(self) -> None:
        req_str(self.ref, "evidence.ref")
        for n, cls in (("role", EvidenceRole), ("status", FactStatus), ("kind", EvidenceKind),
                       ("verification", VerificationState)):
            object.__setattr__(self, n, _enum(cls, getattr(self, n), f"evidence.{n}"))
        if not isinstance(self.scope, ScopeRef):
            raise ResolvedFactError("evidence.scope is required")
        req_str(self.source_id, "evidence.source_id")
        req_str(self.source_version, "evidence.source_version", max_len=200)
        req_hash(self.content_hash, "evidence.content_hash")
        if not isinstance(self.span, EvidenceSpan) or not isinstance(self.extractor, Extractor):
            raise ResolvedFactError("evidence needs its span and extractor")
        if self.value is not None and not isinstance(self.value, TypedValue):
            raise ResolvedFactError("evidence.value must be a TypedValue")
        _req_date(self.effective_from, "evidence.effective_from", allow_empty=True)
        req_str(self.superseded_by, "evidence.superseded_by", allow_empty=True)
        if self.verification is VerificationState.REFUTED:
            raise ResolvedFactError("a refuted item is kept for audit and is never part of a fact")
        if self.verification is VerificationState.VERIFIED_RULE and self.extractor.kind is not ExtractorKind.RULE:
            raise ResolvedFactError("verified_rule needs a rule extractor; a model item is verified by a person")
        if self.role is EvidenceRole.CONTROLLING and self.verification not in VERIFIED:
            raise ResolvedFactError("a proposed item never controls a fact")
        if self.status is FactStatus.SUPERSEDED and not self.superseded_by:
            raise ResolvedFactError("a superseded item names what superseded it")
        if self.role is EvidenceRole.MEMBERSHIP and self.kind not in _MEMBERSHIP_KIND:
            raise ResolvedFactError(f"membership evidence is one of {sorted(k.value for k in _MEMBERSHIP_KIND)}")

    @property
    def membership_kind(self) -> Optional[MembershipEvidence]:
        return _MEMBERSHIP_KIND.get(self.kind) if self.role is EvidenceRole.MEMBERSHIP else None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "ref": self.ref, "role": self.role.value, "status": self.status.value, "kind": self.kind.value,
            "scope": self.scope.to_dict(), "source_id": self.source_id, "source_version": self.source_version,
            "content_hash": self.content_hash, "span": self.span.to_dict(), "extractor": self.extractor.to_dict(),
            "verification": self.verification.value}
        if self.value is not None:
            d["value"] = self.value.to_dict()
        if self.effective_from:
            d["effective_from"] = self.effective_from
        if self.superseded_by:
            d["superseded_by"] = self.superseded_by
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "EvidenceItem":
        d = only_keys(data, required=("ref", "role", "status", "kind", "scope", "source_id", "source_version",
                                      "content_hash", "span", "extractor", "verification"),
                      optional=("value", "effective_from", "superseded_by"), ctx="evidence")
        return cls(d["ref"], d["role"], d["status"], d["kind"], ScopeRef.from_dict(d["scope"]), d["source_id"],
                   d["source_version"], d["content_hash"], EvidenceSpan.from_dict(d["span"]),
                   Extractor.from_dict(d["extractor"]), d["verification"], _value_from(d.get("value")),
                   d.get("effective_from", ""), d.get("superseded_by", ""))


@dataclass(frozen=True)
class ChainStep:
    """One change in the order it was applied. ``spans`` names the scopes the change and its target live in (two
    when the change is registered in another folder than what it changes)."""

    change: str
    op: str
    verification: VerificationState
    spans: Tuple[ScopeRef, ...]
    effective_from: str = ""
    condition_state: ConditionState = ConditionState.NOT_APPLICABLE
    precedence: str = ""

    def __post_init__(self) -> None:
        req_str(self.change, "chain.change")
        if self.op not in CHANGE_OPS:
            raise ResolvedFactError(f"chain.op must be one of {list(CHANGE_OPS)}, got {self.op!r}")
        object.__setattr__(self, "verification", _enum(VerificationState, self.verification, "chain.verification"))
        if self.verification is VerificationState.REFUTED:
            raise ResolvedFactError("a refuted change is never part of a chain")
        object.__setattr__(self, "condition_state", _enum(ConditionState, self.condition_state,
                                                          "chain.condition_state"))
        spans = (self.spans,) if isinstance(self.spans, ScopeRef) else tuple(self.spans)
        if not spans or not all(isinstance(s, ScopeRef) for s in spans):
            raise ResolvedFactError("chain.spans names at least one scope")
        uniq = {s.key(): s for s in spans}
        object.__setattr__(self, "spans", tuple(uniq[k] for k in sorted(uniq)))
        _req_date(self.effective_from, "chain.effective_from", allow_empty=True)
        req_str(self.precedence, "chain.precedence", allow_empty=True)

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"change": self.change, "op": self.op, "verification": self.verification.value,
                             "spans": [s.to_dict() for s in self.spans],
                             "condition_state": self.condition_state.value}
        if self.effective_from:
            d["effective_from"] = self.effective_from
        if self.precedence:
            d["precedence"] = self.precedence
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "ChainStep":
        d = only_keys(data, required=("change", "op", "verification", "spans", "condition_state"),
                      optional=("effective_from", "precedence"), ctx="chain step")
        return cls(d["change"], d["op"], d["verification"], tuple(ScopeRef.from_dict(s) for s in d["spans"]),
                   d.get("effective_from", ""), d["condition_state"], d.get("precedence", ""))


@dataclass(frozen=True)
class ResolutionBasis:
    """Why the fact has its status: ``later_effective``, ``precedence_clause`` (``ref`` = the clause), ...."""

    kind: BasisKind
    ref: str = ""
    detail: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", _enum(BasisKind, self.kind, "basis.kind"))
        req_str(self.ref, "basis.ref", allow_empty=True)
        req_str(self.detail, "basis.detail", max_len=500, allow_empty=True)
        if self.kind is BasisKind.PRECEDENCE_CLAUSE and not self.ref:
            raise ResolvedFactError("a precedence basis names the precedence clause")

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"kind": self.kind.value}
        if self.ref:
            d["ref"] = self.ref
        if self.detail:
            d["detail"] = self.detail
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "ResolutionBasis":
        d = only_keys(data, required=("kind",), optional=("ref", "detail"), ctx="basis")
        return cls(d["kind"], d.get("ref", ""), d.get("detail", ""))


@dataclass(frozen=True)
class Alternative:
    """A candidate value of a fact that withholds its value: before/after a condition, or one side of a conflict."""

    refs: Tuple[str, ...]
    basis: BasisKind
    value: Optional[TypedValue] = None
    applies_from: str = ""

    def __post_init__(self) -> None:
        refs = (self.refs,) if isinstance(self.refs, str) else tuple(self.refs)
        if not refs:
            raise ResolvedFactError("an alternative names the evidence it comes from")
        for r in refs:
            req_str(r, "alternative.ref")
        object.__setattr__(self, "refs", tuple(sorted(set(refs))))
        object.__setattr__(self, "basis", _enum(BasisKind, self.basis, "alternative.basis"))
        if self.value is not None and not isinstance(self.value, TypedValue):
            raise ResolvedFactError("alternative.value must be a TypedValue")
        _req_date(self.applies_from, "alternative.applies_from", allow_empty=True)

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"refs": list(self.refs), "basis": self.basis.value}
        if self.value is not None:
            d["value"] = self.value.to_dict()
        if self.applies_from:
            d["applies_from"] = self.applies_from
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "Alternative":
        d = only_keys(data, required=("refs", "basis"), optional=("value", "applies_from"), ctx="alternative")
        return cls(tuple(d["refs"]), d["basis"], _value_from(d.get("value")), d.get("applies_from", ""))


# ---------------------------------------------------------------------------------------------- rendering
@dataclass(frozen=True)
class RenderRule:
    """The normative rendering obligation of one status. ``label`` is the meaning a consumer must convey (its
    wording may differ; its content may not)."""

    status: FactStatus
    may_show_lines: bool
    may_present_value_as_current: bool
    shows: str          # value | candidates | evidence | nothing
    label: str

    def to_dict(self) -> Dict[str, Any]:
        return {"status": self.status.value, "may_show_lines": self.may_show_lines,
                "may_present_value_as_current": self.may_present_value_as_current, "shows": self.shows,
                "label": self.label}


RENDERING: Mapping[FactStatus, RenderRule] = {r.status: r for r in (
    RenderRule(FactStatus.IN_FORCE, True, True, "value",
               "in force as of {as_of}: {value} (from {controlling}); the chain is listed"),
    RenderRule(FactStatus.DELETED, True, True, "value",
               "deleted by {controlling} from {effective_from}; no value applies"),
    RenderRule(FactStatus.SUPERSEDED, True, False, "evidence",
               "replaced by {superseded_by} from {effective_from}; no current value is stated"),
    RenderRule(FactStatus.CONDITIONAL, True, False, "candidates",
               "{new} applies from {condition}; whether {condition} happened is not stated in the documents"),
    RenderRule(FactStatus.CONFLICTED, True, False, "candidates",
               "documents change this differently and nothing in them says which prevails"),
    RenderRule(FactStatus.UNRESOLVED, True, False, "evidence",
               "a change in {source} may apply to this; which provision it changes cannot be told"),
    RenderRule(FactStatus.NOT_STATED, True, False, "evidence",
               "closest passages, not a checked answer"),
    RenderRule(FactStatus.INCOMPLETE, False, False, "nothing",
               "withheld: {reason}"),
)}

#: Statuses whose fact carries a value that may be presented as current.
VALUE_STATUSES: FrozenSet[FactStatus] = frozenset({FactStatus.IN_FORCE, FactStatus.DELETED})


def render_rule(status: Any) -> RenderRule:
    return RENDERING[_enum(FactStatus, status, "status")]


# ---------------------------------------------------------------------------------------------- the fact
def _tuple(value: Any, cls: Any, name: str) -> tuple:
    items = tuple(value) if not isinstance(value, (str, cls)) else (value,)
    if not all(isinstance(i, cls) for i in items):
        raise ResolvedFactError(f"{name} must hold {cls.__name__} values")
    return items


@dataclass(frozen=True)
class ResolvedFact:
    """The resolved state of one slot as of one date, for one reader scope and snapshot. See the module doc for
    the status rules; :meth:`__post_init__` enforces them."""

    slot: SlotRef
    as_of: str
    status: FactStatus
    evidence: Tuple[EvidenceItem, ...]
    completeness: Completeness
    snapshot_id: str
    reader_scope: ReaderScope
    value: Optional[TypedValue] = None
    chain: Tuple[ChainStep, ...] = ()
    basis: Tuple[ResolutionBasis, ...] = ()
    alternatives: Tuple[Alternative, ...] = ()
    uncertainty: Tuple[Uncertainty, ...] = ()
    gaps: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.slot, SlotRef):
            raise ResolvedFactError("slot must be a SlotRef")
        _req_date(self.as_of, "as_of")
        object.__setattr__(self, "status", _enum(FactStatus, self.status, "status"))
        if not isinstance(self.completeness, Completeness):
            raise ResolvedFactError("completeness must be a graph Completeness")
        req_hash(self.snapshot_id, "snapshot_id")
        if not isinstance(self.reader_scope, ReaderScope):
            raise ResolvedFactError("reader_scope must be a ReaderScope")
        if self.value is not None and not isinstance(self.value, TypedValue):
            raise ResolvedFactError("value must be a TypedValue or None")
        object.__setattr__(self, "evidence", tuple(sorted(_tuple(self.evidence, EvidenceItem, "evidence"),
                                                          key=lambda e: (e.ref, e.role.value))))
        object.__setattr__(self, "chain", _tuple(self.chain, ChainStep, "chain"))
        object.__setattr__(self, "basis", _tuple(self.basis, ResolutionBasis, "basis"))
        object.__setattr__(self, "alternatives", _tuple(self.alternatives, Alternative, "alternatives"))
        object.__setattr__(self, "uncertainty", tuple(sorted(
            {_enum(Uncertainty, u, "uncertainty") for u in (self.uncertainty or ())}, key=lambda u: u.value)))
        gaps = tuple(self.gaps)
        for g in gaps:
            req_str(g, "gap", max_len=500)
        object.__setattr__(self, "gaps", gaps)
        self._check_scope()
        self._check_status()

    # ------------------------------------------------------------------ rules
    def _check_scope(self) -> None:
        keys = [(e.ref, e.role) for e in self.evidence]
        if len(set(keys)) != len(keys):
            raise ResolvedFactError("an evidence item is listed twice in the same role")
        for e in self.evidence:
            if not self.reader_scope.contains(e.scope):
                raise ResolvedFactError(f"evidence {e.ref!r} comes from a scope outside the reader scope")
        refs = {e.ref for e in self.evidence}
        for step in self.chain:
            if not all(self.reader_scope.contains(s) for s in step.spans):
                raise ResolvedFactError(f"chain step {step.change!r} spans a scope outside the reader scope")
            if step.change not in refs:
                raise ResolvedFactError(f"chain step {step.change!r} is not among the evidence")
        for e in self.evidence:
            if e.superseded_by and e.superseded_by not in refs:
                raise ResolvedFactError(f"evidence {e.ref!r} is superseded by {e.superseded_by!r}, which is not "
                                        "among the evidence")
        for a in self.alternatives:
            missing = [r for r in a.refs if r not in refs]
            if missing:
                raise ResolvedFactError(f"alternative cites {missing}, which are not among the evidence")
        by_ref = {e.ref: e for e in self.evidence if e.role is EvidenceRole.PRECEDENCE}
        for b in self.basis:
            if b.kind is BasisKind.PRECEDENCE_CLAUSE:
                clause = by_ref.get(b.ref)
                if clause is None or clause.verification not in VERIFIED:
                    raise ResolvedFactError("a precedence basis needs the clause as verified precedence evidence")

    def _check_status(self) -> None:
        st = self.status
        controlling = [e for e in self.evidence if e.role is EvidenceRole.CONTROLLING]
        unc = set(self.uncertainty)
        basis = {b.kind for b in self.basis}
        if st in VALUE_STATUSES:
            if self.value is None:
                raise ResolvedFactError(f"a {st.value} fact carries its value")
            if st is FactStatus.DELETED and self.value.kind is not ValueKind.NONE:
                raise ResolvedFactError("a deleted fact's value is 'none'")
            if not controlling or any(e.status is not st for e in controlling):
                raise ResolvedFactError(f"a {st.value} fact has controlling evidence with status {st.value}")
            if unc:
                raise ResolvedFactError(f"a {st.value} fact has no uncertainty; {sorted(u.value for u in unc)} "
                                        "means its value must be withheld")
            if not self.completeness.complete:
                raise ResolvedFactError(f"a {st.value} fact needs complete coverage; partial coverage is "
                                        "'incomplete'")
            if not self.basis:
                raise ResolvedFactError(f"a {st.value} fact states its resolution basis")
            if any(e.verification is VerificationState.PROPOSED
                   and e.role in (EvidenceRole.CANDIDATE, EvidenceRole.CONTROLLING) for e in self.evidence):
                raise ResolvedFactError("a proposed change of the slot makes it 'unresolved', never in force")
            if any(s.verification not in VERIFIED for s in self.chain):
                raise ResolvedFactError("every change in the chain of a fact with a value is verified")
            if any(s.condition_state is ConditionState.UNKNOWN for s in self.chain):
                raise ResolvedFactError("a change with an unknown condition state makes the fact 'conditional'")
            members = [e for e in self.evidence if e.role is EvidenceRole.MEMBERSHIP]
            if members and not any(e.membership_kind in ESTABLISHING_EVIDENCE and e.verification in VERIFIED
                                   for e in members):
                raise ResolvedFactError("family membership is not established (a register listing only "
                                        "corroborates)")
            if st is FactStatus.IN_FORCE and not basis & {BasisKind.RELATIVE_CHANGE, BasisKind.SETREF}:
                stated = [e.value for e in controlling if e.value is not None]
                if stated and not any(compare(v, self.value) is Comparison.EQUAL or v.value_key() ==
                                      self.value.value_key() for v in stated):
                    raise ResolvedFactError("the in-force value is not the value its controlling evidence states")
            if st is FactStatus.DELETED and not basis & {BasisKind.DELETION, BasisKind.REVOCATION}:
                raise ResolvedFactError("a deleted fact's basis is a deletion or a revocation")
            return
        # every other status withholds the value
        if self.value is not None:
            raise ResolvedFactError(f"a {st.value} fact withholds its value; candidates go in alternatives")
        if any(e.status in VALUE_STATUSES for e in self.evidence) or controlling:
            raise ResolvedFactError(f"a {st.value} fact has no evidence labelled as current")
        if st is FactStatus.SUPERSEDED:
            if not any(e.status is FactStatus.SUPERSEDED for e in self.evidence) or not self.basis:
                raise ResolvedFactError("a superseded fact lists the superseded evidence and its basis")
        elif st is FactStatus.CONDITIONAL:
            if Uncertainty.CONDITION_STATE_UNKNOWN not in unc or not self.alternatives:
                raise ResolvedFactError("a conditional fact states the unknown condition and its candidate values")
            if not any(s.condition_state is ConditionState.UNKNOWN for s in self.chain):
                raise ResolvedFactError("a conditional fact's chain has a change whose condition state is unknown")
        elif st is FactStatus.CONFLICTED:
            if Uncertainty.CONFLICTING_CHANGES not in unc or len(self.alternatives) < 2:
                raise ResolvedFactError("a conflicted fact states the conflict and at least two candidates")
            if BasisKind.PRECEDENCE_CLAUSE in basis:
                raise ResolvedFactError("a verified precedence clause resolves the conflict: the fact is in force")
        elif st is FactStatus.UNRESOLVED:
            if not unc:
                raise ResolvedFactError("an unresolved fact states why")
        elif st is FactStatus.INCOMPLETE:
            if self.completeness.complete and not unc & {Uncertainty.PARTIAL_COVERAGE,
                                                         Uncertainty.INSTRUMENT_NAMED_NOT_PRESENT}:
                raise ResolvedFactError("an incomplete fact has incomplete coverage or a named instrument missing")
        elif st is FactStatus.NOT_STATED:
            if self.alternatives or self.chain:
                raise ResolvedFactError("a not_stated fact has no parsed statement, change or candidate")

    # ------------------------------------------------------------------ rendering
    @property
    def render(self) -> RenderRule:
        return RENDERING[self.status]

    @property
    def presents_value_as_current(self) -> bool:
        return self.status in VALUE_STATUSES

    def status_of(self, ref: str) -> Optional[FactStatus]:
        """The status an evidence item renders with (the first role it appears in, by role order)."""
        for e in self.evidence:
            if e.ref == ref:
                return e.status
        return None

    # ------------------------------------------------------------------ forms
    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "schema": FACT_SCHEMA, "slot": self.slot.to_dict(), "as_of": self.as_of, "status": self.status.value,
            "evidence": [e.to_dict() for e in self.evidence], "completeness": self.completeness.to_dict(),
            "snapshot_id": self.snapshot_id, "reader_scope": self.reader_scope.to_dict(),
            "chain": [s.to_dict() for s in self.chain], "basis": [b.to_dict() for b in self.basis],
            "alternatives": [a.to_dict() for a in self.alternatives],
            "uncertainty": [u.value for u in self.uncertainty], "gaps": list(self.gaps)}
        if self.value is not None:
            d["value"] = self.value.to_dict()
        return d

    def canonical_form(self) -> Dict[str, Any]:
        return self.to_dict()

    @property
    def id(self) -> str:
        return content_hash(self.canonical_form())

    @classmethod
    def from_dict(cls, data: Any) -> "ResolvedFact":
        d = only_keys(data, required=("schema", "slot", "as_of", "status", "evidence", "completeness", "snapshot_id",
                                      "reader_scope", "chain", "basis", "alternatives", "uncertainty", "gaps"),
                      optional=("value",), ctx="resolved fact")
        if d["schema"] != FACT_SCHEMA:
            raise ResolvedFactError(f"unsupported resolved fact schema {d['schema']!r}")
        return cls(SlotRef.from_dict(d["slot"]), d["as_of"], d["status"],
                   tuple(EvidenceItem.from_dict(e) for e in d["evidence"]), Completeness.from_dict(d["completeness"]),
                   d["snapshot_id"], ReaderScope.from_dict(d["reader_scope"]), _value_from(d.get("value")),
                   tuple(ChainStep.from_dict(s) for s in d["chain"]),
                   tuple(ResolutionBasis.from_dict(b) for b in d["basis"]),
                   tuple(Alternative.from_dict(a) for a in d["alternatives"]), tuple(d["uncertainty"]),
                   tuple(d["gaps"]))


# ---------------------------------------------------------------------------------------------- the context
@dataclass(frozen=True)
class Passage:
    """A retrieved passage the reply may quote, grounded by its span digest."""

    id: str
    scope: ScopeRef
    source_id: str
    source_version: str
    span: EvidenceSpan

    def __post_init__(self) -> None:
        req_str(self.id, "passage.id")
        if not isinstance(self.scope, ScopeRef) or not isinstance(self.span, EvidenceSpan):
            raise ResolvedFactError("a passage needs its scope and span")
        req_str(self.source_id, "passage.source_id")
        req_str(self.source_version, "passage.source_version", max_len=200)

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "scope": self.scope.to_dict(), "source_id": self.source_id,
                "source_version": self.source_version, "span": self.span.to_dict()}

    @classmethod
    def from_dict(cls, data: Any) -> "Passage":
        d = only_keys(data, required=("id", "scope", "source_id", "source_version", "span"), ctx="passage")
        return cls(d["id"], ScopeRef.from_dict(d["scope"]), d["source_id"], d["source_version"],
                   EvidenceSpan.from_dict(d["span"]))


@dataclass(frozen=True)
class LineAnnotation:
    """A quoted line that states (part of) a fact: which slot, which evidence item, and the status it is rendered
    with. Every line that asserts a slot carries the slot's status for that item, wherever it is written."""

    line_id: str
    passage_id: str
    slot: str
    ref: str
    status: FactStatus

    def __post_init__(self) -> None:
        for n in ("line_id", "passage_id", "slot", "ref"):
            req_str(getattr(self, n), f"annotation.{n}")
        object.__setattr__(self, "status", _enum(FactStatus, self.status, "annotation.status"))

    def to_dict(self) -> Dict[str, Any]:
        return {"line_id": self.line_id, "passage_id": self.passage_id, "slot": self.slot, "ref": self.ref,
                "status": self.status.value}

    @classmethod
    def from_dict(cls, data: Any) -> "LineAnnotation":
        d = only_keys(data, required=("line_id", "passage_id", "slot", "ref", "status"), ctx="annotation")
        return cls(d["line_id"], d["passage_id"], d["slot"], d["ref"], d["status"])


@dataclass(frozen=True)
class ResolvedContext:
    """The one contract an answer renders from: passages, the status of every line that states a fact, and the
    resolved facts, all bound to one snapshot, one as-of date and one reader scope."""

    snapshot_id: str
    as_of: str
    reader_scope: ReaderScope
    passages: Tuple[Passage, ...] = ()
    line_annotations: Tuple[LineAnnotation, ...] = ()
    facts: Tuple[ResolvedFact, ...] = ()
    gaps: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        req_hash(self.snapshot_id, "snapshot_id")
        _req_date(self.as_of, "as_of")
        if not isinstance(self.reader_scope, ReaderScope):
            raise ResolvedFactError("reader_scope must be a ReaderScope")
        passages = _tuple(self.passages, Passage, "passages")
        anns = _tuple(self.line_annotations, LineAnnotation, "line_annotations")
        facts = _tuple(self.facts, ResolvedFact, "facts")
        object.__setattr__(self, "passages", tuple(sorted(passages, key=lambda p: p.id)))
        object.__setattr__(self, "line_annotations",
                           tuple(sorted(anns, key=lambda a: (a.passage_id, a.line_id, a.slot, a.ref))))
        object.__setattr__(self, "facts", tuple(sorted(facts, key=lambda f: f.slot.ref)))
        gaps = tuple(self.gaps)
        for g in gaps:
            req_str(g, "gap", max_len=500)
        object.__setattr__(self, "gaps", gaps)
        ids = [p.id for p in self.passages]
        if len(set(ids)) != len(ids):
            raise ResolvedFactError("passage ids are unique")
        for p in self.passages:
            if not self.reader_scope.contains(p.scope):
                raise ResolvedFactError(f"passage {p.id!r} comes from a scope outside the reader scope")
        slots = [f.slot.ref for f in self.facts]
        if len(set(slots)) != len(slots):
            raise ResolvedFactError("one fact per slot")
        for f in self.facts:
            if f.snapshot_id != self.snapshot_id:
                raise ResolvedFactError("every fact is resolved on the context's snapshot (no mixed snapshots)")
            if f.as_of != self.as_of or f.reader_scope.digest != self.reader_scope.digest:
                raise ResolvedFactError("every fact shares the context's as-of date and reader scope")
        by_slot = {f.slot.ref: f for f in self.facts}
        seen = set()
        for a in self.line_annotations:
            key = (a.passage_id, a.line_id, a.slot, a.ref)
            if key in seen:
                raise ResolvedFactError("a line annotation is listed twice")
            seen.add(key)
            if a.passage_id not in ids:
                raise ResolvedFactError(f"annotation of line {a.line_id!r} names an unknown passage")
            fact = by_slot.get(a.slot)
            if fact is None:
                raise ResolvedFactError(f"line {a.line_id!r} states slot {a.slot!r}, which has no resolved fact")
            want = fact.status_of(a.ref)
            if want is None:
                raise ResolvedFactError(f"line {a.line_id!r} cites {a.ref!r}, which is not evidence of its slot")
            if a.status is not want:
                raise ResolvedFactError(f"line {a.line_id!r} is labelled {a.status.value}, but its evidence is "
                                        f"{want.value}")

    def withheld_lines(self) -> Tuple[Tuple[str, str], ...]:
        """``(passage_id, line_id)`` of every line a consumer must not show: lines of an ``incomplete`` fact."""
        return tuple(sorted({(a.passage_id, a.line_id) for a in self.line_annotations
                             if a.status is FactStatus.INCOMPLETE}))

    def fact(self, slot_ref: str) -> Optional[ResolvedFact]:
        for f in self.facts:
            if f.slot.ref == slot_ref:
                return f
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {"schema": CONTEXT_SCHEMA, "snapshot_id": self.snapshot_id, "as_of": self.as_of,
                "reader_scope": self.reader_scope.to_dict(), "passages": [p.to_dict() for p in self.passages],
                "line_annotations": [a.to_dict() for a in self.line_annotations],
                "facts": [f.to_dict() for f in self.facts], "gaps": list(self.gaps)}

    def canonical_form(self) -> Dict[str, Any]:
        return self.to_dict()

    @property
    def id(self) -> str:
        return content_hash(self.canonical_form())

    @classmethod
    def from_dict(cls, data: Any) -> "ResolvedContext":
        d = only_keys(data, required=("schema", "snapshot_id", "as_of", "reader_scope", "passages",
                                      "line_annotations", "facts", "gaps"), ctx="resolved context")
        if d["schema"] != CONTEXT_SCHEMA:
            raise ResolvedFactError(f"unsupported resolved context schema {d['schema']!r}")
        return cls(d["snapshot_id"], d["as_of"], ReaderScope.from_dict(d["reader_scope"]),
                   tuple(Passage.from_dict(p) for p in d["passages"]),
                   tuple(LineAnnotation.from_dict(a) for a in d["line_annotations"]),
                   tuple(ResolvedFact.from_dict(f) for f in d["facts"]), tuple(d["gaps"]))
