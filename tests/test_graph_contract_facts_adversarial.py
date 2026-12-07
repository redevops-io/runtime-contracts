"""Adversarial review tests for runtime-contracts PR #53 (head a1858e94), pinned as regression tests.

Each test asserts the SAFE behaviour. A failing test = the defect is reproduced.
Run from the PR worktree root:  python -m pytest -q <this file>
"""
from __future__ import annotations

import dataclasses
import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import unicodedata

import pytest

from golden import graph_facts as gf
from runtime_contracts.graph import (Edge, EvidenceSpan, Extractor, ExtractorKind, GraphScope, InMemoryGraphProvider,
                                     Node, Provenance, ScopeKind, ScopeRef)
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.resolved import (BasisKind, ChainStep, EvidenceKind, EvidenceRole, FactStatus,
                                              LineAnnotation, Passage, ResolutionBasis, ResolvedContext,
                                              ResolvedFactError, VerificationState)
from runtime_contracts.graph.sqlite_provider import SqliteGraphProvider
from runtime_contracts.graph.typed_value import (Comparison, TypedValue, TypedValueError, compare, parse_duration,
                                                 parse_money)
from runtime_contracts.testing.graph_conformance import FakeClock, commit, memory, session

V0318 = os.environ.get("RC_V0318")   # path of a v0.3.18 checkout, for the cross-version tests


# ================================================================================ (A) equality
def test_A1_large_money_amounts_that_differ_must_not_compare_equal():
    a = TypedValue.money("12345678901234567890123456789", "USD", raw="a")
    b = TypedValue.money("12345678901234567890123456788", "USD", raw="b")
    assert compare(a, b) is not Comparison.EQUAL, (a.amount_minor, b.amount_minor)


def test_A2_large_percent_amounts_that_differ_must_not_compare_equal():
    a = TypedValue.percent("1234567890123456789012345678.91", raw="a")
    b = TypedValue.percent("1234567890123456789012345678.92", raw="b")
    assert compare(a, b) is not Comparison.EQUAL


def test_A3_one_date_has_one_canonical_spelling():
    """Full-width digits pass the date check (Python \\d is Unicode) and are stored verbatim."""
    try:
        fw = TypedValue.of_date("２０２２-０１-１５", raw="15 January 2022")
    except TypedValueError:
        return  # refused: safe
    ascii_ = TypedValue.of_date("2022-01-15", raw="15 January 2022")
    assert compare(fw, ascii_) is Comparison.EQUAL, fw.date


def test_A4_unknown_currency_same_amount_two_exponents():
    """An unknown code accepts any stated exponent; the same amount then has two value keys."""
    x = TypedValue.money("100", "XAU", raw="100 XAU", minor_exponent=2)
    y = TypedValue.money("100", "XAU", raw="100 XAU", minor_exponent=0)
    assert compare(x, y) is Comparison.EQUAL, (x.value_key(), y.value_key())


def test_A5_strict_parsers_refuse_non_ascii_digits():
    for s, f in (("USD ١٣٦٠٠", parse_money), ("٣٠ days", parse_duration), ("USD １３６００", parse_money)):
        with pytest.raises(TypedValueError):
            f(s)


def test_A6_text_never_equal_and_percent_is_not_a_rate():   # sanity (expected to pass)
    t = TypedValue.of_text("the statutory rate")
    assert compare(t, t) is Comparison.INCOMPARABLE
    p = TypedValue.percent("5", raw="5%")
    r = TypedValue.rate(TypedValue.percent("5", raw="x"), "year", raw="5% per annum")
    assert compare(p, r) is Comparison.DIFFERENT


def test_A7_providers_return_the_same_raw_for_a_non_nfc_surface(tmp_path):
    raw = unicodedata.normalize("NFD", "Café fee EUR 10")
    fee = TypedValue.money("10", "EUR", raw=raw)
    s = session(reg="nfc")
    got = []
    for p in (InMemoryGraphProvider(), SqliteGraphProvider(tmp_path / "g")):
        p.open_scope(s)
        commit(p, s, [Node("a1", "entity", s.ref, gf.T0, value=fee)])
        got.append(p.get_node(s, "a1").value.raw)
    assert got[0] == got[1], [ascii(g) for g in got]


# ================================================================================ (B) status invariants
FACTS = gf.facts()
F = FACTS["in_force_later_effective"]          # Warranty: 24 months (superseded) -> 36 months (in force)


def _item(ref, role, status, kind, **kw):
    return gf.item(ref, role, status, kind, **kw)


def test_B1_a_superseded_line_cannot_be_labelled_in_force():
    """Old 24-month base clause listed with role SUPERSEDED but status IN_FORCE; the line annotation then renders
    the replaced value as current."""
    bad_old = _item(gf.BASE_24, EvidenceRole.SUPERSEDED, FactStatus.IN_FORCE, EvidenceKind.CLAUSE,
                    value=parse_duration("24 months"), effective_from="2022-01-15")
    ev = tuple(e for e in F.evidence if e.ref != gf.BASE_24) + (bad_old,)
    with pytest.raises(ResolvedFactError):
        fact = dataclasses.replace(F, evidence=ev)
        p1 = Passage("p1", gf.SCOPE_A, "registration-1", gf.SHA_MSA, gf._q("5.1 WARRANTY PERIOD: 24 months"))
        ResolvedContext(gf.SNAPSHOT, gf.AS_OF, gf.READER, (p1,),
                        (LineAnnotation("p1:L4", "p1", gf.WARRANTY.ref, gf.BASE_24, FactStatus.IN_FORCE),), (fact,))


def test_B2_a_restatement_with_a_different_value_cannot_be_labelled_in_force():
    restated = _item(f"{gf.MSA}#order-form#a1", EvidenceRole.CONTEXT, FactStatus.IN_FORCE, EvidenceKind.RESTATEMENT,
                     value=parse_duration("24 months"))
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(F, evidence=F.evidence + (restated,))


def test_B3_in_force_value_cannot_come_from_a_change_not_yet_effective():
    ctrl = next(e for e in F.evidence if e.role is EvidenceRole.CONTROLLING)
    future = dataclasses.replace(ctrl, effective_from="2030-01-01")
    ev = tuple(e for e in F.evidence if e is not ctrl) + (future,)
    chain = (dataclasses.replace(F.chain[0], effective_from="2030-01-01"),)
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(F, evidence=ev, chain=chain)     # as_of is 2024-01-01


def test_B4_spurious_relative_basis_must_not_disable_the_value_check():
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(F, value=parse_duration("99 months"),
                            basis=F.basis + (ResolutionBasis(BasisKind.RELATIVE_CHANGE),))


def test_B5_same_day_absolute_changes_without_a_precedence_clause_are_conflicted():
    """D-A5: in_force_by_precedence with the precedence clause and basis removed, relabelled later_effective."""
    P = FACTS["in_force_by_precedence"]
    ev = tuple(e for e in P.evidence if e.role is not EvidenceRole.PRECEDENCE)
    chain = tuple(dataclasses.replace(s, precedence="") for s in P.chain)
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(P, evidence=ev, chain=chain, basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))


def test_B6_controlling_evidence_must_state_the_value():
    ctrl = next(e for e in F.evidence if e.role is EvidenceRole.CONTROLLING)
    ev = tuple(e for e in F.evidence if e is not ctrl) + (dataclasses.replace(ctrl, value=None),)
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(F, evidence=ev, value=parse_duration("99 months"))


def test_B7_a_cross_scope_change_needs_established_membership():
    ev = tuple(e for e in F.evidence if e.role is not EvidenceRole.MEMBERSHIP)
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(F, evidence=ev)


def test_B8_a_plain_passage_cannot_control_an_in_force_value():
    ctrl = next(e for e in F.evidence if e.role is EvidenceRole.CONTROLLING)
    with pytest.raises(ResolvedFactError):     # refused when the item is built (a passage never controls) or with the fact
        ev = tuple(e for e in F.evidence if e is not ctrl) + (dataclasses.replace(ctrl, kind=EvidenceKind.PASSAGE),)
        dataclasses.replace(F, evidence=ev)


# ================================================================================ (C) scope
def _edge(scope, src="reg:registration-2/v.txt@" + "b" * 64, dst="fam:x"):
    return Edge(xc.INSTRUMENT_OF, src, dst,
                Provenance("registration-3", "c" * 64, "rcv1:" + "c" * 64, EvidenceSpan.of_quote("l1", "secret"),
                           Extractor(ExtractorKind.RULE, "x", "1"), "1", gf.T0, scope))


def test_C1_cross_scope_relation_recorded_in_an_unread_scope_is_not_admissible():
    """The edge (and its provenance: source, span, quote hash) lives in SCOPE_C; spans claim only A and B."""
    rel = xc.CrossScopeRelation(_edge(gf.SCOPE_C), (gf.SCOPE_A, gf.SCOPE_B))
    assert not rel.admissible_for(gf.READER)


def test_C2_basis_ref_cannot_name_an_item_outside_the_reader_scope():
    hidden = xc.instrument_ref("registration-3", "hr/salary-review.txt", "e" * 64)
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(F, basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE, hidden,
                                                      "replaced per hr/salary-review.txt"),))


def test_C3_chain_precedence_cannot_name_an_item_outside_the_evidence():
    hidden = xc.instrument_ref("registration-3", "hr/salary-review.txt", "e" * 64) + "#p"
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(F, chain=(dataclasses.replace(F.chain[0], precedence=hidden),))


def test_C4_line_annotation_must_cite_evidence_from_the_passage_document():
    """Passage p3 is the MSA order form (SCOPE_A, registration-1); the annotation cites the variation's change."""
    p3 = Passage("p3", gf.SCOPE_A, "registration-1", gf.SHA_MSA, gf._q("ORDER FORM Warranty 24 months"))
    with pytest.raises(ResolvedFactError):
        ResolvedContext(gf.SNAPSHOT, gf.AS_OF, gf.READER, (p3,),
                        (LineAnnotation("p3:L9", "p3", gf.WARRANTY.ref, gf.VAR_36, FactStatus.IN_FORCE),), (F,))


def test_C5_chain_step_outside_reader_scope_is_refused():   # sanity (expected to pass)
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(F, chain=(dataclasses.replace(F.chain[0], spans=(gf.SCOPE_A, gf.SCOPE_C)),))


def test_C6_check_edge_refuses_a_reversed_edge():
    inst = Node(gf.VARIATION, "x-contracts.instrument.amendment", gf.SCOPE_B, gf.T0)
    fam = Node(gf.FAMILY, "x-contracts.family", gf.SCOPE_B, gf.T0)
    prov = Provenance("registration-2", gf.SHA_VAR, "rcv1:" + "b" * 64, EvidenceSpan.of_quote("l1", "q"),
                      Extractor(ExtractorKind.RULE, "x", "1"), "1", gf.T0, gf.SCOPE_B)
    reversed_edge = Edge(xc.INSTRUMENT_OF, fam.ref, inst.ref, prov)      # family -> instrument: wrong direction
    with pytest.raises(xc.XContractsError):
        xc.check_edge(reversed_edge, inst, fam)


# ================================================================================ (D) identity / cross-version
def test_D1_re_extraction_with_a_corrected_value_is_refused_whole_batch():   # documents behaviour
    s = session(reg="re-extract")
    p = InMemoryGraphProvider()
    p.open_scope(s)
    a = Node("a1", "entity", s.ref, gf.T0, value=parse_money("USD 13,600"))
    commit(p, s, [a])
    fixed = Node("a1", "entity", s.ref, gf.T0, value=parse_money("USD 13,600.00"))   # only raw differs
    other = Node("unrelated", "entity", s.ref, gf.T0)
    with pytest.raises(Exception):
        commit(p, s, [fixed, other])
    assert p.get_node(s, "unrelated") is None     # the whole batch is lost, not just the changed node


def _run_old(code: str) -> str:
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")}
    out = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {V0318!r})\n" + code],
                         capture_output=True, text=True, env=env, check=False)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


@pytest.mark.skipif(not V0318, reason="RC_V0318 not set")
def test_D2_v0318_store_opens_and_unvalued_snapshot_is_unchanged(tmp_path):
    d = tmp_path / "g"
    snap_old = _run_old(textwrap.dedent(f"""
        from runtime_contracts.graph.sqlite_provider import SqliteGraphProvider
        from runtime_contracts.testing.graph_conformance import session, node, edge, commit
        s = session(reg="old"); p = SqliteGraphProvider({str(d)!r}); p.open_scope(s)
        commit(p, s, [node(s, "a"), node(s, "b")], [edge(s, "core.depends_on", "a", "b")])
        print(p.snapshot_id(s))"""))
    s = session(reg="old")
    p = SqliteGraphProvider(d)
    p.open_scope(s)
    assert p.snapshot_id(s) == snap_old
    # and back: v0.3.18 opens the store after v0.3.19 added node_values
    assert _run_old(textwrap.dedent(f"""
        from runtime_contracts.graph.sqlite_provider import SqliteGraphProvider
        from runtime_contracts.testing.graph_conformance import session
        s = session(reg="old"); p = SqliteGraphProvider({str(d)!r}); p.open_scope(s); print(p.snapshot_id(s))""")) \
        == snap_old


@pytest.mark.skipif(not V0318, reason="RC_V0318 not set")
def test_D3_old_writer_expire_leaves_an_orphan_value_that_attaches_to_a_new_node(tmp_path):
    """v0.3.19 stores a valued node in a user_memory scope; v0.3.18 expires it (deletes nodes, not node_values);
    v0.3.19 then records a node with the same ref and NO value, and reads back the stale value."""
    d = tmp_path / "g"
    clock = FakeClock()
    s = memory(owner="alice", days=1)
    p = SqliteGraphProvider(d, clock=clock.now)
    p.open_scope(s)
    commit(p, s, [Node("fee", "entity", s.ref, gf.T0, value=parse_money("USD 9,000"))])
    p.close() if hasattr(p, "close") else None
    _run_old(textwrap.dedent(f"""
        from datetime import datetime, timezone
        from runtime_contracts.graph.sqlite_provider import SqliteGraphProvider
        from runtime_contracts.testing.graph_conformance import memory
        s = memory(owner="alice", days=1)
        p = SqliteGraphProvider({str(d)!r}, clock=lambda: datetime(2026, 1, 5, tzinfo=timezone.utc))
        p.open_scope(s); print(p.expire(s).status)"""))
    clock.advance(5 * 86400)
    p2 = SqliteGraphProvider(d, clock=clock.now)
    p2.open_scope(s)
    commit(p2, s, [Node("fee", "entity", s.ref, clock.iso())])        # no value
    got = p2.get_node(s, "fee")
    assert got is not None and got.value is None, f"stale value resurfaced: {got.value}"


def test_B9_lines_of_an_incomplete_slot_are_withheld_whatever_the_item_label():
    """RENDERING: incomplete shows no lines. An incomplete fact whose evidence item is labelled not_stated is accepted,
    and withheld_lines() (which keys on the annotation status) then does not withhold the line."""
    I = FACTS["incomplete"]
    ev = (dataclasses.replace(I.evidence[0], status=FactStatus.NOT_STATED),)
    p1 = Passage("p1", gf.SCOPE_A, "registration-1", gf.SHA_MSA, gf._q("4.2 VOLUME DISCOUNT: 3 per cent"))
    try:
        fact = dataclasses.replace(I, evidence=ev)
        ctx = ResolvedContext(gf.SNAPSHOT, gf.AS_OF, gf.READER, (p1,),
                              (LineAnnotation("p1:L12", "p1", gf.DISCOUNT.ref, f"{gf.MSA}#4.2#a1",
                                              FactStatus.NOT_STATED),), (fact,))
    except ResolvedFactError:
        return
    assert ("p1", "p1:L12") in ctx.withheld_lines()
