"""``FactDecision``: the one validated effective-state decision per contractual fact (``aos.fact-decision/v1``).

A consumer presents a figure as current only when the fact's decision says so (``presentable_current``), and never promotes
evidence to current status on its own. The decision is derived from a resolved fact (``aos.resolved-fact/v2``) and the inputs
it was resolved from; nothing in it is set freely:

* ``contract_version``: the resolution contract the producer implements. An unsupported version fails closed
  (:class:`UnsupportedContractVersion`); there is no fallback.
* ``fact_ref`` (the slot ref), ``as_of`` and ``resolution_version``: the sha256 hex of the canonical JSON of the
  :class:`ResolutionInputs` (family document hashes, extractor, linker and verifier versions, the confirmation set), the fact
  ref, the as-of date and the snapshot id. A change of any input gives another resolution version.
* ``presentable_current``: derived, never stored freely: the status presents a value (``in_force``, ``deleted``) **and** the
  fact's analysis is present and complete **and** the contract version is supported. A ``v1`` fact (no analysis) is never
  presentable.
* ``status``, ``value`` (only when presentable), ``reasons`` (the analysis reasons and the uncertainty), and four labelled lists
  of :class:`DecisionEntry`: ``citations`` (every evidence item with its label), ``candidates`` (values of a withheld fact,
  labelled ``candidate``), ``history`` (earlier values, labelled ``not_currently_applicable``) and ``confirmations`` (the
  confirmation bindings the decision depends on). Every entry carries the decision's ``fact_ref`` and ``resolution_version``; a
  consumer that exports or cites an entry keeps both.

:func:`decide` builds the decision from a fact; :func:`check_decision` checks one against its fact (the shared validator calls
it for every fact of a context); :func:`presentable_value` is the only way a consumer should obtain a current figure.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from ..canonical import canonical_json
from ._util import only_keys, req_str
from .errors import GraphContractError
from .typed_value import TypedValue

DECISION_SCHEMA = "aos.fact-decision/v1"
#: The resolution contract this package implements. A decision naming any other version fails closed.
CONTRACT_VERSION = "aos.resolution-contract/1"
SUPPORTED_CONTRACT_VERSIONS: Tuple[str, ...] = (CONTRACT_VERSION,)
ENTRY_KINDS = ("citation", "candidate", "history", "confirmation")
NOT_CURRENT = "not_currently_applicable"
#: The labels an entry renders with: a fact status (citations), ``candidate``, :data:`NOT_CURRENT` (history) and ``confirmed``.
ENTRY_LABELS = frozenset({"in_force", "deleted", "superseded", "conditional", "conflicted", "unresolved", "not_stated",
                          "incomplete", "candidate", NOT_CURRENT, "confirmed"})
_HEX64 = re.compile(r"^[0-9a-f]{64}$", re.ASCII)


class DecisionError(GraphContractError):
    """A fact decision is malformed or does not follow from its fact."""


class UnsupportedContractVersion(DecisionError):
    """The decision names a resolution contract version this consumer does not implement: withhold."""


class ContradictoryDecision(DecisionError):
    """The decision does not follow from its fact (status, value, completeness, reasons, citations, candidates, history)."""


class DecisionConfirmationMismatch(DecisionError):
    """The decision's confirmation set, or a confirmation's documents, do not match its fact and inputs."""


class IncompleteInputs(DecisionError):
    """A document the decision was resolved from is covered by no analysis."""


def _strs(v: Any, name: str) -> Tuple[str, ...]:
    if not isinstance(v, (list, tuple)):
        raise DecisionError(f"{name} is a list")
    for x in v:
        req_str(x, f"{name}[]", max_len=200)
    if len(set(v)) != len(v):
        raise DecisionError(f"{name} lists an item twice")
    return tuple(sorted(v))


@dataclass(frozen=True)
class ResolutionInputs:
    """What a fact was resolved from."""

    documents: Tuple[str, ...]            # content hashes of every document of the fact's family
    extractor_version: str
    linker_version: str
    verifier_version: str
    confirmations: Tuple[str, ...] = ()   # bindings of the confirmations the resolution applied

    def __post_init__(self) -> None:
        object.__setattr__(self, "documents", _strs(self.documents, "inputs.documents"))
        if not self.documents:
            raise DecisionError("a resolution names the documents it was resolved from")
        for n in ("extractor_version", "linker_version", "verifier_version"):
            req_str(getattr(self, n), f"inputs.{n}", max_len=200)
        from .resolved import free_text_problem
        for n in ("extractor_version", "linker_version"):
            if free_text_problem(getattr(self, n)):
                # N4: shown like free text; a producer spells a version with digits by resolved.digit_free (lossless)
                raise DecisionError(f"inputs.{n} is free text (spell digits with resolved.digit_free)")
        object.__setattr__(self, "confirmations", _strs(self.confirmations, "inputs.confirmations"))

    def to_dict(self) -> Dict[str, Any]:
        return {"documents": list(self.documents), "extractor_version": self.extractor_version,
                "linker_version": self.linker_version, "verifier_version": self.verifier_version,
                "confirmations": list(self.confirmations)}

    @classmethod
    def from_dict(cls, data: Any) -> "ResolutionInputs":
        d = only_keys(data, required=("documents", "extractor_version", "linker_version", "verifier_version", "confirmations"),
                      ctx="resolution inputs")
        return cls(_strs(d["documents"], "inputs.documents"), d["extractor_version"], d["linker_version"],
                   d["verifier_version"], _strs(d["confirmations"], "inputs.confirmations"))


def resolution_version(contract_version: str, fact_ref: str, as_of: str, snapshot_id: str, inputs: ResolutionInputs) -> str:
    body = {"contract_version": contract_version, "fact_ref": fact_ref, "as_of": as_of, "snapshot_id": snapshot_id,
            "inputs": inputs.to_dict()}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DecisionEntry:
    """One labelled entry of a decision, bound to its fact and resolution version."""

    fact_ref: str
    resolution_version: str
    kind: str                             # citation | candidate | history | confirmation
    ref: str                              # the evidence ref, or the confirmation binding
    label: str                            # the status it renders with (candidate, not_currently_applicable, ...)
    value: Optional[TypedValue] = None

    def __post_init__(self) -> None:
        req_str(self.fact_ref, "entry.fact_ref")
        if not isinstance(self.resolution_version, str) or not _HEX64.match(self.resolution_version):
            raise DecisionError("entry.resolution_version is a sha256 hex digest")
        if self.kind not in ENTRY_KINDS:
            raise DecisionError(f"entry.kind is one of {ENTRY_KINDS}")
        req_str(self.ref, "entry.ref")
        req_str(self.label, "entry.label", max_len=100)
        if self.label not in ENTRY_LABELS:
            # L2: an entry label is a word of the vocabulary, never free text that could carry a figure
            raise DecisionError(f"entry.label is one of {sorted(ENTRY_LABELS)}")
        if self.value is not None and not isinstance(self.value, TypedValue):
            raise DecisionError("entry.value is a TypedValue")
        if self.kind in ("candidate",) and self.label != "candidate":
            raise ContradictoryDecision("a candidate entry is labelled 'candidate'")
        if self.kind == "history" and self.label != NOT_CURRENT:
            raise ContradictoryDecision(f"a history entry is labelled {NOT_CURRENT!r}")

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"fact_ref": self.fact_ref, "resolution_version": self.resolution_version, "kind": self.kind,
                             "ref": self.ref, "label": self.label}
        if self.value is not None:
            d["value"] = self.value.to_dict()
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "DecisionEntry":
        d = only_keys(data, required=("fact_ref", "resolution_version", "kind", "ref", "label"), optional=("value",),
                      ctx="decision entry")
        return cls(d["fact_ref"], d["resolution_version"], d["kind"], d["ref"], d["label"],
                   TypedValue.from_dict(d["value"]) if "value" in d else None)


@dataclass(frozen=True)
class FactDecision:
    contract_version: str
    fact_ref: str
    as_of: str
    snapshot_id: str
    resolution_version: str
    inputs: ResolutionInputs
    status: str
    analysis_complete: bool
    value: Optional[TypedValue] = None
    reasons: Tuple[str, ...] = ()
    citations: Tuple[DecisionEntry, ...] = ()
    candidates: Tuple[DecisionEntry, ...] = ()
    history: Tuple[DecisionEntry, ...] = ()
    confirmations: Tuple[DecisionEntry, ...] = ()
    unbound_entries: int = field(default=0, compare=False)   # entries dropped as bound to another fact or resolution

    def __post_init__(self) -> None:
        if self.contract_version not in SUPPORTED_CONTRACT_VERSIONS:
            raise UnsupportedContractVersion(f"resolution contract {self.contract_version!r} is not supported: withhold")
        req_str(self.fact_ref, "decision.fact_ref")
        if unicodedata.normalize("NFC", self.fact_ref) != self.fact_ref:
            raise DecisionError("decision.fact_ref is not in Unicode NFC form")
        req_str(self.as_of, "decision.as_of", max_len=10)
        req_str(self.snapshot_id, "decision.snapshot_id")
        if not isinstance(self.inputs, ResolutionInputs):
            raise DecisionError("decision.inputs is ResolutionInputs")
        if not isinstance(self.analysis_complete, bool):
            raise DecisionError("decision.analysis_complete is a boolean")
        want = resolution_version(self.contract_version, self.fact_ref, self.as_of, self.snapshot_id, self.inputs)
        if self.resolution_version != want:
            raise DecisionError("decision.resolution_version does not follow from its inputs")
        object.__setattr__(self, "reasons", _strs(self.reasons, "decision.reasons"))
        unbound = 0
        for name in ("citations", "candidates", "history", "confirmations"):
            entries = tuple(getattr(self, name))
            kind = {"citations": "citation", "candidates": "candidate", "history": "history",
                    "confirmations": "confirmation"}[name]
            for e in entries:
                if not isinstance(e, DecisionEntry) or e.kind != kind:
                    raise DecisionError(f"decision.{name} holds {kind} entries")
            # an entry bound to another fact or resolution is unbound: dropped, never the fact's, and never withholding it
            bound = tuple(e for e in entries if (e.fact_ref, e.resolution_version) == (self.fact_ref, self.resolution_version))
            unbound += len(entries) - len(bound)
            keys = [canonical_json(e.to_dict()) for e in bound]
            if len(set(keys)) != len(keys):
                raise DecisionError(f"decision.{name} repeats an entry")
            if name == "confirmations" and len({e.ref for e in bound}) != len(bound):
                raise DecisionConfirmationMismatch("a confirmation binding is listed twice (H3)")
            object.__setattr__(self, name, tuple(sorted(bound, key=lambda e: (e.ref, e.label))))
        object.__setattr__(self, "unbound_entries", unbound)
        if {e.ref for e in self.confirmations} != set(self.inputs.confirmations):
            raise DecisionConfirmationMismatch("the decision's confirmations are not the confirmation set it was resolved from")
        if self.value is not None and not self.presentable_current:
            raise ContradictoryDecision("a decision that is not presentable as current carries no value")
        if self.presentable_current and self.value is None:
            raise ContradictoryDecision("a presentable decision carries its value")

    @property
    def presentable_current(self) -> bool:
        """Derived: a value status, a complete analysis, a supported contract. Never stored freely."""
        return self.status in ("in_force", "deleted") and self.analysis_complete and \
            self.contract_version in SUPPORTED_CONTRACT_VERSIONS

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"schema": DECISION_SCHEMA, "contract_version": self.contract_version, "fact_ref": self.fact_ref,
                             "as_of": self.as_of, "snapshot_id": self.snapshot_id,
                             "resolution_version": self.resolution_version, "inputs": self.inputs.to_dict(),
                             "status": self.status, "analysis_complete": self.analysis_complete,
                             "presentable_current": self.presentable_current, "reasons": list(self.reasons),
                             "citations": [e.to_dict() for e in self.citations],
                             "candidates": [e.to_dict() for e in self.candidates],
                             "history": [e.to_dict() for e in self.history],
                             "confirmations": [e.to_dict() for e in self.confirmations]}
        if self.value is not None:
            d["value"] = self.value.to_dict()
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "FactDecision":
        d = only_keys(data, required=("schema", "contract_version", "fact_ref", "as_of", "snapshot_id", "resolution_version",
                                      "inputs", "status", "analysis_complete", "presentable_current", "reasons", "citations",
                                      "candidates", "history", "confirmations"), optional=("value",), ctx="fact decision")
        if d["schema"] != DECISION_SCHEMA:
            raise DecisionError(f"unsupported decision schema {d['schema']!r}")
        for n in ("citations", "candidates", "history", "confirmations"):
            if not isinstance(d[n], list):
                raise DecisionError(f"decision.{n} is a list")
        obj = cls(d["contract_version"], d["fact_ref"], d["as_of"], d["snapshot_id"], d["resolution_version"],
                  ResolutionInputs.from_dict(d["inputs"]), d["status"], d["analysis_complete"],
                  TypedValue.from_dict(d["value"]) if "value" in d else None, _strs(d["reasons"], "decision.reasons"),
                  _entries(d["citations"]), _entries(d["candidates"]), _entries(d["history"]), _entries(d["confirmations"]))
        if d["presentable_current"] is not obj.presentable_current:
            raise ContradictoryDecision("decision.presentable_current is derived; the wire disagrees")
        return obj


def _entries(items) -> Tuple[DecisionEntry, ...]:
    """Entries of a wire list. One without a fact ref or resolution version is unbound and dropped; any other malformed
    entry makes the decision malformed."""
    out = []
    for x in items:
        if isinstance(x, dict) and (not isinstance(x.get("fact_ref"), str) or not isinstance(x.get("resolution_version"), str)
                                    or not _HEX64.match(x.get("resolution_version") or "")):
            continue
        out.append(DecisionEntry.from_dict(x))
    return tuple(out)


def derived_reasons(fact) -> Tuple[str, ...]:
    """The reasons a decision states: the analysis reasons, the uncertainty, and ``unsupported_version`` for a fact without an
    analysis (a ``v1`` fact)."""
    return tuple(sorted({r.value for r in (fact.analysis.all_reasons if fact.analysis is not None else ())} |
                        {u.value for u in fact.uncertainty} | ({"unsupported_version"} if fact.analysis is None else set())))


def decide(fact, inputs: ResolutionInputs, *, contract_version: str = CONTRACT_VERSION) -> FactDecision:
    """The decision of a resolved fact (deterministic). A fact without an analysis (``v1``) gets a withheld decision with the
    reason ``unsupported_version``; history is only what the fact itself marks superseded, never its controlling evidence."""
    rv = resolution_version(contract_version, fact.slot.ref, fact.as_of, fact.snapshot_id, inputs)
    complete = fact.analysis is not None and fact.analysis.complete
    present = fact.status.value in ("in_force", "deleted") and complete
    e = lambda kind, ref, label, value=None: DecisionEntry(fact.slot.ref, rv, kind, ref, label, value)  # noqa: E731
    first = {}
    for x in fact.evidence:
        first.setdefault(x.ref, x)
    # citations carry refs and labels only; a figure (a candidate's or a history entry's value) comes from an admissible item
    # only (resolved.admissible): an unverified, unbound or mislabelled item is cited without its value
    admitted = getattr(fact, "admitted", ()) if fact.analysis is not None else ()   # a v1 fact shows no figure at all
    shown = lambda x: x.value if x in admitted else None  # noqa: E731
    citations = tuple(e("citation", x.ref, x.status.value) for x in first.values())
    candidates = tuple({x.ref: e("candidate", x.ref, "candidate", shown(x))
                        for x in fact.evidence if x.role.value == "candidate"}.values())
    history = tuple({x.ref: e("history", x.ref, NOT_CURRENT, shown(x))
                     for x in fact.evidence if x.role.value == "superseded"}.values())
    confirmations = tuple(e("confirmation", b, "confirmed") for b in inputs.confirmations)
    return FactDecision(contract_version, fact.slot.ref, fact.as_of, fact.snapshot_id, rv, inputs, fact.status.value, complete,
                        fact.value if present else None, derived_reasons(fact), citations, candidates, history, confirmations)


def check_decision(decision: FactDecision, fact, *, context_documents: Optional[Iterable[str]] = None) -> None:
    """The decision is exactly the one :func:`decide` derives from its fact and inputs (every citation, candidate and history
    entry included: a bound set that misses one, adds one or repeats one is refused), the inputs name the analysis's verifier,
    cover every document of the fact, are each covered by the fact's or the context's analysis (``context_documents``), and
    every confirmation depended on exactly the inputs' documents."""
    if (decision.fact_ref, decision.as_of, decision.snapshot_id) != (fact.slot.ref, fact.as_of, fact.snapshot_id):
        raise ContradictoryDecision("the decision is for another fact, date or snapshot")
    want = decide(fact, decision.inputs, contract_version=decision.contract_version)
    for name in ("status", "analysis_complete", "reasons"):
        if getattr(want, name) != getattr(decision, name):
            raise ContradictoryDecision(f"the decision's {name} is not the one its fact gives")
    if json_key(want.value) != json_key(decision.value):
        raise ContradictoryDecision("the decision's value is not its fact's presentable value (compared in full, raw included)")
    for name in ("citations", "candidates", "history", "confirmations"):
        got = [canonical_json(x.to_dict()) for x in getattr(decision, name)]
        if len(set(got)) != len(got) or sorted(got) != sorted(canonical_json(x.to_dict()) for x in getattr(want, name)):
            raise ContradictoryDecision(f"the decision's {name} are not exactly its fact's (missing, added, altered or repeated)")
    bindings = {x.confirmation.binding for x in fact.evidence if x.confirmation is not None}
    if bindings != set(decision.inputs.confirmations):
        raise DecisionConfirmationMismatch("the decision's confirmation set is not its fact's")
    for x in fact.evidence:
        if x.confirmation is not None and set(x.confirmation.documents) != set(decision.inputs.documents):
            raise DecisionConfirmationMismatch("a confirmation did not depend on every document of the family; it is void")
    docs = {x.source_version for x in fact.evidence}
    covered = set(docs)
    if fact.analysis is not None:
        docs |= {x.source_version for x in fact.analysis.documents}
        covered |= {x.source_version for x in fact.analysis.documents}
        if decision.inputs.verifier_version != fact.analysis.verifier_version:
            raise ContradictoryDecision("the decision's verifier is not its analysis's")
    if not docs <= set(decision.inputs.documents):
        raise IncompleteInputs("the decision's inputs do not cover every document of its fact")
    covered |= set(context_documents or ())
    if not set(decision.inputs.documents) <= covered:
        raise IncompleteInputs("a document the decision was resolved from is covered by no analysis")


def json_key(v: Optional[TypedValue]) -> str:
    """A value's full wire form (raw text included) as a comparable key."""
    return canonical_json(v.to_dict()) if v is not None else "null"


def presentable_value(decision: Optional[FactDecision], fact, *, verifier_version: str,
                      context_documents: Optional[Iterable[str]] = None,
                      confirmation_verifier: Optional[Callable[[Any, str], bool]] = None) -> Optional[TypedValue]:
    """The figure a consumer may present as current, or None (withhold). It needs the decision, its validated ``fact`` and the
    consumer's approved ``verifier_version`` (H1: there is no decision-only path): the decision must be exactly the one its
    fact gives, resolved under that verifier, and the fact's own validated value is returned."""
    if decision is None or not isinstance(decision, FactDecision) or not decision.presentable_current:
        return None
    if fact is None or getattr(fact, "analysis", None) is None or not isinstance(verifier_version, str) or not verifier_version:
        return None
    if decision.inputs.verifier_version != verifier_version or fact.analysis.verifier_version != verifier_version:
        return None
    try:
        check_decision(decision, fact, context_documents=context_documents)
    except DecisionError:
        return None
    from .validate_resolved import confirmations_hold
    if not confirmations_hold(fact, confirmation_verifier):
        return None                       # N9: a person's record counts only once the consumer verified it
    return fact.value


__all__ = ["CONTRACT_VERSION", "ContradictoryDecision", "DECISION_SCHEMA", "DecisionConfirmationMismatch", "DecisionEntry",
           "DecisionError", "IncompleteInputs", "ENTRY_KINDS", "ENTRY_LABELS", "FactDecision", "NOT_CURRENT",
           "ResolutionInputs", "SUPPORTED_CONTRACT_VERSIONS", "UnsupportedContractVersion", "check_decision", "decide",
           "presentable_value", "resolution_version"]
