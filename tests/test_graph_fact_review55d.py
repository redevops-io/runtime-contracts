"""The fourth #55 review (probes new_surface.py, fix2.py, ce.py at f13ee4fb): every probe is a regression here. An attack is
refused when the fact is built, or the fact is withheld by ``present``."""
from __future__ import annotations

import dataclasses
import json
import unicodedata

import pytest

import tests.test_graph_fact_decision as T
from golden import graph_facts as gf
from runtime_contracts.graph import Extractor, ExtractorKind
from runtime_contracts.graph.analysis import HumanConfirmation
from runtime_contracts.graph.decision import decide, presentable_value
from runtime_contracts.graph.errors import GraphContractError
from runtime_contracts.graph.models import EvidenceSpan
from runtime_contracts.graph.resolved import (ITEM_LABEL_FIELDS, STEP_LABEL_FIELDS, Admitted, BasisKind, ConditionState,
                                              Derivation, EvidenceItem, EvidenceKind, EvidenceText, ResolutionBasis, SlotRef,
                                              VerificationState, derive, free_text_problem, raw_in_text, raw_states_value)
from runtime_contracts.graph.typed_value import TypedValue
from runtime_contracts.graph.validate_resolved import present
from tests.test_graph_fact_admissibility import TRUST
from tests.test_graph_fact_analysis import confirm

V = VerificationState
MODEL = Extractor(ExtractorKind.MODEL, "change-proposer", "va")
FX = gf.facts()
W0 = FX["in_force_later_effective"]
B = gf.bind(W0)
REFUSED = (GraphContractError, ValueError, TypeError)


def via(f, inputs=None, verifier=TRUST):
    ctx = T.context()
    facts = tuple(f if x.slot.ref == f.slot.ref else x for x in ctx.facts)
    if f.slot.ref not in {x.slot.ref for x in ctx.facts}:
        facts = (*facts, f)
    w = T.wire()
    w["context"]["facts"] = [x.to_dict() for x in facts]
    keys = {(a["source_id"], a["source_version"]) for a in w["context"]["analysis"]}
    for x in facts:
        for e in x.evidence:
            if (e.source_id, e.source_version) not in keys:
                w["context"]["analysis"].append({"source_id": e.source_id, "source_version": e.source_version, "reasons": [],
                                                 "complete": True})
                keys.add((e.source_id, e.source_version))
    w["context"]["analysis"].sort(key=lambda a: (a["source_id"], a["source_version"]))
    w["decisions"] = [decide(x, inputs if (inputs and x.slot.ref == f.slot.ref) else T.inputs_of(x)).to_dict() for x in facts]
    return w, present(w, verifier_version=T.VER, confirmation_verifier=verifier).facts[f.slot.ref]


def shown(build, inputs=None):
    """The figure ``present`` shows for the built fact, or None (refused or withheld)."""
    try:
        f = build()
    except REFUSED:
        return None
    v = via(f, inputs(f) if callable(inputs) else inputs)[1]
    return v.value.raw if v.presentable else None


def set_item(f, ref, value, text):
    out = []
    for e in f.evidence:
        if e.ref == ref:
            d = e.to_dict()
            d["value"] = value.to_dict() if value is not None else None
            if value is None:
                d.pop("value")
            d["span"]["quote_hash"] = EvidenceSpan.of_quote(e.span.locator, text).quote_hash
            d["text"] = {"start": 100, "end": 100 + len(text), "text": text}
            e = EvidenceItem.from_dict(d)
        out.append(e)
    return tuple(out)


def retext(f, ref, text):
    return set_item(f, ref, next(e.value for e in f.evidence if e.ref == ref), text)


# ============================================================================================== HIGH: binding v3
A, C = confirm(T.analysed(W0), gf.VAR_36)


def test_N3_control_a_confirmed_item_is_presented_with_a_verifier_and_withheld_without():
    assert via(A, T.inputs_of(A, (C.binding,)))[1].presentable
    v = via(A, T.inputs_of(A, (C.binding,)), verifier=None)[1]
    assert not v.presentable and "confirmation_mismatch" in v.reasons                # N9: fail closed without a verifier
    v = via(A, T.inputs_of(A, (C.binding,)), verifier=lambda c, b: False)[1]
    assert not v.presentable and "confirmation_mismatch" in v.reasons
    v = via(A, T.inputs_of(A, (C.binding,)), verifier=lambda c, b: 1 / 0)[1]
    assert not v.presentable
    d = decide(A, T.inputs_of(A, (C.binding,)))
    assert presentable_value(d, A, verifier_version=T.VER) is None
    assert presentable_value(d, A, verifier_version=T.VER, confirmation_verifier=TRUST) == A.value


def test_N3a_redating_the_confirmed_item_and_its_step_voids_the_record():
    def build():
        ev = tuple(dataclasses.replace(e, effective_from="2022-03-01") if e.ref == gf.VAR_36 else e for e in A.evidence)
        ch = tuple(dataclasses.replace(s, effective_from="2022-03-01") for s in A.chain)
        return dataclasses.replace(A, evidence=ev, chain=ch)
    assert shown(build, lambda g: T.inputs_of(g, (C.binding,))) is None


def test_N3b_renaming_the_confirmed_item_voids_the_record():
    new = gf.VAR_36.replace("#1#c1", "#7#c9")

    def build():
        ev = tuple(dataclasses.replace(e, ref=new) if e.ref == gf.VAR_36 else
                   dataclasses.replace(e, superseded_by=new) if e.superseded_by == gf.VAR_36 else e for e in A.evidence)
        return dataclasses.replace(A, evidence=ev, chain=tuple(dataclasses.replace(s, change=new) for s in A.chain))
    assert shown(build, lambda g: T.inputs_of(g, (C.binding,))) is None


def test_N3c_N3d_the_kind_of_the_item_and_the_slot_are_bound():
    assert shown(lambda: dataclasses.replace(A, evidence=tuple(dataclasses.replace(e, kind=EvidenceKind.CLAUSE)
                                                                if e.ref == gf.VAR_36 else e for e in A.evidence)),
                 lambda g: T.inputs_of(g, (C.binding,))) is None
    assert shown(lambda: dataclasses.replace(A, slot=dataclasses.replace(A.slot, signed=True)),
                 lambda g: T.inputs_of(g, (C.binding,))) is None
    assert shown(lambda: dataclasses.replace(A, slot=dataclasses.replace(A.slot, label="Warranty Term")),
                 lambda g: T.inputs_of(g, (C.binding,))) is None


def test_N3f_flipping_the_confirmed_set_to_a_relative_change_voids_the_record():
    def build():
        chain = tuple(dataclasses.replace(s, op="relative") for s in A.chain)
        res, used, tr = derive(chain, 0, Admitted.of(A.evidence, bound=True), signed=False)
        return dataclasses.replace(A, chain=chain, basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),), value=res,
                                   derivation=Derivation(tr, used, res))
    assert shown(build, lambda g: T.inputs_of(g, (C.binding,))) is None


ITEM_FIELDS = {
    "ref": lambda e: dataclasses.replace(e, ref=e.ref + "x"),
    "kind": lambda e: dataclasses.replace(e, kind=EvidenceKind.CLAUSE),
    "scope": lambda e: e.to_dict() | {"scope": gf.SCOPE_A.to_dict()},
    "source_id": lambda e: e.to_dict() | {"source_id": "registration-9"},
    "source_version": lambda e: e.to_dict() | {"source_version": "f" * 64},
    "content_hash": lambda e: dataclasses.replace(e, content_hash="rcv1:" + "2" * 64),
    "span": lambda e: e.to_dict() | {"span": {**e.span.to_dict(), "locator": "lines-other"}},
    "extractor": lambda e: dataclasses.replace(e, extractor=Extractor(ExtractorKind.MODEL, "change-proposer", "vb")),
    "value": lambda e: e.to_dict() | {"value": TypedValue.duration("36", "month", raw="3 years").to_dict()},
    "effective_from": lambda e: dataclasses.replace(e, effective_from="2023-03-01"),
    "text": lambda e: dataclasses.replace(e, text=EvidenceText(e.text.start + 1, e.text.end + 1, e.text.text)),
}
STEP_FIELDS = {
    "change": {"change": gf.VAR_36 + "x"}, "op": {"op": "patch"}, "spans": {"spans": [gf.SCOPE_B.to_dict()]},
    "effective_from": {"effective_from": "2023-03-01"}, "condition_state": {"condition_state": "met"},
}
SLOT_FIELDS = {"family": {"family": gf.FAMILY + "x"}, "key": {"key": "Warranty Term"}, "label": {"label": "Warranty Term"},
               "term": {"term": "Warranty Term"}, "signed": {"signed": True}}


def test_every_field_of_the_item_the_step_and_the_slot_is_bound():
    """Binding v3 covers everything that is not a resolution label: each field changed alone gives another binding."""
    from runtime_contracts.graph.resolved import binding_of_item, item_content, step_content
    e = next(x for x in A.evidence if x.ref == gf.VAR_36)
    step = A.chain[0]
    base = binding_of_item(A.slot, e, relation=step_content(step), verifier_version=T.VER, documents=C.documents)
    assert base == C.binding
    wire = e.to_dict()
    covered = set(wire) - set(ITEM_LABEL_FIELDS)
    assert covered == set(ITEM_FIELDS), covered ^ set(ITEM_FIELDS)
    for name, mutate in ITEM_FIELDS.items():
        m = mutate(e)
        m = m if isinstance(m, dict) else m.to_dict()
        assert item_content(m) != item_content(e), name
        assert binding_of_item(A.slot, m, relation=step_content(step), verifier_version=T.VER, documents=C.documents) != base, name
    assert set(step.to_dict()) - set(STEP_LABEL_FIELDS) <= set(STEP_FIELDS)
    for name, patch in STEP_FIELDS.items():
        rel = {**step_content(step), **patch}
        assert binding_of_item(A.slot, e, relation=rel, verifier_version=T.VER, documents=C.documents) != base, name
    for name, patch in SLOT_FIELDS.items():
        slot = dataclasses.replace(A.slot, **patch)
        assert binding_of_item(slot, e, relation=step_content(step), verifier_version=T.VER, documents=C.documents) != base, name
    assert binding_of_item(A.slot, e, relation=step_content(step), verifier_version="verifier-3", documents=C.documents) != base
    assert binding_of_item(A.slot, e, relation=step_content(step), verifier_version=T.VER, documents=C.documents[:1]) != base


def test_a_step_that_applies_the_item_differently_from_the_record_is_refused():
    with pytest.raises(REFUSED, match="relationship"):
        dataclasses.replace(A, chain=tuple(dataclasses.replace(s, condition_state=ConditionState.MET) for s in A.chain))


def test_CE4_the_raw_form_and_the_text_offsets_of_a_confirmed_item_are_bound():
    def raw():
        v = TypedValue.duration("36", "month", raw="3 years")
        return dataclasses.replace(A, evidence=set_item(A, gf.VAR_36, v, "[1#c1] 3 years"), value=v)
    assert shown(raw, lambda g: T.inputs_of(g, (C.binding,))) is None

    def offsets():
        return dataclasses.replace(A, evidence=tuple(
            dataclasses.replace(e, text=EvidenceText(e.text.start + 5, e.text.end + 5, e.text.text)) if e.ref == gf.VAR_36
            else e for e in A.evidence))
    assert shown(offsets, lambda g: T.inputs_of(g, (C.binding,))) is None


# ============================================================================================== MEDIUM
def test_N2_a_text_value_is_its_raw_form_and_states_no_figure():
    assert not raw_states_value(TypedValue.of_text("x", raw="USD 9,999,999"))
    assert not raw_states_value(TypedValue.of_text("thirty-six months", raw="thirty-six months"))
    assert raw_states_value(TypedValue.of_text("as agreed in writing", raw="as agreed in writing"))
    tv = TypedValue.of_text("thirty-six months", raw="USD 9,999,999")
    assert shown(lambda: T.analysed(dataclasses.replace(B, evidence=set_item(B, gf.VAR_36, tv, "[1#c1] USD 9,999,999"),
                                                        value=tv))) is None


@pytest.mark.parametrize("raw", ["extended by 12 months", "increased by 12 months", "plus 12 months"])
def test_N5x_sign_words_never_state_a_set_value(raw):
    v = TypedValue.duration("12", "month", raw=raw)
    assert shown(lambda: T.analysed(dataclasses.replace(
        B, evidence=set_item(B, gf.VAR_36, v, f"[1#c1] The Warranty Period is {raw}"), value=v))) is None


def test_N5x_a_credit_is_a_delta_of_a_signed_slot_only():
    v = TypedValue.money("-500", "USD", raw="a credit of USD 500")
    with pytest.raises(REFUSED):
        T.analysed(dataclasses.replace(B, evidence=set_item(B, gf.VAR_36, v, "[1#c1] a credit of USD 500"), value=v))


def test_N5_raw_forms():
    assert not raw_states_value(TypedValue.percent("-10", raw="reduced by -10%"))
    assert not raw_states_value(TypedValue.money("500", "USD", raw="(USD 500)"))
    assert not raw_states_value(TypedValue.money("5000", "USD", raw="USD 5.000"))
    assert not raw_states_value(TypedValue.money("1", "USD", raw="USD 1 (one million)"))
    for raw in ("500 dollars", "36 months", "3 percent", "3 USD"):                       # COUNT refuses unit and currency nouns
        assert not raw_states_value(TypedValue.count(int(raw.split()[0]), raw=raw)), raw
    assert raw_states_value(TypedValue.count(3, raw="three (3) sites"))


@pytest.mark.parametrize("text", ["thirty-six months", "USD five million", "XXXVI months", "36-month warranty", "5000 dollars",
                                  "5000 USD", "36mo", "$5k", "five percent", "12 mos", "half the fee", "٣٦ months", "３６ months",
                                  "36​months", "36 months", "USD 500", "fee 5000", "rate 12.5", "EUR500", "500EUR",
                                  "the twentieth instalment", "Ⅻ months", "²"])
def test_N6_the_strict_free_text_rule(text):
    assert free_text_problem(text)


@pytest.mark.parametrize("text", ["Warranty Period", "variation-amendment.txt", "was read in part", "Dana Reviewer",
                                  "approvals:rec-alpha"])
def test_N6_plain_free_text_passes(text):
    assert free_text_problem(text) == ""


def test_N6b_N6c_slot_label_and_term_in_a_v2_fact():
    for label in ("Warranty Period (thirty-six months)", "5000 USD fee"):
        with pytest.raises(REFUSED, match="free text"):
            T.analysed(dataclasses.replace(W0, slot=dataclasses.replace(W0.slot, label=label)))


def test_N6d_context_analysis_detail_and_path():
    for field, text in (("detail", "the current fee is USD 9,999,999"), ("path", "fee is USD 9,999,999.txt"),
                        ("detail", "the fee is nine thousand dollars")):
        w = T.wire()
        w["context"]["analysis"][0][field] = text
        p = present(w, verifier_version=T.VER, confirmation_verifier=TRUST)
        assert p.withheld_all or not any(v.presentable for v in p.facts.values())


def test_N6e_N6h_fact_analysis_detail_and_span_locator():
    f = T.analysed(W0)
    with pytest.raises(REFUSED, match="free text"):
        dataclasses.replace(f, analysis=dataclasses.replace(f.analysis, documents=tuple(
            dataclasses.replace(d, detail="current fee USD 9,999,999") for d in f.analysis.documents)))
    with pytest.raises(REFUSED, match="free text"):
        dataclasses.replace(f, evidence=tuple(
            dataclasses.replace(x, span=EvidenceSpan.of_quote("fee USD 9,999,999", x.text.text)) if x.ref == gf.VAR_36 else x
            for x in f.evidence))


def test_N6f_a_non_registration_evidence_ref_is_free_text():
    nm = FX["not_stated"]
    old = nm.evidence[0].ref
    f = dataclasses.replace(nm, evidence=tuple(dataclasses.replace(e, ref="the current fee is USD 9,999,999") if e.ref == old
                                               else e for e in nm.evidence))
    with pytest.raises(REFUSED, match="free text"):
        T.analysed(f)


def test_N6g_confirmation_person_and_approval_ref():
    for kw in ({"person": "approved USD 9,999,999"}, {"approval": "fee USD 9,999,999"}):
        with pytest.raises(REFUSED, match="free text"):
            confirm(T.analysed(W0), gf.VAR_36, **kw)


def test_N9_a_forged_signature_is_for_the_consumer_to_refuse():
    bad = dataclasses.replace(C, signature_ref="x", approval_ref="y")

    def build():
        ev = tuple(dataclasses.replace(e, confirmation=bad) if e.ref == gf.VAR_36 else e for e in A.evidence)
        return dataclasses.replace(A, evidence=ev, chain=tuple(dataclasses.replace(s, confirmation=bad) for s in A.chain))
    f = build()
    inp = T.inputs_of(f, (bad.binding,))
    assert not via(f, inp, verifier=None)[1].presentable
    assert not via(f, inp, verifier=lambda c, b: c.signature_ref != "x")[1].presentable


# ============================================================================================== LOW
@pytest.mark.parametrize("text", ["The Warranty Period is extended to 136 months.",
                                  "The Warranty Period is not 36 months; it is 48 months.",
                                  "The Warranty Period of 36 months is deleted.", "USD 36 months"])
def test_N1_raw_in_text_is_whole_tokens_and_unnegated(text):
    assert not raw_in_text("36 months", text)
    assert shown(lambda: T.analysed(dataclasses.replace(B, evidence=retext(B, gf.VAR_36, text)))) is None


def test_N1_a_faithful_text_passes():
    assert raw_in_text("36 months", "The Warranty Period is 36 months.")
    assert raw_in_text("USD 5,600", "the fee is USD 5,600.")
    assert not raw_in_text("USD 5,600", "the fee is USD 5,600.50")


@pytest.mark.parametrize("text", ["[1#c1] ‮36 months‬ is the warranty", "3​6 months; 36 months",
                                  unicodedata.normalize("NFD", "Garantiée 36 months")])
def test_N4_controlling_text_is_nfc_without_invisible_characters(text):
    with pytest.raises(REFUSED):
        EvidenceText(100, 100 + len(text), text)


def test_N4c_offsets_are_bounded():
    with pytest.raises(REFUSED):
        EvidenceText(10 ** 12, 10 ** 12 + 3, "abc")


def test_N8_admitted_cannot_be_built_directly():
    with pytest.raises(TypeError):
        Admitted(B.evidence)
    with pytest.raises(TypeError):
        Admitted((), object())
    from runtime_contracts.graph.resolved import EvidenceRole, FactStatus
    prop = next(dataclasses.replace(e, extractor=MODEL, verification=V.PROPOSED, role=EvidenceRole.CANDIDATE,
                                    status=FactStatus.CONFLICTED) for e in B.evidence if e.ref == gf.VAR_36)
    assert Admitted.of((prop,), bound=True) == ()


def test_a_value_less_alternative_dates_only_from_an_admissible_item():
    cf = gf.bind(FX["conflicted"])
    ref = cf.alternatives[0].refs[0]
    ev = tuple(dataclasses.replace(e, extractor=MODEL, verification=V.PROPOSED) if e.ref == ref else e for e in cf.evidence)
    ch = tuple(dataclasses.replace(s, verification=V.PROPOSED) if s.change == ref else s for s in cf.chain)
    alts = tuple(dataclasses.replace(x, value=None) if i == 0 else x for i, x in enumerate(cf.alternatives))
    with pytest.raises(REFUSED, match="admissible"):
        T.analysed(dataclasses.replace(cf, evidence=ev, chain=ch, alternatives=alts))
    alts = tuple(dataclasses.replace(x, value=None, applies_from="") if i == 0 else x for i, x in enumerate(cf.alternatives))
    f = T.analysed(dataclasses.replace(cf, evidence=ev, chain=ch, alternatives=alts))
    assert all(e.value is None for e in decide(f, T.inputs_of(f)).candidates if e.ref == ref)


def test_a_v1_decision_shows_no_history_or_candidate_values():
    for f in FX.values():
        d = decide(f, T.inputs_of(f))
        assert all(e.value is None for e in (*d.history, *d.candidates))


def test_N11_a_deletion_is_controlled_by_deletion_wording():
    d = gf.bind(FX["deleted"])
    ctl = next(e for e in d.evidence if e.role.value == "controlling")
    with pytest.raises(REFUSED, match="deletion"):
        T.analysed(dataclasses.replace(d, evidence=retext(d, ctl.ref, "[x] The Monthly Fee shall be USD 9,000.")))
    assert T.analysed(d).status.value == "deleted"


def test_N7_derivations_from_the_probes():
    def mk(delta, base=None, value=None, deriv=None):
        ev = set_item(B, gf.VAR_36, delta, f"[1#c1] {delta.raw}")
        if base is not None:
            ev = set_item(type("X", (), {"evidence": ev})(), gf.BASE_24, base, f"[5.1#a1] {base.raw}")
        chain = tuple(dataclasses.replace(s, op="relative") for s in B.chain)
        res, used, tr = derive(chain, len(chain) - 1, Admitted.of(ev, bound=True), signed=False)
        if res is None:
            return None
        v = value or res
        return shown(lambda: T.analysed(dataclasses.replace(
            B, evidence=ev, chain=chain, basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),), value=v,
            derivation=deriv if deriv is not None else Derivation(tr, used, v))))
    assert mk(TypedValue.duration("12", "month", raw="extended by 12 months")) == "36 month"
    assert mk(TypedValue.duration("10", "day", raw="extended by 10 days")) is None
    assert mk(TypedValue.percent("33.333", raw="increased by 33.333%"), base=TypedValue.money("10", "USD", raw="USD 10.00")) is None
    assert mk(TypedValue.money("5", "EUR", raw="increased by EUR 5"), base=TypedValue.money("10", "USD", raw="USD 10")) is None
    assert mk(TypedValue.money("-15", "USD", raw="reduced by USD 15"), base=TypedValue.money("10", "USD", raw="USD 10")) is None
    assert mk(TypedValue.duration("12", "month", raw="extended by 12 months"),
              deriv=Derivation("relative/v1", (gf.VAR_36, gf.BASE_24), TypedValue.duration("36", "month", raw="36 month"))) is None
    assert mk(TypedValue.duration("12", "month", raw="extended by 12 months"), value=TypedValue.duration(
        "36", "month", raw="36 months"), deriv=Derivation("relative/v1", (gf.BASE_24, gf.VAR_36),
                                                          TypedValue.duration("36", "month", raw="36 month"))) is None
    with pytest.raises(REFUSED):
        Derivation("relative/v1", ("a",), TypedValue.count(1, raw="1"), "half_up")


def test_the_record_carries_its_relationship_on_the_wire():
    w = C.to_dict()
    from runtime_contracts.graph.resolved import step_content
    assert w["relation"] == step_content(A.chain[0]) and "verification" not in w["relation"]
    assert HumanConfirmation.from_dict(json.loads(json.dumps(w))) == C
