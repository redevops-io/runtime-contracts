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
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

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


def _check_fact(f: ResolvedFact, require_analysis: bool, verifier_version: Optional[str],
                verifiers: Optional[frozenset] = None) -> None:
    if verifiers is not None and f.analysis is not None and f.analysis.verifier_version not in verifiers:
        raise ResolvedValidationError(f"{f.slot.ref!r} was analysed by a verifier that is not approved")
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


def validate_fact(wire: Any, *, require_analysis: bool = True, verifier_version: Optional[str] = None,
                  verifiers: Optional[Iterable[str]] = None) -> ResolvedFact:
    if not isinstance(wire, dict):
        raise ResolvedValidationError("a resolved fact is a JSON object")
    if require_analysis and wire.get("schema") != FACT_SCHEMA_V2:
        raise ResolvedValidationError(f"the required-analysis profile accepts {FACT_SCHEMA_V2} only, not {wire.get('schema')!r}")
    if wire.get("schema") not in (FACT_SCHEMA, FACT_SCHEMA_V2):
        raise ResolvedValidationError(f"unknown resolved fact schema {wire.get('schema')!r}")
    f = ResolvedFact.from_dict(wire)
    _round_trip(f, wire, "fact")
    _check_fact(f, require_analysis, verifier_version, frozenset(verifiers) if verifiers is not None else None)
    return f


def validate_context(wire: Any, *, require_analysis: bool = True, verifier_version: Optional[str] = None,
                     verifiers: Optional[Iterable[str]] = None) -> ResolvedContext:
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
        _check_fact(f, require_analysis, verifier_version, frozenset(verifiers) if verifiers is not None else None)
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


__all__ = ["parse_document_analysis", "FactVerdict", "Presentation", "REASON_CLASSES", "RESPONSE_SCHEMA", "ResolvedValidationError", "entry_is_bound",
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

    def __post_init__(self) -> None:
        # fail closed by construction: a presentable verdict carries a validated value, its decision, and no reason class
        if self.presentable is not True or self.value is None or self.decision is None or \
                set(self.reasons) & set(REASON_CLASSES) or self.fact_ref.startswith("unreadable:"):
            object.__setattr__(self, "presentable", False)
            object.__setattr__(self, "value", None)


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


def parse_document_analysis(items: Any) -> Dict[Tuple[str, str], Any]:
    """The one parser of a context's document analysis (``ResolvedContext`` uses the same rules): a list of records, each
    document listed once (a duplicate is refused, never collapsed)."""
    from .analysis import DocumentAnalysis, _documents
    if not isinstance(items, list):
        raise ResolvedValidationError("the document analysis is a list")
    return {x.key: x for x in _documents(tuple(DocumentAnalysis.from_dict(a) for a in items), "context analysis")}


def _bound_wire(dw: Dict[str, Any]) -> Dict[str, Any]:
    """A decision wire without its unbound entries (those the decision drops), for the canonical round trip."""
    out = dict(dw)
    for name in ("citations", "candidates", "history", "confirmations"):
        out[name] = [x for x in dw.get(name, []) if isinstance(x, dict) and x.get("fact_ref") == dw.get("fact_ref")
                     and x.get("resolution_version") == dw.get("resolution_version")]
    return out


#: The members of a v2 context on the wire.
CONTEXT_MEMBERS = frozenset({"schema", "snapshot_id", "as_of", "reader_scope", "passages", "line_annotations", "facts", "gaps",
                             "analysis"})


#: ``confirmation_verifier(confirmation, binding) -> bool``: the consumer's check of a person's record (agentic-os: the approvals
#: signature over the binding, the approval record exists, is not revoked and is for this binding, the person was authorised
#: for the tenant and family at ``at``, and the record is not a replay).
ConfirmationVerifier = Callable[[Any, str], bool]


def confirmations_hold(fact: Any, confirmation_verifier: Optional[ConfirmationVerifier]) -> bool:
    """Every person's record a fact applies passes the consumer's ``confirmation_verifier``; with a record and no verifier,
    nothing passes (N9: fail closed)."""
    records = [e.confirmation for e in fact.evidence if e.confirmation is not None]
    if not records:
        return True
    if confirmation_verifier is None:
        return False
    for c in records:
        try:
            if confirmation_verifier(c, c.binding) is not True:
                return False
        except Exception:                                               # noqa: BLE001 - a verifier that fails refuses
            return False
    return True


def present(wire: Any, *, verifier_version: Optional[str] = None, verifiers: Optional[Iterable[str]] = None,
            confirmation_verifier: Optional[ConfirmationVerifier] = None) -> Presentation:
    """Decide, for every fact of a response, whether a consumer may present its figure as current (the granularity rule).

    ``verifier_version`` (one) or ``verifiers`` (several) is the consumer's approved verifier version (one of the two is
    required): a fact analysed, or a confirmation given, under any other verifier is withheld (``unsupported_version``).
    ``confirmation_verifier(confirmation, binding)`` checks every person's record a fact applies; a fact with a record is
    withheld (``confirmation_mismatch``) when it is missing or says no.

    * an envelope failure (wrong or missing schema, unsupported or missing contract version, a malformed top level, context
      identity, passages or document analysis, a document listed twice) withholds the whole response;
    * a fact-level failure withholds that fact only: a malformed fact, decision, analysis, evidence or confirmation; no
      decision; a decision that is not exactly the one derived from its fact (every citation, candidate and history entry
      included) or not in canonical form; a resolution input covered by no analysis; a fact not resolved on the context's
      snapshot, as-of date or reader scope, or complete over a document the context lists as partial; a quoted line whose
      label disagrees with it (the same per-fact checks a full ``ResolvedContext`` applies: one shared function);
    * a fact whose slot cannot be read gets a ``malformed`` verdict under ``unreadable:<index>``;
    * two facts or two decisions for one slot withhold that slot only;
    * an entry or a line annotation without, or with another, fact ref or resolution version is unbound: dropped, never the
      fact's; it withholds the fact only when what remains no longer covers the fact exactly.

    Consumers render lines and citations only from the decisions' entries; a presentable value is the fact's own validated
    value. Reason classes come from exception types, not message text."""
    from .decision import SUPPORTED_CONTRACT_VERSIONS
    from .resolved import LineAnnotation, Passage
    from .x_contracts import ReaderScope
    if verifier_version is None and verifiers is None:
        raise TypeError("present() needs the approved verifier: verifier_version= or verifiers=")
    approved = frozenset(verifiers or ()) | ({verifier_version} if verifier_version is not None else frozenset())
    if not isinstance(wire, dict) or wire.get("schema") != RESPONSE_SCHEMA:
        return Presentation("malformed", detail="not a resolution response")
    if wire.get("contract_version") not in SUPPORTED_CONTRACT_VERSIONS:            # missing included
        return Presentation("unsupported_version", detail=f"contract version {wire.get('contract_version')!r}")
    if set(wire) != {"schema", "contract_version", "context", "decisions"}:
        return Presentation("malformed", detail="the response has other members than its four")
    ctx, decisions = wire.get("context"), wire.get("decisions")
    if not isinstance(ctx, dict) or not isinstance(decisions, list) or ctx.get("schema") != CONTEXT_SCHEMA_V2 or \
            not isinstance(ctx.get("facts"), list) or not isinstance(ctx.get("passages"), list) or \
            not isinstance(ctx.get("line_annotations"), list):
        return Presentation("malformed", detail="the context is not a v2 context with its analysis, passages and lines")
    if set(ctx) != CONTEXT_MEMBERS:
        # L2: a member the contract does not define (a "current_values" map, say) is never read, and makes the envelope malformed
        return Presentation("malformed", detail="the context has members other than the contract's")
    from .resolved import free_text_problem
    gaps = ctx.get("gaps")
    if not isinstance(gaps, list) or not all(isinstance(g, str) and not free_text_problem(g) for g in gaps):
        return Presentation("malformed", detail="context.gaps is a list of free texts without figures")
    try:
        snapshot_id, as_of = ctx["snapshot_id"], ctx["as_of"]
        if not isinstance(snapshot_id, str) or not isinstance(as_of, str):
            raise ResolvedValidationError("context identity")
        reader = ReaderScope.from_dict(ctx["reader_scope"])
        doc_analysis = parse_document_analysis(ctx.get("analysis"))
        passages = {p.id: p for p in (Passage.from_dict(x) for x in ctx["passages"])}
        if len(passages) != len(ctx["passages"]):
            raise ResolvedValidationError("duplicate passage ids")
    except Exception as exc:                                            # noqa: BLE001 - the envelope itself is unreadable
        return Presentation("malformed", detail=f"context: {exc}"[:300])
    readable = {sc.subject for sc in reader.scopes}
    if any(x.source_id not in readable for x in doc_analysis.values()):
        # a document of a folder the reader cannot read: naming it already discloses it, so nothing of the answer is shown
        return Presentation("malformed", detail="the context's analysis names a document outside the reader scope")
    free = [(x.detail, x.path) for x in doc_analysis.values()] + [(p.span.locator, "") for p in passages.values()]
    if any(free_text_problem(t) for pair in free for t in pair if t):
        # N6d: a document's detail and path, and a passage's locator, are free text a consumer shows as they are
        return Presentation("malformed", detail="the context's free text (an analysis detail or path, a locator) states a figure")
    annotations: Dict[str, list] = {}
    for aw in ctx["line_annotations"]:
        try:
            a = LineAnnotation.from_dict(aw)
        except Exception:                                               # noqa: BLE001 - a malformed line is unbound: dropped
            continue
        if a.passage_id in passages:
            annotations.setdefault(a.slot, []).append(a)
    facts: Dict[str, list] = {}
    out: Dict[str, FactVerdict] = {}
    for i, fw in enumerate(ctx["facts"]):
        try:
            ref = SlotRef.from_dict(fw["slot"]).ref
        except Exception:                                              # noqa: BLE001 - unreadable identity: a verdict all the same
            out[f"unreadable:{i}"] = FactVerdict(f"unreadable:{i}", False, reasons=("malformed",))
            continue
        facts.setdefault(ref, []).append(fw)
    by_ref: Dict[str, list] = {}
    for dw in decisions:
        ref = dw.get("fact_ref") if isinstance(dw, dict) else None
        if isinstance(ref, str):
            by_ref.setdefault(ref, []).append(dw)
    context_docs = {k[1] for k in doc_analysis}
    for ref, fws in facts.items():
        out[ref] = _verdict(ref, fws, by_ref.get(ref, []), snapshot_id, as_of, reader, doc_analysis, context_docs, passages,
                            annotations.get(ref, []), approved, confirmation_verifier)
    return Presentation(None, out)


def _verdict(ref, fws, dws, snapshot_id, as_of, reader, doc_analysis, context_docs, passages, anns, approved,
             confirmation_verifier=None) -> FactVerdict:
    from .decision import (DecisionConfirmationMismatch, FactDecision, UnsupportedContractVersion, check_decision)
    from .resolved import (ConfirmationMismatchError, StaleConfirmationError, check_annotation, check_fact_in_context)

    def withheld(cls: str) -> FactVerdict:
        return FactVerdict(ref, False, reasons=(cls,))
    if len(fws) != 1 or len(dws) > 1:
        return withheld("duplicate_slot")
    from .decision import DECISION_SCHEMA, SUPPORTED_CONTRACT_VERSIONS
    from .resolved import ContradictoryFact, SigningOrderIncomplete
    if isinstance(fws[0], dict) and fws[0].get("schema") != FACT_SCHEMA_V2:
        return withheld("unsupported_version" if fws[0].get("schema") not in (None, "") else "malformed")
    if dws and isinstance(dws[0], dict) and (dws[0].get("schema") != DECISION_SCHEMA or
                                             dws[0].get("contract_version") not in SUPPORTED_CONTRACT_VERSIONS):
        return withheld("unsupported_version")
    try:
        f = ResolvedFact.from_dict(fws[0])
        if canonical_json(f.to_dict()) != canonical_json(fws[0]):
            raise ResolvedValidationError("the fact does not round-trip")
        if f.analysis is None:
            raise ResolvedValidationError("a fact without analysis")
    except StaleConfirmationError:
        return withheld("stale_confirmation")
    except ConfirmationMismatchError:
        return withheld("confirmation_mismatch")
    except SigningOrderIncomplete:
        return FactVerdict(ref, False, reasons=("contradictory_status", "signing_order_incomplete"))
    except ContradictoryFact:
        return withheld("contradictory_status")
    except Exception:                                                   # noqa: BLE001 - any other malformed record: that fact
        return withheld("malformed")
    from .decision import derived_reasons
    own = derived_reasons(f)

    def withheld(cls: str) -> FactVerdict:                              # noqa: F811 - from here on the fact's reasons are known
        return FactVerdict(ref, False, reasons=(cls, *own))
    if f.analysis.verifier_version not in approved or \
            any(e.confirmation is not None and e.confirmation.verifier_version not in approved for e in f.evidence):
        return withheld("unsupported_version")
    try:
        check_fact_in_context(f, snapshot_id=snapshot_id, as_of=as_of, reader_scope=reader, analysis_by_key=doc_analysis)
        for a in anns:
            check_annotation(a, f, passages[a.passage_id])
    except Exception:                                                   # noqa: BLE001
        return withheld("contradictory_status")
    if not dws:
        return withheld("malformed")
    try:
        d = FactDecision.from_dict(dws[0])
        check_decision(d, f, context_documents=context_docs)
        if canonical_json(d.to_dict()) != canonical_json(_bound_wire(dws[0])):
            raise ResolvedValidationError("the decision is not in canonical form")
    except UnsupportedContractVersion:
        return withheld("unsupported_version")
    except DecisionConfirmationMismatch:
        return withheld("confirmation_mismatch")
    except Exception as exc:                                            # noqa: BLE001
        from .decision import ContradictoryDecision, IncompleteInputs
        return withheld("contradictory_status" if isinstance(exc, (ContradictoryDecision, IncompleteInputs)) else "malformed")
    for k in d.inputs.documents:
        # every input document has a context analysis: a family document with none withholds every figure of the family. One
        # analysed only in part withholds only the facts that depend on it (their evidence, chain, confirmations, or the fact's own
        # analysis naming it: check_fact_in_context, shared with ResolvedContext); unrelated facts stay presentable
        x = next((v for key, v in doc_analysis.items() if key[1] == k), None)
        if f.analysis.complete and x is None:
            return withheld("contradictory_status")
    if not confirmations_hold(f, confirmation_verifier):
        return withheld("confirmation_mismatch")
    classes = ["conflict"] if f.status.value == "conflicted" else []
    ok = d.presentable_current and not classes and f.status.value in ("in_force", "deleted") and f.analysis.complete and \
        f.value is not None and d.status == f.status.value and not f.uncertainty
    return FactVerdict(ref, ok, f.value if ok else None, tuple(classes) + tuple(d.reasons), d)


class _MissingDoc:
    complete = False


_Missing = _MissingDoc()


def entry_is_bound(entry_wire: Any, decision) -> bool:
    """A citation, candidate or export entry is bound only when it names its decision's fact ref and resolution version."""
    return isinstance(entry_wire, dict) and decision is not None and \
        entry_wire.get("fact_ref") == decision.fact_ref and entry_wire.get("resolution_version") == decision.resolution_version
