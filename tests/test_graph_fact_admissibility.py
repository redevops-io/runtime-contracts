"""The admissibility gate, strict raw forms, evidence binding and derivations. Every probe of the third #55 review (C1-C3, M4,
X1-X8, H1-H3, L1-L6), every coordinated mutation the conformance run reported as surviving on the wire (G10-G12) and the
formal findings CE1-CE4 are regressions here: each attack is refused when the fact is built, or the fact is withheld."""
from __future__ import annotations

import copy
import dataclasses
import inspect
import json

import pytest

import tests.test_graph_fact_decision as T
from golden import graph_facts as gf
from runtime_contracts.graph import Extractor, ExtractorKind
from runtime_contracts.graph import resolved as R
from runtime_contracts.graph.decision import (DecisionEntry, DecisionError, FactDecision, decide, presentable_value)
from runtime_contracts.graph.errors import GraphContractError
from runtime_contracts.graph.resolved import (Admitted, BasisKind, ChainStep, ConditionState, Derivation, EvidenceKind,
                                              EvidenceRole, EvidenceText, FactStatus, ResolutionBasis, SlotRef,
                                              VerificationState, derive, raw_states_value, render_rule, value_after)
from runtime_contracts.graph.schema_export import DEFAULT_PATH
from runtime_contracts.graph.typed_value import TypedValue, parse_duration, parse_money
from runtime_contracts.graph.validate_resolved import present, validate_context
from tests.test_graph_fact_analysis import confirm

V = VerificationState
ER = EvidenceRole
FS = FactStatus
MODEL = Extractor(ExtractorKind.MODEL, "change-proposer", "va")
FX = gf.facts()
W0 = FX["in_force_later_effective"]
REFUSED = (GraphContractError, ValueError, TypeError)


def TRUST(confirmation, binding):
    """A consumer's confirmation check that accepts every record (the tests of what the contract itself refuses)."""
    return confirmation.binding == binding


def via(f, inputs=None):
    """Present ``f`` inside the golden context (replacing its slot's fact) and return its verdict."""
    ctx = T.context()
    facts = tuple(f if x.slot.ref == f.slot.ref else x for x in ctx.facts)
    if f.slot.ref not in {x.slot.ref for x in ctx.facts}:
        facts = (*facts, f)
    w = T.wire()
    w["context"]["facts"] = [x.to_dict() for x in facts]
    w["decisions"] = [decide(x, inputs if (inputs and x.slot.ref == f.slot.ref) else T.inputs_of(x)).to_dict() for x in facts]
    return present(w, verifier_version=T.VER, confirmation_verifier=TRUST).facts[f.slot.ref]


def refused_or_withheld(build):
    try:
        f = build()
    except REFUSED:
        return True
    v = via(f)
    return not v.presentable and v.value is None


# ============================================================================================== C1-C3, M4: one gate
def _chain_bypass(co_role=ER.SUPERSEDED, co_status=FS.SUPERSEDED, co_ver=V.PROPOSED, step_ver=V.VERIFIED_RULE):
    G = FX["in_force_by_precedence"]
    ev = []
    for e in G.evidence:
        if e.ref == gf.CO_13600:
            e = dataclasses.replace(e, extractor=MODEL, verification=co_ver, role=co_role, status=co_status,
                                    superseded_by=gf.SUPP_5600 if co_status is FS.SUPERSEDED else "")
        if e.ref == gf.SUPP_5600:
            e = dataclasses.replace(e, value=TypedValue.percent("-10", raw="less 10%"))
        ev.append(e)
    chain = (ChainStep(gf.CO_13600, "set", step_ver, (gf.SCOPE_A,), "2023-01-13"),
             ChainStep(gf.SUPP_5600, "relative", V.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B), "2023-01-13",
                       precedence=gf.PRECEDENCE))
    f = dataclasses.replace(G, evidence=tuple(ev), chain=chain, value=TypedValue.money("12240", "USD", raw="USD 12240.00"),
                            basis=(ResolutionBasis(BasisKind.PRECEDENCE_CLAUSE, gf.PRECEDENCE),
                                   ResolutionBasis(BasisKind.RELATIVE_CHANGE)))
    return T.analysed(f)


@pytest.mark.parametrize("role,status", [(ER.SUPERSEDED, FS.SUPERSEDED), (ER.EFFECT, FS.NOT_STATED),
                                         (ER.CONTEXT, FS.NOT_STATED), (ER.DEFINITION, FS.NOT_STATED)])
def test_C1_a_chain_step_never_applies_an_inadmissible_item(role, status):
    assert refused_or_withheld(lambda: _chain_bypass(co_role=role, co_status=status))


def test_C2_a_relative_base_is_never_a_proposed_original():
    def build():
        ev = [dataclasses.replace(e, extractor=MODEL, verification=V.PROPOSED) if e.ref == gf.BASE_24 else
              dataclasses.replace(e, value=TypedValue.duration("12", "month", raw="plus 12 months")) if e.ref == gf.VAR_36 else e
              for e in W0.evidence]
        return T.analysed(dataclasses.replace(
            W0, evidence=tuple(ev), value=TypedValue.duration("36", "month", raw="36 month"),
            chain=(dataclasses.replace(W0.chain[0], op="relative"),), basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),)))
    assert refused_or_withheld(build)


def test_C3_a_setref_value_never_comes_from_a_proposed_reference():
    def build():
        ref = f"{gf.MSA}#ref#x"
        v36 = next(e for e in W0.evidence if e.ref == gf.VAR_36)
        b24 = next(e for e in W0.evidence if e.ref == gf.BASE_24)
        ev = [e for e in W0.evidence if e.ref != gf.VAR_36] + [
            dataclasses.replace(v36, value=None),
            dataclasses.replace(b24, ref=ref, role=ER.REFERENCE, status=FS.NOT_STATED, superseded_by="",
                                value=parse_duration("48 months"), extractor=MODEL, verification=V.PROPOSED)]
        return T.analysed(dataclasses.replace(W0, evidence=tuple(ev), value=parse_duration("48 months"),
                                              chain=(dataclasses.replace(W0.chain[0], op="setref"),),
                                              basis=(ResolutionBasis(BasisKind.SETREF),)))
    assert refused_or_withheld(build)


def test_M4_a_cited_condition_is_never_covered_by_a_step_labelled_not_applicable():
    def build():
        v36 = next(e for e in W0.evidence if e.ref == gf.VAR_36)
        c = dataclasses.replace(v36, ref=f"{gf.VARIATION}#k1", role=ER.CONDITION, status=FS.NOT_STATED,
                                kind=EvidenceKind.CONDITION, value=None, effective_from="")
        return T.analysed(dataclasses.replace(W0, evidence=(*W0.evidence, c)))
    with pytest.raises(R.ResolvedFactError, match="condition"):
        build()
    met = lambda: T.analysed(dataclasses.replace(  # noqa: E731
        W0, chain=(dataclasses.replace(W0.chain[0], condition_state=ConditionState.MET),)))
    with pytest.raises(R.ResolvedFactError, match="satisfaction"):
        met()


def test_value_computation_never_receives_raw_fact_items():
    """The gate is structural: :func:`derive` and :func:`value_after` take :class:`Admitted` and refuse anything else, and the
    fact keeps no method that computes from its raw evidence."""
    f = T.analysed(W0)
    with pytest.raises(TypeError, match="Admitted"):
        value_after(f.chain, 0, f.evidence, signed=False)
    with pytest.raises(TypeError, match="Admitted"):
        derive(f.chain, 0, tuple(f.admitted), signed=False)
    assert value_after(f.chain, 0, f.admitted, signed=False) == f.value
    assert not hasattr(R.ResolvedFact, "_value_after")
    for name in ("derive", "value_after"):
        assert list(inspect.signature(getattr(R, name)).parameters)[:3] == ["chain", "index", "items"]
    # every fact method that reads evidence to compute or check a value reads the admitted set
    for name in ("_check_value", "_check_kind", "_check_membership", "_precedence_refs", "_check_alternative",
                 "_check_conditions", "_check_basis_against_chain"):
        assert "self.admitted" in inspect.getsource(getattr(R.ResolvedFact, name)), name
    src = inspect.getsource(R.ResolvedFact._check_value)
    assert "self.evidence" not in src


def test_an_inadmissible_item_is_kept_for_labelling_but_never_counted():
    f = T.analysed(FX["unresolved_proposed"])
    proposed = [e for e in f.evidence if e.verification is V.PROPOSED]
    assert proposed and not any(e in f.admitted for e in proposed)
    d = decide(f, T.inputs_of(f))
    assert all(c.value is None for c in d.candidates if c.ref in {e.ref for e in proposed})


# ============================================================================================== G10: strict raw forms
@pytest.mark.parametrize("raw", [
    "USD 13,600​", "USD 13,600‮", "⁦USD 13,600", "USD １３,600", "USD ١٣,600",
    "UЅD 13,600", "USD 13,6OO", "USD 13.600", "USD 136,00", "USD 1,3600", "not USD 13,600", "USD 13,600, except",
    "USD 13,600 (superseded)", "deleted USD 13,600", "USD 13,600 deleted"])
def test_G10_a_value_bearing_item_states_its_value_exactly(raw):
    assert not raw_states_value(TypedValue.money("13600", "USD", raw=raw))
    with pytest.raises(REFUSED):
        gf.item(gf.FEE_ORIG, ER.SUPERSEDED, FS.SUPERSEDED, EvidenceKind.CLAUSE,
                value=TypedValue.money("13600", "USD", raw=raw), superseded_by=gf.SUPP_5600)


@pytest.mark.parametrize("raw,ok", [("USD 13,600", True), ("USD 13,600", True), ("13,600 USD", True),
                                    ("USD 13600", True), ("USD 13600.00", True)])
def test_G10_faithful_forms_and_a_no_break_space_are_accepted(raw, ok):
    assert raw_states_value(TypedValue.money("13600", "USD", raw=raw)) is ok


def test_G10_the_sign_is_stated_and_agrees():
    assert raw_states_value(TypedValue.percent("-10", raw="reduced by 10%"))
    assert not raw_states_value(TypedValue.percent("-10", raw="10%"))
    assert not raw_states_value(TypedValue.percent("10", raw="reduced by 10%"))
    assert raw_states_value(TypedValue.money("-200", "USD", raw="USD -200"))


def test_G10_X5_an_in_force_value_whose_raw_states_another_value_is_refused():
    bad = TypedValue.duration("36", "month", raw="24 months")
    with pytest.raises(REFUSED):
        ev = tuple(dataclasses.replace(e, value=bad) if e.ref == gf.VAR_36 else e for e in W0.evidence)
        T.analysed(dataclasses.replace(W0, evidence=ev, value=bad))


# ============================================================================================== G11, G12, M2
def test_G11_an_in_force_fact_never_carries_a_none_value():
    none = TypedValue.none(raw="nil")
    with pytest.raises(REFUSED):
        ev = tuple(dataclasses.replace(e, value=none) if e.ref == gf.VAR_36 else e for e in W0.evidence)
        T.analysed(dataclasses.replace(W0, evidence=ev, value=none))


def test_G12_a_value_never_changes_kind():
    date = TypedValue.from_dict({"kind": "date", "date": "2027-03-01", "raw": "1 March 2027"})
    with pytest.raises(REFUSED, match="kind"):
        ev = tuple(dataclasses.replace(e, value=date) if e.ref == gf.VAR_36 else e for e in W0.evidence)
        T.analysed(dataclasses.replace(W0, evidence=ev, value=date))


def test_M2_X4_a_deleted_fact_shows_only_the_fixed_form():
    D = FX["deleted"]
    dv = TypedValue.none(raw="USD 9,000 per month")
    with pytest.raises(REFUSED):
        T.analysed(dataclasses.replace(D, value=dv))
    with pytest.raises(REFUSED):
        T.analysed(dataclasses.replace(D, value=TypedValue.none(raw="no fee")))


# ============================================================================================== CE3/L1 alternatives
def test_CE3_X7_an_alternative_is_exactly_its_cited_item():
    C = FX["conflicted"]
    for alt in (dataclasses.replace(C.alternatives[0], value=parse_money("USD 1")),
                dataclasses.replace(C.alternatives[0], value=TypedValue.money("13600", "USD", raw="13600 USD")),
                dataclasses.replace(C.alternatives[0], applies_from="2023-01-01"),
                dataclasses.replace(C.alternatives[0], refs=(gf.CO_13600, gf.SUPP_5600))):
        with pytest.raises(REFUSED):
            T.analysed(dataclasses.replace(C, alternatives=(alt, C.alternatives[1])))
    T.analysed(C)


# ============================================================================================== H1-H3
def test_H1_X1_there_is_no_decision_only_path():
    i = T.analysed(FX["incomplete"], "truncated")
    d = decide(i, T.inputs_of(i)).to_dict()
    d.update(status="in_force", analysis_complete=True, presentable_current=True, reasons=[],
             value=TypedValue.money("1", "USD", raw="USD 1").to_dict(), citations=[], candidates=[], history=[])
    forged = FactDecision.from_dict(d)
    assert presentable_value(forged, None, verifier_version=T.VER) is None
    assert presentable_value(forged, i, verifier_version=T.VER) is None
    assert "fact" in inspect.signature(presentable_value).parameters
    assert inspect.signature(presentable_value).parameters["verifier_version"].default is inspect.Parameter.empty


def test_H1_X2_an_unapproved_verifier_is_never_presented():
    f = T.analysed(W0)
    f = dataclasses.replace(f, analysis=dataclasses.replace(f.analysis, verifier_version="verifier-0-known-bad"))
    inp = dataclasses.replace(T.inputs_of(f), verifier_version="verifier-0-known-bad")
    assert presentable_value(decide(f, inp), f, verifier_version=T.VER) is None
    assert not via(f, inp).presentable


def test_H2_rendering_is_never_a_path_to_a_current_figure():
    assert all(not render_rule(s).may_present_value_as_current for s in FactStatus)
    c1 = validate_context(T.GOLDEN["context"]["wire"], require_analysis=False)
    assert not any(render_rule(f.status).may_present_value_as_current or f.presents_value_as_current for f in c1.facts)
    w = T.wire()
    w["decisions"] = []
    assert not any(v.presentable for v in present(w, verifier_version=T.VER).facts.values())
    c2 = validate_context(T.wire()["context"])
    assert not any(f.presents_value_as_current for f in c2.facts)


def test_H3_X3_a_confirmation_entry_is_exactly_its_derived_form():
    a, c = confirm(T.analysed(W0), gf.VAR_36)
    inp = T.inputs_of(a, (c.binding,))
    assert via(a, inp).presentable
    ctx = T.context()
    facts = tuple(a if x.slot.ref == a.slot.ref else x for x in ctx.facts)
    w = T.wire()
    w["context"]["facts"] = [x.to_dict() for x in facts]
    w["decisions"] = [decide(x, inp if x.slot.ref == a.slot.ref else T.inputs_of(x)).to_dict() for x in facts]
    for tamper in (lambda e: e.update(label="in_force"), lambda e: e.update(value=parse_money("USD 99,999").to_dict()),
                   lambda e: e.update(label="confirmed by the CFO: USD 99,999")):
        bad = copy.deepcopy(w)
        d = next(x for x in bad["decisions"] if x["fact_ref"] == a.slot.ref)
        tamper(d["confirmations"][0])
        v = present(bad, verifier_version=T.VER, confirmation_verifier=TRUST).facts[a.slot.ref]
        assert not v.presentable and v.value is None
    dup = copy.deepcopy(w)
    d = next(x for x in dup["decisions"] if x["fact_ref"] == a.slot.ref)
    d["confirmations"].append({**d["confirmations"][0], "label": "candidate"})
    assert not present(dup, verifier_version=T.VER, confirmation_verifier=TRUST).facts[a.slot.ref].presentable


# ============================================================================================== L2, L3, L6
def test_L2_X8_present_refuses_unknown_context_members_and_figures_in_free_text():
    w = T.wire()
    w["context"]["current_values"] = {"warranty": "99 months"}
    p = present(w, verifier_version=T.VER)
    assert p.withheld_all and not any(v.presentable for v in p.facts.values())
    for gaps in (5, ["the fee is USD 99,999"], ["warranty is 99 months"]):
        w = T.wire()
        w["context"]["gaps"] = gaps
        assert present(w, verifier_version=T.VER).withheld_all


@pytest.mark.parametrize("field,text", [("label", "Monthly Fee USD 9,000"), ("label", "Fee 12.5%"),
                                        ("term", "Warranty (36 months)")])
def test_L2_slot_free_text_never_carries_a_figure(field, text):
    with pytest.raises(REFUSED, match="figure"):
        SlotRef(gf.FAMILY, "Monthly Fee", **{"label": "Monthly Fee", field: text})


def test_L2_basis_detail_and_gaps_never_carry_a_figure():
    with pytest.raises(REFUSED, match="figure"):
        ResolutionBasis(BasisKind.LATER_EFFECTIVE, detail="was USD 9,000")
    with pytest.raises(REFUSED, match="figure"):
        dataclasses.replace(FX["incomplete"], gaps=("the discount was 5% before",))


def test_L2_entry_labels_are_a_vocabulary():
    f = T.analysed(W0)
    d = decide(f, T.inputs_of(f))
    with pytest.raises(DecisionError):
        DecisionEntry(d.fact_ref, d.resolution_version, "citation", gf.VAR_36, "in force: USD 99,999")


@pytest.mark.parametrize("key", ["Warranty​Period", "Warranty‮Period", "Warranty⁠Period", "Warranty﻿Period"])
def test_L3_X6_invisible_characters_in_a_slot_key_are_refused(key):
    with pytest.raises(REFUSED):
        SlotRef(gf.FAMILY, key, "Warranty Period")


def test_L6_schema_caps():
    s = json.loads(DEFAULT_PATH.read_text())["$defs"]
    assert set(s["DecisionEntry"]["properties"]["label"]["enum"]) >= {"in_force", "candidate", "confirmed"}
    assert s["FactDecision"]["properties"]["snapshot_id"]["pattern"].startswith("^rcv1:")
    assert "signature_ref" in s["HumanConfirmation"]["required"]
    assert s["EvidenceText"]["properties"]["text"]["maxLength"] == R.MAX_EVIDENCE_TEXT


# ============================================================================================== evidence binding
def test_every_item_of_a_v2_fact_is_bound_to_its_controlling_text():
    with pytest.raises(REFUSED, match="controlling text|not admissible"):
        dataclasses.replace(W0, analysis=T.analysed(W0).analysis)
    f = T.analysed(W0)
    e = next(x for x in f.evidence if x.ref == gf.VAR_36)
    assert e.value.raw in e.text.text
    with pytest.raises(REFUSED, match="quote_hash"):
        dataclasses.replace(e, text=EvidenceText(e.text.start, e.text.end, e.text.text.replace("[", "(")))
    with pytest.raises(REFUSED, match="exactly its text"):
        dataclasses.replace(e, text=EvidenceText(e.text.start, e.text.end + 1, e.text.text))
    other = TypedValue.duration("48", "month", raw="48 months")
    with pytest.raises(REFUSED, match="not in its controlling text"):
        dataclasses.replace(e, value=other)


def test_a_confirmation_carries_the_approvals_signature_reference():
    a, c = confirm(T.analysed(W0), gf.VAR_36)
    assert c.signature_ref and c.to_dict()["signature_ref"] == c.signature_ref
    w = c.to_dict()
    w.pop("signature_ref")
    with pytest.raises(GraphContractError):
        type(c).from_dict(w)


# ============================================================================================== derivations
def _relative():
    ev = [e if e.ref != gf.VAR_36 else dataclasses.replace(e, value=TypedValue.duration("12", "month", raw="plus 12 months"))
          for e in W0.evidence]
    f = dataclasses.replace(W0, evidence=tuple(ev), value=TypedValue.duration("36", "month", raw="36 month"),
                            chain=(dataclasses.replace(W0.chain[0], op="relative"),),
                            basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))
    return gf.bind(f)


def _analysis_of(f):
    from runtime_contracts.graph.analysis import DocumentAnalysis, FactAnalysis
    keys = sorted({(e.source_id, e.source_version) for e in f.evidence})
    return FactAnalysis(tuple(DocumentAnalysis(s, v) for s, v in keys), (), T.VER, T.AT)


def test_a_derived_value_carries_its_derivation_and_the_validator_recomputes_it():
    f = _relative()
    good = Derivation("relative/v1", (gf.BASE_24, gf.VAR_36), f.value)
    a = dataclasses.replace(f, derivation=good, analysis=_analysis_of(f))
    assert via(a).presentable and via(a).value.raw == "36 month"
    with pytest.raises(REFUSED, match="derivation"):
        dataclasses.replace(f, analysis=_analysis_of(f))                      # missing
    for bad in (Derivation("setref/v1", good.inputs, f.value), Derivation("relative/v1", (gf.VAR_36,), f.value),
                Derivation("relative/v1", good.inputs, TypedValue.duration("36", "month", raw="36 months"))):
        with pytest.raises(REFUSED, match="derivation"):
            dataclasses.replace(a, derivation=bad)
    with pytest.raises(REFUSED):
        Derivation("multiply-and-round/v9", good.inputs, f.value)
    with pytest.raises(REFUSED, match="not derived"):
        dataclasses.replace(T.analysed(W0), derivation=Derivation("relative/v1", (gf.VAR_36,), W0.value))


def test_the_admitted_type_is_only_built_from_admissible_items():
    f = T.analysed(W0)
    assert isinstance(f.admitted, Admitted) and set(f.admitted) <= set(f.evidence)
    assert all(R.admissible(e, bound=True) for e in f.admitted)
