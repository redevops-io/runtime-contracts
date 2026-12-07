"""CE5 and the fifth #55 review (probes ce5.py, e5.py, e5b.py, e5c.py, e5d.py at deba019c): labels a producer sets never select
the figure. Each probe is a regression here, next to a property test: rewriting any label of an accepted fact to another value
is refused, or presents the same figure."""
from __future__ import annotations

import dataclasses
import random

import pytest

import tests.test_graph_fact_decision as T
from golden import graph_facts as gf
from runtime_contracts.graph import Extractor, ExtractorKind
from runtime_contracts.graph.errors import GraphContractError
from runtime_contracts.graph.resolved import (Admitted, BasisKind, ConditionState, EvidenceKind, EvidenceRole, FactStatus,
                                              ResolutionBasis, VerificationState, derive)
from runtime_contracts.graph.typed_value import TypedValue, parse_duration, parse_money
from tests.test_graph_fact_analysis import confirm
from tests.test_graph_fact_review55d import set_item, via

ER, FS, V = EvidenceRole, FactStatus, VerificationState
MODEL = Extractor(ExtractorKind.MODEL, "change-proposer", "va")
FX = gf.facts()
W0 = FX["in_force_later_effective"]
REFUSED = (GraphContractError, ValueError, TypeError)


def figure(build, inputs=None):
    """The figure present() shows for the built fact, or None (refused at construction or withheld)."""
    try:
        f = build()
    except REFUSED:
        return None
    v = via(f, inputs(f) if callable(inputs) else inputs)[1]
    return v.value.raw if v.presentable else None


def _relabel_amendment(confirmed=None, **kw):
    f = T.analysed(W0)
    c = None
    if confirmed:
        f, c = confirm(f, confirmed)
    var = {"role": ER.SUPERSEDED, "status": FS.SUPERSEDED, "superseded_by": gf.BASE_24, **kw}
    if var.pop("proposed", False):
        var.update(verification=V.PROPOSED, confirmation=None, extractor=MODEL)
    ev = tuple(dataclasses.replace(e, **var) if e.ref == gf.VAR_36 else
               dataclasses.replace(e, role=ER.CONTROLLING, status=FS.IN_FORCE, superseded_by="") if e.ref == gf.BASE_24 else e
               for e in f.evidence)
    g = dataclasses.replace(f, evidence=ev, chain=(), value=parse_duration("24 months"),
                            basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),))
    return g, c


@pytest.mark.parametrize("name,kw", [
    ("CE5", {}),
    ("CE5-effect", {"role": ER.EFFECT, "status": FS.NOT_STATED, "superseded_by": ""}),
    ("S1-reference", {"role": ER.REFERENCE, "status": FS.NOT_STATED, "superseded_by": ""}),
    ("S3-context", {"role": ER.CONTEXT, "status": FS.NOT_STATED, "superseded_by": ""}),
    ("S4-proposed", {"proposed": True}),
    ("S4b-proposed-context", {"role": ER.CONTEXT, "status": FS.NOT_STATED, "superseded_by": "", "proposed": True}),
    ("S5-scheduled-early", {"role": ER.SCHEDULED, "status": FS.NOT_STATED, "superseded_by": ""}),
])
@pytest.mark.parametrize("confirmed", [None, gf.VAR_36, gf.BASE_24])
def test_CE5_and_S1_S5_relabelling_the_amendment_never_makes_the_older_value_current(name, kw, confirmed):
    if confirmed == gf.VAR_36 and kw.get("proposed"):
        pytest.skip("a proposed item carries no record")

    def build():
        return _relabel_amendment(confirmed, **kw)[0]
    assert figure(build, lambda g: T.inputs_of(g, tuple(sorted({e.confirmation.binding for e in g.evidence
                                                                 if e.confirmation is not None})))) is None


def test_CE5_rule_three_a_confirmed_relationship_needs_its_one_step():
    f, c = confirm(T.analysed(W0), gf.VAR_36)
    with pytest.raises(REFUSED, match="no step|relationship"):
        dataclasses.replace(f, chain=())
    with pytest.raises(REFUSED, match="more than one|twice"):
        dataclasses.replace(f, chain=(f.chain[0], f.chain[0]))


def test_S6_a_condition_cannot_be_relabelled_away():
    f = FX["conditional"]
    cond, chg, dfn, eff = f"{gf.VARIATION}#k1", f"{gf.VARIATION}#3#c1", f"{gf.MSA}#14.2#a1", f"{gf.VARIATION}#2#c1#e"
    for cond_role in (ER.CONTEXT, ER.CONDITION):
        def build(cond_role=cond_role):
            ev = []
            for e in f.evidence:
                if e.ref == cond:
                    e = dataclasses.replace(e, role=cond_role, status=FS.NOT_STATED)
                elif e.ref == chg:
                    e = dataclasses.replace(e, role=ER.CONTROLLING, status=FS.IN_FORCE, effective_from="2023-02-01")
                elif e.ref == dfn:
                    e = dataclasses.replace(e, role=ER.SUPERSEDED, status=FS.SUPERSEDED, superseded_by=chg)
                elif e.ref == eff:
                    continue
                ev.append(e)
            g = dataclasses.replace(f, status=FS.IN_FORCE, evidence=tuple(ev) + tuple(gf.membership()),
                                    value=parse_duration("15 days"), alternatives=(), uncertainty=(),
                                    chain=(dataclasses.replace(f.chain[0], condition_state=ConditionState.NOT_APPLICABLE,
                                                               effective_from="2023-02-01"),),
                                    basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))
            return T.analysed(g)
        assert figure(build) is None, cond_role


def test_S7_superseded_by_points_at_a_change_only():
    def build():
        f = T.analysed(W0)
        return dataclasses.replace(f, evidence=tuple(dataclasses.replace(e, superseded_by=gf.MEMBER_RECITAL)
                                                     if e.ref == gf.BASE_24 else e for e in f.evidence))
    assert figure(build) is None


def _precedence_confirmed():
    P = T.analysed(FX["in_force_by_precedence"])
    P, c1 = confirm(P, gf.CO_13600)
    P, c2 = confirm(P, gf.SUPP_5600)
    return P, (c1, c2)


def test_a1_flipping_the_precedence_of_confirmed_changes_voids_the_records():
    P, (c1, c2) = _precedence_confirmed()
    inp = lambda g: T.inputs_of(g, tuple(sorted({c1.binding, c2.binding})))  # noqa: E731
    assert figure(lambda: P, inp) == "USD 5,600"
    assert c2.relation.get("precedence") == gf.PRECEDENCE

    def flip():
        st = {s.change: s for s in P.chain}
        chain = (dataclasses.replace(st[gf.SUPP_5600], precedence=""), dataclasses.replace(st[gf.CO_13600], precedence=gf.PRECEDENCE))
        ev = tuple(dataclasses.replace(e, role=ER.CONTROLLING, status=FS.IN_FORCE, superseded_by="") if e.ref == gf.CO_13600 else
                   dataclasses.replace(e, role=ER.SUPERSEDED, status=FS.SUPERSEDED, superseded_by=gf.CO_13600)
                   if e.ref == gf.SUPP_5600 else
                   dataclasses.replace(e, superseded_by=gf.CO_13600) if e.superseded_by == gf.SUPP_5600 else e for e in P.evidence)
        return dataclasses.replace(P, evidence=ev, chain=chain, value=parse_money("USD 13,600"))
    assert figure(flip, inp) is None


def test_b1_a_delta_is_never_the_stated_value():
    v = TypedValue.duration("12", "month", raw="12 months")
    B = gf.bind(W0)

    def build():
        return T.analysed(dataclasses.replace(B, evidence=set_item(B, gf.VAR_36, v, "[1#c1] The Warranty Period is extended by "
                                                                                    "12 months"), value=v))
    assert figure(build) is None


def test_b2_a_change_is_applied_once():
    B = gf.bind(W0)
    d = TypedValue.duration("12", "month", raw="extended by 12 months")
    ev = set_item(B, gf.VAR_36, d, f"[1#c1] {d.raw}")
    chain = (dataclasses.replace(B.chain[0], op="relative"), dataclasses.replace(B.chain[0], op="relative", precedence=gf.PRECEDENCE))

    def build():
        res = TypedValue.duration("48", "month", raw="48 month")
        return T.analysed(dataclasses.replace(B, evidence=ev, chain=chain, value=res,
                                              basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),)))
    assert figure(build) is None


def test_b4_a_record_relation_is_exactly_a_step_content():
    f, c = confirm(T.analysed(W0), gf.VAR_36)
    for rel in ({**c.relation, "note": "USD 9,999,999"}, {**c.relation, "change": gf.BASE_24}, {"op": "set"}):
        bad = dataclasses.replace(c, relation=rel)
        with pytest.raises(REFUSED):
            dataclasses.replace(f, evidence=tuple(dataclasses.replace(e, confirmation=bad) if e.ref == gf.VAR_36 else e
                                                  for e in f.evidence),
                                chain=tuple(dataclasses.replace(s, confirmation=bad) for s in f.chain))


def test_F1_F2_extractor_and_signature_are_free_text_in_v2():
    f = T.analysed(W0)
    with pytest.raises(REFUSED, match="free text"):
        dataclasses.replace(f, evidence=tuple(dataclasses.replace(e, extractor=Extractor(ExtractorKind.RULE, "USD 9,999,999", "va"))
                                              if e.ref == gf.VAR_36 else e for e in f.evidence))
    g, c = confirm(T.analysed(W0), gf.VAR_36)
    bad = dataclasses.replace(c, signature_ref="sig USD 9,999,999")
    with pytest.raises(REFUSED, match="free text"):
        dataclasses.replace(g, evidence=tuple(dataclasses.replace(e, confirmation=bad) if e.ref == gf.VAR_36 else e
                                              for e in g.evidence),
                            chain=tuple(dataclasses.replace(s, confirmation=bad) for s in g.chain))


def test_d_admitted_is_rederived_and_revalidated():
    f = T.analysed(W0)
    proposed = dataclasses.replace(next(e for e in f.evidence if e.ref == gf.VAR_36), extractor=MODEL,
                                   verification=V.PROPOSED, role=ER.CANDIDATE, status=FS.CONFLICTED)
    forged = tuple.__new__(Admitted, (proposed,))
    with pytest.raises(TypeError):
        derive(f.chain, 0, forged, signed=False)
    assert "admitted" not in vars(f) and f.admitted == Admitted.of(f.evidence, bound=True)


# ============================================================================================== property: labels never select
LABELS = {
    "role": list(EvidenceRole), "status": list(FactStatus), "verification": [V.PROPOSED, V.VERIFIED_RULE],
    "superseded_by": None,
}


def _label_variants(f, rng):
    refs = [e.ref for e in f.evidence]
    for e in f.evidence:
        for name, values in LABELS.items():
            choices = refs + [""] if values is None else values
            for v in rng.sample(choices, min(4, len(choices))):
                if getattr(e, name) == v:
                    continue
                yield ("evidence", e.ref, name, v)
    for i, st in enumerate(f.chain):
        for name, values in (("precedence", refs + [""]), ("verification", [V.PROPOSED, V.VERIFIED_RULE]),
                             ("condition_state", list(ConditionState))):
            for v in values:
                if getattr(st, name) != v:
                    yield ("chain", i, name, v)


@pytest.mark.parametrize("name", ["in_force_later_effective", "in_force_by_precedence", "deleted"])
def test_property_rewriting_any_label_is_refused_or_presents_the_same_figure(name):
    rng = random.Random(55)
    base = T.analysed(FX[name])
    want = figure(lambda: base)
    assert want is not None
    n = 0
    for where, key, field, value in _label_variants(base, rng):
        if where == "evidence":
            def build(key=key, field=field, value=value):
                ev = tuple(dataclasses.replace(e, **{field: value}) if e.ref == key else e for e in base.evidence)
                return dataclasses.replace(base, evidence=ev)
        else:
            def build(key=key, field=field, value=value):
                chain = tuple(dataclasses.replace(s, **{field: value}) if i == key else s for i, s in enumerate(base.chain))
                return dataclasses.replace(base, chain=chain)
        try:
            got = figure(build)
        except Exception as exc:                                  # noqa: BLE001 - anything but a refusal is a failure
            raise AssertionError((where, key, field, value, exc)) from None
        assert got in (None, want), (where, key, field, value, got)
        n += 1
    assert n > 30


# ============================================================================================== CE6: stray values
def _ce6(role, kind, text="The Warranty Period is 48 months.", value="48 months", eff="2023-06-01"):
    f = T.analysed(W0)
    var = next(e for e in f.evidence if e.ref == gf.VAR_36)
    v = parse_duration(value)
    d = var.to_dict()
    from runtime_contracts.graph.models import EvidenceSpan
    from runtime_contracts.graph.resolved import EvidenceItem
    d.update(ref=f"{gf.VARIATION}#9#a1", role=role.value, status="not_stated", kind=kind.value, value=v.to_dict(),
             effective_from=eff, span={"locator": "lines-stray", "quote_hash": EvidenceSpan.of_quote("lines-stray", text).quote_hash},
             text={"start": 900, "end": 900 + len(text), "text": text}, verification="verified_rule")
    d.pop("superseded_by", None)
    d["extractor"] = next(e for e in f.evidence if e.ref == gf.BASE_24).extractor.to_dict()
    return dataclasses.replace(f, evidence=(*f.evidence, EvidenceItem.from_dict(d)))


@pytest.mark.parametrize("role", [ER.REFERENCE, ER.CONDITION, ER.PRECEDENCE, ER.CONTEXT, ER.DEFINITION, ER.EFFECT])
@pytest.mark.parametrize("kind", [EvidenceKind.CLAUSE, EvidenceKind.RESTATEMENT, EvidenceKind.DEFINITION])
def test_CE6_a_later_disagreeing_statement_never_sits_beside_an_in_force_value(role, kind):
    assert figure(lambda: _ce6(role, kind)) is None


@pytest.mark.parametrize("kind", [EvidenceKind.CLAUSE, EvidenceKind.RESTATEMENT])
def test_CE6_an_agreeing_restatement_is_not_withheld(kind):
    assert figure(lambda: _ce6(ER.CONTEXT, kind, "The Warranty Period is 36 months.", "36 months")) == "36 months"


@pytest.mark.parametrize("kind", [EvidenceKind.CLAUSE, EvidenceKind.RESTATEMENT, EvidenceKind.DEFINITION])
def test_property_labels_of_a_statement_never_select(kind):
    """The label-invariance property over clause, restatement and definition items: every role of a later statement either
    is refused or presents the honest figure."""
    for role in EvidenceRole:
        for value, text in (("48 months", "The Warranty Period is 48 months."), ("36 months", "The Warranty Period is 36 months.")):
            got = figure(lambda role=role, value=value, text=text: _ce6(role, kind, text, value))
            assert got in (None, "36 months"), (kind, role, value, got)
            if value == "48 months":
                assert got is None, (kind, role)


def test_precedence_same_day_supersession_needs_the_clause_on_the_step():
    """Formal counterexample (c057660b): rule items, SUPP_5600 superseded by the same-day CO_13600, one CO step without a
    precedence ref, the clause left unused: USD 13,600 must never be presented."""
    P = T.analysed(FX["in_force_by_precedence"])

    def build():
        st = {s.change: s for s in P.chain}
        ev = tuple(dataclasses.replace(e, role=ER.CONTROLLING, status=FS.IN_FORCE, superseded_by="") if e.ref == gf.CO_13600 else
                   dataclasses.replace(e, role=ER.SUPERSEDED, status=FS.SUPERSEDED, superseded_by=gf.CO_13600)
                   if e.ref == gf.SUPP_5600 else
                   dataclasses.replace(e, superseded_by=gf.CO_13600) if e.superseded_by == gf.SUPP_5600 else e for e in P.evidence)
        return dataclasses.replace(P, evidence=ev, chain=(dataclasses.replace(st[gf.CO_13600], precedence=""),),
                                   value=parse_money("USD 13,600"), basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))
    assert figure(build) is None


def test_an_unused_precedence_clause_is_refused_in_a_value_fact():
    P = T.analysed(FX["in_force_by_precedence"])
    with pytest.raises(REFUSED):
        dataclasses.replace(P, chain=tuple(dataclasses.replace(s, precedence="") for s in P.chain),
                            basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))
    assert figure(lambda: P) == "USD 5,600"
