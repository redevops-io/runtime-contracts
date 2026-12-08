"""The eighth #55 review: lifecycle wording is read by positive parsing with strict whole-sentence templates (never a keyword
or title-presence test). Every probe of h8.py, cycle_order.py and over8.py is a permanent test, and the lifecycle sweep runs
again with the reviewer's text operators (negation, condition, option, scope, title collision, homoglyph)."""
from __future__ import annotations

import dataclasses
import itertools

import pytest

import tests.test_graph_fact_review55f as F
import tests.test_graph_fact_review55g as G
from golden import graph_facts as gf
from runtime_contracts.graph import resolved as R
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.resolved import (BasisKind, ChainStep, ConditionState, EvidenceKind as EK, EvidenceRole as ER,
                                              ResolutionBasis, VerificationState as V)
from tests.test_graph_fact_review55e import figure

it, step, build, revoked = G.it, G.step, G.build, G.revoked
BASE, VAR, REV, V3, P = G.BASE, G.VAR, G.REV, G.V3, G.P
THIRD, REVOKER = G.THIRD, G.REVOKER

NEGATED_REVOCATIONS = [
    "The Second Variation is not revoked.", "The Second Variation shall not expire.", "The Second Variation does not lapse.",
    "The Parties confirm that the Second Variation has not lapsed.",
    "The Second Variation shall not be terminated or cease to have effect.",
    "No provision of the Second Variation is revoked; the Second Variation never expires.",
    "The Second Variation is revoked if the Customer fails to pay the fees.",
    "The Second Variation is revoked unless the Customer renews the licence.",
    "The Second Variation is revoked as to clause 4 only.", "Clause 4 of the Second Variation is revoked.",
    "Schedule 3 of the Second Variation is hereby revoked; the remainder of the Second Variation continues in full force.",
    "The Second Variation shall be revoked only by a further written agreement.",
    "The Customer may elect that the Second Variation is revoked.",
    "The Second Variation would have expired but for this agreement, which extends it.",
    "The notice under the Second Variation is withdrawn.", "The Second Variation is revoked with effect from 1 January 2030.",
    "Nothing in this agreement means that the Second Variation is revoked.", "The Sеcond Variation is revoked."]


def test_controls():
    assert figure(revoked) == "24 months"
    assert figure(lambda: revoked(rev_text="The Second Variation is hereby revoked.")) == "24 months"
    assert figure(lambda: revoked(rev_text="The Second Variation is revoked with effect from 1 June 2023.")) == "24 months"
    assert figure(lambda: revoked(rev_text="THE SECOND VARIATION IS REVOKED.")) == "24 months"


@pytest.mark.parametrize("text", NEGATED_REVOCATIONS)
def test_N8_1_only_a_template_sentence_revokes(text):
    assert figure(lambda: revoked(rev_text=text)) is None


X = f"{gf.VARIATION}#exp"


def _expiry(text, eff="2023-06-01"):
    items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=X), it(X, ER.CONTEXT, eff=eff)]
    return build(items, [step(VAR, "set", "2023-02-01"), step(X, "revoke", eff, target=gf.VARIATION)],
                 "24 months", BasisKind.REVOCATION, {X: text})


@pytest.mark.parametrize("text", ["This Variation shall not expire.", "This Variation does not lapse before 2030.",
                                  "This Variation will terminate only on written notice.",
                                  "This Variation expires if the Customer defaults.",
                                  "This Variation shall cease to have effect if the fees are unpaid.",
                                  "This Variation expires on the first of June 2030.", "This Variation expires on 1 June 2030.",
                                  "This Agreement terminates the Support Term extension.", "This Variation expires."])
def test_N8_1_an_expiry_is_a_template_sentence_dated_as_its_step(text):
    assert figure(lambda: _expiry(text)) is None


def test_N8_5_an_expiry_on_its_step_date_holds():
    assert figure(lambda: _expiry("This Variation expires on 1 June 2023.")) == "24 months"
    assert figure(lambda: _expiry("This Variation ceases to apply on June 1, 2023.")) == "24 months"
    # ninth review #3: the self-word is the instrument's own kind word ("This Amendment" in a Variation is not itself)
    assert figure(lambda: _expiry("This Amendment ceases to apply on June 1, 2023.")) is None


def _void(text, target=V3, value="36 months"):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=V3),
             it(V3, ER.SUPERSEDED, value="48 months", eff="2023-04-01", sb=P), it(P, ER.CONTEXT, eff="2023-06-01")]
    if value == "36 months":
        items[1] = it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01")
    ch = [step(VAR, "set", "2023-02-01"), step(V3, "set", "2023-04-01"), step(P, "patch", "2023-06-01", target=target)]
    return build(items, ch, value, (ResolutionBasis(BasisKind.LATER_EFFECTIVE), ResolutionBasis(BasisKind.PATCH)), {P: text},
                 signed={THIRD: "2023-03-01"})


def test_N8_2_a_void_patch_target_is_the_paragraph_its_sentence_names():
    assert figure(lambda: _void("Paragraph one of the Third Variation is withdrawn.")) == "36 months"
    assert figure(lambda: _void("Paragraph 1 of the Third Variation is withdrawn and of no effect.")) == "36 months"
    for t in ["Clause 9 of the Master Services Agreement is withdrawn.", "Paragraph one of the Second Variation is withdrawn.",
              "Paragraph two of the Third Variation is withdrawn.", "The indemnity in clause 12 is deleted.",
              "Paragraph one of the Third Variation is not withdrawn.",
              "Paragraph one of the Third Variation shall not apply to the Support Term in Germany only.",
              "Paragraph one of the Third Variation is withdrawn if the Customer so elects."]:
        assert figure(lambda t=t: _void(t)) is None, t


VA = xc.instrument_ref("registration-2", "amendment-a.txt", "2" * 64)
VB = xc.instrument_ref("registration-2", "amendment-b.txt", "3" * 64)
RVX = xc.instrument_ref("registration-2", "revocation-x.txt", "4" * 64)
VPLAIN = xc.instrument_ref("registration-2", "variation-plain.txt", "5" * 64)
F.HEADS.setdefault(VA, ("AMENDMENT AGREEMENT dated 20 January 2023 between Alpha Services Ltd and Beta Holdings plc", "2023-01-20"))
F.HEADS.setdefault(VB, ("AMENDMENT AGREEMENT dated 20 April 2023 between Alpha Services Ltd and Beta Holdings plc", "2023-04-20"))
F.HEADS.setdefault(RVX, ("DEED OF REVOCATION between Alpha Services Ltd and Beta Holdings plc", "2023-05-20"))
F.HEADS.setdefault(VPLAIN, ("VARIATION between Alpha Services Ltd and Beta Holdings plc", "2022-05-20"))
A1, B1, RX = f"{VA}#1#c1", f"{VB}#1#c1", f"{RVX}#1#c1"


def _identical(target, value, text="The Amendment Agreement dated 20 January 2023 is hereby revoked."):
    a_ctrl, b_ctrl = value == "36 months", value == "48 months"
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=A1),
             it(A1, ER.CONTROLLING if a_ctrl else ER.SUPERSEDED, value="36 months", eff="2023-02-01",
                sb="" if a_ctrl else (B1 if b_ctrl else RX)),
             it(B1, ER.CONTROLLING if b_ctrl else ER.SUPERSEDED, value="48 months", eff="2023-05-01", sb="" if b_ctrl else RX),
             it(RX, ER.CONTEXT, eff="2023-06-01")]
    ch = [step(A1, "set", "2023-02-01"), step(B1, "set", "2023-05-01"), step(RX, "revoke", "2023-06-01", target=target)]
    return build(items, ch, value, BasisKind.REVOCATION, {RX: text})


def test_N8_3_identical_titles_resolve_only_by_their_date():
    assert figure(lambda: _identical(VA, "48 months")) == "48 months"
    for tgt in (VA, VB):
        for v in ("36 months", "24 months"):
            assert figure(lambda tgt=tgt, v=v: _identical(tgt, v)) is None
    assert figure(lambda: _identical(VB, "48 months")) is None
    assert figure(lambda: _identical(VA, "48 months", "The Amendment Agreement is hereby revoked.")) is None   # undecided


def test_N8_3_contained_titles_and_lists_are_unresolved():
    P1 = f"{VPLAIN}#1#c1"
    for v in ("30 months", "36 months", "24 months"):
        def make(v=v):
            items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=P1),
                     it(P1, ER.CONTROLLING if v == "30 months" else ER.SUPERSEDED, value="30 months", eff="2022-06-01",
                        sb="" if v == "30 months" else VAR),
                     it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=RX), it(RX, ER.CONTEXT, eff="2023-06-01")]
            ch = [step(P1, "set", "2022-06-01"), step(VAR, "set", "2023-02-01"),
                  step(RX, "revoke", "2023-06-01", target=gf.VARIATION)]
            return build(items, ch, v, BasisKind.REVOCATION, {RX: "The Variation and the Second Variation are hereby revoked."})
        assert figure(make) is None, v


@pytest.mark.parametrize("text", ["The variation dated 1 March 2023 which amended the Second Variation is hereby revoked.",
                                  "All references to the Second Variation in the Third Variation are revoked."])
def test_N8_4_the_title_is_what_is_revoked_not_a_mention(text):
    for tgt in (THIRD, gf.VARIATION):
        for v in ("36 months", "48 months", "24 months"):
            def make(tgt=tgt, v=v):
                items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                         it(VAR, ER.CONTROLLING if v == "36 months" else ER.SUPERSEDED, value="36 months", eff="2023-02-01",
                            sb="" if v == "36 months" else (V3 if v == "48 months" else REV)),
                         it(V3, ER.CONTROLLING if v == "48 months" else ER.SUPERSEDED, value="48 months", eff="2023-04-01",
                            sb="" if v == "48 months" else REV), it(REV, ER.CONTEXT, eff="2023-06-01")]
                ch = [step(VAR, "set", "2023-02-01"), step(V3, "set", "2023-04-01"), step(REV, "revoke", "2023-06-01", target=tgt)]
                return build(items, ch, v, BasisKind.REVOCATION, {REV: text}, signed={THIRD: "2023-03-01"})
            assert figure(make) is None, (tgt, v)


def test_N8_7_homoglyphs_never_resolve():
    assert figure(lambda: revoked(rev_text="The Sеcond Variation is revoked.")) is None
    assert figure(lambda: revoked(rev_text="The Second Variation and the Тhird Variation are revoked.", third=True)) is None
    assert R.match_lifecycle("The Sеcond Variation is revoked.") is None
    assert R.match_lifecycle("The Ｓｅｃｏｎｄ Variation is revoked.")[1]["t"] == "second variation"     # NFKC width only


def test_N8_7_an_unaccounted_homoglyph_revocation_withholds():
    def make():
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(REV, ER.CONTEXT, EK.PASSAGE)]
        return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={REV: "The Sеcond Variation is revoked."})
    assert figure(make) is None


def test_N8_8_a_voiding_cycle_is_refused_whatever_the_order():
    sp = (gf.SCOPE_A, gf.SCOPE_B)

    def st(ch, tgt, eff):
        return ChainStep(ch, "revoke", V.VERIFIED_RULE, sp, eff, ConditionState.NOT_APPLICABLE, "", target=tgt)
    a = st("reg:ia@" + "a" * 64 + "#1", "reg:ib@" + "b" * 64, "2023-06-01")
    b = st("reg:ib@" + "b" * 64 + "#1", "reg:ia@" + "a" * 64, "2023-07-01")
    c = st("reg:ic@" + "c" * 64 + "#1", "reg:ia@" + "a" * 64, "2023-08-01")
    for perm in itertools.permutations([a, b, c]):
        assert R.acting_lifecycle(perm, {}) is None
    for perm in itertools.permutations([a, c]):
        assert R.acting_lifecycle(perm, {}) is not None


@pytest.mark.parametrize("text", ["'Term' means the period until this Agreement expires or is terminated.",
                                  "If this Agreement is terminated, the Support Term ends.",
                                  "Any licence granted under clause 3 shall lapse on termination.",
                                  "Clause 14 (Confidentiality) shall survive and shall not cease to have effect on termination.",
                                  "The Supplier's obligations under clause 9 are discharged on payment.",
                                  "Any notice that has been withdrawn is of no effect.", "Schedule 2 is deleted."])
def test_N8_6_generic_lifecycle_words_do_not_withhold(text):
    ctx = f"{gf.MSA}#2#c1"

    def make():
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(ctx, ER.CONTEXT, EK.PASSAGE)]
        return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={ctx: text})
    assert figure(make) == "36 months"


def test_N8_6_a_lifecycle_sentence_about_a_family_instrument_withholds():
    ctx = f"{gf.MSA}#2#c1"
    for text in ("The Second Variation is revoked.", "The Second Variation shall cease to have effect on termination."):
        def make(text=text):
            items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                     it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(ctx, ER.CONTEXT, EK.PASSAGE)]
            return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={ctx: text})
        assert figure(make) is None, text


# ------------------------------------------------------------------------------------------------ the sweep, with text operators
def _homoglyph(t):
    return t.replace("e", "е", 1)


OPERATORS = {
    "negate": lambda t: t.replace(" is ", " is not ", 1).replace(" expires ", " does not expire ", 1),
    "condition": lambda t: t[:-1] + " if the Customer so elects.",
    "unless": lambda t: t[:-1] + " unless the Customer renews the licence.",
    "scope": lambda t: t[:-1] + " as to clause 4 only.",
    "option": lambda t: "The Customer may elect that " + t[0].lower() + t[1:],
    "nothing": lambda t: "Nothing in this agreement means that " + t[0].lower() + t[1:],
    "homoglyph": _homoglyph,
    "other_title": lambda t: t.replace("Second Variation", "Third Variation").replace("Revocation Agreement",
                                                                                      "Second Revocation Agreement"),
}


LIFECYCLE_REFS = (G.REV, G.REV2)


def _texted(items, op):
    """``items`` with the revocations' controlling texts rewritten by ``op`` (whatever kind or role a variant gives them)."""
    return [F._with_text(e, op(e.text.text)) if e.ref in LIFECYCLE_REFS and e.text is not None else e for e in items]


@pytest.mark.parametrize("name", sorted(OPERATORS))
def test_lifecycle_sweep_with_text_operators_has_no_escape(name):
    """Every chain and relabel of the sweep, with the lifecycle sentences rewritten by the reviewer's operators: a rewritten
    sentence is no template, so no lifecycle step acts and nothing that depends on one is presented."""
    op = OPERATORS[name]
    built = 0
    for f in (F._revoked(), F._revoked(twice=True)):
        seen = set()
        for items, ch, val in G._variants(f):
            items = _texted(items, op)
            try:
                g = dataclasses.replace(f, evidence=tuple(items), chain=tuple(ch), value=val, basis=G._basis(ch), derivation=None)
            except G.REFUSED:
                continue
            key = (g.value.raw, tuple(sorted((e.ref, e.kind.value, e.role.value, e.value is not None, e.superseded_by)
                                             for e in g.evidence)), tuple((s.change, s.op, s.target) for s in g.chain))
            if key in seen:
                continue
            seen.add(key)
            built += 1
            try:
                v = G.via(g)[1]
            except G.REFUSED:
                continue
            # a negated revocation revokes nothing, so the variation's 36 months is the honest figure; every other rewrite
            # (condition, option, scope, another title, a homoglyph) leaves it unknown: nothing is presented
            allowed = {"36 months"} if name == "negate" else set()
            assert not v.presentable or v.value.raw in allowed, (name, v.value.raw, [(s.change[-8:], s.op) for s in g.chain])


# ------------------------------------------------------------------------------------------------ ORDER-7, ORDER-8 (formal)
def test_ORDER7_a_document_signed_on_two_dates_is_signing_order_incomplete():
    f = F._retro()
    wire = f.to_dict()
    var_items = [e for e in wire["evidence"] if e["ref"].startswith(gf.VARIATION)]
    assert len(var_items) >= 2
    var_items[0]["signed"] = "2023-01-01"
    var_items[1]["signed"] = "2023-01-05"
    with pytest.raises(R.SigningOrderIncomplete):
        R.ResolvedFact.from_dict(wire)


def test_ORDER8_dated_and_undated_changes_of_one_document_are_signing_order_incomplete():
    """The witness: a (effective 1, text 0), b (undated, text 1), c (effective 0, text 2), all of one document."""
    a, b, c = f"{gf.VARIATION}#1#c1", f"{gf.VARIATION}#2#c1", f"{gf.VARIATION}#3#c1"
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=c),
             it(c, ER.SUPERSEDED, value="30 months", eff="2023-01-01", sb=a),
             it(a, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=b),
             it(b, ER.CONTROLLING, value="40 months", eff="2023-03-01")]
    f = build(items, [step(c, "set", "2023-01-01"), step(a, "set", "2023-02-01"), step(b, "set", "2023-03-01")], "40 months")
    wire = f.to_dict()
    for e in wire["evidence"]:
        if e["ref"] == b:
            e.pop("effective_from", None)
    for st in wire["chain"]:
        if st["change"] == b:
            st.pop("effective_from", None)
    with pytest.raises(R.SigningOrderIncomplete):
        R.ResolvedFact.from_dict(wire)
