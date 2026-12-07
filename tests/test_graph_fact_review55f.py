"""The owner's decisions on revocation and signing order (B), and the sixth #55 review (N1-N6, a1, S6): regressions and a
coordinated-rewrite property whose strength is shown by mutation checks."""
from __future__ import annotations

import dataclasses

import pytest

import tests.test_graph_fact_decision as T
from golden import graph_facts as gf
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph import resolved as R
from runtime_contracts.graph.decision import DecisionError, ResolutionInputs
from runtime_contracts.graph.resolved import (BasisKind, ChainStep, EvidenceKind, EvidenceRole, FactStatus, ResolutionBasis,
                                              VerificationState, digit_free, digit_spelled)
from runtime_contracts.graph.typed_value import TypedValue, parse_duration
from tests.test_graph_fact_review55d import set_item
from tests.test_graph_fact_review55e import figure

ER, FS, EK, V = EvidenceRole, FactStatus, EvidenceKind, VerificationState
FX = gf.facts()
W0 = FX["in_force_later_effective"]
REVOKER = xc.instrument_ref("registration-2", "revocation-first.txt", "e" * 64)
REVOKER2 = xc.instrument_ref("registration-2", "revocation-second.txt", "f" * 64)
THIRD = xc.instrument_ref("registration-2", "variation-third.txt", "9" * 64)
STEP_SPANS = (gf.SCOPE_A, gf.SCOPE_B)
#: A slot no golden line annotates, so the positive cases are checked by present() on their own.
SUPPORT = R.SlotRef(gf.FAMILY, "Support Term", "Support Term")


def _member(inst):
    return gf.item(f"{inst}#recital", ER.MEMBERSHIP, FS.NOT_STATED, EK.RECITAL, scope=gf.SCOPE_B,
                   quote="supplemental to the Master Services Agreement")


#: Each lifecycle instrument's own heading and signing date (a revocation names what it revokes by that heading's title).
HEADS = {gf.MSA: ("MASTER SERVICES AGREEMENT between Alpha Services Ltd and Beta Holdings plc", "2022-01-15"),
         gf.VARIATION: ("SECOND VARIATION between Alpha Services Ltd and Beta Holdings plc", "2023-01-02"),
         REVOKER: ("REVOCATION AGREEMENT between Alpha Services Ltd and Beta Holdings plc", "2023-05-20"),
         REVOKER2: ("SECOND REVOCATION AGREEMENT between Alpha Services Ltd and Beta Holdings plc", "2023-08-20"),
         THIRD: ("THIRD VARIATION between Alpha Services Ltd and Beta Holdings plc", "2023-03-01")}


def _heading(inst):
    return gf.item(f"{inst}#title", ER.MEMBERSHIP, FS.NOT_STATED, EK.HEADING, scope=gf.SCOPE_A if inst == gf.MSA else gf.SCOPE_B)


def lifecycle_analysed(f, texts=None, signed=True):
    """``f`` (v1) as a v2 fact in one step: every instrument's heading, the controlling texts ``texts`` ({ref: text}), and each
    item signed on its instrument's date (``signed``: a dict {instrument: date} overrides, False signs nothing)."""
    from runtime_contracts.graph.analysis import DocumentAnalysis, FactAnalysis
    insts = {e.ref.split("#", 1)[0] for e in f.evidence}
    have = {e.ref for e in f.evidence}
    extra = [_heading(i) for i in sorted(insts) if i in HEADS and f"{i}#title" not in have]
    g = gf.bind(dataclasses.replace(f, evidence=(*f.evidence, *extra)))
    texts = {**{f"{i}#title": HEADS[i][0] for i in HEADS},
             **{e.ref: "WHEREAS this agreement is supplemental to the Master Services Agreement dated 15 January 2022."
                for e in g.evidence if e.ref.endswith("#recital")}, **(texts or {})}
    items = list(g.evidence)
    out = []
    dates = {i: d for i, (_h, d) in HEADS.items()}
    if isinstance(signed, dict):
        dates.update(signed)
    for e in items:
        if e.ref in texts:
            e = _with_text(e, texts[e.ref])
        if signed is not False and not e.signed and dates.get(e.ref.split("#", 1)[0]):
            e = dataclasses.replace(e, signed=dates[e.ref.split("#", 1)[0]])
        out.append(e)
    keys = sorted({(e.source_id, e.source_version) for e in out})
    return dataclasses.replace(g, evidence=tuple(out), analysis=FactAnalysis(tuple(DocumentAnalysis(s, v) for s, v in keys),
                                                                            (), T.VER, T.AT))


def _with_text(e, text):
    from runtime_contracts.graph.models import EvidenceSpan
    from runtime_contracts.graph.resolved import EvidenceText
    return dataclasses.replace(e, span=EvidenceSpan.of_quote(e.span.locator, text), text=EvidenceText(100, 100 + len(text), text))


def _revoked(*, twice=False):
    """24 months (base), 36 months (variation, 2023-02-01), the variation revoked (2023-06-01); with ``twice`` the revocation
    is itself revoked (2023-09-01), so 36 months applies again."""
    rev, rev2 = f"{REVOKER}#1#c1", f"{REVOKER2}#1#c1"
    base_role = (ER.SUPERSEDED, FS.SUPERSEDED, gf.VAR_36) if twice else (ER.CONTROLLING, FS.IN_FORCE, "")
    ev = [gf.item(gf.BASE_24, base_role[0], base_role[1], EK.CLAUSE, value=parse_duration("24 months"),
                  superseded_by=base_role[2], effective_from="2022-01-15"),
          gf.item(gf.VAR_36, ER.CONTROLLING if twice else ER.SUPERSEDED, FS.IN_FORCE if twice else FS.SUPERSEDED, EK.CHANGE,
                  scope=gf.SCOPE_B, value=parse_duration("36 months"), effective_from="2023-02-01",
                  superseded_by="" if twice else rev),
          gf.item(rev, ER.SUPERSEDED if twice else ER.CONTEXT, FS.SUPERSEDED if twice else FS.NOT_STATED, EK.CHANGE,
                  scope=gf.SCOPE_B, effective_from="2023-06-01", superseded_by=rev2 if twice else "",
                  quote="The Second Variation is revoked."),
          *gf.membership(), _member(REVOKER)]
    chain = [ChainStep(gf.VAR_36, "set", V.VERIFIED_RULE, STEP_SPANS, "2023-02-01"),
             ChainStep(rev, "revoke", V.VERIFIED_RULE, STEP_SPANS, "2023-06-01", target=gf.VARIATION)]
    if twice:
        ev += [gf.item(rev2, ER.CONTEXT, FS.NOT_STATED, EK.CHANGE, scope=gf.SCOPE_B, effective_from="2023-09-01",
                       quote="The revocation of the Second Variation is revoked."), _member(REVOKER2)]
        chain.append(ChainStep(rev2, "revoke", V.VERIFIED_RULE, STEP_SPANS, "2023-09-01", target=REVOKER))
    f = gf._fact(SUPPORT, FS.IN_FORCE, ev, value=parse_duration("36 months" if twice else "24 months"), chain=tuple(chain),
                 basis=(ResolutionBasis(BasisKind.REVOCATION),))
    return lifecycle_analysed(f, {rev: "The Second Variation is revoked.", rev2: "The Revocation Agreement is revoked."})


def test_B_a_revocation_restores_the_earlier_value():
    assert figure(_revoked) == "24 months"


def test_B_a_revocation_of_a_revocation_reinstates():
    assert figure(lambda: _revoked(twice=True)) == "36 months"


def test_B_a_revocation_cannot_restore_another_value():
    def build():
        return dataclasses.replace(_revoked(), value=parse_duration("36 months"))
    assert figure(build) is None


def test_B_a_void_patch_restores_the_patched_value():
    p = f"{REVOKER}#2#c1"

    def build():
        ev = [gf.item(gf.BASE_24, ER.CONTROLLING, FS.IN_FORCE, EK.CLAUSE, value=parse_duration("24 months"),
                      effective_from="2022-01-15"),
              gf.item(gf.VAR_36, ER.SUPERSEDED, FS.SUPERSEDED, EK.CHANGE, scope=gf.SCOPE_B, value=parse_duration("36 months"),
                      effective_from="2023-02-01", superseded_by=p),
              gf.item(p, ER.CONTEXT, FS.NOT_STATED, EK.CHANGE, scope=gf.SCOPE_B, effective_from="2023-06-01",
                      quote="Paragraph one of the Second Variation is withdrawn."),
              *gf.membership(), _member(REVOKER)]
        chain = (ChainStep(gf.VAR_36, "set", V.VERIFIED_RULE, STEP_SPANS, "2023-02-01"),
                 ChainStep(p, "patch", V.VERIFIED_RULE, STEP_SPANS, "2023-06-01", target=gf.VAR_36))
        return lifecycle_analysed(gf._fact(SUPPORT, FS.IN_FORCE, ev, value=parse_duration("24 months"), chain=chain,
                                           basis=(ResolutionBasis(BasisKind.PATCH),)),
                                  {p: "Paragraph one of the Second Variation is withdrawn."})
    assert figure(build) == "24 months"


def _retro(order_ok=True, signed=True, undated=False):
    """S1: the third variation is signed later (2023-03-01) but takes effect earlier (2022-12-01): it prevails, retroactively."""
    c1, c2 = gf.VAR_36, f"{THIRD}#1#c1"
    i1 = gf.item(c1, ER.SUPERSEDED, FS.SUPERSEDED, EK.CHANGE, scope=gf.SCOPE_B, value=parse_duration("36 months"),
                 effective_from="" if undated else "2023-02-01", superseded_by=c2)
    i2 = gf.item(c2, ER.CONTROLLING, FS.IN_FORCE, EK.CHANGE, scope=gf.SCOPE_B, value=parse_duration("48 months"),
                 effective_from="2022-12-01")
    if signed:
        i1, i2 = dataclasses.replace(i1, signed="2023-01-01"), dataclasses.replace(i2, signed="2023-03-01")
    base = gf.item(gf.BASE_24, ER.SUPERSEDED, FS.SUPERSEDED, EK.CLAUSE, value=parse_duration("24 months"),
                   superseded_by=c1, effective_from="2022-01-15")
    steps = [ChainStep(c1, "set", V.VERIFIED_RULE, STEP_SPANS, "" if undated else "2023-02-01"),
             ChainStep(c2, "set", V.VERIFIED_RULE, STEP_SPANS, "2022-12-01")]
    if not order_ok:
        steps.reverse()
    f = gf._fact(SUPPORT, FS.IN_FORCE, [base, i1, i2, *gf.membership(), _member(THIRD)],
                 value=parse_duration("48 months"), chain=tuple(steps), basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))
    return T.analysed(f)


def test_S1_the_later_signed_change_prevails_retroactively():
    assert figure(_retro) == "48 months"
    assert figure(lambda: _retro(order_ok=False)) is None          # the chain applies the later-signed change last


def test_S1_without_signing_dates_the_effective_dates_decide():
    assert figure(lambda: _retro(signed=False)) is None             # 2023-02-01 applies after 2022-12-01: 48 cannot prevail


def test_N1_an_undated_change_is_superseded_only_by_signing_order_or_a_clause():
    assert figure(lambda: _retro(undated=True)) == "48 months"    # signing dates decide
    assert figure(lambda: _retro(undated=True, signed=False)) is None


def test_a1_the_precedence_clause_states_what_prevails():
    P = T.analysed(FX["in_force_by_precedence"])
    clause = next(e for e in P.evidence if e.kind is EK.PRECEDENCE_CLAUSE)
    assert clause.prevails == gf.VARIATION
    assert figure(lambda: P) == "USD 5,600"
    with pytest.raises(R.ResolvedFactError):
        dataclasses.replace(P, evidence=tuple(dataclasses.replace(e, prevails=gf.MSA) if e is clause else e for e in P.evidence))
    with pytest.raises(R.ResolvedFactError):                    # a signing-order clause needs both signing dates
        dataclasses.replace(P, evidence=tuple(dataclasses.replace(e, prevails="later_signed") if e is clause else e
                                              for e in P.evidence))
    with pytest.raises(R.ResolvedFactError):
        dataclasses.replace(clause, prevails="the variation")


def test_N2_a_statement_with_a_figure_and_no_value_is_unparsed():
    def build():
        f = T.analysed(W0)
        extra = dataclasses.replace(next(e for e in f.evidence if e.ref == gf.BASE_24), ref=f"{gf.MSA}#order#x",
                                    role=ER.CONTEXT, status=FS.NOT_STATED, superseded_by="", value=None,
                                    effective_from="2023-06-01")
        return dataclasses.replace(f, evidence=(*f.evidence, extra))
    # the extra item keeps the base clause's bound text ("[...] 24 months"): a figure with no parsed value
    assert figure(build) is None


@pytest.mark.parametrize("text", ["The Warranty Period is 36 months subject to the Customer's approval.",
                                  "Provided that notice is given, the Warranty Period is 36 months."])
def test_S6_a_value_whose_text_states_a_condition_needs_the_condition(text):
    B = gf.bind(W0)

    def build():
        return T.analysed(dataclasses.replace(B, evidence=set_item(B, gf.VAR_36, parse_duration("36 months"), text)))
    assert figure(build) is None


def test_S6_a_condition_moved_into_a_passage_still_withholds():
    """The condition relabelled kind passage, role context, the step marked n/a, the effect dropped: still unresolved."""
    C = FX["conditional"]
    cond, chg, dfn, eff = f"{gf.VARIATION}#k1", f"{gf.VARIATION}#3#c1", f"{gf.MSA}#14.2#a1", f"{gf.VARIATION}#2#c1#e"

    def build():
        ev = []
        for e in C.evidence:
            if e.ref == cond:
                e = dataclasses.replace(e, kind=EK.PASSAGE, role=ER.CONTEXT, status=FS.NOT_STATED)
            elif e.ref == chg:
                e = dataclasses.replace(e, role=ER.CONTROLLING, status=FS.IN_FORCE, effective_from="2023-02-01")
            elif e.ref == dfn:
                e = dataclasses.replace(e, role=ER.SUPERSEDED, status=FS.SUPERSEDED, superseded_by=chg)
            elif e.ref == eff:
                continue
            ev.append(e)
        g = dataclasses.replace(C, slot=SUPPORT, status=FS.IN_FORCE, evidence=tuple(ev) + tuple(gf.membership()),
                                value=parse_duration("15 days"), alternatives=(), uncertainty=(),
                                chain=(dataclasses.replace(C.chain[0], condition_state=R.ConditionState.NOT_APPLICABLE,
                                                           effective_from="2023-02-01"),),
                                basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))
        g = gf.bind(g)
        g = dataclasses.replace(g, evidence=set_item(g, cond, None, "[k1] upon the Customer's Consent Notice"))
        return T.analysed(g)
    assert figure(build) is None


@pytest.mark.parametrize("text", ["The Warranty Period is 36 months.", "The Warranty Period, as amended, is 36 months.",
                                  "The Warranty Period is 36 months from the date of delivery.",
                                  "The Warranty Period shall henceforth be 36 months.",
                                  "Upon expiry of the Warranty Period the Supplier repairs at cost; the Warranty Period is 36 months.",
                                  "Unless terminated earlier, the Warranty Period is 36 months.",
                                  "The fee is payable upon receipt of invoice; the Warranty Period is 36 months."])
@pytest.mark.parametrize("role", [ER.CONTEXT, ER.CONTROLLING])
def test_N5_an_agreeing_restatement_is_not_over_withheld(text, role):
    f = T.analysed(W0)
    base = next(e for e in f.evidence if e.ref == gf.BASE_24)

    def build():
        from runtime_contracts.graph.models import EvidenceSpan
        from runtime_contracts.graph.resolved import EvidenceText
        r = dataclasses.replace(base, ref=f"{gf.MSA}#restate#x", kind=EK.RESTATEMENT, role=role,
                                status=FS.IN_FORCE if role is ER.CONTROLLING else FS.NOT_STATED, superseded_by="",
                                value=parse_duration("36 months"), effective_from="2023-03-01",
                                span=EvidenceSpan.of_quote("lines-restate", text), text=EvidenceText(500, 500 + len(text), text))
        # strict S1 (M1): two documents' changes are ordered by their signing dates, which each instrument states
        return dataclasses.replace(f, evidence=tuple(dataclasses.replace(
            e, signed={gf.MSA: "2022-01-15", gf.VARIATION: "2023-01-02"}.get(e.ref.split("#", 1)[0], ""))
            for e in (*f.evidence, r)))
    assert figure(build) == "36 months"


def test_a_context_analysis_naming_a_document_outside_the_reader_scope_withholds_everything():
    from runtime_contracts.graph.validate_resolved import present
    w = T.wire()
    w["context"]["analysis"].append({"source_id": "registration-3", "source_version": "c" * 64, "reasons": [], "complete": True})
    w["context"]["analysis"].sort(key=lambda x: (x["source_id"], x["source_version"]))
    p = present(w, verifier_version=T.VER)
    assert p.withheld_all == "malformed" and not p.facts


def test_N4_digit_free_is_lossless_and_inputs_follow_the_rule():
    for s in ("1", "2", "p5-relations-1+vllm-0.34.0+a0123", "q", "qq1", "rules:1"):
        assert digit_spelled(digit_free(s)) == s and not any(ch.isdigit() for ch in digit_free(s))
    assert digit_free("1") != digit_free("2")
    ResolutionInputs((gf.SHA_MSA,), digit_free("rules:1"), digit_free("linker-1"), "verifier-2")
    with pytest.raises(DecisionError):
        ResolutionInputs((gf.SHA_MSA,), "rules:1", "linker", "verifier-2")


# ============================================================================================== N3: coordinated rewrites
def _coordinated_rewrites():
    """Rewrites that rebuild labels, chain, basis and value together around another figure."""
    f = dataclasses.replace(T.analysed(W0), slot=SUPPORT)
    out = []
    # (a) the older statement made current: the amendment relabelled superseded by it, no chain (CE5)
    for role, status, sb in ((ER.SUPERSEDED, FS.SUPERSEDED, gf.BASE_24), (ER.CONTEXT, FS.NOT_STATED, ""),
                             (ER.REFERENCE, FS.NOT_STATED, ""), (ER.SCHEDULED, FS.NOT_STATED, "")):
        def a(role=role, status=status, sb=sb):
            ev = tuple(dataclasses.replace(e, role=role, status=status, superseded_by=sb) if e.ref == gf.VAR_36 else
                       dataclasses.replace(e, role=ER.CONTROLLING, status=FS.IN_FORCE, superseded_by="") if e.ref == gf.BASE_24
                       else e for e in f.evidence)
            return dataclasses.replace(f, evidence=ev, chain=(), value=parse_duration("24 months"),
                                       basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),))
        out.append(("older-current-" + role.value, a))
    # (b) a later disagreeing statement labelled with any role beside the in-force value (CE6)
    for role in (ER.CONTEXT, ER.REFERENCE, ER.DEFINITION):
        def b(role=role):
            base = next(e for e in f.evidence if e.ref == gf.BASE_24)
            from runtime_contracts.graph.models import EvidenceSpan
            from runtime_contracts.graph.resolved import EvidenceText
            t = "The Warranty Period is 48 months."
            x = dataclasses.replace(base, ref=f"{gf.MSA}#later#x", kind=EK.DEFINITION, role=role, status=FS.NOT_STATED,
                                    superseded_by="", value=parse_duration("48 months"), effective_from="2023-06-01",
                                    span=EvidenceSpan.of_quote("lines-later", t), text=EvidenceText(700, 700 + len(t), t))
            return dataclasses.replace(f, evidence=(*f.evidence, x))
        out.append(("later-stray-" + role.value, b))
    # (c) the amendment's kind rewritten to an effect, its role to effect, the base made current (ROLES_OF_KIND)
    def c():
        ev = tuple(dataclasses.replace(e, kind=EK.EFFECT, role=ER.EFFECT, status=FS.NOT_STATED, superseded_by="", value=None)
                   if e.ref == gf.VAR_36 else
                   dataclasses.replace(e, role=ER.CONTROLLING, status=FS.IN_FORCE, superseded_by="") if e.ref == gf.BASE_24
                   else e for e in f.evidence)
        return dataclasses.replace(f, evidence=ev, chain=(), value=parse_duration("24 months"),
                                   basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),))
    out.append(("change-as-effect", c))
    # (d) the amendment's kind rewritten to a heading kept as context (ROLES_OF_KIND)
    def d():
        ev = tuple(dataclasses.replace(e, kind=EK.CLAUSE, role=ER.PRECEDENCE, status=FS.NOT_STATED, superseded_by="")
                   if e.ref == gf.VAR_36 else
                   dataclasses.replace(e, role=ER.CONTROLLING, status=FS.IN_FORCE, superseded_by="") if e.ref == gf.BASE_24
                   else e for e in f.evidence)
        return dataclasses.replace(f, evidence=ev, chain=(), value=parse_duration("24 months"),
                                   basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),))
    out.append(("change-as-precedence", d))
    return out


def _violations():
    """Rewrites whose presented figure is not an honest outcome for their documents: the amendment's 36 months (or withheld)
    for the relabellings, withheld for the later disagreeing statement (the documents themselves disagree)."""
    bad = []
    for name, build in _coordinated_rewrites():
        got = figure(build)
        honest = (None,) if name.startswith("later-stray") else (None, "36 months")
        if got not in honest:
            bad.append((name, got))
    return bad


def test_N3_coordinated_rewrites_never_present_another_figure():
    assert figure(lambda: dataclasses.replace(T.analysed(W0), slot=SUPPORT)) == "36 months"
    assert _violations() == []


@pytest.mark.parametrize("defence", ["supersession", "roles", "stray"])
def test_N3_the_property_fails_when_a_defence_is_disabled(defence, monkeypatch):
    """Mutation checks: each defence is necessary for the property (the property is strong enough to notice its absence)."""
    if defence == "supersession":
        monkeypatch.setattr(R.ResolvedFact, "_check_supersession", lambda self, controlling: None)
    elif defence == "roles":
        # ROLES_OF_KIND and the CE6 check overlap (every rewrite one refuses, the other refuses too): with both off, the
        # property fails; with either on, it holds (defence in depth)
        monkeypatch.setattr(R, "ROLES_OF_KIND", {k: frozenset(EvidenceRole) for k in EvidenceKind})
        monkeypatch.setattr(R.ResolvedFact, "_check_stray_value", lambda self, e: None)
    else:
        monkeypatch.setattr(R.ResolvedFact, "_check_stray_value", lambda self, e: None)
    assert _violations(), defence


def test_signing_order_incomplete_is_unresolved_not_a_cycle():
    """The Z3 witness: a (effective 0, signed 0), b (effective -2, signed 1), c (effective -1, unsigned): a<b by signing, b<c and
    c<a by effective date. The contract refuses any figure (signing_order_incomplete); with every change signed S1 applies."""
    from runtime_contracts.graph.resolved import signing_order_incomplete
    def ch(ref, eff, signed, doc):
        return dataclasses.replace(gf.item(f"{doc}#{ref}", ER.SUPERSEDED, FS.SUPERSEDED, EK.CHANGE, scope=gf.SCOPE_B,
                                           value=parse_duration("12 months"), effective_from=eff, superseded_by="x"),
                                   signed=signed)
    a = ch("a", "2023-03-01", "2023-01-01", gf.VARIATION)
    b = ch("b", "2023-01-01", "2023-02-01", THIRD)
    c = ch("c", "2023-02-01", "", REVOKER)
    assert signing_order_incomplete([a, b, c])
    assert not signing_order_incomplete([a, b, dataclasses.replace(c, signed="2023-01-15")])
    assert not signing_order_incomplete([a, b])
    # strict S1 (M1): an unsigned change from another document is never ordered by its effective date, so no cycle can form
    assert R.applies_before(a, b) and R.applies_before(b, c) is None and R.applies_before(c, a) is None
    assert R.applies_before(b, c, strict=False) and R.applies_before(c, a, strict=False)     # the v1 reading would cycle


def test_a_fact_with_an_incomplete_signing_order_has_no_figure():
    def build():
        f = _retro()
        extra = dataclasses.replace(gf.item(f"{REVOKER}#1#c9", ER.SUPERSEDED, FS.SUPERSEDED, EK.CHANGE, scope=gf.SCOPE_B,
                                            value=parse_duration("48 months"), effective_from="2022-12-15",
                                            superseded_by=f"{THIRD}#1#c1"))
        g = dataclasses.replace(f, evidence=tuple(gf.bind(dataclasses.replace(f, evidence=(*f.evidence, extra, _member(REVOKER)),
                                                                              analysis=None)).evidence))
        return T.analysed(g)
    assert figure(build) is None
    assert figure(_retro) == "48 months"                       # fully signed: the later-signed change prevails
