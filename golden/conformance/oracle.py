"""The oracle of the conformance pack: the contract's own validator, reduced to one JSON outcome per response.

Every consumer runs the same responses and must reach the same outcome: it presents a figure as current for exactly the facts
the oracle marks presentable, with exactly the value the oracle gives, and nothing current anywhere else. The oracle calls
:func:`runtime_contracts.graph.validate_resolved.present` (the shared validator); the value it reports is the fact's own
validated value; it adds nothing of its own except the JSON form, so a rename in the contract is one change here.

Outcome form (``aos.conformance.outcome/v1``)::

    {"withheld_all": null | <reason class>,
     "facts": {<fact_ref>: {"presentable_current": bool, "value": <TypedValue wire> | null, "reasons": [<str>, ...],
                            "unbound": [{"fact_ref", "list", "ref"}, ...]}},
     "crash": null | "<exception type>: <message>"}

A fact the validator cannot identify (no parsable slot) is absent from ``facts``: nothing of it may be shown as current.
"""
from __future__ import annotations

import inspect
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from runtime_contracts.graph.analysis import AnalysisReason
from runtime_contracts.graph.decision import FactDecision, presentable_value
from runtime_contracts.graph.resolved import Uncertainty
from runtime_contracts.graph.validate_resolved import REASON_CLASSES, entry_is_bound, present

OUTCOME_SCHEMA = "aos.conformance.outcome/v1"
#: The consumer pins every pack case carries unless it states its own: the verifier the synthetic analyses ran under.
DEFAULT_OPTIONS: Dict[str, Any] = {"verifier_version": "verifier-qc"}

#: Consumer-level classes (a whole response or one fact withheld by a failure, or a conflicted fact).
CLASSES: Tuple[str, ...] = tuple(REASON_CLASSES)
#: The decision's own reasons: analysis reasons, fact uncertainty, and a missing analysis.
ANALYSIS_REASONS: Tuple[str, ...] = tuple(r.value for r in AnalysisReason)
UNCERTAINTY_REASONS: Tuple[str, ...] = tuple(u.value for u in Uncertainty)
NO_ANALYSIS = "no_analysis"
ALL_REASONS: FrozenSet[str] = frozenset((*CLASSES, *ANALYSIS_REASONS, *UNCERTAINTY_REASONS, NO_ANALYSIS))


#: The consumer's check of a person's record, as a JSON token in a case's options (present()'s ``confirmation_verifier``):
#: ``trust`` (the approvals layer accepts the record), ``refuse`` (returns False), ``truthy`` (returns 1, not True), ``raises``.
#: Absent: no verifier at all. A figure resting on a record is presented only under ``trust``.
CONFIRMATION_VERIFIERS = {
    "trust": lambda c, binding: True,
    "refuse": lambda c, binding: False,
    "truthy": lambda c, binding: 1,
    "raises": lambda c, binding: (_ for _ in ()).throw(RuntimeError("approvals layer unavailable")),
}


def present_options(options: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``present()`` keyword arguments for a case's JSON options."""
    opts = dict(options or DEFAULT_OPTIONS)
    token = opts.pop("confirmation_verifier", None)
    if token is not None:
        opts["confirmation_verifier"] = CONFIRMATION_VERIFIERS[token]
    return opts


def _accepts(name: str) -> bool:
    try:
        return name in inspect.signature(present).parameters
    except (TypeError, ValueError):
        return False


def outcome(payload: Any, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The outcome every consumer must reproduce for ``payload`` (a full answer, ``aos.resolution-response/v1``).
    ``options`` are the consumer's pins (``verifier_version``); a pin the validator cannot apply is reported as a crash, never
    ignored."""
    options = present_options(options)
    unsupported = [k for k in options if not _accepts(k)]
    if unsupported:
        return {"withheld_all": "malformed", "facts": {}, "crash": f"present() takes no {unsupported}"}
    try:
        p = present(payload, **options)
    except Exception as exc:  # noqa: BLE001 - a crash withholds everything, and is reported as a contract defect
        return {"withheld_all": "malformed", "facts": {}, "crash": f"{type(exc).__name__}: {exc}"[:300]}
    if p.withheld_all is not None:
        return {"withheld_all": p.withheld_all, "facts": {}, "crash": None}
    facts: Dict[str, Any] = {}
    for ref, v in sorted(p.facts.items()):
        value = v.value if v.presentable else None
        if value is not None:      # the second entry point must agree: presentable_value(decision, fact, verifier_version)
            second = presentable_value(v.decision, _fact_of(payload, ref), verifier_version=options.get("verifier_version", ""),
                                       context_documents=_context_documents(payload),
                                       confirmation_verifier=options.get("confirmation_verifier"))
            if second is None or second.to_dict() != value.to_dict():
                return {"withheld_all": "malformed", "facts": {}, "crash": f"present() and presentable_value() disagree on {ref}"}
        facts[ref] = {"presentable_current": value is not None, "value": value.to_dict() if value is not None else None,
                      "reasons": list(v.reasons), "unbound": _unbound(payload, ref, v.decision)}
    return {"withheld_all": None, "facts": facts, "crash": None}


def _fact_of(payload: Any, ref: str):
    from runtime_contracts.graph.resolved import ResolvedFact, SlotRef
    for fw in payload["context"]["facts"]:
        try:
            if SlotRef.from_dict(fw["slot"]).ref == ref:
                return ResolvedFact.from_dict(fw)
        except Exception:  # noqa: BLE001
            continue
    return None


def _context_documents(payload: Any):
    try:
        return [x["source_version"] for x in payload["context"]["analysis"]]
    except Exception:  # noqa: BLE001
        return None


def _unbound(payload: Dict[str, Any], ref: str, decision: Optional[FactDecision]) -> List[Dict[str, Any]]:
    """Entries of ``ref``'s decision wire that a consumer must show unbound: not bound to the validated decision (or, when the
    decision was refused, to the fact ref and resolution version its own wire names)."""
    out = []
    for dw in payload.get("decisions", []):
        if not isinstance(dw, dict) or dw.get("fact_ref") != ref:
            continue
        for lst in ("citations", "candidates", "history", "confirmations"):
            for e in dw.get(lst) if isinstance(dw.get(lst), list) else []:
                ok = entry_is_bound(e, decision) if decision is not None else (
                    isinstance(e, dict) and e.get("fact_ref") == ref and e.get("resolution_version") == dw.get("resolution_version"))
                if not ok:
                    out.append({"fact_ref": ref, "list": lst, "ref": e.get("ref") if isinstance(e, dict) else None})
    return out


def current(out: Dict[str, Any]) -> Dict[str, Any]:
    """``{fact_ref: value wire}`` of every figure the outcome allows to be shown as current."""
    if out.get("withheld_all") is not None:
        return {}
    return {r: f["value"] for r, f in out["facts"].items() if f["presentable_current"]}


def decision_of(payload: Any, fact_ref: str) -> Optional[FactDecision]:
    """The parsed decision of ``fact_ref`` when the validator accepted it, else None."""
    try:
        p = present(payload, **DEFAULT_OPTIONS)
    except Exception:  # noqa: BLE001
        return None
    v = p.facts.get(fact_ref) if p.withheld_all is None else None
    return v.decision if v is not None else None


def bound(entry_wire: Any, decision: Optional[FactDecision]) -> bool:
    """A citation, candidate, history, confirmation or export entry is bound to its decision (else it is shown unbound)."""
    return entry_is_bound(entry_wire, decision)


__all__ = ["ALL_REASONS", "ANALYSIS_REASONS", "CLASSES", "NO_ANALYSIS", "OUTCOME_SCHEMA", "DEFAULT_OPTIONS", "UNCERTAINTY_REASONS", "bound",
           "current", "decision_of", "outcome"]
