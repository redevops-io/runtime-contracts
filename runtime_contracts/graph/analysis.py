"""Analysis completeness and person confirmation for resolved contract facts (additive to ``aos.resolved-fact/v1``).

A resolver states how completely it analysed the documents behind a fact, per document and per fact, so that no limit,
truncation, timeout, unavailable model or unfinished processing can pass for a complete answer:

* :class:`DocumentAnalysis`: one document version, as analysed **for one fact** (or, in a context, for the whole reader
  scope): the reasons its analysis is partial, and how many sentences that could change the fact are unresolved or wait for
  a person;
* :class:`FactAnalysis`: one fact: fact-level reasons plus the analysis of every document of its family. ``complete`` is
  derived: no reason anywhere.

Reasons (:class:`AnalysisReason`):

====================  ==============================================================================================
reason                meaning
====================  ==============================================================================================
``truncated``         a length, count or work bound stopped the reading (a document, a candidate list, a request)
``timeout``           a deadline or watchdog fired
``not_processed``     a document or registration was not (yet) analysed, or its analysis is not available
``unread_candidates`` sentences that could change the fact were read by no rule and are not resolved
``model_negative``    only a model's "no change" answer says a sentence leaves the fact alone; that never suffices
``unconfirmed``       a model-proposed change of the fact waits for a person's confirmation
``model_unavailable`` model-assisted reading was configured and gave no answer; the rules' reading stands
``model_not_used``    model-assisted reading is not configured; the rules' reading stands
====================  ==============================================================================================

Normative rule (enforced by :class:`~.resolved.ResolvedFact`): a fact that presents a value (``in_force``, ``deleted``) with
an analysis may carry only the *disclosable* reasons (``model_unavailable``, ``model_not_used``: the reading the release
policy accepts with a stated limit), and then states that limit in ``gaps``. Every other reason withholds the value.

:class:`HumanConfirmation` records a named person's acceptance of a model-proposed item: who, when, the binding digest of
exactly what was shown, the verifier version and the content hash of every document the decision depended on. An evidence
item extracted by a model and verified by a person (``verified_human``) must carry it; a confirmation establishes the item
only, and every status rule (time, condition, conflict, membership, scope) still applies to the fact.
"""
from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Iterable, Tuple

from ._util import only_keys, req_str
from .errors import GraphContractError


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


#: The only reasons a fact may present a value with (stating the limit in its gaps).
DISCLOSABLE_REASONS: FrozenSet[AnalysisReason] = frozenset({AnalysisReason.MODEL_UNAVAILABLE, AnalysisReason.MODEL_NOT_USED})

_TS = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$", re.ASCII)
_HEX64 = re.compile(r"^[0-9a-f]{64}$", re.ASCII)


def _reasons(values: Iterable[Any], ctx: str) -> Tuple[AnalysisReason, ...]:
    out = set()
    for v in values or ():
        try:
            out.add(v if isinstance(v, AnalysisReason) else AnalysisReason(v))
        except ValueError:
            raise AnalysisError(f"{ctx}: unknown analysis reason {v!r}") from None
    return tuple(sorted(out, key=lambda r: r.value))


def _count(v: Any, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise AnalysisError(f"{name} must be a non-negative integer")
    return v


@dataclass(frozen=True)
class DocumentAnalysis:
    """How completely one document version was analysed (for one fact, or for a context)."""

    source_id: str                    # the registration (as in coverage records)
    source_version: str               # the document's content hash
    path: str = ""                    # the document inside its registration
    reasons: Tuple[AnalysisReason, ...] = ()
    unresolved_candidates: int = 0    # sentences that could change the fact and are not resolved
    pending_confirmations: int = 0    # model-proposed changes waiting for a person
    detail: str = ""

    def __post_init__(self) -> None:
        req_str(self.source_id, "analysis.source_id")
        req_str(self.source_version, "analysis.source_version", max_len=200)
        req_str(self.path, "analysis.path", allow_empty=True)
        req_str(self.detail, "analysis.detail", max_len=500, allow_empty=True)
        object.__setattr__(self, "reasons", _reasons(self.reasons, "document analysis"))
        _count(self.unresolved_candidates, "analysis.unresolved_candidates")
        _count(self.pending_confirmations, "analysis.pending_confirmations")
        if self.unresolved_candidates and not self.reasons:
            raise AnalysisError("unresolved candidates are partial analysis: name the reason")
        if self.pending_confirmations and AnalysisReason.UNCONFIRMED not in self.reasons:
            raise AnalysisError("a pending confirmation makes the analysis partial ('unconfirmed')")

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
        obj = cls(d["source_id"], d["source_version"], d.get("path", ""), tuple(d["reasons"]),
                  d.get("unresolved_candidates", 0), d.get("pending_confirmations", 0), d.get("detail", ""))
        if d["complete"] != obj.complete:
            raise AnalysisError("analysis.complete does not follow from its reasons")
        return obj


@dataclass(frozen=True)
class FactAnalysis:
    """How completely the documents behind one fact were analysed. ``complete`` is derived: no reason at the fact level
    and none in any document."""

    documents: Tuple[DocumentAnalysis, ...] = ()
    reasons: Tuple[AnalysisReason, ...] = ()

    def __post_init__(self) -> None:
        docs = tuple(self.documents)
        if not all(isinstance(x, DocumentAnalysis) for x in docs):
            raise AnalysisError("documents are DocumentAnalysis records")
        keys = [(x.source_id, x.source_version, x.path) for x in docs]
        if len(set(keys)) != len(keys):
            raise AnalysisError("a document is analysed once per fact")
        object.__setattr__(self, "documents", tuple(sorted(docs, key=lambda x: (x.source_id, x.path, x.source_version))))
        object.__setattr__(self, "reasons", _reasons(self.reasons, "fact analysis"))

    @property
    def all_reasons(self) -> Tuple[AnalysisReason, ...]:
        return _reasons(set(self.reasons) | {r for x in self.documents for r in x.reasons}, "fact analysis")

    @property
    def complete(self) -> bool:
        return not self.all_reasons

    @property
    def unresolved_candidates(self) -> int:
        return sum(x.unresolved_candidates for x in self.documents)

    @property
    def pending_confirmations(self) -> int:
        return sum(x.pending_confirmations for x in self.documents)

    @property
    def disclosable(self) -> bool:
        """Partial only for reasons the release policy accepts with a stated limit."""
        return set(self.all_reasons) <= DISCLOSABLE_REASONS

    def to_dict(self) -> Dict[str, Any]:
        return {"documents": [x.to_dict() for x in self.documents], "reasons": [r.value for r in self.reasons],
                "complete": self.complete}

    @classmethod
    def from_dict(cls, data: Any) -> "FactAnalysis":
        d = only_keys(data, required=("documents", "reasons", "complete"), ctx="fact analysis")
        obj = cls(tuple(DocumentAnalysis.from_dict(x) for x in d["documents"]), tuple(d["reasons"]))
        if d["complete"] != obj.complete:
            raise AnalysisError("analysis.complete does not follow from its reasons")
        return obj


@dataclass(frozen=True)
class HumanConfirmation:
    """A named person's acceptance of a model-proposed item, bound to exactly what was shown."""

    person: str
    at: str                               # UTC, "YYYY-MM-DDTHH:MM:SSZ"
    binding: str                          # sha256 hex of what was shown (span, value, slot, model, prompt, verifier, documents)
    verifier_version: str
    documents: Tuple[str, ...]            # content hashes of every document the decision depended on

    def __post_init__(self) -> None:
        req_str(self.person, "confirmation.person", max_len=200)
        if not isinstance(self.at, str) or not _TS.match(self.at):
            raise AnalysisError("confirmation.at is a UTC timestamp 'YYYY-MM-DDTHH:MM:SSZ'")
        if not isinstance(self.binding, str) or not _HEX64.match(self.binding):
            raise AnalysisError("confirmation.binding is a sha256 hex digest")
        req_str(self.verifier_version, "confirmation.verifier_version", max_len=100)
        docs = tuple(self.documents)
        if not docs:
            raise AnalysisError("a confirmation names the documents it depended on")
        for x in docs:
            req_str(x, "confirmation.documents[]", max_len=200)
        object.__setattr__(self, "documents", tuple(sorted(set(docs))))

    def to_dict(self) -> Dict[str, Any]:
        return {"person": self.person, "at": self.at, "binding": self.binding, "verifier_version": self.verifier_version,
                "documents": list(self.documents)}

    @classmethod
    def from_dict(cls, data: Any) -> "HumanConfirmation":
        d = only_keys(data, required=("person", "at", "binding", "verifier_version", "documents"), ctx="confirmation")
        return cls(d["person"], d["at"], d["binding"], d["verifier_version"], tuple(d["documents"]))


__all__ = ["AnalysisError", "AnalysisReason", "DISCLOSABLE_REASONS", "DocumentAnalysis", "FactAnalysis", "HumanConfirmation"]
