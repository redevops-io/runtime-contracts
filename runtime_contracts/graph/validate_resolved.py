"""The shared validator every consumer of resolved facts calls (P3a, P3b's UI path, connected agents).

The JSON schema (``golden/graph.schema.json``) states structure only. The status, analysis, coverage, binding and consistency
rules live in the Python models; a wire object is valid only if it parses through them, survives a round trip unchanged (so a
tampered ``complete`` flag, a reordered or edited field is refused), and meets the profile the consumer requires:

* ``require_analysis=True`` (the default): the required-analysis profile. Only ``aos.resolved-fact/v2`` /
  ``aos.resolved-context/v2`` are accepted, so a missing analysis can never read as complete. A ``v1`` object stays readable
  with ``require_analysis=False`` (it carries no analysis and must be rendered as such).
* ``verifier_version``: when given, every analysis and every confirmation must name it (a confirmation given under another
  verifier is void).

The validator checks shape, binding and consistency only. Whether the person who confirmed an item was authorised, and the
approval record's signature, are checked by the agentic-os identity and approvals layer when the fact is used.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Optional, Tuple

from ..canonical import canonical_json
from .analysis import HumanConfirmation
from .errors import GraphContractError
from .resolved import (CONTEXT_SCHEMA, CONTEXT_SCHEMA_V2, FACT_SCHEMA, FACT_SCHEMA_V2, ResolvedContext, ResolvedFact,
                       ResolvedFactError, SlotRef)


class ResolvedValidationError(ResolvedFactError):
    """A resolved fact or context does not meet the profile or rules a consumer requires."""


def _confirmations(f: ResolvedFact) -> Iterable[HumanConfirmation]:
    for e in f.evidence:
        if e.confirmation is not None:
            yield e.confirmation
    for s in f.chain:
        if s.confirmation is not None:
            yield s.confirmation


def _check_fact(f: ResolvedFact, require_analysis: bool, verifier_version: Optional[str]) -> None:
    if require_analysis and f.analysis is None:
        raise ResolvedValidationError(f"the required-analysis profile needs {FACT_SCHEMA_V2}; {f.slot.ref!r} has no analysis")
    if verifier_version is not None:
        if f.analysis is not None and f.analysis.verifier_version != verifier_version:
            raise ResolvedValidationError(f"{f.slot.ref!r} was analysed by verifier {f.analysis.verifier_version!r}, not "
                                          f"{verifier_version!r}")
        for c in _confirmations(f):
            if c.verifier_version != verifier_version:
                raise ResolvedValidationError(f"a confirmation of {f.slot.ref!r} was given under verifier "
                                              f"{c.verifier_version!r}, not {verifier_version!r}: it is void")


def _round_trip(obj: Any, wire: Any, ctx: str) -> None:
    if canonical_json(obj.to_dict()) != canonical_json(wire):
        raise ResolvedValidationError(f"the {ctx} does not round-trip: a field was altered or is not in its canonical form")


def validate_fact(wire: Any, *, require_analysis: bool = True, verifier_version: Optional[str] = None) -> ResolvedFact:
    if not isinstance(wire, dict):
        raise ResolvedValidationError("a resolved fact is a JSON object")
    if require_analysis and wire.get("schema") != FACT_SCHEMA_V2:
        raise ResolvedValidationError(f"the required-analysis profile accepts {FACT_SCHEMA_V2} only, not {wire.get('schema')!r}")
    if wire.get("schema") not in (FACT_SCHEMA, FACT_SCHEMA_V2):
        raise ResolvedValidationError(f"unknown resolved fact schema {wire.get('schema')!r}")
    f = ResolvedFact.from_dict(wire)
    _round_trip(f, wire, "fact")
    _check_fact(f, require_analysis, verifier_version)
    return f


def validate_context(wire: Any, *, require_analysis: bool = True, verifier_version: Optional[str] = None) -> ResolvedContext:
    if not isinstance(wire, dict):
        raise ResolvedValidationError("a resolved context is a JSON object")
    if require_analysis and wire.get("schema") != CONTEXT_SCHEMA_V2:
        raise ResolvedValidationError(f"the required-analysis profile accepts {CONTEXT_SCHEMA_V2} only, not "
                                      f"{wire.get('schema')!r}")
    if wire.get("schema") not in (CONTEXT_SCHEMA, CONTEXT_SCHEMA_V2):
        raise ResolvedValidationError(f"unknown resolved context schema {wire.get('schema')!r}")
    ctx = ResolvedContext.from_dict(wire)
    _round_trip(ctx, wire, "context")
    if require_analysis and ctx.analysis is None:
        raise ResolvedValidationError("the required-analysis profile needs the context's document analysis")
    for f in ctx.facts:
        _check_fact(f, require_analysis, verifier_version)
    return ctx


def require_analysis(obj: Any) -> None:
    """For an object already built in process: refuse a fact or context without its analysis."""
    if isinstance(obj, ResolvedFact):
        _check_fact(obj, True, None)
    elif isinstance(obj, ResolvedContext):
        if obj.analysis is None:
            raise ResolvedValidationError("the context carries no document analysis")
        for f in obj.facts:
            _check_fact(f, True, None)
    else:
        raise ResolvedValidationError("require_analysis takes a ResolvedFact or a ResolvedContext")


__all__ = ["FactVerdict", "Presentation", "REASON_CLASSES", "RESPONSE_SCHEMA", "ResolvedValidationError", "entry_is_bound",
           "present", "require_analysis", "response", "validate_context", "validate_fact"]


# ---------------------------------------------------------------------------------------------- the response envelope
RESPONSE_SCHEMA = "aos.resolution-response/v1"
#: Consumer-level reason classes of a withheld response or fact.
REASON_CLASSES = ("malformed", "unsupported_version", "contradictory_status", "duplicate_slot", "stale_confirmation",
                  "confirmation_mismatch", "conflict")


@dataclass(frozen=True)
class FactVerdict:
    fact_ref: str
    presentable: bool
    value: Optional[Any] = None
    reasons: Tuple[str, ...] = ()            # reason classes, then the decision's own reasons
    decision: Optional[Any] = None


@dataclass(frozen=True)
class Presentation:
    withheld_all: Optional[str]              # a reason class: the whole response is withheld
    facts: Dict[str, FactVerdict] = field(default_factory=dict)
    detail: str = ""

    def value(self, fact_ref: str):
        """The figure a consumer may show as current for ``fact_ref``, or None (withhold)."""
        if self.withheld_all is not None:
            return None
        v = self.facts.get(fact_ref)
        return v.value if v is not None and v.presentable else None


def response(context, decisions) -> Dict[str, Any]:
    """The envelope a producer returns: the v2 context and one decision per fact."""
    from .decision import CONTRACT_VERSION
    return {"schema": RESPONSE_SCHEMA, "contract_version": CONTRACT_VERSION, "context": context.to_dict(),
            "decisions": [d.to_dict() for d in decisions]}


def _fact_error_class(exc: Exception) -> str:
    text = str(exc)
    if "not current" in text or "void" in text or "after the analysis" in text or "another verifier" in text:
        return "stale_confirmation"
    if "bound to something else" in text or "does not carry" in text or "confirmation" in text:
        return "confirmation_mismatch"
    return "malformed"


def present(wire: Any) -> Presentation:
    """Decide, for every fact of a response, whether a consumer may present its figure as current (the granularity rule):

    * an envelope failure (wrong or missing schema, unsupported or missing contract version, a malformed top level, context
      identity, passages or document analysis) withholds the whole response;
    * a fact-level failure withholds that fact only: a malformed fact, decision, analysis, evidence or confirmation; no
      decision; a decision that contradicts its fact; a fact not resolved on the context's snapshot, as-of date or reader
      scope; a fact complete over a document the context lists as partial; a quoted line whose label disagrees with it (the
      same per-fact checks a full ``ResolvedContext`` applies: one shared function);
    * two facts or two decisions for one slot withhold that slot only;
    * an entry or a line annotation without, or with another, fact ref or resolution version is unbound: dropped, never the
      fact's, and it does not withhold the fact.

    Consumers render lines and citations only from the decisions' entries; a presentable value is the fact's own validated
    value."""
    from .analysis import DocumentAnalysis
    from .decision import SUPPORTED_CONTRACT_VERSIONS, DecisionError, FactDecision, UnsupportedContractVersion, check_decision
    from .resolved import LineAnnotation, Passage, check_annotation, check_fact_in_context
    from .x_contracts import ReaderScope
    if not isinstance(wire, dict) or wire.get("schema") != RESPONSE_SCHEMA:
        return Presentation("malformed", detail="not a resolution response")
    if wire.get("contract_version") not in SUPPORTED_CONTRACT_VERSIONS:
        return Presentation("unsupported_version", detail=f"contract version {wire.get('contract_version')!r}")
    ctx, decisions = wire.get("context"), wire.get("decisions")
    if not isinstance(ctx, dict) or not isinstance(decisions, list) or ctx.get("schema") != CONTEXT_SCHEMA_V2 or \
            not isinstance(ctx.get("facts"), list) or not isinstance(ctx.get("analysis"), list) or \
            not isinstance(ctx.get("passages"), list) or not isinstance(ctx.get("line_annotations"), list):
        return Presentation("malformed", detail="the context is not a v2 context with its analysis, passages and lines")
    try:
        snapshot_id, as_of = ctx["snapshot_id"], ctx["as_of"]
        if not isinstance(snapshot_id, str) or not isinstance(as_of, str):
            raise ValueError("context identity")
        reader = ReaderScope.from_dict(ctx["reader_scope"])
        doc_analysis = {x.key: x for x in (DocumentAnalysis.from_dict(a) for a in ctx["analysis"])}
        passages = {p.id: p for p in (Passage.from_dict(x) for x in ctx["passages"])}
        if len(passages) != len(ctx["passages"]):
            raise ValueError("duplicate passage ids")
    except Exception as exc:                                            # noqa: BLE001 - the envelope itself is unreadable
        return Presentation("malformed", detail=f"context: {exc}"[:300])
    annotations: Dict[str, list] = {}
    for aw in ctx["line_annotations"]:
        try:
            a = LineAnnotation.from_dict(aw)
        except Exception:                                               # noqa: BLE001 - a malformed line is unbound: dropped
            continue
        if a.passage_id in passages:
            annotations.setdefault(a.slot, []).append(a)
    facts: Dict[str, list] = {}
    for fw in ctx["facts"]:
        try:
            ref = SlotRef.from_dict(fw["slot"]).ref
        except Exception:                                              # noqa: BLE001 - no identity: it cannot be shown at all
            continue
        facts.setdefault(ref, []).append(fw)
    by_ref: Dict[str, list] = {}
    for dw in decisions:
        ref = dw.get("fact_ref") if isinstance(dw, dict) else None
        if isinstance(ref, str):
            by_ref.setdefault(ref, []).append(dw)
    out: Dict[str, FactVerdict] = {}
    for ref, fws in facts.items():
        out[ref] = _verdict(ref, fws, by_ref.get(ref, []), snapshot_id, as_of, reader, doc_analysis, passages,
                            annotations.get(ref, []), FactDecision, check_decision, check_fact_in_context, check_annotation,
                            DecisionError, UnsupportedContractVersion)
    return Presentation(None, out)


def _verdict(ref, fws, dws, snapshot_id, as_of, reader, doc_analysis, passages, anns, FactDecision, check_decision,
             check_fact_in_context, check_annotation, DecisionError, UnsupportedContractVersion) -> FactVerdict:
    if len(fws) != 1 or len(dws) > 1:
        return FactVerdict(ref, False, reasons=("duplicate_slot",))
    try:
        f = ResolvedFact.from_dict(fws[0])
        if canonical_json(f.to_dict()) != canonical_json(fws[0]):
            raise ResolvedValidationError("the fact does not round-trip")
        if f.analysis is None:
            raise ResolvedValidationError("a fact without analysis")
    except Exception as exc:                                            # noqa: BLE001 - any malformed record: that fact
        return FactVerdict(ref, False, reasons=(_fact_error_class(exc),))
    try:
        check_fact_in_context(f, snapshot_id=snapshot_id, as_of=as_of, reader_scope=reader, analysis_by_key=doc_analysis)
        for a in anns:
            check_annotation(a, f, passages[a.passage_id])
    except Exception:                                                   # noqa: BLE001
        return FactVerdict(ref, False, reasons=("contradictory_status",))
    if not dws:
        return FactVerdict(ref, False, reasons=("malformed",))
    try:
        d = FactDecision.from_dict(dws[0])
        check_decision(d, f)
    except UnsupportedContractVersion:
        return FactVerdict(ref, False, reasons=("unsupported_version",))
    except DecisionError as exc:
        text = str(exc)
        cls = "confirmation_mismatch" if "confirmation" in text else (
            "contradictory_status" if any(w in text for w in ("status", "value", "analysis_complete", "labelled", "reasons",
                                                              "history", "candidate")) else "malformed")
        return FactVerdict(ref, False, reasons=(cls,))
    except Exception:                                                   # noqa: BLE001
        return FactVerdict(ref, False, reasons=("malformed",))
    classes = ["conflict"] if f.status.value == "conflicted" else []
    ok = d.presentable_current and not classes
    return FactVerdict(ref, ok, f.value if ok else None, tuple(classes) + tuple(d.reasons), d)


class _MissingDoc:
    complete = False


_Missing = _MissingDoc()


def entry_is_bound(entry_wire: Any, decision) -> bool:
    """A citation, candidate or export entry is bound only when it names its decision's fact ref and resolution version."""
    return isinstance(entry_wire, dict) and decision is not None and \
        entry_wire.get("fact_ref") == decision.fact_ref and entry_wire.get("resolution_version") == decision.resolution_version
