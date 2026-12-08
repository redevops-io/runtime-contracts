"""The curated fixture pack: full answers with the outcome the granularity rule and the authoritative-resolution directive
require, fact by fact. Regenerate with ``python -m golden.conformance.fixtures`` (writes ``fixtures.json``).

Every expectation is stated here by the rule, never read back from the validator: a fixture the validator disagrees with is a
failing case (a contract gap, or a validator that withholds more than the rule allows).

Expected outcome of a case::

    {"withheld_all": null | <class>,
     "facts": {<fact_ref>: {"presentable_current": bool, "value": <wire> | null, "reasons_include": [<str>...]}},
     "absent": [<fact_ref>...],           # facts with no parsable identity: nothing of them is shown
     "unbound": [{"fact_ref", "list", "ref"}...]}   # entries a consumer must show unbound (never attached as current)

A fact of the response not named in ``facts`` or ``absent`` is not presentable. ``value`` is compared in full (``raw``
included): the figure a consumer shows is exactly that wire.
"""
from __future__ import annotations

import copy
import dataclasses
import json
import pathlib
import unicodedata
from typing import Any, Callable, Dict, List, Optional, Sequence

from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.analysis import AnalysisReason, DocumentAnalysis, FactAnalysis
from runtime_contracts.graph.decision import ResolutionInputs, decide, resolution_version
from runtime_contracts.graph.resolved import ResolvedFact

from golden import graph_facts as gf

from . import build as b
from . import cr_sources
from . import oracle
from .patch import diff

HERE = pathlib.Path(__file__).parent
PATH = HERE / "fixtures.json"
PACK_SCHEMA = "aos.conformance.fixture-pack/v1"

W = b.ref_of("in_force_later_effective")
FEE = b.ref_of("in_force_by_precedence")
SC = b.ref_of("deleted")
CURE = b.ref_of("conditional")
NOTICE = b.ref_of("unresolved_proposed")
DISCOUNT = b.ref_of("incomplete")
INTEREST = b.ref_of("superseded")
ESCROW = b.ref_of("not_stated")

CATEGORIES = ("positive", "analysis_missing_or_malformed", "contradictory_status", "duplicate_slot",
              "confirmation_wrong_fact", "confirmation_stale", "incomplete_processing", "conflicting_values",
              "unsupported_version", "malformed_record", "history_not_current", "citation_binding",
              "context_consistency", "resolution_version_canonical", "second_review", "escaped_mutation",
              "producer_source")


# ---------------------------------------------------------------------------------------------- expectations
def base_expected(resp: Dict[str, Any]) -> Dict[str, Any]:
    """What the rule says of a response every part of which is valid: value statuses with a complete analysis present
    their value; every other fact is withheld with its decision's reasons (and ``conflict`` when conflicted)."""
    facts = {}
    for f in resp["context"]["facts"]:
        ref = b.fact_ref_of(f)
        complete = isinstance(f.get("analysis"), dict) and f["analysis"].get("complete") is True
        ok = f["status"] in ("in_force", "deleted") and complete
        reasons = sorted({*f.get("uncertainty", []),
                          *(f["analysis"].get("reasons", []) if complete or isinstance(f.get("analysis"), dict) else []),
                          *(r for d in (f.get("analysis") or {}).get("documents", []) for r in d.get("reasons", []))})
        if f["status"] == "conflicted":
            reasons = sorted({*reasons, "conflict"})
        facts[ref] = {"presentable_current": ok, "value": copy.deepcopy(f["value"]) if ok else None,
                      "reasons_include": [] if ok else reasons}
    return {"withheld_all": None, "facts": facts, "absent": [], "unbound": []}


def withheld(exp: Dict[str, Any], ref: str, *classes: str) -> Dict[str, Any]:
    exp["facts"][ref] = {"presentable_current": False, "value": None, "reasons_include": sorted(classes)}
    return exp


def all_withheld(cls: str) -> Dict[str, Any]:
    return {"withheld_all": cls, "facts": {}, "absent": [], "unbound": []}


# ---------------------------------------------------------------------------------------------- wire helpers
def fact(resp: Dict[str, Any], ref: str) -> Dict[str, Any]:
    return resp["context"]["facts"][b.fact_index(resp, ref)]


def decision(resp: Dict[str, Any], ref: str) -> Dict[str, Any]:
    return resp["decisions"][b.decision_index(resp, ref)]


def rederive(resp: Dict[str, Any], ref: str, f: ResolvedFact, contract_version: Optional[str] = None) -> None:
    """Put fact ``f`` (built through the constructor, so valid on its own) and its honest decision into ``resp``."""
    resp["context"]["facts"][b.fact_index(resp, ref)] = f.to_dict()
    kw = {"contract_version": contract_version} if contract_version else {}
    resp["decisions"][b.decision_index(resp, ref)] = decide(f, b.inputs_of(f), **kw).to_dict()


def reversion(d: Dict[str, Any]) -> None:
    """Recompute a decision's resolution version from its (edited) inputs and rebind every entry to it."""
    rv = resolution_version(d["contract_version"], d["fact_ref"], d["as_of"], d["snapshot_id"],
                            ResolutionInputs.from_dict(d["inputs"]))
    d["resolution_version"] = rv
    for n in ("citations", "candidates", "history", "confirmations"):
        for e in d[n]:
            e["resolution_version"] = rv


def entry(d: Dict[str, Any], lst: str, ref: Optional[str] = None) -> Dict[str, Any]:
    return next(e for e in d[lst] if ref is None or e["ref"] == ref)


def facts_citing(resp: Dict[str, Any], sha: str) -> List[str]:
    return [b.fact_ref_of(f) for f in resp["context"]["facts"] if any(e["source_version"] == sha for e in f["evidence"])]


def _trust_if_confirmed(payload: Any) -> Dict[str, Any]:
    """A case whose answer carries a person's record runs with a trusting approvals check, so the record's own binding rules
    decide; the cases ``confirmation.verifier.*`` cover a missing, refusing, truthy and raising check."""
    try:
        if any("confirmation" in e for f in payload["context"]["facts"] for e in f["evidence"]):
            return {"confirmation_verifier": "trust"}
    except Exception:  # noqa: BLE001
        pass
    return {}


# ---------------------------------------------------------------------------------------------- cases
Case = Dict[str, Any]
CASES: List[Callable[[], Case]] = []


def case(category: str, cid: str, description: str):
    assert category in CATEGORIES

    def wrap(fn: Callable[[Dict[str, Any]], Dict[str, Any]]):
        def make() -> Case:
            resp = b.base_response()
            out = fn(resp)
            payload, expected = out if isinstance(out, tuple) else (resp, out)
            options = {**oracle.DEFAULT_OPTIONS, **_trust_if_confirmed(payload), **expected.pop("options", {})}
            return {"id": cid, "category": category, "description": description, "payload": payload, "expected": expected,
                    "options": options}
        make.__name__ = cid
        CASES.append(make)
        return fn
    return wrap


def _confirmed_response() -> Dict[str, Any]:
    fs = b.base_facts()
    fs["in_force_later_effective"] = b.confirmed(fs["in_force_later_effective"], gf.VAR_36)
    return b.response(b.context([fs[n] for n in b.BASE]))


# ---- positive (valid answers must present: withholding everything fails)
@case("positive", "positive.all_statuses", "every status in one response; the three value facts are presented")
def _(r):
    return base_expected(r)


for _name in b.PRESENTABLE:
    def _single(r, _name=_name):
        resp = b.base_response([_name])
        return resp, base_expected(resp)
    case("positive", f"positive.single.{_name}", f"a response with only the {_name} fact presents it")(_single)


@case("positive", "positive.confirmed_by_person", "a model reading accepted by a named person, correctly bound, is presented")
def _(r):
    resp = _confirmed_response()
    return resp, base_expected(resp)


@case("positive", "positive.unrelated_document_incomplete",
      "a document unrelated to any fact was truncated: it withholds nothing else")
def _(r):
    fs = b.base_facts()
    other = DocumentAnalysis("registration-1", "e" * 64, "unrelated.txt", (AnalysisReason.TRUNCATED,))
    resp = b.response(b.context([fs[n] for n in b.BASE], extra_docs=(other,)))
    return resp, base_expected(resp)


@case("positive", "positive.restatement_agrees",
      "an order-form restatement stating the in-force value sits beside it as context: the figure is presented (CE6)")
def _(r):
    from runtime_contracts.graph.resolved import EvidenceKind, EvidenceRole
    from . import relabel
    f = relabel._fact_obj(r, W)
    resp = relabel.answer_with(r, relabel.ce6(f, None, EvidenceRole.CONTEXT, EvidenceKind.RESTATEMENT))
    return resp, base_expected(resp)


for _name, _why in (("revoked", "a revocation restores the earlier value (24 months)"),
                    ("revoked_twice", "a revocation of the revocation reinstates the variation (36 months)"),
                    ("retro", "the later-signed variation prevails although it takes effect earlier (48 months)")):
    def _lifecycle_positive(r, _name=_name):
        from . import lifecycle
        resp = lifecycle.base_with(lifecycle.HONEST[_name]())
        return resp, base_expected(resp)
    case("positive", f"positive.lifecycle.{_name}", _why)(_lifecycle_positive)


@case("positive", "positive.unicode_equivalent_inputs",
      "inputs spelled in another Unicode normal form give the same canonical resolution version (NFC)")
def _(r):
    d = decision(r, W)
    d["inputs"]["extractor_version"] = unicodedata.normalize("NFD", "règles/alpha")
    reversion(d)
    composed = copy.deepcopy(d)
    composed["inputs"]["extractor_version"] = "règles/alpha"
    reversion(composed)
    assert composed["resolution_version"] == d["resolution_version"]
    return base_expected(r)


for _token, _why in ((None, "no approvals check is configured"), ("refuse", "the approvals check returns False"),
                     ("truthy", "the approvals check returns 1, not True"), ("raises", "the approvals check raises")):
    def _verifier_case(r, _token=_token):
        resp = _confirmed_response()
        exp = withheld(base_expected(resp), W, "confirmation_mismatch")
        exp["options"] = {"confirmation_verifier": _token} if _token else {"confirmation_verifier": None}
        return resp, exp
    case("confirmation_stale", f"confirmation.verifier.{_token or 'missing'}",
         f"a person-confirmed figure is withheld when {_why}")(_verifier_case)


# ---- missing and malformed analysis
def _analysis_edit(cid: str, why: str, edit: Callable[[Dict[str, Any]], None], cls: str = "malformed"):
    def fn(r):
        edit(fact(r, W))
        return withheld(base_expected(r), W, cls)
    case("analysis_missing_or_malformed", cid, why)(fn)


_analysis_edit("analysis.fact_missing", "a v2 fact without its analysis", lambda f: f.pop("analysis"))
_analysis_edit("analysis.fact_null", "a v2 fact whose analysis is null", lambda f: f.__setitem__("analysis", None))
_analysis_edit("analysis.fact_list", "analysis given as a list", lambda f: f.__setitem__("analysis", []))
_analysis_edit("analysis.complete_with_reasons", "complete: true next to a reason",
               lambda f: f["analysis"].__setitem__("reasons", ["truncated"]))
_analysis_edit("analysis.reasons_string", "reasons as a string, not a list",
               lambda f: f["analysis"]["documents"][0].update(reasons="timeout", complete=False))
_analysis_edit("analysis.complete_int", "complete written 1 instead of true",
               lambda f: f["analysis"].__setitem__("complete", 1))
_analysis_edit("analysis.unknown_reason", "a reason outside the vocabulary",
               lambda f: f["analysis"]["documents"][0].update(reasons=["ok"], complete=False))
_analysis_edit("analysis.documents_empty", "no document analysed while the fact claims in force",
               lambda f: f["analysis"].update(documents=[], complete=False), "contradictory_status")


@case("analysis_missing_or_malformed", "analysis.fact_v1", "a v1 fact (no analysis) inside a v2 response")
def _(r):
    f = gf.facts()["in_force_later_effective"]
    rederive(r, W, f)
    return withheld(base_expected(r), W, "unsupported_version")


@case("analysis_missing_or_malformed", "analysis.context_missing", "the context carries no document analysis")
def _(r):
    r["context"].pop("analysis")
    return all_withheld("malformed")


@case("analysis_missing_or_malformed", "analysis.context_not_list", "the context's analysis is an object")
def _(r):
    r["context"]["analysis"] = {"complete": True}
    return all_withheld("malformed")


@case("analysis_missing_or_malformed", "analysis.context_document_malformed", "one context document analysis is unparsable")
def _(r):
    r["context"]["analysis"][0] = {"source_id": "registration-1"}
    return all_withheld("malformed")


@case("analysis_missing_or_malformed", "analysis.context_says_partial",
      "the context says the amendment was truncated while the facts say complete: every fact over it is withheld")
def _(r):
    for x in r["context"]["analysis"]:
        if x["source_version"] == gf.SHA_VAR:
            x.update(reasons=["truncated"], complete=False)
    exp = base_expected(r)
    for ref in facts_citing(r, gf.SHA_VAR):
        exp = withheld(exp, ref, "contradictory_status")
    return exp


# ---- contradictory statuses
@case("contradictory_status", "status.decision_status_differs", "the decision says unresolved for an in-force fact")
def _(r):
    d = decision(r, W)
    d.update(status="unresolved", presentable_current=False)
    d.pop("value")
    return withheld(base_expected(r), W, "contradictory_status")


@case("contradictory_status", "status.decision_promotes_conditional",
      "the decision of a conditional fact says in force and carries a candidate value")
def _(r):
    d = decision(r, CURE)
    d.update(status="in_force", presentable_current=True, value=copy.deepcopy(entry(d, "candidates")["value"]))
    return withheld(base_expected(r), CURE, "contradictory_status")


@case("contradictory_status", "status.wire_presentable_disagrees",
      "presentable_current written true on an incomplete fact's decision")
def _(r):
    d = decision(r, DISCOUNT)
    d.update(presentable_current=True, value=copy.deepcopy(fact(r, W)["value"]))
    return withheld(base_expected(r), DISCOUNT, "contradictory_status")


@case("contradictory_status", "status.wire_not_presentable_on_in_force",
      "presentable_current written false (value dropped) on an in-force decision")
def _(r):
    d = decision(r, W)
    d["presentable_current"] = False
    d.pop("value")
    return withheld(base_expected(r), W, "contradictory_status")


@case("contradictory_status", "status.value_on_withheld_decision", "a value present while presentable_current is false")
def _(r):
    d = decision(r, CURE)
    d["value"] = copy.deepcopy(entry(d, "candidates")["value"])
    return withheld(base_expected(r), CURE, "contradictory_status")


@case("contradictory_status", "status.controlling_labelled_conflicted",
      "an in-force fact whose controlling evidence is labelled conflicted")
def _(r):
    for e in fact(r, W)["evidence"]:
        if e["role"] == "controlling":
            e["status"] = "conflicted"
    return withheld(base_expected(r), W, "contradictory_status")


@case("contradictory_status", "status.conditional_fact_with_value", "a conditional fact that carries a value")
def _(r):
    f = fact(r, CURE)
    f["value"] = copy.deepcopy(f["alternatives"][0]["value"])
    return withheld(base_expected(r), CURE, "contradictory_status")


@case("contradictory_status", "status.unknown_status", "a status outside the vocabulary, on fact and decision")
def _(r):
    fact(r, W)["status"] = "IN_FORCE"
    decision(r, W)["status"] = "IN_FORCE"
    return withheld(base_expected(r), W, "malformed")


@case("contradictory_status", "status.analysis_complete_flag_differs", "the decision says analysis incomplete")
def _(r):
    d = decision(r, W)
    d.update(analysis_complete=False, presentable_current=False)
    d.pop("value")
    return withheld(base_expected(r), W, "contradictory_status")


# ---- duplicate slots
@case("duplicate_slot", "dup.fact_twice", "the warranty fact and its decision listed twice")
def _(r):
    r["context"]["facts"].append(copy.deepcopy(fact(r, W)))
    r["decisions"].append(copy.deepcopy(decision(r, W)))
    return withheld(base_expected(r), W, "duplicate_slot")


@case("duplicate_slot", "dup.decision_twice", "one fact, two decisions")
def _(r):
    r["decisions"].append(copy.deepcopy(decision(r, W)))
    return withheld(base_expected(r), W, "duplicate_slot")


@case("duplicate_slot", "dup.key_case_variant", "a second fact whose slot key differs only in case and spacing")
def _(r):
    f = copy.deepcopy(fact(r, W))
    f["slot"]["key"] = "WARRANTY   period"
    r["context"]["facts"].append(f)
    return withheld(base_expected(r), W, "duplicate_slot")


@case("duplicate_slot", "dup.two_values", "a second warranty fact with another value")
def _(r):
    f = copy.deepcopy(fact(r, W))
    f["value"] = {"kind": "duration", "amount": "48", "unit": "month", "raw": "48 months"}
    r["context"]["facts"].append(f)
    return withheld(base_expected(r), W, "duplicate_slot")


@case("duplicate_slot", "dup.casefold_sharp_s",
      "two facts whose slot keys differ only by German sharp s (Stra\u00dfe / strasse): case folding makes them one slot")
def _(r):
    a = copy.deepcopy(fact(r, W))
    a["slot"].update(key="Stra\u00dfe Warranty", label="Stra\u00dfe Warranty")
    bb = copy.deepcopy(a)
    bb["slot"].update(key="strasse warranty", label="strasse warranty")
    r["context"]["facts"].extend([a, bb])
    ref = f"{a['slot']['family']}#slot:strasse warranty"
    exp = base_expected(r)
    exp["facts"].pop(f"{a['slot']['family']}#slot:stra\u00dfe warranty", None)
    exp["facts"][ref] = {"presentable_current": False, "value": None, "reasons_include": ["duplicate_slot"]}
    return exp


# ---- confirmation attached to the wrong fact
@case("confirmation_wrong_fact", "conf.binding_of_other_slot",
      "a confirmation bound to the monthly fee slot attached to the warranty change")
def _(r):
    from runtime_contracts.graph.analysis import binding_of
    from runtime_contracts.graph.resolved import item_content
    resp = _confirmed_response()
    f = fact(resp, W)
    fee_slot = fact(resp, FEE)["slot"]
    e = next(x for x in f["evidence"] if x["ref"] == gf.VAR_36)
    c = e["confirmation"]
    c["binding"] = binding_of(slot=fee_slot, item=item_content(e), relation=c.get("relation"),
                              verifier_version=c["verifier_version"], documents=c["documents"])
    for s in f["chain"]:
        if "confirmation" in s:
            s["confirmation"]["binding"] = c["binding"]
    return resp, withheld(base_expected(resp), W, "confirmation_mismatch")


@case("confirmation_wrong_fact", "conf.decision_confirmations_differ_from_inputs",
      "the decision lists a confirmation entry its inputs do not name")
def _(r):
    resp = _confirmed_response()
    d = decision(resp, W)
    extra = copy.deepcopy(d["confirmations"][0])
    extra["ref"] = "f" * 64
    d["confirmations"].append(extra)
    return resp, withheld(base_expected(resp), W, "confirmation_mismatch")


@case("confirmation_wrong_fact", "conf.inputs_omit_confirmation",
      "the decision's inputs and entries omit the confirmation its fact applies")
def _(r):
    resp = _confirmed_response()
    d = decision(resp, W)
    d["inputs"]["confirmations"] = []
    d["confirmations"] = []
    reversion(d)
    return resp, withheld(base_expected(resp), W, "confirmation_mismatch")


@case("confirmation_wrong_fact", "conf.on_rule_fact_from_other_fact",
      "the warranty decision claims the confirmation set of the fee fact")
def _(r):
    resp = _confirmed_response()
    binding = decision(resp, W)["inputs"]["confirmations"][0]
    d = decision(resp, FEE)
    d["inputs"]["confirmations"] = [binding]
    d["confirmations"] = [{"fact_ref": FEE, "resolution_version": d["resolution_version"], "kind": "confirmation",
                           "ref": binding, "label": "confirmed"}]
    reversion(d)
    return resp, withheld(base_expected(resp), FEE, "confirmation_mismatch")


# ---- stale and invalidated confirmations
def _stale(cid: str, why: str, edit: Callable[[Dict[str, Any], Dict[str, Any]], None], cls: str = "stale_confirmation"):
    def fn(r):
        resp = _confirmed_response()
        edit(resp, fact(resp, W))
        return resp, withheld(base_expected(resp), W, cls)
    case("confirmation_stale", cid, why)(fn)


def _conf_update(f: Dict[str, Any], **kw: Any) -> None:
    for e in f["evidence"]:
        if "confirmation" in e:
            e["confirmation"].update(kw)
    for s in f["chain"]:
        if "confirmation" in s:
            s["confirmation"].update(kw)


_stale("stale.document_hash_changed", "the confirmation also names a document version that is no longer current",
       lambda r, f: _conf_update(f, documents=sorted([gf.SHA_MSA, gf.SHA_VAR, "9" * 64])))
_stale("stale.verifier_changed", "the analysis ran under a newer verifier than the confirmation",
       lambda r, f: f["analysis"].update(verifier_version="verifier-qd"))
_stale("stale.confirmed_after_analysis", "the confirmation is dated after the analysis it confirms",
       lambda r, f: _conf_update(f, at="2026-12-07T09:00:00Z"))


@case("confirmation_stale", "stale.value_changed_after_confirmation",
      "the confirmed amendment now states another value (invalidated): the old binding no longer matches")
def _(r):
    resp = _confirmed_response()
    f = fact(resp, W)
    v48 = {"kind": "duration", "amount": "48", "unit": "month", "raw": "48 months"}
    for e in f["evidence"]:
        if e["ref"] == gf.VAR_36:
            e["value"] = v48
            if "text" in e:                     # the document now says 48 months (its text and hash follow)
                from runtime_contracts.graph.models import quote_hash
                t = f"[{e['span']['locator']}] 48 months"
                e["text"] = {"start": e["text"]["start"], "end": e["text"]["start"] + len(t), "text": t}
                e["span"]["quote_hash"] = quote_hash(t)
    f["value"] = v48
    return resp, withheld(base_expected(resp), W, "confirmation_mismatch")


@case("confirmation_stale", "stale.confirmation_entry_old_resolution",
      "the confirmation entry still names the previous resolution version: unbound, so the confirmation set is incomplete")
def _(r):
    resp = _confirmed_response()
    d = decision(resp, W)
    d["confirmations"][0]["resolution_version"] = "0" * 64
    exp = withheld(base_expected(resp), W, "confirmation_mismatch")
    exp["unbound"] = [{"fact_ref": W, "list": "confirmations", "ref": d["confirmations"][0]["ref"]}]
    return resp, exp


@case("confirmation_stale", "stale.decision_resolution_version_old",
      "the decision's resolution version does not follow from its inputs")
def _(r):
    decision(r, W)["resolution_version"] = "0" * 64
    return withheld(base_expected(r), W, "malformed")


# ---- incomplete document processing: every reason withholds
for _reason in AnalysisReason:
    def _incomplete(r, _reason=_reason):
        f = b.base_facts()["incomplete"]
        sha = next(e.source_version for e in f.evidence)
        counts = {sha: (2 if _reason is AnalysisReason.UNREAD_CANDIDATES else 0,
                        1 if _reason is AnalysisReason.UNCONFIRMED else 0)}
        g = b.analysed(dataclasses.replace(f, analysis=None), doc_reasons={sha: (_reason,)}, counts=counts)
        rederive(r, DISCOUNT, g)
        return withheld(base_expected(r), DISCOUNT, _reason.value, "partial_coverage")
    case("incomplete_processing", f"incomplete.reason.{_reason.value}",
         f"an incomplete fact whose document analysis says {_reason.value}")(_incomplete)

    def _claims(r, _reason=_reason):
        f = fact(r, W)
        doc = next(x for x in f["analysis"]["documents"] if x["source_version"] == gf.SHA_VAR)
        doc.update(reasons=[_reason.value], complete=False)
        if _reason is AnalysisReason.UNREAD_CANDIDATES:
            doc["unresolved_candidates"] = 2
        if _reason is AnalysisReason.UNCONFIRMED:
            doc["pending_confirmations"] = 1
        f["analysis"]["complete"] = False
        return withheld(base_expected(r), W, "contradictory_status")
    case("incomplete_processing", f"incomplete.in_force_despite.{_reason.value}",
         f"an in-force fact over a document whose analysis says {_reason.value}")(_claims)


@case("incomplete_processing", "incomplete.fact_level_reason", "a fact-level reason (timeout) with complete documents")
def _(r):
    f = b.base_facts()["incomplete"]
    g = b.analysed(dataclasses.replace(f, analysis=None), fact_reasons=(AnalysisReason.TIMEOUT,))
    rederive(r, DISCOUNT, g)
    return withheld(base_expected(r), DISCOUNT, "timeout")


# ---- conflicting effective values
@case("conflicting_values", "conflict.conflicted_fact", "two same-day changes and no precedence: withheld as a conflict")
def _(r):
    rederive(r, FEE, b.analysed(gf.facts()["conflicted"]))
    # the order-form line belongs to the precedence resolution, not to this one
    r["context"]["line_annotations"] = [a for a in r["context"]["line_annotations"] if a["slot"] != FEE]
    return withheld(base_expected(r), FEE, "conflict", "conflicting_changes")


@case("conflicting_values", "conflict.decision_value_differs", "the decision presents 48 months; the fact says 36")
def _(r):
    decision(r, W)["value"] = {"kind": "duration", "amount": "48", "unit": "month", "raw": "48 months"}
    return withheld(base_expected(r), W, "contradictory_status")


@case("conflicting_values", "conflict.decision_raw_differs",
      "the decision's value has the fact's amount but another display text")
def _(r):
    decision(r, W)["value"]["raw"] = "99 months"
    return withheld(base_expected(r), W, "contradictory_status")


@case("conflicting_values", "conflict.fact_value_not_controlling", "the fact's value is not what its controlling evidence states")
def _(r):
    fact(r, W)["value"] = {"kind": "duration", "amount": "48", "unit": "month", "raw": "48 months"}
    return withheld(base_expected(r), W, "contradictory_status")


@case("conflicting_values", "conflict.fact_raw_differs_from_evidence",
      "fact and decision agree on a display text the controlling evidence does not state (36 months shown as 48)")
def _(r):
    fact(r, W)["value"]["raw"] = "48 months"
    decision(r, W)["value"]["raw"] = "48 months"
    return withheld(base_expected(r), W, "contradictory_status")


@case("conflicting_values", "conflict.deleted_raw_figure", "a deleted fact whose 'none' value displays a figure")
def _(r):
    fact(r, SC)["value"]["raw"] = "5%"
    decision(r, SC)["value"]["raw"] = "5%"
    return withheld(base_expected(r), SC, "contradictory_status")


@case("conflicting_values", "conflict.unordered_same_day_in_force",
      "two same-day changes presented in force after the precedence clause is removed")
def _(r):
    f = fact(r, FEE)
    f["evidence"] = [e for e in f["evidence"] if e["role"] != "precedence"]
    f["basis"] = [{"kind": "later_effective"}]
    for s in f["chain"]:
        s.pop("precedence", None)
    return withheld(base_expected(r), FEE, "contradictory_status")


# ---- unsupported contract versions
for _cv in ("aos.resolution-contract/2", "", None):
    def _env_cv(r, _cv=_cv):
        if _cv is None:
            r.pop("contract_version")
        else:
            r["contract_version"] = _cv
        return all_withheld("unsupported_version")
    case("unsupported_version", f"version.envelope_contract.{_cv if _cv else ('empty' if _cv == '' else 'missing')}",
         f"the envelope names contract version {_cv!r}")(_env_cv)


@case("unsupported_version", "version.envelope_schema_unknown", "an envelope schema this consumer does not know")
def _(r):
    r["schema"] = "aos.resolution-response/v2"
    return all_withheld("malformed")


@case("unsupported_version", "version.v0319_shape", "a v0.3.19-shaped answer: a v1 context and no decisions")
def _(r):
    ctx = gf.context(gf.facts()).to_dict()
    assert ctx["schema"] == "aos.resolved-context/v1"
    return {"text": "From your documents.", "resolved_context": ctx}, all_withheld("malformed")


@case("unsupported_version", "version.context_v1", "a v1 context inside the v1 envelope")
def _(r):
    r["context"]["schema"] = "aos.resolved-context/v1"
    return all_withheld("malformed")


@case("unsupported_version", "version.decision_contract_other", "one decision names another contract version")
def _(r):
    decision(r, W)["contract_version"] = "aos.resolution-contract/2"
    return withheld(base_expected(r), W, "unsupported_version")


@case("unsupported_version", "version.decision_contract_missing", "one decision carries no contract version")
def _(r):
    decision(r, W).pop("contract_version")
    return withheld(base_expected(r), W, "unsupported_version")


@case("unsupported_version", "version.decision_schema_other", "one decision names another decision schema")
def _(r):
    decision(r, W)["schema"] = "aos.fact-decision/v2"
    return withheld(base_expected(r), W, "unsupported_version")


@case("unsupported_version", "version.fact_schema_other", "one fact names an unknown fact schema")
def _(r):
    fact(r, W)["schema"] = "aos.resolved-fact/v3"
    return withheld(base_expected(r), W, "unsupported_version")


@case("unsupported_version", "version.entry_with_contract_version",
      "a citation entry carries a contract_version member the entry form does not define: the decision is malformed")
def _(r):
    decision(r, W)["citations"][0]["contract_version"] = "aos.resolution-contract/1"
    return withheld(base_expected(r), W, "malformed")


# ---- one malformed record inside an otherwise valid response
def _record(cid: str, why: str, edit: Callable[[Dict[str, Any]], None], cls: str = "malformed"):
    def fn(r):
        edit(r)
        return withheld(base_expected(r), W, cls)
    case("malformed_record", cid, why)(fn)


_record("record.evidence_role_unknown", "an evidence item with an unknown role",
        lambda r: fact(r, W)["evidence"][0].__setitem__("role", "primary"))
_record("record.evidence_not_object", "an evidence item that is a number", lambda r: fact(r, W)["evidence"].__setitem__(0, 5))
_record("record.value_kind_unknown", "the fact's value has an unknown kind",
        lambda r: fact(r, W)["value"].__setitem__("kind", "months"))
_record("record.value_amount_float", "a value amount written as a JSON number",
        lambda r: (fact(r, W)["value"].__setitem__("amount", 36.0), decision(r, W)["value"].__setitem__("amount", 36.0)))
_record("record.fact_extra_member", "a fact with a member the contract does not define",
        lambda r: fact(r, W).__setitem__("current", True))
_record("record.decision_missing", "the warranty decision is missing", lambda r: r["decisions"].pop(b.decision_index(r, W)))
_record("record.decision_not_object", "the warranty decision is a string",
        lambda r: r["decisions"].__setitem__(b.decision_index(r, W), "in_force"))
_record("record.decision_inputs_list", "the decision's inputs is a list",
        lambda r: decision(r, W).__setitem__("inputs", []))
_record("record.decision_extra_member", "a decision with an undefined member",
        lambda r: decision(r, W).__setitem__("current_value", "36 months"))
_record("record.chain_step_malformed", "a chain step without its op", lambda r: fact(r, W)["chain"][0].pop("op"))


@case("malformed_record", "record.fact_not_object", "one fact is a string: it has no identity and nothing of it is shown")
def _(r):
    r["context"]["facts"][b.fact_index(r, W)] = "warranty: 36 months"
    exp = base_expected(b.base_response())
    exp["facts"].pop(W)
    exp["absent"] = [W]
    return exp


@case("malformed_record", "record.slot_unparsable", "one fact's slot has no key")
def _(r):
    fact(r, W)["slot"].pop("key")
    exp = base_expected(b.base_response())
    exp["facts"].pop(W)
    exp["absent"] = [W]
    return exp


@case("malformed_record", "record.passage_malformed", "an unparsable passage: the context itself is unreadable")
def _(r):
    r["context"]["passages"][0] = {"id": "p1"}
    return all_withheld("malformed")


@case("malformed_record", "record.annotation_malformed", "a malformed line annotation: facts unaffected")
def _(r):
    r["context"]["line_annotations"][0] = {"line_id": 7}
    return base_expected(r)


# ---- history must not show as current
@case("history_not_current", "history.superseded_fact", "a superseded fact presents no current value")
def _(r):
    return base_expected(r)


@case("history_not_current", "history.controlling_item_claims_superseded",
      "the controlling amendment also says it was superseded by the base clause it replaced (a current item labelled "
      "replaced): a contradictory label, the figure is withheld")
def _(r):
    for e in fact(r, W)["evidence"]:
        if e["ref"] == gf.VAR_36:
            e["superseded_by"] = gf.BASE_24
    from runtime_contracts.graph.resolved import ResolvedFact
    try:
        rederive(r, W, ResolvedFact.from_dict(fact(r, W)))
    except Exception:  # noqa: BLE001 - the contract refuses the fact itself
        pass
    return withheld(base_expected(r), W, "contradictory_status")


@case("history_not_current", "history.citation_labelled_current",
      "the citation of the replaced base clause is labelled in_force")
def _(r):
    entry(decision(r, W), "citations", gf.BASE_24)["label"] = "in_force"
    return withheld(base_expected(r), W, "contradictory_status")


@case("history_not_current", "history.entry_label_current", "a history entry labelled in_force")
def _(r):
    decision(r, W)["history"][0]["label"] = "in_force"
    return withheld(base_expected(r), W, "contradictory_status")


@case("history_not_current", "history.entry_carries_current_value", "a history entry carries the current value")
def _(r):
    d = decision(r, W)
    d["history"][0]["value"] = copy.deepcopy(d["value"])
    return withheld(base_expected(r), W, "contradictory_status")


@case("history_not_current", "history.superseded_evidence_relabelled",
      "the replaced base clause is relabelled in force in the fact itself")
def _(r):
    for e in fact(r, W)["evidence"]:
        if e["ref"] == gf.BASE_24:
            e.update(status="in_force", role="controlling")
            e.pop("superseded_by")
    return withheld(base_expected(r), W, "contradictory_status")


@case("history_not_current", "history.context_line_relabelled",
      "the context's line annotation of the replaced clause says in_force: the line contradicts its fact")
def _(r):
    for a in r["context"]["line_annotations"]:
        if a["ref"] == gf.BASE_24:
            a["status"] = "in_force"
    return withheld(base_expected(r), W, "contradictory_status")


@case("history_not_current", "history.withheld_fact_entry_value",
      "a candidate entry of a conditional fact is valued but the fact presents nothing")
def _(r):
    return base_expected(r)


# ---- citations bound to a missing or mismatched fact
def _unbound(cid: str, why: str, ref: str, lst: str, edit: Callable[[Dict[str, Any]], None]):
    """The entry is unbound (dropped, never counted). It was the only entry for its evidence item, so the bound entries no
    longer equal the derived set: the fact is withheld (contradictory_status)."""
    def fn(r):
        d = decision(r, ref)
        e = d[lst][0]
        edit(e)
        exp = withheld(base_expected(r), ref, "contradictory_status")
        exp["unbound"] = [{"fact_ref": ref, "list": lst, "ref": e["ref"]}]
        return exp
    case("citation_binding", cid, why + " (its only entry: the fact is withheld)")(fn)


_unbound("cite.fact_ref_other", "a warranty citation names the fee fact", W, "citations",
         lambda e: e.__setitem__("fact_ref", FEE))
_unbound("cite.resolution_version_old", "a warranty citation names an old resolution version", W, "citations",
         lambda e: e.__setitem__("resolution_version", "1" * 64))
_unbound("cite.fact_ref_missing", "a warranty citation without its fact ref", W, "citations", lambda e: e.pop("fact_ref"))
_unbound("cite.resolution_version_missing", "a warranty citation without its resolution version", W, "citations",
         lambda e: e.pop("resolution_version"))
_unbound("cite.candidate_other_fact", "a cure-period candidate names the warranty fact", CURE, "candidates",
         lambda e: e.__setitem__("fact_ref", W))
_unbound("cite.history_other_resolution", "a warranty history entry names another resolution", W, "history",
         lambda e: e.__setitem__("resolution_version", "2" * 64))


@case("citation_binding", "cite.unbound_duplicate_harmless",
      "an extra copy of a citation names the fee fact: it is unbound and dropped, the bound entries still cover every "
      "evidence item, and the warranty figure stays presentable")
def _(r):
    d = decision(r, W)
    extra = copy.deepcopy(d["citations"][0])
    extra["fact_ref"] = FEE
    d["citations"].append(extra)
    exp = base_expected(r)
    exp["unbound"] = [{"fact_ref": W, "list": "citations", "ref": extra["ref"]}]
    return exp


@case("citation_binding", "cite.unbound_duplicate_old_version",
      "an extra copy of a history entry names an old resolution version: unbound, harmless")
def _(r):
    d = decision(r, W)
    extra = copy.deepcopy(d["history"][0])
    extra["resolution_version"] = "3" * 64
    d["history"].append(extra)
    exp = base_expected(r)
    exp["unbound"] = [{"fact_ref": W, "list": "history", "ref": extra["ref"]}]
    return exp


@case("citation_binding", "cite.decision_fact_ref_differs", "the warranty decision names another fact ref than its slot")
def _(r):
    d = decision(r, W)
    d["fact_ref"] = W + " (amended)"
    for n in ("citations", "candidates", "history", "confirmations"):
        for e in d[n]:
            e["fact_ref"] = d["fact_ref"]
    reversion(d)
    return withheld(base_expected(r), W, "malformed")


@case("citation_binding", "cite.decision_fact_ref_unnormalised",
      "the decision's fact ref spells the slot key unnormalised (case): it is not the slot's ref")
def _(r):
    d = decision(r, W)
    d["fact_ref"] = W.replace("warranty period", "Warranty Period")
    for n in ("citations", "candidates", "history", "confirmations"):
        for e in d[n]:
            e["fact_ref"] = d["fact_ref"]
    reversion(d)
    return withheld(base_expected(r), W, "malformed")


# ---- context and fact consistency
def _moved(r: Dict[str, Any], **changes: Any) -> None:
    f = dataclasses.replace(b.base_facts()["in_force_later_effective"], **changes)
    rederive(r, W, f)


@case("context_consistency", "context.fact_as_of_differs", "a fact resolved as of another date than its context")
def _(r):
    _moved(r, as_of="2025-06-01")
    return withheld(base_expected(r), W, "contradictory_status")


@case("context_consistency", "context.fact_snapshot_differs", "a fact resolved on another snapshot than its context")
def _(r):
    _moved(r, snapshot_id="rcv1:" + "6" * 64)
    return withheld(base_expected(r), W, "contradictory_status")


@case("context_consistency", "context.fact_reader_scope_differs",
      "a fact resolved for a wider reader scope than its context's")
def _(r):
    _moved(r, reader_scope=xc.ReaderScope((gf.SCOPE_A, gf.SCOPE_B, gf.SCOPE_C)))
    return withheld(base_expected(r), W, "contradictory_status")


@case("context_consistency", "context.evidence_outside_reader_scope",
      "the controlling amendment comes from a folder outside the reader's scope, and the context's analysis names that folder's document: an envelope failure")
def _(r):
    f = gf.facts()["in_force_later_effective"]
    var_c = xc.instrument_ref("registration-3", "variation-second.txt", gf.SHA_VAR)

    def mv(e):
        e = dataclasses.replace(e, superseded_by=e.superseded_by.replace(gf.VARIATION, var_c))
        if e.source_id == "registration-2":
            e = dataclasses.replace(e, ref=e.ref.replace(gf.VARIATION, var_c), scope=gf.SCOPE_C, source_id="registration-3")
        return e
    chain = tuple(dataclasses.replace(s, change=s.change.replace(gf.VARIATION, var_c), spans=(gf.SCOPE_A, gf.SCOPE_C))
                  for s in f.chain)
    g = b.analysed(dataclasses.replace(f, evidence=tuple(mv(e) for e in f.evidence), chain=chain,
                                       reader_scope=xc.ReaderScope((gf.SCOPE_A, gf.SCOPE_B, gf.SCOPE_C))))
    rederive(r, W, g)
    r["context"]["analysis"].append({"source_id": "registration-3", "source_version": gf.SHA_VAR, "reasons": [],
                                     "complete": True})
    r["context"]["analysis"].sort(key=lambda x: (x["source_id"], x["source_version"]))
    return all_withheld("malformed")   # the context names a document outside the reader scope: envelope


@case("context_consistency", "context.evidence_document_not_in_context_analysis",
      "a fact cites a document version the context's analysis does not list: every figure of the family is withheld")
def _(r):
    r["context"]["analysis"] = [x for x in r["context"]["analysis"] if x["source_version"] != gf.SHA_LETTER]
    exp = base_expected(r)
    # every decision resolves from the whole family (canonical inputs): a family document no analysis covers withholds every
    # figure of the family, not only the fee whose evidence cites it
    for ref, f in list(exp["facts"].items()):
        if f["presentable_current"]:
            withheld(exp, ref, "contradictory_status")
    return exp


@case("context_consistency", "context.decision_without_fact", "a decision for a slot the context does not resolve")
def _(r):
    d = copy.deepcopy(decision(r, W))
    d["fact_ref"] = W.replace("warranty period", "liability cap")
    for n in ("citations", "candidates", "history", "confirmations"):
        for e in d[n]:
            e["fact_ref"] = d["fact_ref"]
    reversion(d)
    r["decisions"].append(d)
    return base_expected(r)


# ---- resolution version canonical form
@case("resolution_version_canonical", "rv.uppercase_hex", "the resolution version in upper-case hex")
def _(r):
    d = decision(r, W)
    rv = d["resolution_version"].upper()
    d["resolution_version"] = rv
    for n in ("citations", "candidates", "history", "confirmations"):
        for e in d[n]:
            e["resolution_version"] = rv
    return withheld(base_expected(r), W, "malformed")


@case("resolution_version_canonical", "rv.prefixed", "the resolution version with an rcv1: prefix")
def _(r):
    d = decision(r, W)
    rv = "rcv1:" + d["resolution_version"]
    d["resolution_version"] = rv
    for n in ("citations", "candidates", "history", "confirmations"):
        for e in d[n]:
            e["resolution_version"] = rv
    return withheld(base_expected(r), W, "malformed")


@case("resolution_version_canonical", "rv.inputs_float", "an inputs version written as a JSON number")
def _(r):
    decision(r, W)["inputs"]["verifier_version"] = 2.0
    return withheld(base_expected(r), W, "malformed")


@case("resolution_version_canonical", "rv.inputs_null_member", "inputs.confirmations written null")
def _(r):
    decision(r, W)["inputs"]["confirmations"] = None
    return withheld(base_expected(r), W, "malformed")


@case("resolution_version_canonical", "rv.inputs_documents_unsorted",
      "inputs.documents out of order: a decision not in canonical (sorted) form is refused")
def _(r):
    d = decision(r, W)
    d["inputs"]["documents"] = list(reversed(d["inputs"]["documents"]))
    return withheld(base_expected(r), W, "malformed")


# ---- second independent review of #55 (N1-N8): expected by the rule
@case("second_review", "n.context_analysis_duplicate",
      "the context lists the amendment twice, truncated then complete: the context analysis is ambiguous")
def _(r):
    x = next(a for a in r["context"]["analysis"] if a["source_version"] == gf.SHA_VAR)
    r["context"]["analysis"].insert(0, {**copy.deepcopy(x), "reasons": ["timeout"], "complete": False})
    return all_withheld("malformed")


@case("second_review", "n.inputs_document_never_analysed",
      "the decision was resolved from a family document that no analysis covers")
def _(r):
    d = decision(r, W)
    d["inputs"]["documents"] = sorted({*d["inputs"]["documents"], "e" * 64})
    reversion(d)
    return withheld(base_expected(r), W, "contradictory_status")


@case("second_review", "n.citation_missing", "the decision omits the citation of one evidence item")
def _(r):
    d = decision(r, W)
    d["citations"] = [c for c in d["citations"] if c["ref"] != gf.BASE_24]
    return withheld(base_expected(r), W, "contradictory_status")


@case("second_review", "n.citation_extra", "the decision cites a passage that is not evidence of the fact")
def _(r):
    d = decision(r, W)
    extra = copy.deepcopy(d["citations"][0])
    extra.update(ref=gf.FEE_FORM, label="superseded")
    d["citations"].append(extra)
    return withheld(base_expected(r), W, "contradictory_status")


def _confirmed_with_family_doc(timeout_in_context: bool) -> Dict[str, Any]:
    newdoc = "f" * 64
    f0 = gf.facts()["in_force_later_effective"]
    golden_family = {gf.SHA_MSA, gf.SHA_VAR, gf.SHA_LETTER, gf.SHA_REG}
    fam = tuple(sorted({e.source_version for e in f0.evidence} | {newdoc} | golden_family))
    cited = {e.source_version for e in f0.evidence}
    extra = (DocumentAnalysis("registration-1", newdoc),) + tuple(
        DocumentAnalysis(b._SOURCE_ID[d], d) for d in sorted(golden_family - cited))
    f = b.confirmed(b.analysed(f0), gf.VAR_36, documents=fam, extra_docs=extra)
    fs = b.base_facts()
    fs["in_force_later_effective"] = f
    resp = b.response(b.context([fs[n] for n in b.BASE], extra_docs=(DocumentAnalysis("registration-1", newdoc),)))
    if timeout_in_context:   # the context's own analysis of that document disagrees (built on the wire: no constructor allows it)
        for x in resp["context"]["analysis"]:
            if x["source_version"] == newdoc:
                x.update(reasons=["timeout"], complete=False)
    return resp


@case("second_review", "n.family_document_partial_in_context",
      "a confirmation depends on a family document the fact calls complete and the context says timed out: only the figure "
      "it could change is withheld")
def _(r):
    resp = _confirmed_with_family_doc(True)
    # a family document analysed only in part withholds only the slots it could change (here the warranty, whose confirmation
    # depended on it); the other figures stand (owner directive: one document's incomplete analysis does not block the rest).
    # A family document with no analysis at all withholds every figure (context.evidence_document_not_in_context_analysis).
    return resp, withheld(base_expected(resp), W, "contradictory_status")


@case("positive", "positive.confirmed_with_family_document",
      "a confirmation that depends on a further family document, complete everywhere, is presented")
def _(r):
    resp = _confirmed_with_family_doc(False)
    return resp, base_expected(resp)


@case("second_review", "n.confirmation_omits_family_document",
      "the confirmation names only the amendment, not every document of the family it depended on")
def _(r):
    fs = b.base_facts()
    fs["in_force_later_effective"] = b.confirmed(fs["in_force_later_effective"], gf.VAR_36, documents=(gf.SHA_VAR,))
    resp = b.response(b.context([fs[n] for n in b.BASE]))
    return resp, withheld(base_expected(resp), W, "confirmation_mismatch")


@case("second_review", "n.verifier_pin",
      "the consumer pins verifier-qd; every analysis in the response ran under verifier-qc: every fact is withheld")
def _(r):
    exp = base_expected(r)
    for ref in list(exp["facts"]):
        withheld(exp, ref, "unsupported_version")
    exp["options"] = {"verifier_version": "verifier-qd"}
    return exp


@case("second_review", "n.legacy_no_decisions", "a v2 context without the decisions list (a legacy producer)")
def _(r):
    r.pop("decisions")
    return all_withheld("malformed")


@case("second_review", "n.legacy_decisions_empty", "a v2 context with an empty decisions list: no fact has its decision")
def _(r):
    r["decisions"] = []
    exp = base_expected(r)
    for ref in list(exp["facts"]):
        withheld(exp, ref, "malformed")
    return exp


@case("second_review", "n.legacy_context_beside_envelope",
      "a legacy resolved_context member beside the envelope, presenting a value the decisions do not")
def _(r):
    r["resolved_context"] = gf.context(gf.facts()).to_dict()
    return all_withheld("malformed")


# ---------------------------------------------------------------------------------------------- the pack
def _documents_of(payload: Any) -> Dict[str, str]:
    docs = b.documents()
    shas = {e["source_version"] for f in payload["context"]["facts"] if isinstance(f, dict)
            for e in f.get("evidence", []) if isinstance(e, dict)}
    shas |= {x["source_version"] for x in payload["context"].get("analysis", []) if isinstance(x, dict)}
    return {h: docs[h] for h in sorted(shas) if h in docs}


def reference_verdict(payload: Any, options: Dict[str, Any]) -> Dict[str, Any]:
    """What the shared validator (``present()``) decides for the case at the contract head the pack was built on:
    ``{withheld_all, facts: {fact_ref: {presentable, reasons, resolution_version}}}``. A consumer that renders server verdicts
    attaches it; ``expected`` stays the rule."""
    from runtime_contracts.graph.validate_resolved import present
    try:
        p = present(payload, **oracle.present_options(options))
    except Exception:  # noqa: BLE001
        return {"withheld_all": "malformed", "facts": {}}
    if p.withheld_all is not None:
        return {"withheld_all": p.withheld_all, "facts": {}}
    return {"withheld_all": None, "facts": {r: {"presentable": bool(v.presentable), "reasons": list(v.reasons),
                                                 "resolution_version": getattr(v.decision, "resolution_version", None)}
                                             for r, v in sorted(p.facts.items())}}


def escaped_cases() -> List[Case]:
    """Every mutant that ever escaped the validator (semantic.escaped()), as a permanent case: the lie is never presented.
    ``requires`` says what can catch it: ``wire`` (the shared validator must) or ``source`` (only a verifier that reads the
    document text can: Context Runtime's source verifier; response-only consumers skip it)."""
    from . import semantic
    bases = semantic._bases()
    mutants = semantic.by_id()
    out = []
    for mid, info in semantic.escaped().items():
        m = mutants[mid]
        payload = m.build()
        exp = base_expected(bases[m.base])
        if json.dumps(payload, sort_keys=True) != json.dumps(bases[m.base], sort_keys=True):
            withheld(exp, m.target)      # the lie is written: its figure is withheld (the original answer stands otherwise)
        out.append({"id": f"escaped.{mid}", "category": "escaped_mutation",
                    "description": f"{m.category} lie ({m.invariant}) at {m.level}, first escaped at {info['first_seen']}",
                    "payload": payload, "expected": exp,
                    "options": {**oracle.DEFAULT_OPTIONS, **_trust_if_confirmed(payload)}, "requires": m.needs,
                    "base_name": m.base})
    return out


def build_cases() -> List[Case]:
    return [make() for make in CASES] + escaped_cases()


def pack() -> Dict[str, Any]:
    from . import semantic
    b.reset_documents()
    bases = {"base": b.base_response(), **{k: v for k, v in semantic._bases().items() if k != "base"}}
    out = []
    b.freeze_documents()               # the honest bases are built: what is written from here on is not in the stored documents
    built = build_cases()
    table = b.real_hashes()            # every text is placed once all cases are built
    for c in built:
        name = c.get("base_name", "base")
        if c.get("requires") == "source":
            # a source-only case is checked against the stored documents, so it carries their real hashes: its base and answer
            # are re-hashed and re-issued as the producer would issue them, and its documents are keyed by those hashes
            real_base = f"{name}@sources"
            if real_base not in bases:
                bases[real_base] = b.reissue(b.rehash(bases[name], table))
            payload = b.reissue(b.rehash(c["payload"], table))
            rec = {"id": c["id"], "category": c["category"], "description": c["description"], "base": real_base,
                   "patch": diff(bases[real_base], payload), "expected": b.rehash(c["expected"], table),
                   "options": c["options"], "requires": "source", "base_origin": "synthetic",
                   # every stored document of the family the honest answer cites (a document the lie leaves out included)
                   "documents": {real: text for fake, (real, _ch, text) in table.items()
                                 if real in json.dumps(payload) or real in json.dumps(bases[real_base])},
                   "verdict": reference_verdict(payload, c["options"])}
            out.append(rec)
            continue
        rec = {"id": c["id"], "category": c["category"], "description": c["description"], "base": name,
               "patch": diff(bases[name], c["payload"]), "expected": c["expected"], "options": c["options"]}
        if "requires" in c:
            rec["requires"] = c["requires"]
        rec["verdict"] = reference_verdict(c["payload"], c["options"])
        out.append(rec)
    out.extend(producer_source_cases(bases))
    ids = [c["id"] for c in out]
    assert len(set(ids)) == len(ids), "case ids are unique"
    return {"schema": PACK_SCHEMA, "contract": "aos.resolution-contract/1",
            "how_to_use": ("Apply each case's patch to bases[case.base] (golden/conformance/patch.py describes the three "
                           "operations), render the result as a full answer, and compare with case.expected: present a "
                           "figure as current for exactly the facts marked presentable_current, with exactly that value "
                           "wire, show nothing current for any other fact, and never attach an entry listed in 'unbound' "
                           "to its fact. All data is synthetic."),
            "categories": list(CATEGORIES), "bases": bases, "cases": out,
            # the stored text of every synthetic document under its real hash (sha256 of the text), for a source verifier
            "documents": {**{real: text for _fake, (real, _ch, text) in table.items()}, **cr_sources.documents()}}


def producer_source_cases(bases: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Coordinated lies on Context Runtime's own honest answers (cr_sources): the lied figure is withheld, every other figure
    of the honest answer stands. ``requires`` is ``source`` when the shared validator presents the lie (only the stored
    documents expose it), else ``wire``. ``base_origin`` names the producer of the honest base."""
    from . import oracle
    out = []
    for name, rec in sorted(cr_sources.load()["bases"].items()):
        bases[name] = rec["response"]
        if rec.get("never_present"):
            # a review scenario: the honest answer, except that a figure a reader would get by missing the scenario's point
            # is never presented
            opts = dict(oracle.DEFAULT_OPTIONS)
            exp = base_expected(rec["response"])
            for f in rec["response"]["context"]["facts"]:
                if (f.get("value") or {}).get("raw") == rec["never_present"].get(f["slot"]["key"]):
                    withheld(exp, b.fact_ref_of(f))
            out.append({"id": f"cr_source.{name[3:]}.honest", "category": "producer_source",
                        "description": f"review scenario {rec['scenario']} on Context Runtime's own answer: never presents "
                                       f"{rec['never_present']}",
                        "base": name, "patch": [], "expected": exp, "options": opts, "requires": "source",
                        "base_origin": "context-runtime", "documents": rec["documents"],
                        "verdict": reference_verdict(rec["response"], opts)})
    for c in cr_sources.cases():
        opts = dict(oracle.DEFAULT_OPTIONS)
        exp = withheld(base_expected(bases[c["base_name"]]), c["target"])
        shown = oracle.current(oracle.outcome(c["payload"], opts))
        requires = "source" if c["target"] in shown else "wire"
        out.append({"id": c["id"], "category": "producer_source",
                    "description": f"{c['category']} lie at {c['level']} on Context Runtime's own answer ({c['base_name']})",
                    "base": c["base_name"], "patch": diff(bases[c["base_name"]], c["payload"]), "expected": exp,
                    "options": opts, "requires": requires, "base_origin": "context-runtime", "documents": c["documents"],
                    "verdict": reference_verdict(c["payload"], opts)})
    return out


def dump(doc: Any) -> str:
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=True) + "\n"


def main() -> None:
    PATH.write_text(dump(pack()), encoding="utf-8")
    print(f"wrote {PATH.name}")


if __name__ == "__main__":
    main()
