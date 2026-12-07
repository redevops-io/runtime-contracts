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
import unicodedata
from dataclasses import dataclass
from datetime import date as _date
from decimal import Decimal
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

from ..canonical import canonical_json, content_hash
from ._util import only_keys, req_hash, req_str
from .analysis import AnalysisError, DocumentAnalysis, FactAnalysis, HumanConfirmation, binding_of, parse_utc
from .errors import GraphContractError
from .models import Completeness, EvidenceSpan, Extractor, ExtractorKind, ScopeRef
from .typed_value import _EXACT, TypedValue, TypedValueError, ValueKind
from .x_contracts import (CHANGE_OPS, ESTABLISHING_EVIDENCE, MembershipEvidence, ReaderScope, XContractsError,
                          normalize_key, parse_instrument_ref)

FACT_SCHEMA = "aos.resolved-fact/v1"
CONTEXT_SCHEMA = "aos.resolved-context/v1"
#: The required-analysis profile: a v2 fact carries its ``analysis`` and a v2 context its document analysis and v2 facts only.
#: A v1 object (no analysis) stays readable under its own id; a consumer that needs the analysis refuses v1
#: (:mod:`.validate_resolved`).
FACT_SCHEMA_V2 = "aos.resolved-fact/v2"
CONTEXT_SCHEMA_V2 = "aos.resolved-context/v2"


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
    REFERENCE = "reference"        # the value of the slot a setref change takes its value from
    SCHEDULED = "scheduled"        # a change or statement that takes effect after as_of: listed, never applied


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


_DATE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$", re.ASCII)

#: Evidence kinds that can control a value. A passage, a register listing or a membership recital never does.
CONTROLLING_KINDS: FrozenSet[EvidenceKind] = frozenset({EvidenceKind.CLAUSE, EvidenceKind.DEFINITION,
                                                        EvidenceKind.RESTATEMENT, EvidenceKind.CHANGE})


#: The raw form of a deleted fact's value (its evidence states no text a consumer could check, so the form is fixed).
DELETED_RAW = "deleted"


def computed_raw(v: TypedValue) -> str:
    """The fixed raw form of a computed value, derived from its parts (never free text): ``USD 5600.00``, ``36 month``,
    ``12.5%``, ``7``."""
    if v.kind is ValueKind.MONEY:
        return f"{v.currency} {v.major_amount}"
    if v.kind is ValueKind.DURATION:
        return f"{v.amount} {v.unit.value}"
    if v.kind is ValueKind.PERCENT:
        return f"{v.amount}%"
    if v.kind is ValueKind.COUNT:
        return str(v.n)
    return "computed"


def raw_states_value(v: TypedValue) -> bool:
    """``v.raw``, read by the strict parser of its kind, gives exactly ``v`` (a faithful rendering, not free text)."""
    from .typed_value import parse_duration, parse_money, parse_percent
    parser = {ValueKind.MONEY: parse_money, ValueKind.DURATION: parse_duration, ValueKind.PERCENT: parse_percent}.get(v.kind)
    if parser is None:
        return v.kind is ValueKind.COUNT and v.raw.strip() == str(v.n)
    try:
        return parser(v.raw).value_key() == v.value_key()
    except (TypedValueError, ValueError):
        return False


def _computed(v: Optional[TypedValue]) -> Optional[TypedValue]:
    return None if v is None else TypedValue.from_dict({**v.to_dict(), "raw": computed_raw(v)})


def _scale(base: TypedValue, factor: Decimal) -> Optional[TypedValue]:
    """``base`` x ``factor``, exactly; None when the result is not representable (sub-minor money, a kind that
    does not scale)."""
    try:
        if base.kind is ValueKind.MONEY:
            minor = _EXACT.multiply(Decimal(base.amount_minor), factor)
            if minor != minor.to_integral_value(context=_EXACT):
                return None
            return _computed(TypedValue(ValueKind.MONEY, "computed", amount_minor=int(minor), currency=base.currency,
                                        minor_exponent=base.minor_exponent))
        if base.kind in (ValueKind.DURATION, ValueKind.PERCENT):
            amount = _EXACT.multiply(Decimal(base.amount), factor)
            return _computed(TypedValue(base.kind, "computed", amount=amount, unit=base.unit))
        if base.kind is ValueKind.COUNT:
            n = _EXACT.multiply(Decimal(base.n), factor)
            return _computed(TypedValue.count(int(n), raw="computed")) if n == n.to_integral_value(context=_EXACT) else None
    except (ArithmeticError, TypedValueError):
        return None
    return None


def _is_negative(v: TypedValue) -> bool:
    if v.kind is ValueKind.MONEY:
        return v.amount_minor < 0
    if v.kind in (ValueKind.DURATION, ValueKind.PERCENT):
        return v.amount.startswith("-")
    if v.kind is ValueKind.COUNT:
        return v.n < 0
    if v.kind is ValueKind.RATE:
        return _is_negative(v.quantity)
    return False


def apply_relative(base: TypedValue, delta: TypedValue) -> Optional[TypedValue]:
    """The value a relative change gives: ``base + delta`` for the same kind and unit (percent: percentage points),
    or ``base x (100 + delta) / 100`` for a percent delta of a money, duration or count. None when the change cannot
    be computed exactly (different currencies or units, other kinds)."""
    try:
        if delta.kind is ValueKind.PERCENT and base.kind is not ValueKind.PERCENT:
            return _scale(base, _EXACT.divide(_EXACT.add(Decimal(100), Decimal(delta.amount)), Decimal(100)))
        if base.kind is not delta.kind:
            return None
        if base.kind is ValueKind.MONEY:
            if base.currency != delta.currency:
                return None
            exp = max(base.minor_exponent, delta.minor_exponent)
            total = (base.amount_minor * 10 ** (exp - base.minor_exponent)
                     + delta.amount_minor * 10 ** (exp - delta.minor_exponent))
            return _computed(TypedValue(ValueKind.MONEY, "computed", amount_minor=total, currency=base.currency,
                                        minor_exponent=base.minor_exponent)) if exp == base.minor_exponent else None
        if base.kind in (ValueKind.DURATION, ValueKind.PERCENT):
            if base.unit != delta.unit:
                return None
            return _computed(TypedValue(base.kind, "computed", amount=_EXACT.add(Decimal(base.amount), Decimal(delta.amount)),
                                        unit=base.unit))
        if base.kind is ValueKind.COUNT:
            return _computed(TypedValue.count(base.n + delta.n, raw="computed"))
    except (ArithmeticError, TypedValueError):
        return None
    return None


def apply_setref(referenced: TypedValue, multiplier: Optional[TypedValue]) -> Optional[TypedValue]:
    """The value a setref change gives: the referenced slot's value, times ``multiplier`` percent (100 if none)."""
    if multiplier is None:
        return referenced
    if multiplier.kind is not ValueKind.PERCENT:
        return None
    try:
        return _scale(referenced, _EXACT.divide(Decimal(multiplier.amount), Decimal(100)))
    except ArithmeticError:
        return None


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
    signed: bool = False   # the slot's value may be negative (a credit, a balance); otherwise a negative is refused

    def __post_init__(self) -> None:
        req_str(self.family, "slot.family")
        if unicodedata.normalize("NFC", self.family) != self.family:
            raise ResolvedFactError("slot.family is not in Unicode NFC form")
        object.__setattr__(self, "key", normalize_key(req_str(self.key, "slot.key")))
        if unicodedata.normalize("NFC", self.key) != self.key:
            raise ResolvedFactError("slot.key is not in Unicode NFC form")
        req_str(self.label, "slot.label", max_len=500)
        req_str(self.term, "slot.term", allow_empty=True)
        if not isinstance(self.signed, bool):
            raise ResolvedFactError("slot.signed is a boolean")

    @property
    def ref(self) -> str:
        return f"{self.family}#slot:{self.key}"

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"family": self.family, "key": self.key, "label": self.label}
        if self.term:
            d["term"] = self.term
        if self.signed:
            d["signed"] = True
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "SlotRef":
        d = only_keys(data, required=("family", "key", "label"), optional=("term", "signed"), ctx="slot")
        return cls(d["family"], d["key"], d["label"], d.get("term", ""), d.get("signed", False))


class ContradictoryFact(ResolvedFactError):
    """A well-formed fact whose statuses, labels, value, time, scope or analysis contradict each other (a structurally broken
    record raises another error)."""


class StaleConfirmationError(ResolvedFactError):
    """A confirmation no longer matches the current documents, verifier or analysis time: it is void."""


class ConfirmationMismatchError(ResolvedFactError):
    """A confirmation is bound to something else than the item that carries it."""


def _check_confirmation_state(verification: Any, confirmation: Any, ctx: str) -> None:
    """``verified_human`` is decided by the record, never by the extractor: a person-verified item or relationship carries a
    :class:`~.analysis.HumanConfirmation`, and a record makes it ``verified_human`` and nothing else. So an item relabelled
    (a model item given a ``human`` or ``import`` extractor) cannot escape: it needs a record, and the record's binding covers
    the extractor."""
    if confirmation is not None and not isinstance(confirmation, HumanConfirmation):
        raise ResolvedFactError(f"{ctx}.confirmation must be a HumanConfirmation")
    if confirmation is not None and verification is not VerificationState.VERIFIED_HUMAN:
        raise ResolvedFactError(f"a person's confirmation makes the {ctx} verified_human")
    if verification is VerificationState.VERIFIED_HUMAN and confirmation is None:
        raise ResolvedFactError(f"{'an' if ctx[0] in 'aeiou' else 'a'} {ctx} verified by a person carries the recorded "
                                "confirmation")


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
    confirmation: Optional[HumanConfirmation] = None     # who accepted a model item, bound to what was shown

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
        _check_confirmation_state(self.verification, self.confirmation, "evidence item")
        if self.confirmation is not None and self.source_version not in self.confirmation.documents:
            raise ResolvedFactError("the confirmation does not cover this version of the evidence's document")
        if self.role is EvidenceRole.CONTROLLING and self.verification not in VERIFIED:
            raise ResolvedFactError("a proposed item never controls a fact")
        if self.status is FactStatus.SUPERSEDED and not self.superseded_by:
            raise ResolvedFactError("a superseded item names what superseded it")
        if self.ref.startswith("reg:"):
            try:
                reg, _path, sha = parse_instrument_ref(self.ref.split("#", 1)[0])
            except XContractsError as exc:
                raise ResolvedFactError(f"evidence.ref: {exc}") from None
            if (reg, sha) != (self.source_id, self.source_version):
                raise ResolvedFactError("evidence.ref names another document than its source_id / source_version")
            if self.scope.kind.value == "session_document" and self.scope.subject != reg:
                raise ResolvedFactError("evidence.ref names another registration than its scope")
        if self.role is EvidenceRole.SCHEDULED and not self.effective_from:
            raise ResolvedFactError("a scheduled item states the date it takes effect")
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
        if self.confirmation is not None:
            d["confirmation"] = self.confirmation.to_dict()
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "EvidenceItem":
        d = only_keys(data, required=("ref", "role", "status", "kind", "scope", "source_id", "source_version",
                                      "content_hash", "span", "extractor", "verification"),
                      optional=("value", "effective_from", "superseded_by", "confirmation"), ctx="evidence")
        return cls(d["ref"], d["role"], d["status"], d["kind"], ScopeRef.from_dict(d["scope"]), d["source_id"],
                   d["source_version"], d["content_hash"], EvidenceSpan.from_dict(d["span"]),
                   Extractor.from_dict(d["extractor"]), d["verification"], _value_from(d.get("value")),
                   d.get("effective_from", ""), d.get("superseded_by", ""),
                   HumanConfirmation.from_dict(d["confirmation"]) if "confirmation" in d else None)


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
    confirmation: Optional[HumanConfirmation] = None     # a person-verified relationship carries the record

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
        _check_confirmation_state(self.verification, self.confirmation, "chain step")

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"change": self.change, "op": self.op, "verification": self.verification.value,
                             "spans": [s.to_dict() for s in self.spans],
                             "condition_state": self.condition_state.value}
        if self.effective_from:
            d["effective_from"] = self.effective_from
        if self.precedence:
            d["precedence"] = self.precedence
        if self.confirmation is not None:
            d["confirmation"] = self.confirmation.to_dict()
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "ChainStep":
        d = only_keys(data, required=("change", "op", "verification", "spans", "condition_state"),
                      optional=("effective_from", "precedence", "confirmation"), ctx="chain step")
        return cls(d["change"], d["op"], d["verification"], tuple(ScopeRef.from_dict(s) for s in d["spans"]),
                   d.get("effective_from", ""), d["condition_state"], d.get("precedence", ""),
                   HumanConfirmation.from_dict(d["confirmation"]) if "confirmation" in d else None)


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
    analysis: Optional[FactAnalysis] = None      # how completely the documents behind the fact were analysed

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
        if self.analysis is not None and not isinstance(self.analysis, FactAnalysis):
            raise ResolvedFactError("analysis must be a FactAnalysis")
        try:
            self._check_scope()
            self._check_status()
            self._check_analysis()
        except (StaleConfirmationError, ConfirmationMismatchError):
            raise
        except ResolvedFactError as exc:
            # a well-formed fact whose statuses, labels, value, time or scope contradict each other
            raise ContradictoryFact(str(exc)) from None
        self._check_confirmations()

    def _check_analysis(self) -> None:
        """The analysis covers every document of the evidence, lists no unrelated complete document, and a value is shown only
        on a complete analysis (every reason withholds: owner decision 2026-12-06)."""
        a = self.analysis
        if a is None:
            return
        keys = {x.key for x in a.documents}
        cited = {(e.source_id, e.source_version) for e in self.evidence}
        missing = sorted(cited - keys)
        if missing:
            raise ResolvedFactError(f"the analysis does not cover {len(missing)} document(s) of the evidence")
        confirmed = {d for e in self.evidence if e.confirmation is not None for d in e.confirmation.documents}
        for x in a.documents:
            # a document that is not evidence is related only if something in it is unresolved, or a confirmation of the
            # fact depended on it (its family documents); any other listing is unrelated
            if x.key not in cited and x.complete and x.source_version not in confirmed:
                raise ResolvedFactError("the analysis lists a complete document that is not evidence of the fact")
        if self.status in VALUE_STATUSES and not a.complete:
            raise ResolvedFactError(f"a {self.status.value} fact needs a complete analysis; "
                                    f"{sorted(r.value for r in a.all_reasons) or ['no document analysed']} withholds its value")

    def _check_confirmations(self) -> None:
        """Every confirmation is bound to this fact's slot, the item's value, span, document and extractor, and to the
        current documents and verifier (:func:`~.analysis.binding_of`); a chain step's record is its evidence item's."""
        current = {e.source_version for e in self.evidence}
        if self.analysis is not None:
            current |= {x.source_version for x in self.analysis.documents}
        by_ref: Dict[str, HumanConfirmation] = {}
        for e in self.evidence:
            c = e.confirmation
            if c is None:
                continue
            stale = sorted(set(c.documents) - current)
            if stale:
                raise StaleConfirmationError(f"the confirmation of {e.ref!r} names {len(stale)} document version(s) that are "
                                             "not current; it is void")
            want = binding_of(slot_ref=self.slot.ref, value_key=e.value.value_key() if e.value is not None else None,
                              locator=e.span.locator, quote_hash=e.span.quote_hash, content_hash=e.content_hash,
                              extractor=e.extractor, verifier_version=c.verifier_version, documents=c.documents)
            if want != c.binding:
                raise ConfirmationMismatchError(f"the confirmation of {e.ref!r} is bound to something else (slot, value, span, "
                                                "extractor, verifier or documents)")
            if self.analysis is not None:
                if c.verifier_version != self.analysis.verifier_version:
                    raise StaleConfirmationError(f"the confirmation of {e.ref!r} was given under another verifier version")
                if parse_utc(c.at, "confirmation.at") > parse_utc(self.analysis.analysed_at, "analysis.analysed_at"):
                    raise StaleConfirmationError(f"the confirmation of {e.ref!r} is dated after the analysis")
            prev = by_ref.setdefault(e.ref, c)
            if prev != c:
                raise ConfirmationMismatchError(f"evidence {e.ref!r} carries two different confirmations")
        for s in self.chain:
            if s.confirmation is not None and by_ref.get(s.change) != s.confirmation:
                raise ConfirmationMismatchError(f"chain step {s.change!r} is confirmed by a record its evidence does not carry")

    # ------------------------------------------------------------------ rules
    def _check_scope(self) -> None:
        """Every item lies inside the reader scope, and every ref a fact names is one of its evidence items."""
        keys = [(e.ref, e.role) for e in self.evidence]
        if len(set(keys)) != len(keys):
            raise ResolvedFactError("an evidence item is listed twice in the same role")
        labels: Dict[str, FactStatus] = {}
        for e in self.evidence:
            if labels.setdefault(e.ref, e.status) is not e.status:
                raise ResolvedFactError(f"evidence {e.ref!r} is listed with two different statuses")
            if not self.reader_scope.contains(e.scope):
                raise ResolvedFactError(f"evidence {e.ref!r} comes from a scope outside the reader scope")
        refs = {e.ref for e in self.evidence}
        for step in self.chain:
            if not all(self.reader_scope.contains(s) for s in step.spans):
                raise ResolvedFactError(f"chain step {step.change!r} spans a scope outside the reader scope")
            if step.change not in refs:
                raise ResolvedFactError(f"chain step {step.change!r} is not among the evidence")
            cited = [e for e in self.evidence if e.ref == step.change]
            if any(e.role is EvidenceRole.SCHEDULED for e in cited):
                raise ResolvedFactError(f"chain step {step.change!r} cites a scheduled item, which is never applied")
            if any(e.effective_from != step.effective_from for e in cited):
                raise ResolvedFactError(f"chain step {step.change!r} is dated {step.effective_from or 'nothing'}, "
                                        "not the date of the item it cites")
            if step.effective_from > self.as_of:
                raise ResolvedFactError(f"chain step {step.change!r} takes effect after as_of; it is not applied")
            if step.precedence and step.precedence not in self._precedence_refs():
                raise ResolvedFactError(f"chain step {step.change!r} names a precedence clause that is not verified "
                                        "precedence evidence of this fact")
        for e in self.evidence:
            if e.superseded_by and e.superseded_by not in refs:
                raise ResolvedFactError(f"evidence {e.ref!r} is superseded by {e.superseded_by!r}, which is not "
                                        "among the evidence")
        for a in self.alternatives:
            missing = [r for r in a.refs if r not in refs]
            if missing:
                raise ResolvedFactError(f"alternative cites {missing}, which are not among the evidence")
        for b in self.basis:
            if b.ref and b.ref not in refs:
                raise ResolvedFactError(f"basis {b.kind.value} names {b.ref!r}, which is not among the evidence")
            if b.kind is BasisKind.PRECEDENCE_CLAUSE and b.ref not in self._precedence_refs():
                raise ResolvedFactError("a precedence basis needs the clause as verified precedence evidence")

    def _precedence_refs(self) -> FrozenSet[str]:
        return frozenset(e.ref for e in self.evidence
                         if e.role is EvidenceRole.PRECEDENCE and e.verification in VERIFIED)

    def _check_labels(self) -> None:
        """The label every evidence item renders with follows from the fact's status and the item's role. No item
        but a controlling one is ever labelled current; every restatement or replaced statement carries the slot's
        computed status."""
        st = self.status
        for e in self.evidence:
            if (e.role is EvidenceRole.SUPERSEDED) != (e.status is FactStatus.SUPERSEDED):
                raise ResolvedFactError(f"evidence {e.ref!r}: a superseded item is labelled superseded, and only it")
            if st is FactStatus.INCOMPLETE:
                if e.status is not FactStatus.INCOMPLETE and e.role is not EvidenceRole.SUPERSEDED:
                    raise ResolvedFactError("every line of an incomplete fact is labelled incomplete (withheld)")
                if e.role is EvidenceRole.SUPERSEDED:
                    raise ResolvedFactError("an incomplete fact states nothing about what superseded what")
                continue
            if e.role in (EvidenceRole.CONTROLLING, EvidenceRole.SUPERSEDED):
                continue
            if st in VALUE_STATUSES:
                if e.role is EvidenceRole.CANDIDATE:
                    raise ResolvedFactError("a fact with a value has no candidates; a candidate means the value is "
                                            "withheld")
                if e.status is not FactStatus.NOT_STATED:
                    raise ResolvedFactError(f"evidence {e.ref!r} ({e.role.value}) of a {st.value} fact is labelled "
                                            "not_stated; only controlling evidence is labelled current")
                if e.role is EvidenceRole.SCHEDULED and not e.effective_from > self.as_of:
                    raise ResolvedFactError(f"scheduled evidence {e.ref!r} takes effect after as_of, or it is applied")
                if (e.role in (EvidenceRole.CONTEXT, EvidenceRole.DEFINITION) and e.value is not None
                        and not e.effective_from > self.as_of):
                    raise ResolvedFactError(f"evidence {e.ref!r} states a value: it either controls (the same value), "
                                            "is superseded, or is scheduled after as_of")
            else:
                if e.role is EvidenceRole.CANDIDATE and st not in (FactStatus.CONDITIONAL, FactStatus.CONFLICTED,
                                                                   FactStatus.UNRESOLVED):
                    raise ResolvedFactError(f"a {st.value} fact has no candidates")
                allowed = {st} if e.role is EvidenceRole.CANDIDATE else {st, FactStatus.NOT_STATED}
                if e.status not in allowed:
                    raise ResolvedFactError(f"evidence {e.ref!r} of a {st.value} fact cannot be labelled "
                                            f"{e.status.value}")

    def _check_time(self) -> None:
        """Nothing that takes effect after ``as_of`` decides a value."""
        if self.status not in VALUE_STATUSES:
            return
        by_ref = {e.ref: e for e in self.evidence}
        for e in self.evidence:
            if e.role is EvidenceRole.CONTROLLING and e.effective_from > self.as_of:
                raise ResolvedFactError(f"controlling evidence {e.ref!r} takes effect on {e.effective_from}, after "
                                        f"as_of {self.as_of}")
            if e.superseded_by:
                rep = by_ref[e.superseded_by]
                if rep.effective_from > self.as_of:
                    raise ResolvedFactError(f"{e.ref!r} is replaced only from {rep.effective_from}, after as_of")
        for s in self.chain:
            if s.effective_from > self.as_of:
                raise ResolvedFactError(f"chain step {s.change!r} takes effect on {s.effective_from}, after as_of "
                                        f"{self.as_of}; a change not yet effective is not applied")

    def _check_basis_against_chain(self) -> None:
        ops = {s.op for s in self.chain if s.verification in VERIFIED}
        need = {BasisKind.RELATIVE_CHANGE: "relative", BasisKind.SETREF: "setref", BasisKind.DELETION: "delete",
                BasisKind.REVOCATION: "revoke", BasisKind.PATCH: "patch", BasisKind.RESTATEMENT: "restate"}
        for b in self.basis:
            op = need.get(b.kind)
            if op is not None and op not in ops:
                raise ResolvedFactError(f"a {b.kind.value} basis needs a verified {op} change in the chain")
            if b.kind is BasisKind.PRECEDENCE_CLAUSE and not any(s.precedence == b.ref for s in self.chain):
                raise ResolvedFactError("a precedence basis names the chain step the clause decides")
            if b.kind is BasisKind.LATER_EFFECTIVE and not self.chain:
                raise ResolvedFactError("a later-effective basis needs the change in the chain")
        if self.status in VALUE_STATUSES:
            dates = [s.effective_from for s in self.chain if s.effective_from]
            if dates != sorted(dates):
                raise ResolvedFactError("the chain lists changes in the order they apply (by effective date)")
            prec = {b.ref for b in self.basis if b.kind is BasisKind.PRECEDENCE_CLAUSE}
            stated = {e.ref: e.value for e in self.evidence if e.value is not None}
            for i, a in enumerate(self.chain):
                for b in self.chain[i + 1:]:
                    unordered = not a.effective_from or not b.effective_from or a.effective_from == b.effective_from
                    if not unordered or (a.precedence and a.precedence in prec) or \
                            (b.precedence and b.precedence in prec):
                        continue
                    va, vb = stated.get(a.change), stated.get(b.change)
                    commutes = (a.op == b.op and a.op in ("set", "delete") and
                                (va.value_key() if va else None) == (vb.value_key() if vb else None))
                    if not commutes:
                        when = a.effective_from if a.effective_from == b.effective_from else ""
                        raise ResolvedFactError(f"two changes ({a.op}, {b.op}) take effect on "
                                                f"{when or 'an unstated date'}, their order changes the result, and "
                                                "no verified precedence clause orders them: the fact is conflicted")

    def _check_value(self, controlling: List[EvidenceItem]) -> None:
        """The value of an in-force fact is what its controlling evidence states, or what a verified relative or
        setref change computes from stated values. Nothing else switches this check off."""
        steps = {s.change: s for s in self.chain if s.verification in VERIFIED}
        for c in controlling:
            if c.kind not in CONTROLLING_KINDS:
                raise ResolvedFactError(f"a {c.kind.value} cannot control a value (a passage is not_stated at most)")
        if self.status is FactStatus.DELETED:
            if not all(c.kind is EvidenceKind.CHANGE for c in controlling):
                raise ResolvedFactError("a deletion is controlled by the deleting change")
            stated = {canonical_json(c.value.to_dict()) for c in controlling if c.value is not None}
            if self.value.raw != DELETED_RAW and canonical_json(self.value.to_dict()) not in stated:
                raise ResolvedFactError(f"a deleted fact's value is the deleting evidence's or the fixed form {DELETED_RAW!r}")
            return
        if not self.slot.signed and _is_negative(self.value):
            raise ResolvedFactError("a negative value is in force only for a slot declared signed")
        computed = [c for c in controlling if c.ref in steps and steps[c.ref].op in ("relative", "setref")]
        if computed:
            if len(computed) != 1:
                raise ResolvedFactError("a computed value has exactly one controlling change")
            c = computed[0]
            if not self.chain or self.chain[-1].change != c.ref:
                raise ResolvedFactError("the computing change is the last change applied")
            result = self._value_after(len(self.chain) - 1)
            if result is None or result.value_key() != self.value.value_key():
                raise ResolvedFactError("the in-force value is not what the verified computation gives")
            if self.value.raw != computed_raw(self.value) and not raw_states_value(self.value):
                raise ResolvedFactError("a computed value's raw form is the fixed computed form, or text that the strict "
                                        "parser reads as exactly that value; never free text")
            for other in controlling:
                if other is c:
                    continue
                if other.kind is EvidenceKind.CHANGE or other.value is None or \
                        other.value.value_key() != self.value.value_key():
                    raise ResolvedFactError("besides the computing change, controlling evidence only restates the "
                                            "computed value")
            return
        stated = [c.value for c in controlling if c.value is not None]
        if not stated:
            raise ResolvedFactError("controlling evidence states the in-force value")
        for v in stated:
            if v.value_key() != self.value.value_key():
                raise ResolvedFactError("the in-force value is not the value its controlling evidence states")
        if not any(v.to_dict() == self.value.to_dict() for v in stated):
            raise ResolvedFactError("the in-force value is not, in full (raw text included), what a controlling item states")
        if self.chain:
            result = self._value_after(len(self.chain) - 1)
            if result is None or result.value_key() != self.value.value_key():
                raise ResolvedFactError("the in-force value is not what the chain gives: a statement that disagrees "
                                        "with the last change applied cannot control")

    def _value_after(self, index: int) -> Optional[TypedValue]:
        """The value in force right after chain step ``index``, following the chain in its applied order. Before the
        first step it is the value every original statement (superseded, not a change of the chain) agrees on;
        statements that disagree, or none at all, give no value."""
        if index < 0:
            changes = {s.change for s in self.chain}
            originals = [e.value for e in self.evidence
                         if e.role is EvidenceRole.SUPERSEDED and e.ref not in changes and e.value is not None]
            if not originals or any(v.value_key() != originals[0].value_key() for v in originals):
                return None
            return originals[0]
        step = self.chain[index]
        if step.verification not in VERIFIED:
            return None
        stated = next((e.value for e in self.evidence if e.ref == step.change and e.value is not None), None)
        if step.op in ("set", "patch"):   # a patch with a stated value sets that value at its place in the chain
            return stated
        if step.op == "relative":
            base = self._value_after(index - 1)
            result = apply_relative(base, stated) if base is not None and stated is not None else None
        elif step.op == "setref":
            refs = [e.value for e in self.evidence if e.role is EvidenceRole.REFERENCE and e.value is not None]
            result = apply_setref(refs[0], stated) if len(refs) == 1 else None
        else:
            return None
        if result is not None and not self.slot.signed and _is_negative(result):
            return None
        return result

    def _check_membership(self, controlling: List[EvidenceItem]) -> None:
        """Every instrument that contributes a controlling item or a change of the chain is established as a member
        of the family by verified evidence from that instrument itself (or a person). A register listing only
        corroborates, and one instrument's heading never covers another instrument."""
        established = {(e.source_id, e.source_version) for e in self.evidence
                       if e.role is EvidenceRole.MEMBERSHIP and e.membership_kind in ESTABLISHING_EVIDENCE
                       and e.verification in VERIFIED}
        by_ref = {e.ref: e for e in self.evidence}
        contributors = {(c.source_id, c.source_version) for c in controlling}
        contributors |= {(by_ref[s.change].source_id, by_ref[s.change].source_version) for s in self.chain}
        missing = sorted(contributors - established)
        if missing:
            raise ResolvedFactError(f"family membership is not established for {len(missing)} contributing "
                                    "instrument(s): each needs a verified recital, heading, contract id or a "
                                    "person's confirmation of its own; a register listing only corroborates")

    def _check_status(self) -> None:
        st = self.status
        controlling = [e for e in self.evidence if e.role is EvidenceRole.CONTROLLING]
        unc = set(self.uncertainty)
        basis = {b.kind for b in self.basis}
        self._check_labels()
        self._check_basis_against_chain()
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
            self._check_membership(controlling)
            if st is FactStatus.DELETED and not basis & {BasisKind.DELETION, BasisKind.REVOCATION}:
                raise ResolvedFactError("a deleted fact's basis is a deletion or a revocation")
            self._check_time()
            self._check_value(controlling)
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
        """Deprecated: a consumer presents a figure only through its ``FactDecision`` (``decision.presentable_value``). This
        stays False for a fact without a complete analysis (every ``v1`` fact)."""
        return self.status in VALUE_STATUSES and self.analysis is not None and self.analysis.complete

    def status_of(self, ref: str) -> Optional[FactStatus]:
        """The status an evidence item renders with (the first role it appears in, by role order)."""
        for e in self.evidence:
            if e.ref == ref:
                return e.status
        return None

    # ------------------------------------------------------------------ forms
    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "schema": FACT_SCHEMA if self.analysis is None else FACT_SCHEMA_V2, "slot": self.slot.to_dict(), "as_of": self.as_of, "status": self.status.value,
            "evidence": [e.to_dict() for e in self.evidence], "completeness": self.completeness.to_dict(),
            "snapshot_id": self.snapshot_id, "reader_scope": self.reader_scope.to_dict(),
            "chain": [s.to_dict() for s in self.chain], "basis": [b.to_dict() for b in self.basis],
            "alternatives": [a.to_dict() for a in self.alternatives],
            "uncertainty": [u.value for u in self.uncertainty], "gaps": list(self.gaps)}
        if self.value is not None:
            d["value"] = self.value.to_dict()
        if self.analysis is not None:
            d["analysis"] = self.analysis.to_dict()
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
                      optional=("value", "analysis"), ctx="resolved fact")
        if d["schema"] == FACT_SCHEMA and "analysis" in d:
            raise ResolvedFactError(f"a {FACT_SCHEMA} fact carries no analysis; one with an analysis is {FACT_SCHEMA_V2}")
        if d["schema"] == FACT_SCHEMA_V2 and not isinstance(d.get("analysis"), dict):
            raise ResolvedFactError(f"a {FACT_SCHEMA_V2} fact carries its analysis")
        if d["schema"] not in (FACT_SCHEMA, FACT_SCHEMA_V2):
            raise ResolvedFactError(f"unsupported resolved fact schema {d['schema']!r}")
        return cls(SlotRef.from_dict(d["slot"]), d["as_of"], d["status"],
                   tuple(EvidenceItem.from_dict(e) for e in d["evidence"]), Completeness.from_dict(d["completeness"]),
                   d["snapshot_id"], ReaderScope.from_dict(d["reader_scope"]), _value_from(d.get("value")),
                   tuple(ChainStep.from_dict(s) for s in d["chain"]),
                   tuple(ResolutionBasis.from_dict(b) for b in d["basis"]),
                   tuple(Alternative.from_dict(a) for a in d["alternatives"]), tuple(d["uncertainty"]),
                   tuple(d["gaps"]), FactAnalysis.from_dict(d["analysis"]) if "analysis" in d else None)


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


def check_fact_in_context(f: "ResolvedFact", *, snapshot_id: str, as_of: str, reader_scope: ReaderScope,
                          analysis_by_key: Optional[Mapping[Tuple[str, str], DocumentAnalysis]]) -> None:
    """The per-fact checks of a context, shared by :class:`ResolvedContext` and the consumer validator (one function, so the
    two paths cannot drift): the fact is resolved on the context's snapshot, as-of date and reader scope; in a ``v2`` context
    (``analysis_by_key`` given) it carries its analysis, the context's analysis covers every document of its evidence, and it
    is not complete over a document the context lists as analysed in part."""
    if f.snapshot_id != snapshot_id:
        raise ResolvedFactError("every fact is resolved on the context's snapshot (no mixed snapshots)")
    if f.as_of != as_of or f.reader_scope.digest != reader_scope.digest:
        raise ResolvedFactError("every fact shares the context's as-of date and reader scope")
    if analysis_by_key is None:
        return
    if f.analysis is None:
        raise ResolvedFactError(f"every fact of a {CONTEXT_SCHEMA_V2} context carries its analysis")
    keys = {(e.source_id, e.source_version) for e in f.evidence} | {x.key for x in f.analysis.documents}
    for k in sorted(keys):
        x = analysis_by_key.get(k)
        if x is None:
            raise ResolvedFactError(f"the context's analysis does not cover {k[0]}@{k[1]}")
        if f.analysis.complete and not x.complete:
            raise ResolvedFactError(f"fact {f.slot.ref!r} is complete over {k[0]}@{k[1]}, which the context says was "
                                    f"analysed in part ({[r.value for r in x.reasons]})")


def check_annotation(a: "LineAnnotation", fact: "ResolvedFact", passage: "Passage") -> None:
    """A quoted line's label agrees with its fact: it cites evidence of the slot, from its passage's document, with that
    evidence's status (and an incomplete slot's lines are withheld)."""
    want = fact.status_of(a.ref)
    if want is None:
        raise ResolvedFactError(f"line {a.line_id!r} cites {a.ref!r}, which is not evidence of its slot")
    item = next(e for e in fact.evidence if e.ref == a.ref)
    if (item.scope.key(), item.source_id, item.source_version) != (passage.scope.key(), passage.source_id,
                                                                   passage.source_version):
        raise ResolvedFactError(f"line {a.line_id!r} cites evidence from another document than its passage")
    if fact.status is FactStatus.INCOMPLETE and a.status is not FactStatus.INCOMPLETE:
        raise ResolvedFactError(f"line {a.line_id!r} states an incomplete slot and is withheld")
    if a.status is not want:
        raise ResolvedFactError(f"line {a.line_id!r} is labelled {a.status.value}, but its evidence is {want.value}")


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
    analysis: Optional[Tuple[DocumentAnalysis, ...]] = None   # v2: every document of the reader scope, document-wide reasons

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
        if self.analysis is not None:
            try:
                from .analysis import _documents
                object.__setattr__(self, "analysis", _documents(tuple(self.analysis), "context analysis"))
            except AnalysisError as exc:
                raise ResolvedFactError(str(exc)) from None
        ids = [p.id for p in self.passages]
        if len(set(ids)) != len(ids):
            raise ResolvedFactError("passage ids are unique")
        for p in self.passages:
            if not self.reader_scope.contains(p.scope):
                raise ResolvedFactError(f"passage {p.id!r} comes from a scope outside the reader scope")
        slots = [f.slot.ref for f in self.facts]
        if len(set(slots)) != len(slots):
            raise ResolvedFactError("one fact per slot")
        by_key = {x.key: x for x in self.analysis} if self.analysis is not None else None
        for f in self.facts:
            check_fact_in_context(f, snapshot_id=self.snapshot_id, as_of=self.as_of, reader_scope=self.reader_scope,
                                  analysis_by_key=by_key)
        by_slot = {f.slot.ref: f for f in self.facts}
        by_id = {p.id: p for p in self.passages}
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
            check_annotation(a, fact, by_id[a.passage_id])
        self._check_analysis()

    def _check_analysis(self) -> None:
        """v2: the context lists every document of its passages and facts (document-wide reasons), every fact carries its
        analysis, and no fact is complete over a document the context says was analysed in part."""
        if self.analysis is None:
            if any(f.analysis is not None for f in self.facts):
                raise ResolvedFactError(f"a context with analysed facts is {CONTEXT_SCHEMA_V2} and carries its document analysis")
            return
        by_key = {x.key: x for x in self.analysis}
        need = {(p.source_id, p.source_version) for p in self.passages}
        missing = sorted(need - set(by_key))
        if missing:
            raise ResolvedFactError(f"the context's analysis does not cover {len(missing)} document(s) it cites")

    def withheld_lines(self) -> Tuple[Tuple[str, str], ...]:
        """``(passage_id, line_id)`` of every line a consumer must not show: every annotated line of a slot whose
        fact is ``incomplete``, decided by the fact's status, whatever a label says."""
        incomplete = {f.slot.ref for f in self.facts if f.status is FactStatus.INCOMPLETE}
        return tuple(sorted({(a.passage_id, a.line_id) for a in self.line_annotations
                             if a.slot in incomplete or a.status is FactStatus.INCOMPLETE}))

    def fact(self, slot_ref: str) -> Optional[ResolvedFact]:
        for f in self.facts:
            if f.slot.ref == slot_ref:
                return f
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {"schema": CONTEXT_SCHEMA if self.analysis is None else CONTEXT_SCHEMA_V2, "snapshot_id": self.snapshot_id,
                "as_of": self.as_of,
                "reader_scope": self.reader_scope.to_dict(), "passages": [p.to_dict() for p in self.passages],
                "line_annotations": [a.to_dict() for a in self.line_annotations],
                "facts": [f.to_dict() for f in self.facts], "gaps": list(self.gaps),
                **({"analysis": [x.to_dict() for x in self.analysis]} if self.analysis is not None else {})}

    def canonical_form(self) -> Dict[str, Any]:
        return self.to_dict()

    @property
    def id(self) -> str:
        return content_hash(self.canonical_form())

    @classmethod
    def from_dict(cls, data: Any) -> "ResolvedContext":
        d = only_keys(data, required=("schema", "snapshot_id", "as_of", "reader_scope", "passages",
                                      "line_annotations", "facts", "gaps"), optional=("analysis",), ctx="resolved context")
        if d["schema"] == CONTEXT_SCHEMA and "analysis" in d:
            raise ResolvedFactError(f"a {CONTEXT_SCHEMA} context carries no analysis")
        if d["schema"] == CONTEXT_SCHEMA_V2 and not isinstance(d.get("analysis"), list):
            raise ResolvedFactError(f"a {CONTEXT_SCHEMA_V2} context carries its document analysis (a list)")
        if d["schema"] not in (CONTEXT_SCHEMA, CONTEXT_SCHEMA_V2):
            raise ResolvedFactError(f"unsupported resolved context schema {d['schema']!r}")
        return cls(d["snapshot_id"], d["as_of"], ReaderScope.from_dict(d["reader_scope"]),
                   tuple(Passage.from_dict(p) for p in d["passages"]),
                   tuple(LineAnnotation.from_dict(a) for a in d["line_annotations"]),
                   tuple(ResolvedFact.from_dict(f) for f in d["facts"]), tuple(d["gaps"]),
                   tuple(DocumentAnalysis.from_dict(x) for x in d["analysis"]) if "analysis" in d else None)
