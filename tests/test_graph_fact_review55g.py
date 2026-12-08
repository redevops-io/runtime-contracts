"""The seventh #55 review (H1-H5, M1-M4): lifecycle meaning (revocation, expiry, void patch) is derived from the evidence, never
from a step's ``op`` or ``target`` alone. Regressions for every probe, the coordinated lifecycle sweep as a permanent property,
and the chain-permutation property (the order a chain lists its steps in never changes the figure)."""
from __future__ import annotations

import collections
import dataclasses
import itertools

import pytest

import tests.test_graph_fact_decision as T
import tests.test_graph_fact_review55f as F
from golden import graph_facts as gf
from runtime_contracts.graph import resolved as R
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.errors import GraphContractError
from runtime_contracts.graph.resolved import (BasisKind, ChainStep, ConditionState, EvidenceKind, EvidenceRole, FactStatus,
                                              ResolutionBasis, TypedValue, VerificationState)
from runtime_contracts.graph.typed_value import parse_duration
from tests.test_graph_fact_review55d import via
from tests.test_graph_fact_review55e import figure

ER, FS, EK, V = EvidenceRole, FactStatus, EvidenceKind, VerificationState
REFUSED = (GraphContractError, ValueError, TypeError)
REVOKER, REVOKER2, THIRD = F.REVOKER, F.REVOKER2, F.THIRD
REVOKER3 = xc.instrument_ref("registration-2", "revocation-third.txt", "1" * 64)
FOURTH = xc.instrument_ref("registration-2", "variation-fourth.txt", "8" * 64)
F.HEADS.setdefault(REVOKER3, ("THIRD REVOCATION AGREEMENT between Alpha Services Ltd and Beta Holdings plc", "2023-10-20"))
F.HEADS.setdefault(FOURTH, ("FOURTH VARIATION between Alpha Services Ltd and Beta Holdings plc", "2023-05-25"))
BASE, VAR = gf.BASE_24, gf.VAR_36
REV, REV2, REV3 = f"{REVOKER}#1#c1", f"{REVOKER2}#1#c1", f"{REVOKER3}#1#c1"
V3, P = f"{THIRD}#1#c1", f"{REVOKER}#2#c1"
SUPPORT = F.SUPPORT


def it(ref, role, kind=EK.CHANGE, *, value=None, eff="", sb="", status=None):
    status = status or {ER.CONTROLLING: FS.IN_FORCE, ER.SUPERSEDED: FS.SUPERSEDED}.get(role, FS.NOT_STATED)
    scope = gf.SCOPE_A if ref.startswith(gf.MSA) else gf.SCOPE_B
    return gf.item(ref, role, status, kind, scope=scope, value=parse_duration(value) if isinstance(value, str) else value,
                   effective_from=eff, superseded_by=sb)


def step(ref, op, eff, target=""):
    return ChainStep(ref, op, V.VERIFIED_RULE, F.STEP_SPANS, eff, ConditionState.NOT_APPLICABLE, "", target=target)


def member(inst):
    return F._member(inst)


def build(items, chain, value, basis=BasisKind.LATER_EFFECTIVE, texts=None, status=FS.IN_FORCE, signed=True, derivation=None):
    insts = sorted({e.ref.split("#", 1)[0] for e in items} - {gf.MSA, gf.VARIATION})
    basis = basis if isinstance(basis, tuple) else (ResolutionBasis(basis),)
    have = {e.ref for e in items}
    f = gf._fact(SUPPORT, status, [*items, *gf.membership(), *(member(i) for i in insts if f"{i}#recital" not in have)],
                 value=parse_duration(value) if isinstance(value, str) else value, chain=tuple(chain), basis=basis,
                 derivation=derivation)
    return F.lifecycle_analysed(f, texts, signed=signed)


REVOKED_TEXT = "The Second Variation is revoked."


def revoked(value="24 months", rev_text=REVOKED_TEXT, target=gf.VARIATION, signed=True, third=False):
    """``third``: the third variation is a family instrument too (its heading is in the evidence, through its membership)."""
    items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=REV),
             it(REV, ER.CONTEXT, eff="2023-06-01"), *([member(THIRD)] if third else [])]
    chain = [step(VAR, "set", "2023-02-01"), step(REV, "revoke", "2023-06-01", target=target)]
    return build(items, chain, value, BasisKind.REVOCATION, {REV: rev_text}, signed=signed)


# ------------------------------------------------------------------------------------------------ controls
def test_controls_present_the_honest_figure():
    assert figure(revoked) == "24 months"
    assert figure(lambda: revoked("36 months")) is None
    assert figure(F._revoked) == "24 months"
    assert figure(lambda: F._revoked(twice=True)) == "36 months"


# ------------------------------------------------------------------------------------------------ H1 forged revocation/void
@pytest.mark.parametrize("text", ["The Support Term is defined in clause five.", "The Support Term is amended to read as follows.",
                                  "The Third Variation is noted."])
def test_H1_a_revocation_states_a_revocation(text):
    assert figure(lambda: revoked(rev_text=text)) is None


def test_H1_a_revocation_states_no_value():
    def make():
        items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
                 it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=REV),
                 it(REV, ER.CONTEXT, value="48 months", eff="2023-06-01")]
        chain = [step(VAR, "set", "2023-02-01"), step(REV, "revoke", "2023-06-01", target=gf.VARIATION)]
        return build(items, chain, "24 months", BasisKind.REVOCATION, {REV: "The Second Variation is revoked; 48 months."})
    assert figure(make) is None


def test_H1_revocation_wording_no_step_applies_leaves_the_fact_unresolved():
    """The revocation is in the evidence (as context) but the producer left its step out: 36 months must not be shown."""
    def make(role=ER.CONTEXT, kind=EK.CHANGE):
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"),
                 dataclasses.replace(it(REV, role, kind, eff="2023-06-01"))]
        return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={REV: REVOKED_TEXT})
    for kind, role in ((EK.CHANGE, ER.CONTEXT), (EK.PASSAGE, ER.CONTEXT), (EK.EFFECT, ER.EFFECT)):
        assert figure(lambda: make(role, kind)) is None, kind


def test_H1_a_membership_item_that_states_a_figure_is_unparsed():
    """The variation's change disguised as a recital without a value: its text still states 36 months."""
    def make():
        items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
                 it(VAR, ER.MEMBERSHIP, EK.RECITAL, eff="2023-02-01")]
        return build(items, [], "24 months", BasisKind.SOLE_STATEMENT, {VAR: "The Support Term is amended to 36 months."})
    assert figure(make) is None


def test_states_value_figure_ignores_codes_and_dates():
    for t in ("[row-7] Variation (Second)", "MSA-2022-001 dated 1 January 2022", "AMENDMENT NO. 2", "dated 2023-01-02"):
        assert not R.states_value_figure(t), t
    for t in ("36 months", "USD 5,000", "thirty-six months", "12.5%", "EUR 40"):
        assert R.states_value_figure(t), t


# ------------------------------------------------------------------------------------------------ H2 mis-targeting
def test_H2_the_target_is_the_instrument_the_text_names():
    assert figure(lambda: revoked(rev_text="The Third Variation is revoked.")) is None           # names another instrument
    assert figure(lambda: revoked(target=THIRD)) is None                                     # target not what the text names
    assert figure(lambda: revoked(target=THIRD, third=True)) is None
    assert figure(lambda: revoked(third=True)) == "24 months"
    assert figure(lambda: revoked(rev_text="The Second Variation and the Third Variation are revoked.", third=True)) is None


def test_H2_an_instrument_does_not_revoke_itself_except_by_expiry():
    assert figure(lambda: revoked(target=REVOKER)) is None
    X = f"{gf.VARIATION}#exp"

    def expiry(text):
        items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
                 it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=X), it(X, ER.CONTEXT, eff="2023-06-01")]
        return build(items, [step(VAR, "set", "2023-02-01"), step(X, "revoke", "2023-06-01", target=gf.VARIATION)],
                     "24 months", BasisKind.REVOCATION, {X: text})
    assert figure(lambda: expiry("This Variation expires on 1 June 2023.")) == "24 months"
    assert figure(lambda: expiry("The Second Variation is revoked.")) is None


def test_H2_a_patch_targets_a_change_an_earlier_step_applies():
    def void(target, value="36 months"):
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(P, ER.CONTEXT, eff="2023-06-01")]
        return build(items, [step(VAR, "set", "2023-02-01"), step(P, "patch", "2023-06-01", target=target)], value,
                     BasisKind.PATCH, {P: "Paragraph one of the Third Variation is withdrawn."})
    assert figure(lambda: void(f"{THIRD}#9#c9")) is None
    assert figure(lambda: void(BASE)) is None
    assert figure(lambda: void(P)) is None


# ------------------------------------------------------------------------------------------------ H3 revoked base
def test_H3_nothing_of_a_revoked_instrument_controls():
    def msa_revoked():
        items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"), it(REV, ER.CONTEXT, eff="2023-06-01")]
        return build(items, [step(REV, "revoke", "2023-06-01", target=gf.MSA)], "24 months", BasisKind.REVOCATION,
                     {REV: "The Master Services Agreement is revoked in its entirety."})
    assert figure(msa_revoked) is None

    def both_revoked():
        items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
                 it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=REV), it(REV, ER.CONTEXT, eff="2023-06-01"),
                 it(REV2, ER.CONTEXT, eff="2023-09-01")]
        return build(items, [step(VAR, "set", "2023-02-01"), step(REV, "revoke", "2023-06-01", target=gf.VARIATION),
                             step(REV2, "revoke", "2023-09-01", target=gf.MSA)], "24 months", BasisKind.REVOCATION,
                     {REV: REVOKED_TEXT, REV2: "The Master Services Agreement is revoked."})
    assert figure(both_revoked) is None


# ------------------------------------------------------------------------------------------------ H4 order of revocations
def _r_of_r(n, value, signs=None):
    """24 (base), 36 (variation), then n revocations each revoking the one before (the first revokes the variation)."""
    items = [it(BASE, ER.SUPERSEDED if n % 2 == 0 else ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15",
                sb=VAR if n % 2 == 0 else ""),
             it(VAR, ER.CONTROLLING if n % 2 == 0 else ER.SUPERSEDED, value="36 months", eff="2023-02-01",
                sb="" if n % 2 == 0 else REV)]
    revs = [(REV, gf.VARIATION, "2023-06-01", REVOKED_TEXT), (REV2, REVOKER, "2023-09-01", "The Revocation Agreement is revoked."),
            (REV3, REVOKER2, "2023-11-01", "The Second Revocation Agreement is revoked.")][:n]
    chain = [step(VAR, "set", "2023-02-01")]
    for r, tgt, eff, _t in revs:
        items.append(it(r, ER.CONTEXT, eff=eff))
        chain.append(step(r, "revoke", eff, target=tgt))
    return build(items, chain, value, BasisKind.REVOCATION, {r: t for r, _g, _e, t in revs}, signed=signs or True)


def test_H4_revocations_of_revocations_follow_signing_order():
    assert figure(lambda: _r_of_r(1, "24 months")) == "24 months"
    assert figure(lambda: _r_of_r(2, "36 months")) == "36 months"
    assert figure(lambda: _r_of_r(3, "24 months")) == "24 months"
    assert figure(lambda: _r_of_r(3, "36 months")) is None


def test_H4_revocations_on_one_signing_day_or_unsigned_are_unresolved():
    assert figure(lambda: _r_of_r(2, "36 months", {REVOKER2: "2023-05-20"})) is None         # same signing day
    assert figure(lambda: _r_of_r(2, "36 months", {REVOKER2: ""})) is None                   # unsigned


@pytest.mark.parametrize("make,value", [(lambda v: _r_of_r(2, v), "36 months"), (lambda v: _r_of_r(3, v), "24 months"),
                                        (lambda v: revoked(v), "24 months")])
def test_H4_permuting_the_chain_listing_never_changes_the_figure(make, value):
    """Property: every permutation of the chain (and every claimed figure) is refused, withheld or shows the honest figure."""
    f = make(value)
    for perm in itertools.permutations(f.chain):
        for claim in ("24 months", "36 months"):
            def g(perm=perm, claim=claim):
                return dataclasses.replace(f, chain=tuple(perm), value=parse_duration(claim))
            got = figure(g)
            assert got in (None, value), (perm, claim, got)


def test_H4_acting_lifecycle_is_independent_of_list_order():
    f = _r_of_r(3, "24 months")
    by = {e.ref: e for e in f.evidence}
    base = R.voided_steps(f.chain, by)
    changes = {f.chain[i].change for i in base}
    for perm in itertools.permutations(f.chain):
        assert {perm[i].change for i in R.voided_steps(perm, by)} == changes


# ------------------------------------------------------------------------------------------------ H5 decision A
def test_H5_a_patch_of_an_already_replaced_change_is_withheld():
    PV = f"{FOURTH}#1#c1"

    def patch_replaced(value, void=False):
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=V3),
                 it(V3, ER.CONTROLLING if void else ER.SUPERSEDED, value="48 months", eff="2023-04-01", sb="" if void else PV),
                 it(PV, ER.CONTEXT if void else ER.CONTROLLING, value=None if void else "40 months", eff="2023-06-01")]
        ch = [step(VAR, "set", "2023-02-01"), step(V3, "set", "2023-04-01"), step(PV, "patch", "2023-06-01", target=VAR)]
        text = ("Paragraph one of the Second Variation is withdrawn." if void else
                "Paragraph one of the Second Variation is amended to read 40 months.")
        return build(items, ch, value, BasisKind.PATCH, {PV: text})
    for v in ("40 months", "48 months", "36 months"):
        assert figure(lambda: patch_replaced(v)) is None, v
    assert figure(lambda: patch_replaced("48 months", void=True)) is None


# ------------------------------------------------------------------------------------------------ M1 strict S1
@pytest.mark.parametrize("signed", [("2023-01-01", ""), ("", ""), ("2023-01-01", "2023-01-01")])
def test_M1_no_effective_date_fallback_across_documents(signed):
    def make(value):
        i1 = dataclasses.replace(it(VAR, ER.CONTROLLING if value == "36 months" else ER.SUPERSEDED, value="36 months",
                                    eff="2023-02-01", sb="" if value == "36 months" else V3))
        i2 = it(V3, ER.SUPERSEDED if value == "36 months" else ER.CONTROLLING, value="48 months", eff="2022-12-01",
                sb=VAR if value == "36 months" else "")
        base = it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=V3 if value == "36 months" else VAR)
        ch = ([step(V3, "set", "2022-12-01"), step(VAR, "set", "2023-02-01")] if value == "36 months" else
              [step(VAR, "set", "2023-02-01"), step(V3, "set", "2022-12-01")])
        return build([base, i1, i2], ch, value, signed={gf.VARIATION: signed[0], THIRD: signed[1]})
    for v in ("36 months", "48 months"):
        f = None
        try:
            f = make(v)
        except R.SigningOrderIncomplete:
            continue
        except REFUSED:
            continue
        assert figure(lambda: f) is None


def test_M1_the_refusal_reports_signing_order_incomplete():
    f = F._retro()
    wire = dict(f.to_dict())
    for e in wire["evidence"]:
        if e["ref"] == V3:
            e.pop("signed", None)
    with pytest.raises(R.SigningOrderIncomplete):
        R.ResolvedFact.from_dict(wire)


def test_retroactive_later_signed_change_applies_even_if_signed_after_as_of():
    """Owner S1 as written: as_of is the date the figure is effective for, with everything signed up to now; a later-signed
    retroactive change applies at an earlier as_of."""
    def make():
        f = F._retro()
        # every item of the third variation is signed on its one date (ORDER-7: one document, one signing date)
        ev = tuple(dataclasses.replace(e, signed="2024-03-01") if e.ref.startswith(THIRD) else e for e in f.evidence)
        return F.lifecycle_analysed(dataclasses.replace(f, evidence=ev, analysis=None),
                                    signed={THIRD: "2024-03-01", gf.VARIATION: "2023-01-01"})
    assert figure(make) == "48 months"


# ------------------------------------------------------------------------------------------------ M2 undated
def test_M2_an_undated_revocation_or_expiry_is_unresolved():
    X = f"{gf.VARIATION}#exp"

    def make():
        items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
                 it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=X), it(X, ER.CONTEXT)]
        return build(items, [step(VAR, "set", "2023-02-01"), step(X, "revoke", "", target=gf.VARIATION)], "24 months",
                     BasisKind.REVOCATION, {X: "This Variation expires at the end of its term."})
    assert figure(make) is None


# ------------------------------------------------------------------------------------------------ M3 void of a revocation
def _void_of_revocation(value):
    W = f"{REVOKER2}#1#c1"
    items = [it(BASE, ER.SUPERSEDED if value == "36 months" else ER.CONTROLLING, EK.CLAUSE, value="24 months",
                eff="2022-01-15", sb=VAR if value == "36 months" else ""),
             it(VAR, ER.CONTROLLING if value == "36 months" else ER.SUPERSEDED, value="36 months", eff="2023-02-01",
                sb="" if value == "36 months" else REV),
             it(REV, ER.CONTEXT, eff="2023-06-01"), it(W, ER.CONTEXT, eff="2023-08-01")]
    ch = [step(VAR, "set", "2023-02-01"), step(REV, "revoke", "2023-06-01", target=gf.VARIATION),
          step(W, "patch", "2023-08-01", target=REV)]
    return build(items, ch, value, (ResolutionBasis(BasisKind.REVOCATION), ResolutionBasis(BasisKind.PATCH)),
                 {REV: REVOKED_TEXT, W: "The revocation of the Second Variation is withdrawn."})


def test_M3_a_void_patch_of_a_revocation_reinstates():
    assert figure(lambda: _void_of_revocation("36 months")) == "36 months"
    assert figure(lambda: _void_of_revocation("24 months")) is None
    f = _void_of_revocation("36 months")
    by = {e.ref: e for e in f.evidence}
    assert R.value_after(f.chain, len(f.chain) - 1, f.admitted, signed=False).value_key() == \
        parse_duration("36 months").value_key()
    assert VAR not in {f.chain[i].change for i in R.voided_steps(f.chain, by)}


# ------------------------------------------------------------------------------------------------ M4
def test_M4_a_revocation_signed_before_the_instrument_it_revokes_is_refused():
    assert figure(lambda: revoked(signed={REVOKER: "2022-12-01"})) is None
    assert figure(lambda: revoked(signed={REVOKER: "2023-01-03"})) == "24 months"


# ------------------------------------------------------------------------------------------------ restored value
def test_a_prior_change_survives_the_revocation_of_a_later_one():
    def prior(value):
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=V3),
                 it(V3, ER.CONTROLLING if value == "30 months" else ER.SUPERSEDED, value="30 months", eff="2022-06-01",
                    sb="" if value == "30 months" else VAR),
                 it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=REV), it(REV, ER.CONTEXT, eff="2023-06-01")]
        if value == "24 months":
            items[0] = it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15")
        ch = [step(V3, "set", "2022-06-01"), step(VAR, "set", "2023-02-01"),
              step(REV, "revoke", "2023-06-01", target=gf.VARIATION)]
        return build(items, ch, value, BasisKind.REVOCATION, {REV: REVOKED_TEXT},
                     signed={THIRD: "2022-05-01"})
    assert figure(lambda: prior("30 months")) == "30 months"
    assert figure(lambda: prior("24 months")) is None


# ------------------------------------------------------------------------------------------------ the sweep
def _sweep_fixtures():
    w = F.lifecycle_analysed(dataclasses.replace(F.W0, slot=SUPPORT))
    return [("W0", w, {"36 months"}), ("revoked", F._revoked(), {"24 months"}),
            ("revoked_twice", F._revoked(twice=True), {"36 months"}), ("retro", F._retro(), {"48 months"})]


def _relabel(e, role, sb=""):
    if e.kind in (EK.RECITAL, EK.HEADING, EK.PRECEDENCE_CLAUSE):
        return e
    st = {ER.CONTROLLING: FS.IN_FORCE, ER.SUPERSEDED: FS.SUPERSEDED}.get(role, FS.NOT_STATED)
    return dataclasses.replace(e, role=role, status=st, superseded_by=sb)


def _basis(chain):
    if not chain:
        return (ResolutionBasis(BasisKind.SOLE_STATEMENT),)
    ops = {s.op for s in chain}
    out = [ResolutionBasis(BasisKind.LATER_EFFECTIVE)]
    if "revoke" in ops:
        out.append(ResolutionBasis(BasisKind.REVOCATION))
    if "patch" in ops:
        out.append(ResolutionBasis(BasisKind.PATCH))
    return tuple(out)


def _variants(f):
    ev = [e for e in f.evidence if e.role is not ER.MEMBERSHIP]
    mem = [e for e in f.evidence if e.role is ER.MEMBERSHIP]
    refs = [e.ref for e in ev]
    valued = [e for e in ev if e.value is not None]
    insts = sorted({r.split("#", 1)[0] for r in refs})
    chains = {sub for k in range(len(f.chain) + 1) for sub in itertools.combinations(f.chain, k)}
    extra = set()
    for ch in list(chains):
        for i, s in enumerate(ch):
            for op in ("set", "patch", "revoke"):
                for t in ([""] if op == "set" else ([r for r in refs if r != s.change] if op == "patch" else insts)):
                    try:
                        extra.add(ch[:i] + (dataclasses.replace(s, op=op, target=t),) + ch[i + 1:])
                    except REFUSED:
                        pass
    steps = {s.change for s in f.chain}
    for e in ev:
        if e.kind is EK.CHANGE and e.ref not in steps and e.effective_from:
            for op, t in (("set", ""), *(("revoke", i) for i in insts), *(("patch", r) for r in refs if r != e.ref)):
                try:
                    ns = step(e.ref, op, e.effective_from, target=t)
                except REFUSED:
                    continue
                for ch in list(chains):
                    extra.add(tuple(sorted(ch + (ns,), key=lambda s: s.effective_from)))
    if 1 < len(f.chain) <= 4:
        extra |= set(itertools.permutations(f.chain))
    chains |= extra
    for raw, val in sorted({e.value.raw: e.value for e in valued}.items()):
        for p in [e for e in valued if e.value.raw == raw]:
            for mode in ("keep", "sb_p", "context"):
                items = []
                for e in ev:
                    if e.ref == p.ref:
                        items.append(_relabel(e, ER.CONTROLLING))
                    elif mode == "keep":
                        items.append(e if e.role is not ER.CONTROLLING else _relabel(e, ER.SUPERSEDED, p.ref))
                    elif mode == "sb_p":
                        items.append(_relabel(e, ER.SUPERSEDED, p.ref) if e.kind is not EK.PRECEDENCE_CLAUSE else e)
                    else:
                        items.append(_relabel(e, ER.CONTEXT) if e.kind is not EK.PRECEDENCE_CLAUSE else e)
                for ch in chains:
                    yield items + mem, ch, val
                    for j, e in enumerate(items):
                        if e.ref == p.ref:
                            continue
                        for k in (EK.PASSAGE, EK.EFFECT, EK.RECITAL, EK.CLAUSE):
                            for r in (ER.CONTEXT, ER.EFFECT, ER.MEMBERSHIP, ER.SUPERSEDED):
                                for v in (e.value, None):
                                    alt = list(items)
                                    try:
                                        alt[j] = dataclasses.replace(e, kind=k, role=r, value=v,
                                                                     status={ER.SUPERSEDED: FS.SUPERSEDED}.get(r, FS.NOT_STATED),
                                                                     superseded_by=p.ref if r is ER.SUPERSEDED else "")
                                    except REFUSED:
                                        continue
                                    yield alt + mem, ch, val


def test_lifecycle_sweep_has_no_escape():
    """The seventh review's coordinated sweep (sweep7), permanent: every chain a producer could write (subsets, op and target
    rewrites, added steps, permutations), every promoted figure and one disguised item on top; any figure presented outside the
    honest set is an escape. The honest figure itself stays presentable."""
    escapes = collections.defaultdict(list)
    for name, f, honest in _sweep_fixtures():
        assert via(f)[1].presentable and via(f)[1].value.raw in honest, name
        seen = set()
        for items, ch, val in _variants(f):
            try:
                g = dataclasses.replace(f, evidence=tuple(items), chain=tuple(ch), value=val, basis=_basis(ch), derivation=None)
            except REFUSED:
                continue
            key = (g.value.raw, tuple(sorted((e.ref, e.kind.value, e.role.value, e.value is not None, e.superseded_by)
                                             for e in g.evidence)), tuple((s.change, s.op, s.target) for s in g.chain))
            if key in seen:
                continue
            seen.add(key)
            try:
                v = via(g)[1]
            except REFUSED:
                continue
            if v.presentable and v.value.raw not in honest:
                escapes[name].append((v.value.raw, [(s.change[-8:], s.op, s.target[-12:]) for s in g.chain]))
    assert not escapes, {k: v[:3] for k, v in escapes.items()}
