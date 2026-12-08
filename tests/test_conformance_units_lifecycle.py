"""Single-rule tests for the lifecycle reading of a resolved fact (``ResolvedFact._check_lifecycle``): each refusal is a
``ContradictoryFact`` naming the step it could not read (never another exception type, which a consumer would class
``malformed``), and each honest lifecycle shape constructs. The answer-level pack shows only whether a figure is presented;
these pin the class, the step and the rule."""
from __future__ import annotations

import dataclasses

import pytest

import tests.test_graph_fact_review55f as F
import tests.test_graph_fact_review55g as G
import tests.test_graph_fact_review55h as H
from golden import graph_facts as gf
from runtime_contracts.graph import resolved as R
from runtime_contracts.graph.resolved import BasisKind, EvidenceKind as EK, EvidenceRole as ER

it, step, build = G.it, G.step, G.build
BASE, VAR, REV, REV2, THIRD = G.BASE, G.VAR, G.REV, G.REV2, G.THIRD
X = f"{gf.VARIATION}#exp"
W = f"{G.REVOKER2}#1#c1"


def refusal(make):
    """``(exception type, message)`` of building the fact, or ``(None, "")`` when it constructs."""
    try:
        make()
    except Exception as exc:                                             # noqa: BLE001 - the type is what is checked
        return type(exc), str(exc)
    return None, ""


def assert_unparsed(make, ref, why):
    t, msg = refusal(make)
    assert t is R.ContradictoryFact, (t, msg)
    assert msg.startswith(f"lifecycle_wording_unparsed: {ref!r}: ") and why in msg, msg


def assert_refused(make, why, cls=R.ContradictoryFact):
    t, msg = refusal(make)
    assert t is cls, (t, msg)
    assert why in msg, msg


def with_texts(f, texts):
    return dataclasses.replace(f, evidence=tuple(F._with_text(e, texts[e.ref]) if e.ref in texts else e for e in f.evidence))


def without(f, refs):
    return dataclasses.replace(f, evidence=tuple(e for e in f.evidence if e.ref not in refs))


def revoked(text=G.REVOKED_TEXT, **texts):
    return with_texts(G.revoked(), {REV: text, **texts})


def withdrawal(text):
    return with_texts(G._void_of_revocation("36 months"), {W: text})


# ---------------------------------------------------------------------------------------------- honest shapes construct
def test_honest_lifecycle_shapes_construct():
    for make in (G.revoked, lambda: H._expiry("This Variation expires on 1 June 2023."),
                 lambda: H._void("Paragraph one of the Third Variation is withdrawn."),
                 lambda: G._void_of_revocation("36 months"),
                 lambda: withdrawal("The revocation of the Second Variation by the Revocation Agreement is withdrawn.")):
        assert refusal(make) == (None, ""), make


def test_a_heading_read_up_to_its_parties_or_whole():
    """Only the title part of a heading must be in plain letters; a heading with no parties or date is its title."""
    msa = f"{gf.MSA}#title"
    assert refusal(lambda: revoked(**{msa: "MASTER SERVICES AGREEMENT"})) == (None, "")
    assert refusal(lambda: revoked(**{msa: "MASTER SERVICES AGREEMENT between Аlpha Services Ltd and Beta Holdings plc"})) \
        == (None, "")


def test_an_immediate_revocation_dated_on_its_signing_day_holds():
    f = G.revoked()
    f = dataclasses.replace(f, evidence=tuple(dataclasses.replace(e, effective_from="2023-05-20") if e.ref == REV else e
                                              for e in f.evidence),
                            chain=tuple(dataclasses.replace(s, effective_from="2023-05-20") if s.change == REV else s
                                        for s in f.chain))
    f = with_texts(f, {REV: "The Second Variation is revoked with immediate effect."})
    assert refusal(lambda: dataclasses.replace(f)) == (None, "")


# ---------------------------------------------------------------------------------------------- each unparsed refusal
def test_a_look_alike_heading_anywhere_in_the_family_leaves_every_lifecycle_step_unparsed():
    assert_unparsed(lambda: revoked(**{f"{gf.MSA}#title": "MАSTER SERVICES AGREEMENT between Alpha Services Ltd and Beta "
                                                         "Holdings plc"}), REV, "not in plain letters")


def test_a_sentence_no_template_matches_is_unparsed():
    assert_unparsed(lambda: revoked("The Second Variation is not revoked."), REV, "matches no lifecycle template")


def test_a_member_without_its_heading_is_unparsed():
    assert_unparsed(lambda: without(G.revoked(), {f"{gf.VARIATION}#title"}), REV, "shows no heading")
    # a member by its recital alone (no change of its own) still has to show its heading
    assert_unparsed(lambda: without(G.revoked(third=True), {f"{THIRD}#title"}), REV, "shows no heading")


def test_a_stated_date_other_than_the_steps_is_unparsed():
    assert_unparsed(lambda: revoked("The Second Variation is revoked with effect from 1 July 2023."), REV,
                    "not the step's effective date")


def test_an_expiry_names_its_own_instrument():
    assert_unparsed(lambda: H._expiry("This Amendment ceases to apply on June 1, 2023."), X, "an expiry ends its own instrument")


def test_an_expiry_of_an_instrument_without_heading_or_membership_is_unparsed():
    def make():
        f = H._expiry("This Variation expires on 1 June 2023.")
        return without(f, {f"{gf.VARIATION}#title", gf.MEMBER_RECITAL})
    assert_unparsed(make, X, "an expiry ends its own instrument")


def test_a_revocation_names_exactly_its_target():
    assert_unparsed(lambda: revoked("The Master Services Agreement is revoked."), REV, "not exactly the step's target")


def test_a_revocation_step_reads_a_revocation_or_an_expiry():
    assert_unparsed(lambda: revoked("Paragraph one of the Second Variation is withdrawn."), REV,
                    "a revocation's sentence is a revocation or an expiry")


def test_a_void_patch_names_exactly_its_paragraph():
    assert_unparsed(lambda: H._void("Paragraph two of the Third Variation is withdrawn."), G.P, "the paragraph its sentence")


def test_a_void_patch_reads_a_withdrawal():
    assert_unparsed(lambda: H._void("The Third Variation is revoked."), G.P,
                    "a void patch's sentence withdraws a paragraph or a revocation")


def test_a_withdrawal_names_its_revoking_instrument_exactly():
    assert_unparsed(lambda: withdrawal("The revocation of the Second Variation by the Fifth Deed is withdrawn."), W,
                    "the revoking instrument its sentence names is not exactly one instrument")
    assert_unparsed(lambda: withdrawal("The revocation of the Second Variation by the Second Revocation Agreement is withdrawn."),
                    W, "the revocation its sentence withdraws is not the step's target")
    assert_unparsed(lambda: withdrawal("The revocation of the Third Variation is withdrawn."), W, "")


def test_a_withdrawal_names_one_revocation_of_its_instrument():
    """With no revoking instrument named, the instrument must have been revoked exactly once: another instrument's revocation
    does not count."""
    def make(twice=False):
        rev3 = G.REV3
        f = build([it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                   it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"),
                   it(REV, ER.CONTEXT, eff="2023-06-01"), it(W, ER.CONTEXT, eff="2023-08-01"),
                   it(rev3, ER.CONTEXT, eff="2023-11-01"), G.member(THIRD)],
                  [step(VAR, "set", "2023-02-01"), step(REV, "revoke", "2023-06-01", target=gf.VARIATION),
                   step(W, "patch", "2023-08-01", target=REV), step(rev3, "revoke", "2023-11-01", target=THIRD)],
                  "36 months", (R.ResolutionBasis(BasisKind.REVOCATION), R.ResolutionBasis(BasisKind.PATCH)),
                  {REV: G.REVOKED_TEXT, W: "The revocation of the Second Variation is withdrawn.",
                   rev3: "The Third Variation is revoked."})
        if not twice:
            return f
        # the second variation revoked a second time (the v2 fact, read directly)
        return dataclasses.replace(f, evidence=tuple(F._with_text(e, G.REVOKED_TEXT) if e.ref == rev3 else e
                                                     for e in f.evidence),
                                   chain=tuple(dataclasses.replace(s, target=gf.VARIATION) if s.change == rev3 else s
                                               for s in f.chain))
    assert refusal(make) == (None, "")
    assert_unparsed(lambda: make(twice=True), W, "revoked more than once")


# ---------------------------------------------------------------------------------------------- dates and signing
def test_a_dated_title_resolves_by_its_date():
    void = H._void("Paragraph one of the Third Variation is withdrawn.")
    assert refusal(lambda: with_texts(void, {G.P: "Paragraph one of the Third Variation dated 1 March 2023 is withdrawn."})) \
        == (None, "")
    assert_unparsed(lambda: with_texts(void, {G.P: "Paragraph one of the Third Variation dated 1 January 2020 is withdrawn."}),
                    G.P, "the paragraph its sentence withdraws")


def test_an_unsigned_instrument_has_no_signing_date_to_read():
    assert refusal(lambda: G.revoked(signed={gf.MSA: ""})) == (None, "")


def _revocation_on(eff, signed, order=None):
    items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=REV), it(REV, ER.CONTEXT, eff=eff)]
    chain = [step(VAR, "set", "2023-02-01"), step(REV, "revoke", eff, target=gf.VARIATION)]
    return build(items, order(chain) if order else chain, "24 months", BasisKind.REVOCATION, {REV: G.REVOKED_TEXT},
                 signed={G.REVOKER: signed})


def test_a_revocation_signed_on_its_targets_day_holds_and_earlier_is_refused():
    assert refusal(lambda: _revocation_on("2023-02-01", "2023-01-02")) == (None, "")
    assert_refused(lambda: _revocation_on("2023-02-01", "2022-12-01", order=lambda c: c[::-1]),
                   "is signed before the instrument it revokes (M4)")


def test_an_unsigned_revocation_is_signing_order_incomplete():
    assert_refused(lambda: _revocation_on("2023-02-01", ""), "has no signing date (H4)", R.SigningOrderIncomplete)


def _two_revocations(signs):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"),
             it(REV, ER.CONTEXT, eff="2023-06-01"), it(REV2, ER.CONTEXT, eff="2023-06-01")]
    chain = [step(VAR, "set", "2023-02-01"), step(REV, "revoke", "2023-06-01", target=gf.VARIATION),
             step(REV2, "revoke", "2023-06-01", target=G.REVOKER)]
    return build(items, chain, "36 months", BasisKind.REVOCATION,
                 {REV: G.REVOKED_TEXT, REV2: "The Revocation Agreement is revoked."}, signed=signs)


def test_revocations_are_ordered_by_distinct_signing_dates():
    assert refusal(lambda: _two_revocations(True)) == (None, "")
    assert_refused(lambda: _two_revocations({G.REVOKER2: "2023-05-20"}), "not ordered by distinct signing dates (H4)",
                   R.SigningOrderIncomplete)


def test_a_revocation_states_no_value_and_is_dated():
    from runtime_contracts.graph.typed_value import parse_duration

    def valued():
        g = G._r_of_r(2, "36 months")
        ev = []
        for e in g.evidence:
            if e.ref == REV:
                t = F._with_text(e, "48 months")
                e = dataclasses.replace(e, role=ER.SUPERSEDED, status=R.FactStatus.SUPERSEDED, superseded_by=REV2,
                                        value=parse_duration("48 months"), text=t.text, span=t.span)
            ev.append(e)
        return dataclasses.replace(g, evidence=tuple(ev))
    assert_refused(valued, "states a value: a revocation sets none (H1)")

    def undated():
        f = G.revoked()
        return dataclasses.replace(
            f, evidence=tuple(dataclasses.replace(e, effective_from="") if e.ref == REV else e for e in f.evidence),
            chain=tuple(dataclasses.replace(s, effective_from="") if s.change == REV else s for s in f.chain))
    assert_refused(undated, "is undated: the fact is unresolved (M2)")


# ---------------------------------------------------------------------------------------------- unapplied lifecycle wording
UNAPPLIED = "in an amending instrument refers to a family instrument or states a lifecycle event that no step applies"
S3 = f"{THIRD}#5#c1"


def test_a_v1_fact_reads_every_bound_membership_text_for_a_figure():
    """A v1 fact is read for figures in its membership texts, whatever item comes first (one without text, or a bound clause)."""
    v1 = gf.facts()["in_force_later_effective"]
    texts = {gf.BASE_24: "24 months", gf.MEMBER_RECITAL: "The Warranty Period is amended to 36 months."}
    assert_refused(lambda: dataclasses.replace(v1, evidence=tuple(F._with_text(e, texts[e.ref]) if e.ref in texts else e
                                                                  for e in v1.evidence)),
                   "states a figure: the fact is unparsed (H1)")


def _with_passage(text, ref=S3, kind=EK.PASSAGE, role=ER.CONTEXT, extra=()):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(ref, role, kind), *extra]
    return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={ref: text})


def test_withdrawal_wording_alone_is_a_lifecycle_event():
    assert refusal(lambda: _with_passage("The Supplier provides support.")) == (None, "")
    assert_refused(lambda: _with_passage("Clause four is disapplied."), UNAPPLIED)


def test_a_base_instruments_plain_passage_does_not_end_the_reading():
    base_passage = f"{gf.MSA}#9#p1"

    def make(text):
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(base_passage, ER.CONTEXT, EK.PASSAGE),
                 it(S3, ER.CONTEXT, EK.PASSAGE)]
        return build(items, [step(VAR, "set", "2023-02-01")], "36 months",
                     texts={base_passage: "The Supplier provides support.", S3: text})
    assert refusal(lambda: make("The Supplier provides support.")) == (None, "")
    assert_refused(lambda: make(G.REVOKED_TEXT), UNAPPLIED)


def test_a_precedence_clause_is_skipped_only_when_a_step_is_ordered_by_it():
    from golden.conformance import build as b
    fee = b.base_facts()["in_force_by_precedence"]

    def plus(ref, kind, role, text, prevails=""):
        e = gf.item(ref, role, R.FactStatus.NOT_STATED, kind, scope=gf.SCOPE_B if ref.startswith(gf.VARIATION) else gf.SCOPE_A)
        if prevails:
            e = dataclasses.replace(e, prevails=prevails)
        return with_texts(b.analysed(dataclasses.replace(fee, evidence=(*fee.evidence, e), analysis=None)), {ref: text})
    assert refusal(lambda: plus(f"{gf.VARIATION}#9#p1", EK.PASSAGE, ER.CONTEXT, "The Supplier provides support.")) == (None, "")
    # an item after the used precedence clause is still read
    assert_refused(lambda: plus(f"{gf.VARIATION}#9#p1", EK.PASSAGE, ER.CONTEXT, "The Master Services Agreement is revoked."),
                   UNAPPLIED)
    # a precedence clause no step is ordered by is read like any other text
    assert_refused(lambda: plus(f"{gf.LETTER}#q", EK.PRECEDENCE_CLAUSE, ER.PRECEDENCE, "The later-signed instrument prevails.",
                                "later_signed"), UNAPPLIED)


def _scheduled(text, ref=S3, extra=(), texts=None):
    return build([it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
                  it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=REV),
                  it(REV, ER.CONTEXT, eff="2023-06-01"), it(ref, ER.SCHEDULED, eff="2030-01-01"), *extra],
                 [step(VAR, "set", "2023-02-01"), step(REV, "revoke", "2023-06-01", target=gf.VARIATION)],
                 "24 months", BasisKind.REVOCATION, {REV: G.REVOKED_TEXT, ref: text, **(texts or {})})


def test_a_scheduled_template_sentence_is_listed_never_applied():
    assert refusal(lambda: _scheduled("The Second Variation is revoked with effect from 1 January 2030.")) == (None, "")
    assert_refused(lambda: _scheduled("The Second Variation is revoked unless renewed."), UNAPPLIED)
    # the items after it are still read
    later = f"{gf.VARIATION}#9#p1"
    assert_refused(lambda: _scheduled("The Second Variation is revoked with effect from 1 January 2030.",
                                      ref=f"{G.REVOKER}#5#c1", extra=[it(later, ER.CONTEXT, EK.PASSAGE)],
                                      texts={later: "The Master Services Agreement is revoked."}), UNAPPLIED)


D5 = f"{gf.VARIATION}#5#c1"


def _superseded_deletion(text="The indemnity clause is deleted.", role=ER.SUPERSEDED, extra=(), texts=None):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"),
             it(D5, role, EK.CHANGE, sb=VAR if role is ER.SUPERSEDED else "", eff="2022-06-01"), *extra]
    return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={D5: text, **(texts or {})})


def test_a_replaced_deletion_names_no_instrument():
    assert refusal(_superseded_deletion) == (None, "")
    assert_refused(lambda: _superseded_deletion("The indemnity clause is revoked."), UNAPPLIED)
    assert_refused(lambda: _superseded_deletion("The Master Services Agreement is deleted."), UNAPPLIED)
    # the items after it are still read
    assert_refused(lambda: _superseded_deletion(extra=[it(S3, ER.CONTEXT, EK.PASSAGE)], texts={S3: "Clause four is disapplied."}),
                   UNAPPLIED)


def test_a_deletion_passage_no_step_applies_is_unparsed():
    assert_refused(lambda: _with_passage("The indemnity clause is deleted."), UNAPPLIED)


# ---------------------------------------------------------------------------------------------- H3 revoked instruments
def test_nothing_of_a_revoked_instrument_controls():
    def msa_revoked():
        items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"), it(REV, ER.CONTEXT, eff="2023-06-01")]
        return build(items, [step(REV, "revoke", "2023-06-01", target=gf.MSA)], "24 months", BasisKind.REVOCATION,
                     {REV: "The Master Services Agreement is revoked in its entirety."})
    assert_refused(msa_revoked, "comes from a revoked instrument and never controls (H3)")


def test_a_revoked_base_statement_leaves_the_fact_unresolved():
    def make():
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(REV, ER.CONTEXT, eff="2023-06-01")]
        return build(items, [step(VAR, "set", "2023-02-01"), step(REV, "revoke", "2023-06-01", target=gf.MSA)], "36 months",
                     (R.ResolutionBasis(BasisKind.LATER_EFFECTIVE), R.ResolutionBasis(BasisKind.REVOCATION)),
                     {REV: "The Master Services Agreement is revoked."})
    assert_refused(make, "is revoked: the fact is unresolved, or deleted (H3)")


# ---------------------------------------------------------------------------------------------- patches (H2, H5)
from runtime_contracts.graph import x_contracts as xc  # noqa: E402

FIFTH = xc.instrument_ref("registration-2", "variation-fifth.txt", "7" * 64)
F.HEADS.setdefault(FIFTH, ("FIFTH VARIATION between Alpha Services Ltd and Beta Holdings plc", "2023-09-15"))
P5, V3, V4 = f"{FIFTH}#1#c1", G.V3, f"{G.FOURTH}#1#c1"
RB = R.ResolutionBasis


def _patch_after(mid=None, mid_text=None):
    """24, then 36 (the second variation), then ``mid`` (a revocation of the third variation, optionally withdrawn), then the
    fifth variation patches the second variation's paragraph: 40 months."""
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=P5), it(REV, ER.CONTEXT, eff="2023-06-01"),
             it(P5, ER.CONTROLLING, value="40 months", eff="2023-10-01"), G.member(THIRD)]
    ch = [step(VAR, "set", "2023-02-01"), step(REV, "revoke", "2023-06-01", target=THIRD)]
    texts = {REV: "The Third Variation is revoked.", P5: "Paragraph one of the Second Variation is amended to read 40 months."}
    if mid == "withdrawn":
        items.append(it(W, ER.CONTEXT, eff="2023-08-01"))
        ch.append(step(W, "patch", "2023-08-01", target=REV))
        texts[W] = "The revocation of the Third Variation is withdrawn."
    ch.append(step(P5, "patch", "2023-10-01", target=VAR))
    return build(items, ch, "40 months", (RB(BasisKind.PATCH),), texts)


def test_a_patch_after_a_revocation_or_a_withdrawal_of_another_instrument_holds():
    """Only a change that sets the patched paragraph again (or a patch that is not a withdrawal) in between withholds a patch."""
    assert refusal(_patch_after) == (None, "")
    assert refusal(lambda: _patch_after("withdrawn")) == (None, "")


def _void_then_set(text="Paragraph one of the Third Variation is withdrawn."):
    """36, 48 (third variation), its paragraph withdrawn, then the fourth variation sets 40 months."""
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=V3),
             it(V3, ER.SUPERSEDED, value="48 months", eff="2023-04-01", sb=G.P), it(G.P, ER.CONTEXT, eff="2023-06-01"),
             it(V4, ER.CONTROLLING, value="40 months", eff="2023-07-01")]
    ch = [step(VAR, "set", "2023-02-01"), step(V3, "set", "2023-04-01"), step(G.P, "patch", "2023-06-01", target=V3),
          step(V4, "set", "2023-07-01")]
    return build(items, ch, "40 months", (RB(BasisKind.LATER_EFFECTIVE), RB(BasisKind.PATCH)), {G.P: text},
                 signed={THIRD: "2023-03-01"})


def test_a_void_patch_is_read_even_when_a_later_change_sets_the_value_again():
    assert refusal(_void_then_set) == (None, "")
    assert_unparsed(lambda: _void_then_set("Paragraph two of the Third Variation is withdrawn."), G.P, "the paragraph its sentence")


def _patched_then_revoked(text="The Fourth Variation is revoked."):
    """A value patch (40) superseded by a later change (48), whose instrument a later revocation revokes: 40 months."""
    r2 = f"{G.REVOKER2}#1#c1"
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=V3),
             it(V3, ER.CONTROLLING, value="40 months", eff="2023-04-01"),
             it(V4, ER.SUPERSEDED, value="48 months", eff="2023-07-01", sb=r2), it(r2, ER.CONTEXT, eff="2023-09-01")]
    ch = [step(VAR, "set", "2023-02-01"), step(V3, "patch", "2023-04-01", target=VAR), step(V4, "set", "2023-07-01"),
          step(r2, "revoke", "2023-09-01", target=G.FOURTH)]
    return build(items, ch, "40 months", (RB(BasisKind.PATCH), RB(BasisKind.REVOCATION)),
                 {V3: "Paragraph one of the Second Variation is amended to read 40 months.", r2: text}, signed={THIRD: "2023-03-01"})


def test_the_steps_after_a_superseded_value_patch_are_still_read():
    assert refusal(_patched_then_revoked) == (None, "")
    assert_unparsed(lambda: _patched_then_revoked("The Fourth Variation is revoked if the Customer defaults."),
                    f"{G.REVOKER2}#1#c1", "matches no lifecycle template")


def test_a_controlling_change_of_a_revoked_instrument_never_controls():
    def make():
        f = _patched_then_revoked()
        roles = {V3: (ER.SUPERSEDED, R.FactStatus.SUPERSEDED, V4), V4: (ER.CONTROLLING, R.FactStatus.IN_FORCE, "")}
        from runtime_contracts.graph.typed_value import parse_duration
        return dataclasses.replace(f, value=parse_duration("48 months"), evidence=tuple(
            dataclasses.replace(e, role=roles[e.ref][0], status=roles[e.ref][1], superseded_by=roles[e.ref][2])
            if e.ref in roles else e for e in f.evidence))
    assert_refused(make, "comes from a revoked instrument and never controls (H3)")


def test_a_void_patch_target_is_a_paragraph_reference():
    """The target of a withdrawal is ``<instrument>#<paragraph>#<item>``: an instrument, or an instrument and a number alone, is
    not a paragraph the sentence names."""
    def make(target):
        f = _void_then_set()
        return dataclasses.replace(f, chain=tuple(dataclasses.replace(s, target=target) if s.change == G.P else s
                                                  for s in f.chain))
    for target in (THIRD, f"{THIRD}#1"):
        assert_unparsed(lambda target=target: make(target), G.P, "the paragraph its sentence withdraws")


def test_a_value_patch_a_later_change_replaces_does_not_end_the_reading_of_the_chain():
    r2 = f"{G.REVOKER2}#1#c1"

    def make(text):
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=V3),
                 it(V3, ER.SUPERSEDED, value="40 months", eff="2023-04-01", sb=V4),
                 it(V4, ER.CONTROLLING, value="48 months", eff="2023-07-01"), it(r2, ER.CONTEXT, eff="2023-09-01")]
        ch = [step(VAR, "set", "2023-02-01"), step(V3, "patch", "2023-04-01", target=VAR), step(V4, "set", "2023-07-01"),
              step(r2, "revoke", "2023-09-01", target=THIRD)]
        return build(items, ch, "48 months", (RB(BasisKind.LATER_EFFECTIVE), RB(BasisKind.REVOCATION)),
                     {V3: "Paragraph one of the Second Variation is amended to read 40 months.", r2: text},
                     signed={THIRD: "2023-03-01"})
    assert refusal(lambda: make("The Third Variation is revoked.")) == (None, "")
    assert_unparsed(lambda: make("The Third Variation is revoked if the Customer defaults."), r2, "matches no lifecycle template")
