"""Round 3 probes for runtime-contracts PR #53 (head 4465080b).

test_UNSAFE_*: asserts the safe behaviour (failure = hole). test_LEGIT_*: a correct fact (failure = wrongly refused).
"""
from __future__ import annotations

import dataclasses

import pytest

from golden import graph_facts as gf
from runtime_contracts.graph.resolved import (BasisKind, ChainStep, EvidenceKind, EvidenceRole, FactStatus,
                                              LineAnnotation, Passage, ResolutionBasis, ResolvedContext,
                                              ResolvedFactError, SlotRef, VerificationState)
from runtime_contracts.graph.typed_value import TypedValue, parse_duration, parse_money, parse_percent

V = VerificationState.VERIFIED_RULE
A, B = gf.SCOPE_A, gf.SCOPE_B
item = gf.item
M = gf.membership()
SUP, CTL, SCH = EvidenceRole.SUPERSEDED, EvidenceRole.CONTROLLING, EvidenceRole.SCHEDULED
CH, CL, RS = EvidenceKind.CHANGE, EvidenceKind.CLAUSE, EvidenceKind.RESTATEMENT
usd = parse_money
ORIG = f"{gf.MSA}#3.1#a1"
R1, S1, R2, SR = (f"{gf.VARIATION}#{k}#c1" for k in ("r1", "s1", "r2", "sr"))
LAST = R2


def sup(ref, value, by=LAST, scope=A, **kw):
    return item(ref, SUP, FactStatus.SUPERSEDED, kw.pop("kind", CL), scope=scope, value=value, superseded_by=by, **kw)


def ctl(ref, value, scope=B, kind=CH, **kw):
    return item(ref, CTL, FactStatus.IN_FORCE, kind, scope=scope, value=value, **kw)


def step(ref, op, date, scope=(A, B), **kw):
    return ChainStep(ref, op, V, scope, date, **kw)


def fact(value, ev, chain, basis=BasisKind.RELATIVE_CHANGE, slot=gf.FEE):
    return gf._fact(slot, FactStatus.IN_FORCE, [*ev, *M], value=value, chain=tuple(chain),
                    basis=(ResolutionBasis(basis),))


# ------------------------------------------------------------------ (2) B-3 variants
def _two_relatives(claimed):
    ev = [sup(ORIG, usd("USD 9,000")), sup(R1, parse_percent("5%"), scope=B, kind=CH, effective_from="2023-02-01"),
          ctl(R2, usd("USD 500"), effective_from="2023-03-01")]
    return fact(claimed, ev, [step(R1, "relative", "2023-02-01"), step(R2, "relative", "2023-03-01")])


def test_LEGIT_two_relatives():
    _two_relatives(usd("USD 9,950"))         # 9,000 x 1.05 + 500


@pytest.mark.parametrize("wrong", ["USD 9,500", "USD 9,450", "USD 9,975"])
def test_UNSAFE_two_relatives_wrong_value(wrong):
    with pytest.raises(ResolvedFactError) as _ei:
        _two_relatives(usd(wrong))


def _rel_set_rel(claimed, extra=()):
    ev = [sup(ORIG, usd("USD 9,000")), sup(R1, parse_percent("10%"), scope=B, kind=CH, effective_from="2023-01-01"),
          sup(S1, usd("USD 13,600"), scope=B, kind=CH, effective_from="2023-02-01"),
          ctl(R2, parse_percent("5%"), effective_from="2023-03-01"), *extra]
    return fact(claimed, ev, [step(R1, "relative", "2023-01-01"), step(S1, "set", "2023-02-01"),
                              step(R2, "relative", "2023-03-01")])


def test_LEGIT_set_between_two_relatives():
    _rel_set_rel(usd("USD 14,280"))


@pytest.mark.parametrize("wrong", ["USD 9,900", "USD 10,395", "USD 9,450"])
def test_UNSAFE_set_between_two_relatives_wrong(wrong):
    with pytest.raises(ResolvedFactError) as _ei:
        _rel_set_rel(usd(wrong))


def test_LEGIT_superseded_restatement_of_an_intermediate_value():
    """An order form restated the intermediate USD 13,600 (after the set); it is superseded by the final change."""
    form = sup(f"{gf.VARIATION}#order-form#a1", usd("13600 USD"), scope=B, kind=RS)
    _rel_set_rel(usd("USD 14,280"), extra=(form,))


def test_UNSAFE_originals_disagree():
    ev = [sup(ORIG, usd("USD 9,000")), sup(f"{gf.MSA}#order-form#a1", usd("USD 9,500"), kind=RS),
          ctl(R2, parse_percent("5%"), effective_from="2023-03-01")]
    for claimed in ("USD 9,450", "USD 9,975"):
        with pytest.raises(ResolvedFactError) as _ei:
            fact(usd(claimed), ev, [step(R2, "relative", "2023-03-01")])


def test_LEGIT_relative_after_setref():
    ref_ev = item(f"{gf.MSA}#4.1#a1", EvidenceRole.REFERENCE, FactStatus.NOT_STATED, CL, value=usd("USD 10,000"))
    ev = [sup(ORIG, usd("USD 9,000")), sup(SR, parse_percent("50%"), scope=B, kind=CH, effective_from="2023-01-01"),
          ref_ev, ctl(R2, usd("USD 100"), effective_from="2023-03-01")]
    fact(usd("USD 5,100"), ev, [step(SR, "setref", "2023-01-01"), step(R2, "relative", "2023-03-01")])


def test_UNSAFE_same_day_set_and_relative_unordered():
    """A set and a relative change on the same day: the order decides the value (13,600 then +5% = 14,280, or +5%
    then 13,600 = 13,600) and nothing orders them."""
    ev = [sup(ORIG, usd("USD 9,000")), sup(S1, usd("USD 13,600"), scope=B, kind=CH, effective_from="2023-03-01"),
          ctl(R2, parse_percent("5%"), effective_from="2023-03-01")]
    with pytest.raises(ResolvedFactError) as _ei:
        fact(usd("USD 14,280"), ev, [step(S1, "set", "2023-03-01"), step(R2, "relative", "2023-03-01")])


def test_UNSAFE_undated_intermediate_step_with_a_future_item_date():
    """The chain step's date is left empty while its evidence item says it takes effect in 2030."""
    ev = [sup(ORIG, usd("USD 9,000")), sup(R1, usd("USD 1,000"), scope=B, kind=CH, effective_from="2030-01-01"),
          ctl(R2, usd("USD 500"), effective_from="2023-03-01")]
    with pytest.raises(ResolvedFactError) as _ei:
        fact(usd("USD 10,500"), ev, [step(R1, "relative", ""), step(R2, "relative", "2023-03-01")])


# ------------------------------------------------------------------ (3) S-12 abuse
def test_UNSAFE_restatement_co_controls_a_value_no_chain_computed():
    ev = [sup(ORIG, usd("USD 9,000")), ctl(R2, usd("USD 500"), effective_from="2023-03-01"),
          ctl(f"{gf.VARIATION}#order-form#a1", usd("USD 12,000"), kind=RS)]
    for claimed in ("USD 12,000", "USD 9,500"):
        with pytest.raises(ResolvedFactError) as _ei:
            fact(usd(claimed), ev, [step(R2, "relative", "2023-03-01")])


def test_UNSAFE_stale_restatement_controls_over_a_later_set():
    """Non-computed path: chain = [set 36 months]; the set item is relabelled superseded by an order-form restatement
    of the old 24 months, which controls."""
    form = f"{gf.MSA}#order-form#w1"
    ev = [item(gf.BASE_24, SUP, FactStatus.SUPERSEDED, CL, value=parse_duration("24 months"), superseded_by=gf.VAR_36,
               effective_from="2022-01-15"),
          item(gf.VAR_36, SUP, FactStatus.SUPERSEDED, CH, scope=B, value=parse_duration("36 months"),
               superseded_by=form, effective_from="2023-02-01"),
          item(form, CTL, FactStatus.IN_FORCE, RS, value=parse_duration("24 months"))]
    with pytest.raises(ResolvedFactError) as _ei:
        fact(parse_duration("24 months"), ev, [step(gf.VAR_36, "set", "2023-02-01")],
             basis=BasisKind.LATER_EFFECTIVE, slot=gf.WARRANTY)


def test_UNSAFE_restatement_controls_with_a_different_set_value():
    ev = [item(gf.BASE_24, SUP, FactStatus.SUPERSEDED, CL, value=parse_duration("24 months"), superseded_by=gf.VAR_36,
               effective_from="2022-01-15"),
          ctl(gf.VAR_36, parse_duration("36 months"), effective_from="2023-02-01"),
          ctl(f"{gf.MSA}#order-form#w2", parse_duration("24 months"), scope=A, kind=RS)]
    with pytest.raises(ResolvedFactError) as _ei:
        fact(parse_duration("24 months"), ev, [step(gf.VAR_36, "set", "2023-02-01")],
             basis=BasisKind.LATER_EFFECTIVE, slot=gf.WARRANTY)


# ------------------------------------------------------------------ (4) scheduled
def _scheduled_fact(status=FactStatus.NOT_STATED):
    fut = f"{gf.VARIATION}#9#c1"
    ev = [item(gf.BASE_24, CTL, FactStatus.IN_FORCE, CL, value=parse_duration("24 months"),
               effective_from="2022-01-15"),
          item(fut, SCH, status, CH, scope=B, value=parse_duration("36 months"), effective_from="2030-01-01")]
    return fut, gf._fact(gf.WARRANTY, FactStatus.IN_FORCE, [*ev, *M], value=parse_duration("24 months"),
                         basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),))


def test_LEGIT_scheduled_change_listed():
    _scheduled_fact()


@pytest.mark.parametrize("label", [FactStatus.IN_FORCE, FactStatus.DELETED, FactStatus.SUPERSEDED])
def test_UNSAFE_scheduled_item_labelled_current(label):
    with pytest.raises(ResolvedFactError) as _ei:
        _scheduled_fact(label)


def test_UNSAFE_scheduled_line_annotated_current():
    fut, f = _scheduled_fact()
    p = Passage("p2", B, "registration-2", gf.SHA_VAR, gf._q("36 months from 1 January 2030"))
    with pytest.raises(ResolvedFactError) as _ei:
        ResolvedContext(gf.SNAPSHOT, gf.AS_OF, gf.READER, (p,),
                        (LineAnnotation("p2:L1", "p2", gf.WARRANTY.ref, fut, FactStatus.IN_FORCE),), (f,))


def test_UNSAFE_scheduled_item_used_as_a_chain_step():
    fut = f"{gf.VARIATION}#9#c1"
    ev = [item(gf.BASE_24, SUP, FactStatus.SUPERSEDED, CL, value=parse_duration("24 months"), superseded_by=fut,
               effective_from="2022-01-15"),
          item(fut, SCH, FactStatus.NOT_STATED, CH, scope=B, value=parse_duration("36 months"),
               effective_from="2030-01-01")]
    with pytest.raises(ResolvedFactError) as _ei:
        fact(parse_duration("24 months"), ev, [step(fut, "set", "")], basis=BasisKind.LATER_EFFECTIVE,
             slot=gf.WARRANTY)


# ------------------------------------------------------------------ (5) legit
def test_LEGIT_same_day_sets_ordered_by_verified_precedence():
    gf.facts()["in_force_by_precedence"]


CREDIT = SlotRef(gf.FAMILY, "Service Credit Balance", "Service Credit Balance", signed=True)


def test_LEGIT_signed_credit_slot_negative_set():
    # a set states the value with its minus sign; sign words ("a credit of") state a relative delta only (N5x)
    ev = [sup(f"{gf.MSA}#7.9#a1", usd("USD 0"), by=S1),
          ctl(S1, TypedValue.money("-500", "USD", raw="USD -500"), effective_from="2023-02-01")]
    fact(TypedValue.money("-500", "USD", raw="USD -500"), ev, [step(S1, "set", "2023-02-01")],
         basis=BasisKind.LATER_EFFECTIVE, slot=CREDIT)


def test_LEGIT_signed_credit_slot_relative_to_negative():
    ev = [sup(ORIG, usd("USD 100"), by=R2), ctl(R2, TypedValue.money("-300", "USD", raw="less USD 300"),
                                                effective_from="2023-02-01")]
    fact(TypedValue.money("-200", "USD", raw="USD -200"), ev, [step(R2, "relative", "2023-02-01")], slot=CREDIT)


def test_UNSAFE_unsigned_slot_negative_set():
    ev = [sup(ORIG, usd("USD 9,000"), by=S1),
          ctl(S1, TypedValue.money("-500", "USD", raw="a credit of USD 500"), effective_from="2023-02-01")]
    with pytest.raises(ResolvedFactError) as _ei:
        fact(TypedValue.money("-500", "USD", raw="a credit of USD 500"), ev, [step(S1, "set", "2023-02-01")],
             basis=BasisKind.LATER_EFFECTIVE)


def test_UNSAFE_a_raw_without_its_currency_never_states_a_money_value():
    with pytest.raises(ResolvedFactError, match="does not state its value"):
        ctl(S1, TypedValue.money("-500", "USD", raw="minus 500"), effective_from="2023-02-01")


def test_LEGIT_golden_facts_and_deletion_still_build():
    fs = gf.facts()
    assert {f.status.value for f in fs.values()} == {s.value for s in FactStatus}


@pytest.fixture(autouse=True)
def _show_reason(request, capsys):
    yield


def test_UNSAFE_scheduled_item_applied_as_an_intermediate_step():
    """A 2030 change (role scheduled) cited by an undated chain step is applied into the 2024 in-force value."""
    ev = [sup(ORIG, usd("USD 9,000")), item(R1, SCH, FactStatus.NOT_STATED, CH, scope=B, value=usd("USD 1,000"),
                                            effective_from="2030-01-01"),
          ctl(R2, usd("USD 500"), effective_from="2023-03-01")]
    with pytest.raises(ResolvedFactError):
        fact(usd("USD 10,500"), ev, [step(R1, "relative", ""), step(R2, "relative", "2023-03-01")])


def test_UNSAFE_scheduled_set_applied_through_a_controlling_restatement():
    fut, form = f"{gf.VARIATION}#9#c1", f"{gf.VARIATION}#order-form#w9"
    ev = [item(gf.BASE_24, SUP, FactStatus.SUPERSEDED, CL, value=parse_duration("24 months"), superseded_by=form,
               effective_from="2022-01-15"),
          item(fut, SCH, FactStatus.NOT_STATED, CH, scope=B, value=parse_duration("36 months"),
               effective_from="2030-01-01"),
          item(form, CTL, FactStatus.IN_FORCE, RS, scope=B, value=parse_duration("36 months"))]
    with pytest.raises(ResolvedFactError):
        fact(parse_duration("36 months"), ev, [step(fut, "set", "")], basis=BasisKind.LATER_EFFECTIVE,
             slot=gf.WARRANTY)
