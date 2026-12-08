"""Single-rule tests for the wire records and the consumer validator: length limits, type guards, normalisation, the
round-trip of optional members, and the reason classes ``present`` gives. Each pins one rule the answer-level pack cannot
isolate (the pack never sends a field one character over its limit, for instance), so a mutant that weakens only that rule
fails here."""
from __future__ import annotations

import copy
import dataclasses

import pytest

from golden.conformance import build as b
from golden.conformance import fixtures as fx
from runtime_contracts.graph import resolved as rs
from runtime_contracts.graph.analysis import AnalysisError, AnalysisReason, DocumentAnalysis, FactAnalysis, HumanConfirmation
from runtime_contracts.graph.decision import (ContradictoryDecision, DecisionConfirmationMismatch, DecisionEntry,
                                              DecisionError, FactDecision, IncompleteInputs, ResolutionInputs,
                                              check_decision, decide, presentable_value, resolution_version)
from runtime_contracts.graph.errors import GraphContractError
from runtime_contracts.graph.resolved import (Admitted, Alternative, ChainStep, Derivation, EvidenceText, Passage,
                                              ResolutionBasis, ResolvedContext, ResolvedFact, ResolvedFactError, SlotRef)
from runtime_contracts.graph.validate_resolved import present

V = b.VERIFIER
REFUSED = (GraphContractError, ResolvedFactError, AnalysisError, DecisionError)


def _fact(name="in_force_later_effective"):
    return b.base_facts()[name]


def _decision(f, **inputs_kw):
    i = b.inputs_of(f)
    return decide(f, dataclasses.replace(i, **inputs_kw) if inputs_kw else i)


def _confirmation():
    f = ResolvedFact.from_dict(fx.fact(fx._confirmed_response(), fx.W))
    return next(e.confirmation for e in f.evidence if e.confirmation is not None)


def _limit(make, n):
    """``make`` accepts a string of ``n`` characters and refuses one of ``n + 1``."""
    make("x" * n)
    with pytest.raises(REFUSED):
        make("x" * (n + 1))


# ---------------------------------------------------------------------------------------------- length limits
def test_document_analysis_length_limits():
    d = _fact().analysis.documents[0]
    _limit(lambda s: dataclasses.replace(d, source_version=s), 200)
    _limit(lambda s: dataclasses.replace(d, detail=s), 500)


def test_fact_analysis_verifier_length_limit():
    a = _fact().analysis
    _limit(lambda s: dataclasses.replace(a, verifier_version=s), 100)


@pytest.mark.parametrize("field,n", [("person", 200), ("verifier_version", 100), ("approval_ref", 500),
                                     ("signature_ref", 500)])
def test_confirmation_length_limits(field, n):
    c = _confirmation()
    _limit(lambda s: dataclasses.replace(c, **{field: s}), n)


def test_confirmation_document_length_limit():
    c = _confirmation()
    _limit(lambda s: dataclasses.replace(c, documents=(s,)), 200)


def test_decision_as_of_length_limit():
    d = _decision(_fact())

    def make(s):
        rv = resolution_version(d.contract_version, d.fact_ref, s, d.snapshot_id, d.inputs)
        return FactDecision(d.contract_version, d.fact_ref, s, d.snapshot_id, rv, d.inputs, d.status, d.analysis_complete,
                            d.value, d.reasons)
    make("2024-01-01")
    with pytest.raises(REFUSED):
        make("2024-01-011")


@pytest.mark.parametrize("field", ["extractor_version", "linker_version", "verifier_version"])
def test_resolution_inputs_version_length_limits(field):
    i = b.inputs_of(_fact())
    _limit(lambda s: dataclasses.replace(i, **{field: s}), 200)


def test_resolution_inputs_list_item_length_limit():
    i = b.inputs_of(_fact())
    _limit(lambda s: dataclasses.replace(i, documents=(s,)), 200)


def test_passage_source_version_length_limit():
    p = ResolvedContext.from_dict(b.base_response()["context"]).passages[0]
    _limit(lambda s: dataclasses.replace(p, source_version=s), 200)


def test_evidence_source_version_length_limit():
    """A registered item's ref names its document version, so a reference that is not registered is used."""
    e = _fact().evidence[0]
    plain = dataclasses.replace(e, ref="doc-1#p")
    _limit(lambda s: dataclasses.replace(plain, source_version=s), 200)


def test_basis_detail_length_limit():
    _limit(lambda s: ResolutionBasis(rs.BasisKind(list(rs.BasisKind)[0].value), "", s), 500)


def test_slot_label_and_term_length_limits():
    s = _fact().slot
    _limit(lambda x: dataclasses.replace(s, label=x), 500)
    _limit(lambda x: dataclasses.replace(s, term=x), 500)


def test_context_gap_rules():
    """A gap is free text of at most 500 characters; a plain one is kept."""
    ctx = b.base_response()["context"]
    for g in ("the schedule", "x" * 500):
        w = copy.deepcopy(ctx)
        w["gaps"] = [g]
        assert ResolvedContext.from_dict(w).gaps == (g,)
    w = copy.deepcopy(ctx)
    w["gaps"] = ["x" * 501]
    with pytest.raises(REFUSED):
        ResolvedContext.from_dict(w)


def test_present_reads_a_plain_gap():
    r = b.base_response()
    r["context"]["gaps"] = ["the schedule was read in part"]
    p = present(r, verifier_version=V)
    assert p.withheld_all is None and p.value(fx.W) is not None


# ---------------------------------------------------------------------------------------------- type guards
def test_document_analysis_counts_are_non_negative_integers():
    d = _fact().analysis.documents[0]
    dataclasses.replace(d, unresolved_candidates=0)
    for bad in (True, 1.5, -1):
        with pytest.raises(AnalysisError):
            dataclasses.replace(d, unresolved_candidates=bad)


def test_fact_analysis_documents_are_document_analyses():
    a = _fact().analysis
    with pytest.raises(AnalysisError):
        dataclasses.replace(a, documents=("not an analysis",))


def test_decision_entry_resolution_version_is_hex():
    e = _decision(_fact()).citations[0]
    with pytest.raises(DecisionError):
        dataclasses.replace(e, resolution_version="z" * 64)


def test_decision_lists_hold_entries_of_their_own_kind():
    d = _decision(_fact("conflicted"))
    assert d.candidates
    with pytest.raises(DecisionError):
        dataclasses.replace(d, citations=d.citations + d.candidates[:1])


def test_a_confirmation_binding_listed_twice_is_a_mismatch():
    f = ResolvedFact.from_dict(fx.fact(fx._confirmed_response(), fx.W))
    d = _decision(f)
    assert d.confirmations
    c = d.confirmations[0]
    twin = dataclasses.replace(c, label="in_force" if c.label != "in_force" else "confirmed")
    with pytest.raises(DecisionConfirmationMismatch):
        dataclasses.replace(d, confirmations=d.confirmations + (twin,))


def test_single_refs_are_read_as_one_ref():
    v = _fact().value
    assert Alternative("doc-1#p", rs.BasisKind(list(rs.BasisKind)[0].value), v).refs == ("doc-1#p",)
    st = _fact().chain[0]
    assert dataclasses.replace(st, spans=st.spans[0]).spans == (st.spans[0],)


def test_chain_step_spans_are_scope_refs():
    st = _fact().chain[0]
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(st, spans=(st.spans[0], "registration-1"))


def test_evidence_and_passage_spans_are_typed():
    e = _fact().evidence[0]
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(e, span="a span")
    p = ResolvedContext.from_dict(b.base_response()["context"]).passages[0]
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(p, span="a span")


def test_evidence_text_offsets_and_characters():
    EvidenceText(0, 3, "abc")
    EvidenceText(rs.MAX_DOCUMENT_OFFSET - 3, rs.MAX_DOCUMENT_OFFSET, "abc")
    EvidenceText(0, 5, "a\tb\nc")
    with pytest.raises(ResolvedFactError):
        EvidenceText(0, 3, "a\x07b")
    EvidenceText(0, rs.MAX_EVIDENCE_TEXT, "x" * rs.MAX_EVIDENCE_TEXT)
    with pytest.raises(ResolvedFactError):
        EvidenceText(0, rs.MAX_EVIDENCE_TEXT + 1, "x" * (rs.MAX_EVIDENCE_TEXT + 1))


# ---------------------------------------------------------------------------------------------- optional members round-trip
def test_detail_members_round_trip():
    d = _fact().analysis.documents[0]
    with_detail = dataclasses.replace(d, detail="read in part")
    assert with_detail.to_dict()["detail"] == "read in part"
    assert DocumentAnalysis.from_dict(with_detail.to_dict()) == with_detail
    basis = ResolutionBasis(rs.BasisKind(list(rs.BasisKind)[0].value), "", "the later instrument prevails")
    assert basis.to_dict()["detail"] == "the later instrument prevails"
    assert ResolutionBasis.from_dict(basis.to_dict()) == basis


# ---------------------------------------------------------------------------------------------- context records
def test_a_line_annotation_listed_twice_is_refused():
    w = copy.deepcopy(b.base_response()["context"])
    w["line_annotations"].append(copy.deepcopy(w["line_annotations"][0]))
    with pytest.raises(REFUSED):
        ResolvedContext.from_dict(w)


@pytest.mark.parametrize("field", ["detail", "path"])
def test_every_context_analysis_free_text_is_checked(field):
    """A number word in the first listed document's detail or path is refused, not only in the last one's."""
    w = copy.deepcopy(b.base_response()["context"])
    w["analysis"][0][field] = "clause four"
    with pytest.raises(REFUSED):
        ResolvedContext.from_dict(w)


# ---------------------------------------------------------------------------------------------- helpers
def test_tuple_wraps_a_single_record():
    p = ResolvedContext.from_dict(b.base_response()["context"]).passages[0]
    assert rs._tuple(p, Passage, "passages") == (p,)


def test_admitted_of_bound_needs_text():
    e = next(x for x in _fact().evidence if rs.admissible(x, bound=True))
    bare = dataclasses.replace(e, text=None)
    assert rs.admissible(bare, bound=False)
    assert tuple(Admitted.of([bare], bound=True)) == ()
    assert tuple(Admitted.of([bare], bound=False)) == (bare,)


def test_carries_figure_and_invisible_characters():
    assert rs.carries_figure("a​b")
    assert not rs.carries_figure("a\tb")


def test_digit_free_spells_nine():
    assert rs.digit_free("9") == "qj" and rs.digit_spelled("qj") == "9"


def test_latin_reads_homoglyphs_only_as_plain_letters():
    assert rs._latin("й") == "й"        # a Cyrillic letter whose stripped form is not ASCII stays as it is
    assert rs._latin("é") == "e"


def test_states_change_reads_the_text():
    import types
    e = next(x for x in _fact().evidence if x.value is not None and x.text is not None and x.kind is not rs.EvidenceKind.CHANGE)
    worded = types.SimpleNamespace(kind=e.kind, value=e.value, text=types.SimpleNamespace(text="the period is amended to " + e.text.text))
    assert rs.CHANGE_WORDING.search(worded.text.text)
    assert rs.states_change(worded)
    plain = types.SimpleNamespace(kind=e.kind, value=e.value, text=types.SimpleNamespace(text="the fee is payable"))
    assert not rs.CHANGE_WORDING.search(plain.text.text) and not rs.states_change(plain)


# ---------------------------------------------------------------------------------------------- decisions
def test_check_decision_needs_an_analysis_only_document_in_the_inputs():
    """A document the fact's analysis lists (and its evidence does not) must be among the decision's inputs."""
    from golden import graph_facts as gf
    g = b.analysed(gf.facts()["conflicted"], extra_docs=(DocumentAnalysis("registration-1", "e" * 64, "", (AnalysisReason.TRUNCATED,)),))
    extra = {x.source_version for x in g.analysis.documents} - {x.source_version for x in g.evidence}
    assert extra
    i = b.inputs_of(g)
    check_decision(decide(g, i), g)
    short = dataclasses.replace(i, documents=tuple(x for x in i.documents if x not in extra))
    with pytest.raises(IncompleteInputs):
        check_decision(decide(g, short), g)


def test_presentable_value_withholds_for_an_object_that_is_not_a_fact():
    d = _decision(_fact())
    assert presentable_value(d, object(), verifier_version=V) is None


def _with_input_document(complete):
    r = b.base_response()
    extra = "e" * 64
    r["context"]["analysis"].append({"source_id": "registration-1", "source_version": extra,
                                     "reasons": [] if complete else ["truncated"], "complete": complete})
    f = ResolvedFact.from_dict(fx.fact(r, fx.W))
    d = decide(f, dataclasses.replace(b.inputs_of(f), documents=tuple(sorted({*b.inputs_of(f).documents, extra}))))
    r["decisions"][b.decision_index(r, fx.W)] = d.to_dict()
    return present(r, verifier_version=V)


def test_a_partly_analysed_input_document_unrelated_to_the_fact_withholds_nothing():
    """An input document outside the fact's analysis, evidence and chain that the context analysed only in part changes no
    slot of this fact: the fact is presented, as it is when that document is analysed in full (per-slot partial rule)."""
    assert _with_input_document(True).value(fx.W) is not None
    assert _with_input_document(False).value(fx.W) is not None


# ---------------------------------------------------------------------------------------------- further single rules
def test_document_analysis_counts_need_integers_with_their_reason():
    d = dataclasses.replace(_fact().analysis.documents[0], reasons=(AnalysisReason.UNREAD_CANDIDATES,))
    assert dataclasses.replace(d, unresolved_candidates=1).unresolved_candidates == 1
    for bad in (True, 1.5):
        with pytest.raises(AnalysisError):
            dataclasses.replace(d, unresolved_candidates=bad)


def test_fact_analysis_documents_are_kept_sorted():
    a = _fact().analysis
    assert len(a.documents) > 1
    again = dataclasses.replace(a, documents=list(reversed(a.documents)))
    assert again.documents == a.documents and isinstance(again.documents, tuple)


def test_a_confirmation_without_relation_has_no_relation_member():
    c = dataclasses.replace(_confirmation(), relation=None)
    assert "relation" not in c.to_dict()


def test_a_registered_item_lives_in_its_own_registration_folder():
    from golden import graph_facts as gf
    e = next(x for x in _fact().evidence if x.ref.startswith("reg:registration-1/"))
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(e, scope=gf.SCOPE_B)


def test_context_analysis_covers_a_passage_only_document():
    w = copy.deepcopy(b.base_response()["context"])
    p = copy.deepcopy(w["passages"][0])
    p["id"], p["source_version"] = "p-extra", "e" * 64
    w["passages"].append(p)
    with pytest.raises(REFUSED):
        ResolvedContext.from_dict(w)
    w["analysis"].append({"source_id": p["source_id"], "source_version": "e" * 64, "reasons": [], "complete": True})
    ResolvedContext.from_dict(w)


def test_an_unbound_entry_first_drops_only_itself():
    r = b.base_response()
    d = r["decisions"][b.decision_index(r, fx.W)]
    stray = copy.deepcopy(d["citations"][0])
    stray.pop("resolution_version")
    d["citations"].insert(0, stray)
    assert present(r, verifier_version=V).value(fx.W) is not None


def test_a_malformed_line_first_does_not_hide_the_lines_after_it():
    """A line annotation that cannot be read is dropped; a mislabelled one after it still withholds its fact."""
    r = b.base_response()
    anns = r["context"]["line_annotations"]
    bad = copy.deepcopy(next(a for a in anns if a["slot"] == fx.W and a["status"] == "in_force"))
    bad["status"] = "superseded"
    anns.insert(0, {"line_id": 5})
    anns.append(bad)
    v = present(r, verifier_version=V).facts[fx.W]
    assert not v.presentable and "contradictory_status" in v.reasons


def test_derivation_reads_a_single_input_and_its_rounding():
    v = _fact().value
    d = Derivation("relative/v1", "doc-1#p", v)
    assert d.inputs == ("doc-1#p",)
    w = Derivation("relative/v1", ("doc-1#p", "doc-2#q"), v).to_dict()
    w["rounding"] = "half-up"
    with pytest.raises(ResolvedFactError):
        Derivation.from_dict(w)


def test_latin_keeps_every_letter_of_a_ligature_skeleton():
    assert rs._latin("æ") == "ae"


def test_value_after_keeps_a_negative_result_on_a_signed_slot():
    from golden import graph_facts as gf
    from runtime_contracts.graph.resolved import EvidenceKind, EvidenceRole, FactStatus, VerificationState
    from runtime_contracts.graph.typed_value import TypedValue, parse_money
    base_ref, change_ref = f"{gf.MSA}#3.4#a1", f"{gf.VARIATION}#7#c1"
    delta = TypedValue.from_dict({**parse_money("USD 1,000").to_dict(), "amount_minor": -100000, "raw": "minus USD 1,000"})
    items = Admitted.of([
        gf.item(base_ref, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE, value=parse_money("USD 500"),
                superseded_by=change_ref),
        gf.item(change_ref, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B, value=delta,
                effective_from="2023-02-01")], bound=False)
    chain = (ChainStep(change_ref, "relative", VerificationState.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B), "2023-02-01"),)
    assert rs.value_after(chain, 0, items, signed=True).amount_minor == -50000
    assert rs.value_after(chain, 0, items, signed=False) is None


def test_signing_order_incomplete_is_its_own_reason():
    """A change whose document carries no signing date cannot be ordered: contradictory_status with the reason
    signing_order_incomplete, for that fact only."""
    from golden.conformance import runner
    case = next(c for c in runner.cases(runner.load(runner.FIXTURES)) if c.id == "positive.lifecycle.retro")
    r = copy.deepcopy(case.response)
    k = next(i for i, f in enumerate(r["context"]["facts"]) if f["slot"]["key"] == "support term")
    for e in r["context"]["facts"][k]["evidence"]:
        if e["source_version"] == "b" * 64:
            e.pop("signed", None)
    p = present(r, verifier_version=V)
    ref = b.fact_ref_of(r["context"]["facts"][k])
    assert p.facts[ref].reasons == ("contradictory_status", "signing_order_incomplete")
    assert not p.facts[ref].presentable
    assert p.value(fx.W) is not None
