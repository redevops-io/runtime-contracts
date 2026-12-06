"""Round 2 adversarial / regression probes for runtime-contracts PR #53 (head 3dbbde99), pinned as regression tests.

Two tests are adapted to the decisions taken in the fix (marked "pinned:"): a sole statement needs its instrument's
own membership evidence (documented in docs/graph-contract-facts.md), and an evidence item whose ref names another
registration is refused when the item is built, not only when the fact is.

Tests named test_UNSAFE_* assert the safe behaviour (a failure = a remaining hole).
Tests named test_LEGIT_* build a correct fact (a failure = a legitimate fact is now refused: a regression).
"""
from __future__ import annotations

import dataclasses
import resource
import time

import pytest

from golden import graph_facts as gf
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.resolved import (BasisKind, ChainStep, EvidenceKind, EvidenceRole, FactStatus,
                                              ResolutionBasis, ResolvedFactError, VerificationState)
from runtime_contracts.graph.typed_value import TypedValue, TypedValueError, parse_duration, parse_money, parse_percent

FACTS = gf.facts()
F = FACTS["in_force_later_effective"]
P = FACTS["in_force_by_precedence"]
V = VerificationState.VERIFIED_RULE
item = gf.item
MEMBERS = gf.membership()
MSA_HEADING = item(f"{gf.MSA}#heading", EvidenceRole.MEMBERSHIP, FactStatus.NOT_STATED, EvidenceKind.HEADING,
                   quote="MASTER SERVICES AGREEMENT dated 15 January 2022")


def _fact(slot, status, evidence, **kw):
    return gf._fact(slot, status, evidence, **kw)


# ------------------------------------------------------------------ relative change: base choice
REL = f"{gf.VARIATION}#7#c1"


def _relative_fact(claimed, orig_ref):
    """Fee: original 9,000 (clause), then change order 13,600 (2023-01-13), then +5% (2023-03-01). As the golden
    does for precedence, the resolver marks every earlier statement superseded by the final, controlling change."""
    ev = [item(orig_ref, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
               value=parse_money("USD 9,000"), superseded_by=REL),
          item(gf.CO_13600, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CHANGE,
               value=parse_money("USD 13,600"), superseded_by=REL, effective_from="2023-01-13"),
          item(REL, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
               value=parse_percent("5%"), effective_from="2023-03-01"), *MEMBERS]
    return _fact(gf.FEE, FactStatus.IN_FORCE, ev, value=claimed, chain=(
        ChainStep(gf.CO_13600, "set", V, (gf.SCOPE_A,), "2023-01-13"),
        ChainStep(REL, "relative", V, (gf.SCOPE_A, gf.SCOPE_B), "2023-03-01")),
        basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))


def test_LEGIT_relative_change_on_the_latest_value():
    _relative_fact(parse_money("USD 14,280"), f"{gf.MSA}#3.1#a1")        # 13,600 x 1.05


def test_LEGIT_relative_change_independent_of_ref_sort_order():
    _relative_fact(parse_money("USD 14,280"), f"{gf.MSA}#zz-3.1#a1")     # orig ref now sorts after the CO ref


def test_UNSAFE_relative_change_on_a_stale_base_value():
    with pytest.raises(ResolvedFactError):
        _relative_fact(parse_money("USD 9,450"), f"{gf.MSA}#zz-3.1#a1")  # 9,000 x 1.05: the superseded base


def test_LEGIT_simple_relative_change_single_base():
    ev = [item(gf.FEE_ORIG, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
               value=parse_money("USD 9,000"), superseded_by=REL),
          item(REL, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
               value=parse_money("USD 500"), effective_from="2023-03-01"), *MEMBERS]
    _fact(gf.FEE, FactStatus.IN_FORCE, ev, value=parse_money("USD 9,500"),
          chain=(ChainStep(REL, "relative", V, (gf.SCOPE_A, gf.SCOPE_B), "2023-03-01"),),
          basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))


def test_LEGIT_order_form_restating_a_relatively_changed_value():
    """An order form (restatement) issued after the +USD 500 change states USD 9,500: it states the in-force value."""
    ev = [item(gf.FEE_ORIG, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
               value=parse_money("USD 9,000"), superseded_by=REL),
          item(REL, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
               value=parse_money("USD 500"), effective_from="2023-03-01"),
          item(f"{gf.VARIATION}#order-form#a1", EvidenceRole.CONTROLLING, FactStatus.IN_FORCE,
               EvidenceKind.RESTATEMENT, scope=gf.SCOPE_B, value=parse_money("USD 9,500")), *MEMBERS]
    _fact(gf.FEE, FactStatus.IN_FORCE, ev, value=parse_money("USD 9,500"),
          chain=(ChainStep(REL, "relative", V, (gf.SCOPE_A, gf.SCOPE_B), "2023-03-01"),),
          basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))


# ------------------------------------------------------------------ legit facts
def test_LEGIT_sole_statement_of_the_base_agreement():
    ev = [item(gf.BASE_24, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CLAUSE,
               value=parse_duration("24 months"), effective_from="2022-01-15"), MSA_HEADING]
    _fact(gf.WARRANTY, FactStatus.IN_FORCE, ev, value=parse_duration("24 months"),
          basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),))


def test_LEGIT_sole_statement_without_membership_item():
    """pinned: a membership item is mandatory, the base agreement included (its heading or title identifies the
    family); documented. With MSA_HEADING the same fact is accepted (test_LEGIT_sole_statement_of_the_base_agreement)."""
    ev = [item(gf.BASE_24, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CLAUSE,
               value=parse_duration("24 months"), effective_from="2022-01-15")]
    with pytest.raises(ResolvedFactError, match="membership"):
        _fact(gf.WARRANTY, FactStatus.IN_FORCE, ev, value=parse_duration("24 months"),
              basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),))


def test_LEGIT_restatement_controls_with_the_clause():
    ev = [item(gf.BASE_24, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CLAUSE,
               value=parse_duration("24 months"), effective_from="2022-01-15"),
          item(f"{gf.MSA}#order-form#a2", EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.RESTATEMENT,
               value=parse_duration("2 years")), MSA_HEADING]
    _fact(gf.WARRANTY, FactStatus.IN_FORCE, ev, value=parse_duration("24 months"),
          basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),))


def test_LEGIT_deletion():
    FACTS["deleted"]  # built at import: the golden deletion still constructs


def test_LEGIT_in_force_now_with_a_scheduled_future_change_listed():
    """as_of 2024-01-01: 24 months in force; a variation sets 36 months from 2030-01-01. The future change should be
    listable (labelled, not current)."""
    fut = f"{gf.VARIATION}#9#c1"
    ev = [item(gf.BASE_24, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CLAUSE,
               value=parse_duration("24 months"), effective_from="2022-01-15"),
          item(fut, EvidenceRole.CONTEXT, FactStatus.NOT_STATED, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
               value=parse_duration("36 months"), effective_from="2030-01-01"), MSA_HEADING, *MEMBERS]
    _fact(gf.WARRANTY, FactStatus.IN_FORCE, ev, value=parse_duration("24 months"),
          basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),))


# ------------------------------------------------------------------ remaining holes
def test_UNSAFE_two_undated_sets_without_precedence():
    """S-7 variant: the same-day check groups by effective_from and skips steps without a date."""
    ev = tuple(e for e in P.evidence if e.role is not EvidenceRole.PRECEDENCE)
    ev = tuple(dataclasses.replace(e, effective_from="") for e in ev)
    chain = tuple(dataclasses.replace(s, precedence="", effective_from="") for s in P.chain)
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(P, evidence=ev, chain=chain, basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))


def test_UNSAFE_membership_of_another_instrument_does_not_cover_the_change():
    """D-A10 variant: the only establishing item is the MSA's own heading; the controlling change comes from the
    Variation (registration-2) with only a register listing for it."""
    ev = tuple(e for e in F.evidence if e.role is not EvidenceRole.MEMBERSHIP) + (MSA_HEADING, MEMBERS[1])
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(F, evidence=ev)


def test_UNSAFE_evidence_ref_naming_an_unread_registration():
    """Scope variant: the item claims SCOPE_A but its ref (rendered as a locator) names registration-3's file."""
    hidden = xc.instrument_ref("registration-3", "hr/salary-review.txt", "e" * 64) + "#2#a1"
    ctrl = next(e for e in F.evidence if e.role is EvidenceRole.SUPERSEDED)
    with pytest.raises(ResolvedFactError):   # pinned: refused when the item is built
        bad = dataclasses.replace(ctrl, ref=hidden, scope=gf.SCOPE_A)
        ev = tuple(e for e in F.evidence if e is not ctrl) + (bad,)
        dataclasses.replace(F, evidence=ev)


def test_UNSAFE_negative_in_force_value_from_a_relative_change():
    ev = [item(gf.FEE_ORIG, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
               value=parse_money("USD 9,000"), superseded_by=REL),
          item(REL, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
               value=TypedValue.money("-20000", "USD", raw="reduced by USD 20,000"), effective_from="2023-03-01"),
          *MEMBERS]
    with pytest.raises(ResolvedFactError):
        _fact(gf.FEE, FactStatus.IN_FORCE, ev, value=TypedValue.money("-11000", "USD", raw="computed"),
              chain=(ChainStep(REL, "relative", V, (gf.SCOPE_A, gf.SCOPE_B), "2023-03-01"),),
              basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))


# ------------------------------------------------------------------ TypedValue bounds
@pytest.mark.parametrize("amount", ["1E+20000000", "1E-20000000"])
def test_UNSAFE_exponent_magnitude_is_bounded(amount):
    """60 significant digits are capped, but the exponent is not: the canonical string is materialised."""
    t0 = time.monotonic()
    rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    try:
        TypedValue.percent(amount, raw="x")
    except TypedValueError:
        pass
    dt = time.monotonic() - t0
    grew = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - rss0
    assert dt < 0.5 and grew < 10_000_000, f"{dt:.2f}s, maxrss +{grew}"


def test_LEGIT_60_digit_cap_boundary():
    TypedValue.money("1" * 58, "USD", raw="x")                 # 58 + 2 minor digits = 60 significant: allowed
    with pytest.raises(TypedValueError):
        TypedValue.money("1" * 61, "USD", raw="x")
    a, b = TypedValue.percent("1" * 59 + "1", raw="a"), TypedValue.percent("1" * 59 + "2", raw="b")
    assert a.value_key() != b.value_key()
