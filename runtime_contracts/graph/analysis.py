"""Analysis completeness and person confirmation for resolved contract facts (``aos.resolved-fact/v2``).

A resolver states how completely it analysed the documents behind a fact, so that no limit, truncation, timeout, missing model
or unfinished processing can pass for a complete answer.

* :class:`DocumentAnalysis`: one document version, identified by ``(source_id, source_version)`` (the registration and the
  document's content hash), with the reasons its analysis is partial, the number of sentences in it that could change the
  fact and are unresolved, and the number waiting for a person.
* :class:`FactAnalysis`: one fact: fact-level reasons, the analysis of the documents behind it, the verifier version and the
  time of the analysis. ``complete`` is derived: at least one document, and no reason anywhere.

Reasons (:class:`AnalysisReason`):

=====================  =============================================================================================
reason                 meaning
=====================  =============================================================================================
``truncated``          a length, count or work bound stopped the reading
``timeout``            a deadline or watchdog fired
``not_processed``      a document or registration was not (yet) analysed, or its analysis is not available
``unread_candidates``  sentences that could change the fact were read by no rule and are not resolved
``model_negative``     only a model's "no change" answer says a sentence leaves the fact alone; that never suffices
``unconfirmed``        a model-proposed reading waits for a person's confirmation
``model_unavailable``  model-assisted reading was configured and gave no answer
``model_not_used``     model-assisted reading is not configured
=====================  =============================================================================================

Normative rule (owner decision 2026-12-06): **every reason withholds the value**. A fact that presents a value
(``in_force``, ``deleted``) needs a complete analysis; there is no disclosable exception. A resolver withholds only the facts
an unread sentence could change (``incomplete``, with the reasons): a fact whose documents have nothing unread is shown.

:class:`HumanConfirmation` records a named person's acceptance of an item: who, when, the binding digest (:func:`binding_of`,
a normative recipe over the slot, the value, the evidence span and document content hash, the extractor, the verifier version
and the content hash of every document of the family), the verifier version, those document hashes, and a reference to the
approval record. Identity, authorization and signing belong to the agentic-os identity and approvals layer, which issues the
approval record and verifies it when the fact is used; this contract checks the record's shape and its binding only.
"""
from __future__ import annotations

import enum
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, FrozenSet, Iterable, Optional, Tuple

from ..canonical import canonical_json
from ._util import only_keys, req_str
from .errors import GraphContractError

#: The binding recipe's version (part of every binding).
BINDING_RECIPE = "aos.confirmation-binding/v3"


class AnalysisError(GraphContractError):
    """An analysis or confirmation record breaks a rule."""


class AnalysisReason(str, enum.Enum):
    TRUNCATED = "truncated"
    TIMEOUT = "timeout"
    NOT_PROCESSED = "not_processed"
    UNREAD_CANDIDATES = "unread_candidates"
    MODEL_NEGATIVE = "model_negative"
    UNCONFIRMED = "unconfirmed"
    MODEL_UNAVAILABLE = "model_unavailable"
    MODEL_NOT_USED = "model_not_used"


#: Reasons a value may be shown with. Empty by owner decision (2026-12-06): every reason withholds.
DISCLOSABLE_REASONS: FrozenSet[AnalysisReason] = frozenset()

_TS = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$", re.ASCII)
_HEX64 = re.compile(r"^[0-9a-f]{64}$", re.ASCII)


def parse_utc(value: Any, name: str) -> datetime:
    """A real UTC instant written ``YYYY-MM-DDTHH:MM:SSZ``."""
    if not isinstance(value, str) or not _TS.match(value):
        raise AnalysisError(f"{name} is a UTC timestamp 'YYYY-MM-DDTHH:MM:SSZ'")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise AnalysisError(f"{name} is not a real date and time: {value!r}") from None


def _reasons(values: Any, ctx: str) -> Tuple[AnalysisReason, ...]:
    if not isinstance(values, (list, tuple)):
        raise AnalysisError(f"{ctx}: reasons is a list")
    out = []
    for v in values:
        try:
            out.append(v if isinstance(v, AnalysisReason) else AnalysisReason(v))
        except (ValueError, TypeError):
            raise AnalysisError(f"{ctx}: unknown analysis reason {v!r}") from None
    if len(set(out)) != len(out):
        raise AnalysisError(f"{ctx}: a reason is listed twice")
    return tuple(sorted(out, key=lambda r: r.value))


def _count(v: Any, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise AnalysisError(f"{name} must be a non-negative integer")
    return v


def _bool(v: Any, name: str) -> bool:
    if not isinstance(v, bool):
        raise AnalysisError(f"{name} is a boolean")
    return v


@dataclass(frozen=True)
class DocumentAnalysis:
    """How completely one document version was analysed: for one fact (in :class:`FactAnalysis`), or for every fact it
    could affect (in a context: document-wide reasons only)."""

    source_id: str                    # the registration (as in evidence and coverage records)
    source_version: str               # the document's content hash
    path: str = ""                    # the document inside its registration (shown; not part of its identity)
    reasons: Tuple[AnalysisReason, ...] = ()
    unresolved_candidates: int = 0    # sentences that could change the fact and are not resolved
    pending_confirmations: int = 0    # model-proposed readings waiting for a person
    detail: str = ""

    def __post_init__(self) -> None:
        req_str(self.source_id, "analysis.source_id")
        req_str(self.source_version, "analysis.source_version", max_len=200)
        req_str(self.path, "analysis.path", allow_empty=True)
        req_str(self.detail, "analysis.detail", max_len=500, allow_empty=True)
        object.__setattr__(self, "reasons", _reasons(self.reasons, "document analysis"))
        _count(self.unresolved_candidates, "analysis.unresolved_candidates")
        _count(self.pending_confirmations, "analysis.pending_confirmations")
        if self.unresolved_candidates and AnalysisReason.UNREAD_CANDIDATES not in self.reasons:
            raise AnalysisError("unresolved candidates need the reason 'unread_candidates'")
        if self.pending_confirmations and AnalysisReason.UNCONFIRMED not in self.reasons:
            raise AnalysisError("a pending confirmation needs the reason 'unconfirmed'")

    @property
    def key(self) -> Tuple[str, str]:
        return (self.source_id, self.source_version)

    @property
    def complete(self) -> bool:
        return not self.reasons

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"source_id": self.source_id, "source_version": self.source_version,
                             "reasons": [r.value for r in self.reasons], "complete": self.complete}
        if self.path:
            d["path"] = self.path
        if self.unresolved_candidates:
            d["unresolved_candidates"] = self.unresolved_candidates
        if self.pending_confirmations:
            d["pending_confirmations"] = self.pending_confirmations
        if self.detail:
            d["detail"] = self.detail
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "DocumentAnalysis":
        d = only_keys(data, required=("source_id", "source_version", "reasons", "complete"),
                      optional=("path", "unresolved_candidates", "pending_confirmations", "detail"), ctx="document analysis")
        complete = _bool(d["complete"], "analysis.complete")
        obj = cls(d["source_id"], d["source_version"], d.get("path", ""), _reasons(d["reasons"], "document analysis"),
                  d.get("unresolved_candidates", 0), d.get("pending_confirmations", 0), d.get("detail", ""))
        if complete != obj.complete:
            raise AnalysisError("analysis.complete does not follow from its reasons")
        return obj


def _documents(docs: Any, ctx: str) -> Tuple[DocumentAnalysis, ...]:
    if not isinstance(docs, (list, tuple)) or not all(isinstance(x, DocumentAnalysis) for x in docs):
        raise AnalysisError(f"{ctx}: documents is a list of DocumentAnalysis")
    keys = [x.key for x in docs]
    if len(set(keys)) != len(keys):
        raise AnalysisError(f"{ctx}: a document (source_id, source_version) is listed once")
    return tuple(sorted(docs, key=lambda x: x.key))


@dataclass(frozen=True)
class FactAnalysis:
    """How completely the documents behind one fact were analysed. ``complete`` is derived: at least one document, and no
    reason at the fact level or in any document."""

    documents: Tuple[DocumentAnalysis, ...]
    reasons: Tuple[AnalysisReason, ...] = ()
    verifier_version: str = ""            # the verifier the analysis ran with (a confirmation must name the same)
    analysed_at: str = ""                 # UTC instant of the analysis (no confirmation may be later)

    def __post_init__(self) -> None:
        object.__setattr__(self, "documents", _documents(self.documents, "fact analysis"))
        object.__setattr__(self, "reasons", _reasons(self.reasons, "fact analysis"))
        req_str(self.verifier_version, "analysis.verifier_version", max_len=100)
        parse_utc(self.analysed_at, "analysis.analysed_at")

    @property
    def all_reasons(self) -> Tuple[AnalysisReason, ...]:
        return tuple(sorted(set(self.reasons) | {r for x in self.documents for r in x.reasons}, key=lambda r: r.value))

    @property
    def complete(self) -> bool:
        return bool(self.documents) and not self.all_reasons

    @property
    def unresolved_candidates(self) -> int:
        return sum(x.unresolved_candidates for x in self.documents)

    @property
    def pending_confirmations(self) -> int:
        return sum(x.pending_confirmations for x in self.documents)

    def document(self, source_id: str, source_version: str) -> Optional[DocumentAnalysis]:
        return next((x for x in self.documents if x.key == (source_id, source_version)), None)

    def to_dict(self) -> Dict[str, Any]:
        return {"documents": [x.to_dict() for x in self.documents], "reasons": [r.value for r in self.reasons],
                "verifier_version": self.verifier_version, "analysed_at": self.analysed_at, "complete": self.complete}

    @classmethod
    def from_dict(cls, data: Any) -> "FactAnalysis":
        d = only_keys(data, required=("documents", "reasons", "verifier_version", "analysed_at", "complete"),
                      ctx="fact analysis")
        if not isinstance(d["documents"], list):
            raise AnalysisError("fact analysis: documents is a list")
        complete = _bool(d["complete"], "analysis.complete")
        obj = cls(tuple(DocumentAnalysis.from_dict(x) for x in d["documents"]), _reasons(d["reasons"], "fact analysis"),
                  d["verifier_version"], d["analysed_at"])
        if complete != obj.complete:
            raise AnalysisError("analysis.complete does not follow from its reasons and documents")
        return obj


@dataclass(frozen=True)
class HumanConfirmation:
    """A named person's acceptance of an item, bound to exactly what was shown (:func:`binding_of`)."""

    person: str
    at: str                               # UTC, "YYYY-MM-DDTHH:MM:SSZ"
    binding: str                          # sha256 hex of the binding recipe
    verifier_version: str
    documents: Tuple[str, ...]            # content hashes of every document of the family the decision depended on
    approval_ref: str                     # the approval record issued by the identity and approvals layer
    signature_ref: str                    # that layer's signature over ``binding`` (verified by the consumer when used)
    relation: Optional[Dict[str, Any]] = None   # the confirmed relationship: the chain step's content (``step_content``)

    def __hash__(self) -> int:
        return hash((self.binding, self.person, self.at))

    def __post_init__(self) -> None:
        req_str(self.person, "confirmation.person", max_len=200)
        parse_utc(self.at, "confirmation.at")
        if not isinstance(self.binding, str) or not _HEX64.match(self.binding):
            raise AnalysisError("confirmation.binding is a sha256 hex digest")
        req_str(self.verifier_version, "confirmation.verifier_version", max_len=100)
        req_str(self.approval_ref, "confirmation.approval_ref", max_len=500)
        req_str(self.signature_ref, "confirmation.signature_ref", max_len=500)
        if self.relation is not None:
            if not isinstance(self.relation, dict):
                raise AnalysisError("confirmation.relation is an object (a chain step's content)")
            object.__setattr__(self, "relation", json.loads(canonical_json(self.relation)))
        docs = self.documents
        if not isinstance(docs, (list, tuple)) or not docs:
            raise AnalysisError("a confirmation names the documents it depended on")
        for x in docs:
            req_str(x, "confirmation.documents[]", max_len=200)
        if len(set(docs)) != len(docs):
            raise AnalysisError("a document hash is listed twice in a confirmation")
        object.__setattr__(self, "documents", tuple(sorted(docs)))

    def to_dict(self) -> Dict[str, Any]:
        return {"person": self.person, "at": self.at, "binding": self.binding, "verifier_version": self.verifier_version,
                "documents": list(self.documents), "approval_ref": self.approval_ref, "signature_ref": self.signature_ref,
                **({"relation": self.relation} if self.relation is not None else {})}

    @classmethod
    def from_dict(cls, data: Any) -> "HumanConfirmation":
        d = only_keys(data, required=("person", "at", "binding", "verifier_version", "documents", "approval_ref",
                                      "signature_ref"), optional=("relation",), ctx="confirmation")
        if not isinstance(d["documents"], list):
            raise AnalysisError("confirmation.documents is a list")
        return cls(d["person"], d["at"], d["binding"], d["verifier_version"], tuple(d["documents"]), d["approval_ref"],
                   d["signature_ref"], d.get("relation"))


def binding_of(*, slot: Dict[str, Any], item: Dict[str, Any], relation: Optional[Dict[str, Any]], verifier_version: str,
               documents: Iterable[str]) -> str:
    """The normative binding of a confirmation (v3): sha256 (hex) of the canonical JSON of

    ``{"recipe": BINDING_RECIPE, "slot": <the slot's wire form>, "item": <the confirmed item's content>, "relation": <the
    confirmed relationship (a chain step's content) or null>, "verifier_version": <str>, "documents": <sorted content hashes
    of every family document>}``.

    The item's content is its whole wire form except what resolution assigns rather than what was confirmed (role, status,
    superseded_by, verification and the record itself: ``resolved.item_content``); the relationship is a chain step's whole
    wire form except its verification, precedence and record (``resolved.step_content``). So everything the person was shown
    and everything added to those records later is covered: the value and its raw form, the controlling text and its offsets,
    the span, the document, the extractor, the ref, the kind, the dates, the operation, the slot (label, term, signed). The
    binding is public, so a producer can recompute it for altered evidence: what makes a record authentic is the approvals
    layer's signature (``HumanConfirmation.signature_ref``), which the consumer verifies when it uses the fact."""
    body = {"recipe": BINDING_RECIPE, "slot": slot, "item": item, "relation": relation, "verifier_version": verifier_version,
            "documents": sorted(set(documents))}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


__all__ = ["AnalysisError", "AnalysisReason", "BINDING_RECIPE", "DISCLOSABLE_REASONS", "DocumentAnalysis", "FactAnalysis",
           "HumanConfirmation", "binding_of", "parse_utc"]
