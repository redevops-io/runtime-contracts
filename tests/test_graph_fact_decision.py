"""``FactDecision`` and the response envelope: one validated decision per fact; a consumer presents a figure as current only
when the decision says so; failures withhold the whole response (envelope), one fact (fact-level) or one slot (duplicates)."""
from __future__ import annotations

import copy
import dataclasses
import json

import pytest

from golden import graph_facts as gf
from runtime_contracts.graph.analysis import DocumentAnalysis, FactAnalysis
from runtime_contracts.graph.decision import (CONTRACT_VERSION, DecisionEntry, DecisionError, FactDecision, ResolutionInputs,
                                              UnsupportedContractVersion, check_decision, decide, presentable_value)
from runtime_contracts.graph.resolved import VALUE_STATUSES, ResolvedContext, SlotRef
from runtime_contracts.graph.typed_value import TypedValue
from runtime_contracts.graph.validate_resolved import REASON_CLASSES, entry_is_bound, response
from runtime_contracts.graph.validate_resolved import present as _present

VER = "verifier-2"


def present(w):
    return _present(w, verifier_version=VER)
AT = "2026-12-06T22:00:00Z"
GOLDEN = json.loads(gf.PATH.read_text())


def analysed(f, *reasons):
    keys = sorted({(e.source_id, e.source_version) for e in f.evidence})
    f = gf.bind(f)
    return dataclasses.replace(f, analysis=FactAnalysis(tuple(DocumentAnalysis(s, v) for s, v in keys), tuple(reasons), VER, AT))


def inputs_of(f, confirmations=()):
    return ResolutionInputs(tuple(sorted({e.source_version for e in f.evidence})), "rules-qb", "linker-qb", VER, confirmations)


def context():
    ctx = ResolvedContext.from_dict(GOLDEN["context"]["wire"])
    facts = tuple(analysed(f) if f.status in VALUE_STATUSES else analysed(f, *(["truncated"] if f.status.value == "incomplete"
                                                                                  else [])) for f in ctx.facts)
    cited = sorted({(e.source_id, e.source_version) for f in facts for e in f.evidence} |
                   {(p.source_id, p.source_version) for p in ctx.passages})
    return dataclasses.replace(ctx, facts=facts, analysis=tuple(DocumentAnalysis(s, v) for s, v in cited))


def wire():
    ctx = context()
    return response(ctx, [decide(f, inputs_of(f)) for f in ctx.facts])


def test_a_decision_is_presentable_only_on_a_value_status_with_a_complete_analysis():
    for f in context().facts:
        d = decide(f, inputs_of(f))
        assert d.presentable_current == (f.status in VALUE_STATUSES)
        assert (presentable_value(d, f, verifier_version=VER) is not None) == d.presentable_current
        assert presentable_value(d, f, verifier_version="verifier-0-known-bad") is None
        check_decision(d, f)
        assert FactDecision.from_dict(d.to_dict()) == d
    v1 = gf.facts()["in_force_later_effective"]
    d = decide(v1, inputs_of(v1))
    assert not d.presentable_current and "unsupported_version" in d.reasons and presentable_value(d, v1, verifier_version=VER) is None
    assert not v1.presents_value_as_current and all(h.label == "not_currently_applicable" for h in d.history)
    assert not any(h.ref == c.ref for h in d.history for c in v1.evidence if c.role.value == "controlling")
    assert presentable_value(None, v1, verifier_version=VER) is None


def test_presentable_current_is_derived_never_set():
    f = analysed(gf.facts()["in_force_later_effective"])
    w = decide(f, inputs_of(f)).to_dict()
    for k, v in (("presentable_current", False), ("analysis_complete", False), ("status", "unresolved")):
        bad = copy.deepcopy(w)
        bad[k] = v
        with pytest.raises(DecisionError):
            FactDecision.from_dict(bad)
    i = analysed(gf.facts()["incomplete"], "truncated")
    w2 = decide(i, inputs_of(i)).to_dict()
    w2["presentable_current"] = True
    w2["value"] = f.value.to_dict()
    with pytest.raises(DecisionError):
        FactDecision.from_dict(w2)


def test_an_unsupported_contract_version_fails_closed():
    f = analysed(gf.facts()["in_force_later_effective"])
    with pytest.raises(UnsupportedContractVersion):
        decide(f, inputs_of(f), contract_version="aos.resolution-contract/0")
    w = wire()
    for cv in ("aos.resolution-contract/2", None, ""):
        bad = copy.deepcopy(w)
        bad["contract_version"] = cv
        p = present(bad)
        assert p.withheld_all == "unsupported_version" and p.value(w["decisions"][0]["fact_ref"]) is None
    bad = copy.deepcopy(w)
    bad["decisions"][0]["contract_version"] = "aos.resolution-contract/9"
    p = present(bad)
    assert p.withheld_all is None and p.facts[bad["decisions"][0]["fact_ref"]].reasons[0] == "unsupported_version"


def test_the_resolution_version_covers_every_input():
    f = analysed(gf.facts()["in_force_later_effective"])
    base = decide(f, inputs_of(f)).resolution_version
    variants = [dataclasses.replace(inputs_of(f), documents=(*inputs_of(f).documents, "f" * 64)),
                dataclasses.replace(inputs_of(f), extractor_version="rules-qc"),
                dataclasses.replace(inputs_of(f), linker_version="linker-qc"),
                dataclasses.replace(inputs_of(f), verifier_version="verifier-3")]
    assert len({base, *(decide(f, i).resolution_version for i in variants)}) == 5
    w = decide(f, inputs_of(f)).to_dict()
    w["inputs"]["linker_version"] = "linker-qj"
    with pytest.raises(DecisionError, match="does not follow"):
        FactDecision.from_dict(w)


def test_every_entry_is_bound_to_its_fact_and_resolution():
    f = analysed(gf.facts()["in_force_later_effective"])
    d = decide(f, inputs_of(f))
    for e in (*d.citations, *d.candidates, *d.history):
        assert (e.fact_ref, e.resolution_version) == (d.fact_ref, d.resolution_version)
        assert entry_is_bound(e.to_dict(), d)
    other = DecisionEntry("fam:x#slot:y", d.resolution_version, "citation", "r", "in_force")
    d2 = dataclasses.replace(d, citations=(*d.citations, other))          # unbound: dropped, not the fact's
    assert d2.citations == d.citations and d2.unbound_entries == 1
    loose = {**d.citations[0].to_dict(), "resolution_version": "0" * 64}
    assert not entry_is_bound(loose, d) and not entry_is_bound({k: v for k, v in loose.items() if k != "fact_ref"}, d)
    assert all(h.label == "not_currently_applicable" for h in d.history) and d.history


def test_granularity_envelope_fact_and_slot():
    w = wire()
    ok = present(w)
    shown = {k for k, v in ok.facts.items() if v.presentable}
    assert ok.withheld_all is None and shown
    # an unparsable context analysis withholds everything
    bad = copy.deepcopy(w)
    bad["context"]["analysis"][0]["reasons"] = "timeout"
    assert present(bad).withheld_all == "malformed"
    # a malformed fact withholds that fact only
    victim = sorted(shown)[0]
    bad = copy.deepcopy(w)
    fw = next(x for x in bad["context"]["facts"] if SlotRef.from_dict(x["slot"]).ref == victim)
    fw["analysis"]["complete"] = False
    p = present(bad)
    assert p.withheld_all is None and not p.facts[victim].presentable
    assert {k for k, v in p.facts.items() if v.presentable} == shown - {victim}
    # a missing decision withholds that fact
    bad = copy.deepcopy(w)
    bad["decisions"] = [d for d in bad["decisions"] if d["fact_ref"] != victim]
    assert not present(bad).facts[victim].presentable
    # duplicates withhold that slot only
    bad = copy.deepcopy(w)
    bad["decisions"].append(copy.deepcopy(next(d for d in bad["decisions"] if d["fact_ref"] == victim)))
    p = present(bad)
    assert p.facts[victim].reasons[0] == "duplicate_slot" and \
        {k for k, v in p.facts.items() if v.presentable} == shown - {victim}
    # a decision contradicting its fact (another value) withholds that fact
    bad = copy.deepcopy(w)
    dw = next(d for d in bad["decisions"] if d["fact_ref"] == victim)
    dw["status"] = "unresolved"
    assert not present(bad).facts[victim].presentable


def test_a_fact_complete_over_a_document_the_context_lists_as_partial_is_withheld():
    w = wire()
    victim = next(k for k, v in present(w).facts.items() if v.presentable)
    bad = copy.deepcopy(w)
    fw = next(x for x in bad["context"]["facts"] if SlotRef.from_dict(x["slot"]).ref == victim)
    sv = fw["evidence"][0]["source_version"]
    for a in bad["context"]["analysis"]:
        if a["source_version"] == sv:
            a["reasons"], a["complete"] = ["timeout"], False
    p = present(bad)
    assert not p.facts[victim].presentable and "contradictory_status" in p.facts[victim].reasons


def test_reason_classes_are_the_agreed_vocabulary():
    assert REASON_CLASSES == ("malformed", "unsupported_version", "contradictory_status", "duplicate_slot",
                              "stale_confirmation", "confirmation_mismatch", "conflict")
    p = present(wire())
    conflicted = [v for v in p.facts.values() if v.decision is not None and v.decision.status == "conflicted"]
    assert all("conflict" in v.reasons and not v.presentable for v in conflicted)


def test_a_v1_answer_without_decisions_is_withheld():
    ctx = ResolvedContext.from_dict(GOLDEN["context"]["wire"])
    w = {"schema": "aos.resolution-response/v1", "contract_version": CONTRACT_VERSION, "context": ctx.to_dict(), "decisions": []}
    assert present(w).withheld_all == "malformed"
    assert present(GOLDEN["context"]["wire"]).withheld_all == "malformed"


# ============================================================================================== conformance gaps G1-G8
F_REF = gf.facts()["in_force_later_effective"].slot.ref


def _fact_wire(w, ref):
    return next(x for x in w["context"]["facts"] if SlotRef.from_dict(x["slot"]).ref == ref)


def _decision_wire(w, ref):
    return next(x for x in w["decisions"] if x["fact_ref"] == ref)


def _replace_fact(w, f):
    i = next(i for i, x in enumerate(w["context"]["facts"]) if SlotRef.from_dict(x["slot"]).ref == f.slot.ref)
    w["context"]["facts"][i] = f.to_dict()
    j = next(i for i, x in enumerate(w["decisions"]) if x["fact_ref"] == f.slot.ref)
    w["decisions"][j] = decide(f, inputs_of(f)).to_dict()


def _shown(w):
    return present(w).facts[F_REF]


def test_G1_the_value_is_compared_in_full_and_the_facts_own_value_is_presented():
    w = wire()
    assert _shown(w).presentable and _shown(w).value.raw == "36 months"
    bad = copy.deepcopy(w)
    _decision_wire(bad, F_REF)["value"]["raw"] = "99 months"
    assert not _shown(bad).presentable and _shown(bad).value is None
    f = analysed(gf.facts()["in_force_later_effective"])
    d = decide(f, inputs_of(f))
    assert presentable_value(d, f, verifier_version=VER) is f.value
    assert presentable_value(d, None, verifier_version=VER) is None          # H1: no decision-only path
    forged = dataclasses.replace(d, value=TypedValue.from_dict({**f.value.to_dict(), "raw": "99 months"}))
    assert presentable_value(forged, f, verifier_version=VER) is None


def test_G2_a_citation_label_is_its_evidence_status():
    bad = copy.deepcopy(wire())
    for c in _decision_wire(bad, F_REF)["citations"]:
        if c["ref"] == gf.BASE_24:
            c["label"] = "in_force"
    assert not _shown(bad).presentable


def test_G3_candidate_and_history_values_are_their_evidence_values():
    bad = copy.deepcopy(wire())
    d = _decision_wire(bad, F_REF)
    d["history"][0]["value"] = d["value"]
    assert not _shown(bad).presentable


@pytest.mark.parametrize("change", ["as_of", "reader_scope", "snapshot_id"])
def test_G4_G5_G6_a_fact_is_checked_against_its_context(change):
    from runtime_contracts.graph import x_contracts as xc
    f = analysed(gf.facts()["in_force_later_effective"])
    g = {"as_of": dataclasses.replace(f, as_of="2025-06-01"),
         "reader_scope": dataclasses.replace(f, reader_scope=xc.ReaderScope((gf.SCOPE_A, gf.SCOPE_B, gf.SCOPE_C))),
         "snapshot_id": dataclasses.replace(f, snapshot_id="rcv1:" + "6" * 64)}[change]
    bad = copy.deepcopy(wire())
    _replace_fact(bad, g)
    v = _shown(bad)
    assert not v.presentable and v.reasons[0] == "contradictory_status"
    others = {k for k, x in present(bad).facts.items() if x.presentable}
    assert others == {k for k, x in present(wire()).facts.items() if x.presentable} - {F_REF}


def test_G7_quoted_lines_are_validated_and_a_bad_label_withholds_its_fact():
    bad = copy.deepcopy(wire())
    hit = [a for a in bad["context"]["line_annotations"] if a["ref"] == gf.BASE_24]
    assert hit
    for a in hit:
        a["status"] = "in_force"
    assert not _shown(bad).presentable
    bad = copy.deepcopy(wire())
    bad["context"]["passages"] = 5
    assert present(bad).withheld_all == "malformed"
    bad = copy.deepcopy(wire())
    bad["context"]["line_annotations"].append({"junk": True})                # a malformed line is dropped
    assert _shown(bad).presentable


def test_G8_reasons_are_derived_from_the_fact():
    w = wire()
    ref = gf.facts()["incomplete"].slot.ref
    bad = copy.deepcopy(w)
    _decision_wire(bad, ref)["reasons"] = []
    assert present(bad).facts[ref].reasons[0] == "contradictory_status"


def test_an_unbound_entry_is_dropped_and_does_not_withhold_its_fact():
    for field_, val in (("fact_ref", "fam:other#slot:x"), ("resolution_version", "0" * 64)):
        bad = copy.deepcopy(wire())
        d = _decision_wire(bad, F_REF)
        d["citations"].append({**d["citations"][0], field_: val})
        assert _shown(bad).presentable
        d["candidates"].append({**d["citations"][0], "kind": "candidate", "label": "candidate", field_: val})
        assert _shown(bad).presentable
    bad = copy.deepcopy(wire())
    d = _decision_wire(bad, F_REF)
    d["citations"].append({k: v for k, v in d["citations"][0].items() if k != "fact_ref"})
    assert _shown(bad).presentable
    bad = copy.deepcopy(wire())
    _decision_wire(bad, F_REF)["fact_ref"] = "fam:other#slot:x"           # the decision's own identity: withheld
    assert not _shown(bad).presentable


@pytest.mark.parametrize("mutate", [
    lambda w: _fact_wire(w, F_REF)["evidence"].__setitem__(0, 5),
    lambda w: _fact_wire(w, F_REF).__setitem__("analysis", []),
    lambda w: _decision_wire(w, F_REF)["value"].__setitem__("amount", 5),
    lambda w: _decision_wire(w, F_REF).__setitem__("inputs", []),
    lambda w: _decision_wire(w, F_REF)["citations"].__setitem__(0, "x"),
])
def test_a_malformed_record_withholds_its_fact_only_and_never_crashes(mutate):
    bad = copy.deepcopy(wire())
    mutate(bad)
    p = present(bad)
    assert p.withheld_all is None and not p.facts[F_REF].presentable
    assert {k for k, x in p.facts.items() if x.presentable} == {k for k, x in present(wire()).facts.items() if x.presentable} - {F_REF}


# ============================================================================================== second review N1-N8
def test_N1_a_document_listed_twice_in_the_context_analysis_is_an_envelope_failure():
    w = copy.deepcopy(wire())
    sv = _fact_wire(w, F_REF)["evidence"][0]["source_version"]
    entry = next(a for a in w["context"]["analysis"] if a["source_version"] == sv)
    w["context"]["analysis"].insert(0, {**copy.deepcopy(entry), "reasons": ["timeout"], "complete": False})
    assert present(w).withheld_all == "malformed"
    with pytest.raises(Exception):
        ResolvedContext.from_dict(w["context"])


def test_N2_every_input_document_is_covered_by_an_analysis():
    f = context().fact(F_REF)
    inp = dataclasses.replace(inputs_of(f), documents=(*inputs_of(f).documents, "e" * 64))
    w = copy.deepcopy(wire())
    w["decisions"] = [decide(f, inp).to_dict() if d["fact_ref"] == F_REF else d for d in w["decisions"]]
    assert _shown(w).reasons[0] == "contradictory_status"
    w["context"]["analysis"].append({"source_id": "registration-2", "source_version": "e" * 64, "reasons": [], "complete": True})
    w["context"]["analysis"].sort(key=lambda x: (x["source_id"], x["source_version"]))
    assert _shown(w).presentable                                           # covered by the context: fine
    w["context"]["analysis"][[x["source_version"] for x in w["context"]["analysis"]].index("e" * 64)].update(
        reasons=["timeout"], complete=False)
    # covered, but partial: an input document the fact does not depend on (no evidence, chain, confirmation or analysis entry of
    # the fact names it) does not withhold it (coordinator decision 2026-12-08); a document with no analysis still does
    assert _shown(w).presentable
    w["context"]["analysis"] = [x for x in w["context"]["analysis"] if x["source_version"] != "e" * 64]
    assert _shown(w).reasons[0] == "contradictory_status"


def test_a_partial_family_document_withholds_only_the_facts_that_depend_on_it():
    """Conformance n.family_document_partial_in_context: every family document is an input of every decision; one family
    document (a notice no fact cites) is analysed only in part. The facts that do not depend on it present; the fact whose
    person's confirmation depended on it is withheld."""
    from tests.test_graph_fact_analysis import confirm
    notice = "9" * 64
    F = analysed(gf.facts()["in_force_later_effective"])
    docs = tuple(sorted({e.source_version for e in F.evidence} | {notice}))
    f, c = confirm(F, gf.VAR_36, verifier=VER, documents=docs,
                   analysis_docs=(*F.analysis.documents, DocumentAnalysis("registration-1", notice)))
    ctx = context()
    every = tuple(sorted({e.source_version for x in ctx.facts for e in x.evidence} | {notice}))
    facts = tuple(f if x.slot.ref == F_REF else x for x in ctx.facts)
    analysis = tuple(sorted((*ctx.analysis, DocumentAnalysis("registration-1", notice)), key=lambda x: x.key))
    w = response(dataclasses.replace(ctx, facts=facts, analysis=analysis),
                 [decide(x, dataclasses.replace(inputs_of(x), documents=every,
                                                confirmations=(c.binding,) if x.slot.ref == F_REF else ())) for x in facts])
    p0 = present(w)
    before = {k for k, x in p0.facts.items() if x.presentable}
    assert before and p0.facts[F_REF].reasons[0] != "contradictory_status"
    for x in w["context"]["analysis"]:
        if x["source_version"] == notice:
            x["reasons"], x["complete"] = ["timeout"], False
    p = present(w)
    assert {k for k, x in p.facts.items() if x.presentable} == before - {F_REF}   # unrelated facts stay presentable
    assert not p.facts[F_REF].presentable
    assert p.facts[F_REF].reasons[0] == "contradictory_status"
    # the same rule in ResolvedContext (one shared per-fact check)
    with pytest.raises(Exception, match="analysed in part"):
        dataclasses.replace(ctx, facts=facts, analysis=tuple(sorted((*ctx.analysis, DocumentAnalysis(
            "registration-1", notice, reasons=("timeout",))), key=lambda x: x.key)))



@pytest.mark.parametrize("change", ["drop_citations", "drop_history", "add_candidate", "duplicate", "unbind_all_but_one"])
def test_N3_entries_must_be_exactly_the_derived_ones(change):
    w = copy.deepcopy(wire())
    d = _decision_wire(w, F_REF)
    if change == "drop_citations":
        d["citations"] = [c for c in d["citations"] if c["label"] == "in_force"]
    elif change == "drop_history":
        d["history"] = []
    elif change == "add_candidate":
        d["candidates"].append({"fact_ref": F_REF, "resolution_version": d["resolution_version"], "kind": "candidate",
                                "ref": "invented#1", "label": "candidate", "value": {**d["value"], "raw": "777"}})
    elif change == "duplicate":
        d["citations"].append(copy.deepcopy(d["citations"][0]))
    else:
        for c in d["citations"]:
            if c["label"] != "in_force":
                c["resolution_version"] = "0" * 64                          # dropped as unbound: coverage incomplete
    v = _shown(w)
    assert not v.presentable and v.reasons[0] in ("contradictory_status", "malformed")


def test_N3_a_conflict_cannot_lose_a_side():
    c = analysed(gf.facts()["conflicted"])
    d = decide(c, inputs_of(c)).to_dict()
    d["candidates"] = d["candidates"][:1]
    with pytest.raises(DecisionError):
        check_decision(FactDecision.from_dict(d), c)


def test_N4_a_non_evidence_document_of_the_fact_is_checked_against_the_context():
    from tests.test_graph_fact_analysis import confirm
    F = analysed(gf.facts()["in_force_later_effective"])
    letter = DocumentAnalysis("registration-1", gf.SHA_LETTER)
    docs = tuple(sorted({e.source_version for e in F.evidence} | {gf.SHA_LETTER}))
    f, c = confirm(F, gf.VAR_36, verifier=VER, documents=docs, analysis_docs=(*F.analysis.documents, letter))
    ctx = context()
    bad = response(dataclasses.replace(ctx, facts=tuple(f if x.slot.ref == F_REF else x for x in ctx.facts),
                                       analysis=tuple(sorted((*(a for a in ctx.analysis if a.source_version != gf.SHA_LETTER),
                                                              DocumentAnalysis("registration-1", gf.SHA_LETTER)),
                                                             key=lambda x: x.key))),
                   [decide(x, dataclasses.replace(inputs_of(x), documents=docs, confirmations=(c.binding,)))
                    if x.slot.ref == F_REF else decide(x, inputs_of(x)) for x in ctx.facts if x.slot.ref != F_REF] +
                   [decide(f, dataclasses.replace(inputs_of(f), documents=docs, confirmations=(c.binding,)))])
    for a in bad["context"]["analysis"]:
        if a["source_version"] == gf.SHA_LETTER:
            a["reasons"], a["complete"] = ["timeout"], False
    assert _shown(bad).reasons[0] == "contradictory_status"


def test_G9_the_value_is_the_controlling_items_in_full():
    w = copy.deepcopy(wire())
    _fact_wire(w, F_REF)["value"]["raw"] = "48 months"
    _decision_wire(w, F_REF)["value"]["raw"] = "48 months"
    assert not _shown(w).presentable
    f = gf.facts()["in_force_later_effective"]
    from runtime_contracts.graph.resolved import ResolvedFactError
    with pytest.raises(ResolvedFactError, match="in full"):
        dataclasses.replace(f, value=TypedValue.from_dict({**f.value.to_dict(), "raw": "48 months"}))
    deleted = gf.facts()["deleted"]
    assert deleted.value.raw == "deleted"
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(deleted, value=TypedValue.none(raw="Clause 9 is deleted, the fee is USD 1"))


def test_N5_a_confirmation_depends_on_every_family_document():
    from tests.test_graph_fact_analysis import confirm
    F = analysed(gf.facts()["in_force_later_effective"])
    f, c = confirm(F, gf.VAR_36, verifier=VER, documents=(gf.SHA_VAR,), analysis_docs=F.analysis.documents)
    inp = dataclasses.replace(inputs_of(f), confirmations=(c.binding,))
    with pytest.raises(DecisionError, match="every document"):
        check_decision(decide(f, inp), f)


def test_N6_present_needs_and_applies_the_approved_verifier():
    with pytest.raises(TypeError):
        _present(wire())
    p = _present(wire(), verifier_version="verifier-0-known-bad")
    assert p.withheld_all is None and not any(v.presentable for v in p.facts.values())
    assert all(v.reasons[0] == "unsupported_version" for v in p.facts.values())


def test_N7_no_legacy_path_says_current():
    f = gf.facts()["in_force_later_effective"]
    assert f.analysis is None and not f.presents_value_as_current
    d = decide(f, inputs_of(f))
    assert not d.presentable_current and d.reasons[0] == "unsupported_version"


def test_N8_identifiers_are_nfc():
    import unicodedata

    from runtime_contracts.graph.resolved import ResolvedFactError
    with pytest.raises(ResolvedFactError):
        SlotRef(unicodedata.normalize("NFD", "fam:café"), "k", "l")
    assert SlotRef("fam:café", "k", "l").ref == "fam:café#slot:k"


def test_envelope_members_and_decision_lists():
    w = copy.deepcopy(wire())
    w["resolved_context"] = w["context"]
    assert present(w).withheld_all == "malformed"
    w = copy.deepcopy(wire())
    w.pop("decisions")
    assert present(w).withheld_all == "malformed"
    w = copy.deepcopy(wire())
    w["decisions"] = []
    p = present(w)
    assert p.withheld_all is None and all(v.reasons[0] == "malformed" for v in p.facts.values())


def test_an_unreadable_slot_gets_a_malformed_verdict_and_a_non_canonical_decision_is_refused():
    w = copy.deepcopy(wire())
    _fact_wire(w, F_REF)["slot"]["key"] = ""
    p = present(w)
    assert any(k.startswith("unreadable:") and v.reasons[0] == "malformed" for k, v in p.facts.items())
    w = copy.deepcopy(wire())
    d = _decision_wire(w, F_REF)
    d["citations"] = list(reversed(d["citations"]))
    assert not _shown(w).presentable


def test_fuzz_no_single_mutation_promotes_or_crashes():
    """A mutation pass over present(): 3000 single-field replacements; none raises, none makes a withheld fact presentable
    or changes a presented value."""
    import random
    base = present(wire())
    rnd = random.Random(7)
    vals = [None, 1, 1.5, True, "", "x", [], {}, [1], {"a": 1}, "in_force", -1, 10 ** 30]
    W = wire()

    def paths(o, p=()):
        yield p
        if isinstance(o, dict):
            for k, v in o.items():
                yield from paths(v, p + (k,))
        elif isinstance(o, list):
            for i, v in enumerate(o):
                yield from paths(v, p + (i,))
    allp = [p for p in paths(W) if p]
    for n in range(3000):
        w = copy.deepcopy(W)
        p = rnd.choice(allp)
        o = w
        for k in p[:-1]:
            o = o[k]
        o[p[-1]] = rnd.choice(vals)
        r = present(w)
        for ref, v in r.facts.items():
            if v.presentable:
                b = base.facts.get(ref)
                assert b is not None and b.presentable and b.value.to_dict() == v.value.to_dict(), (n, p)


# ============================================================================================== reason classes from types; S1
def test_reason_classes_come_from_exception_types():
    w = wire()
    cases = {
        "contradictory_status": [lambda d, f: f.__setitem__("status", "conditional"),            # a conditional fact with a value
                                 lambda d, f: next(e for e in f["evidence"] if e["role"] == "superseded").__setitem__(
                                     "role", "controlling")],
        "unsupported_version": [lambda d, f: d.pop("contract_version"), lambda d, f: d.__setitem__("schema", "aos.fact-decision/v2"),
                                lambda d, f: f.__setitem__("schema", "aos.resolved-fact/v3")],
        "malformed": [lambda d, f: d["inputs"].__setitem__("confirmations", None), lambda d, f: f.__setitem__("evidence", 5)],
    }
    for want, mutations in cases.items():
        for m in mutations:
            bad = copy.deepcopy(w)
            m(_decision_wire(bad, F_REF), _fact_wire(bad, F_REF))
            assert _shown(bad).reasons[0] == want, (want, m)


def test_S1_the_response_schema_takes_a_v2_context_only():
    from runtime_contracts.graph.schema_export import DEFAULT_PATH
    defs = json.loads(DEFAULT_PATH.read_text())["$defs"]
    ctx = defs["ResolvedContextV2"]
    assert defs["ResolutionResponse"]["properties"]["context"] == {"$ref": "#/$defs/ResolvedContextV2"}
    assert ctx["properties"]["schema"] == {"const": "aos.resolved-context/v2"} and "analysis" in ctx["required"]
    assert ctx["properties"]["facts"]["items"] == {"$ref": "#/$defs/ResolvedFactV2"}
    assert "analysis" in defs["ResolvedFactV2"]["required"]
    assert defs["FactDecision"]["allOf"] and defs["DocumentAnalysis"]["allOf"]


def test_more_reason_classes_and_the_facts_own_reasons_are_kept():
    w = wire()
    cases = [
        ("contradictory_status", lambda d: d.__setitem__("presentable_current", False)),
        ("contradictory_status", lambda d: d["history"][0].__setitem__("label", "in_force")),
        ("confirmation_mismatch", lambda d: d["confirmations"].append({"fact_ref": d["fact_ref"], "kind": "confirmation",
                                                                        "resolution_version": d["resolution_version"],
                                                                        "ref": "f" * 64, "label": "confirmed"})),
    ]
    for want, m in cases:
        bad = copy.deepcopy(w)
        m(_decision_wire(bad, F_REF))
        assert _shown(bad).reasons[0] == want, want
    bad = copy.deepcopy(w)
    bad.pop("contract_version")
    assert present(bad).withheld_all == "unsupported_version"
    cure = gf.facts()["incomplete"].slot.ref
    bad = copy.deepcopy(w)
    d = _decision_wire(bad, cure)
    other = _decision_wire(bad, F_REF)["citations"][0]
    d["candidates"].append({**other, "fact_ref": cure, "resolution_version": d["resolution_version"], "kind": "candidate",
                            "label": "candidate"})
    v = present(bad).facts[cure]
    assert v.reasons[0] == "contradictory_status" and "partial_coverage" in v.reasons


def test_an_unbound_duplicate_of_a_bound_entry_is_harmless_but_an_uncovering_one_withholds():
    bad = copy.deepcopy(wire())
    d = _decision_wire(bad, F_REF)
    d["citations"].append({**d["citations"][0], "resolution_version": "0" * 64})
    assert _shown(bad).presentable
    bad = copy.deepcopy(wire())
    d = _decision_wire(bad, F_REF)
    d["citations"][0]["resolution_version"] = "0" * 64
    assert not _shown(bad).presentable


# ============================================================================================== wrapper label vs cited item
def _model_proposed(e):
    from runtime_contracts.graph import Extractor, ExtractorKind
    from runtime_contracts.graph.resolved import VerificationState
    return dataclasses.replace(e, extractor=Extractor(ExtractorKind.MODEL, "m", "va"), verification=VerificationState.PROPOSED)


def test_a_chain_step_label_is_never_trusted_over_its_item():
    from runtime_contracts.graph.resolved import ResolvedFactError
    f = gf.facts()["in_force_by_precedence"]
    ev = tuple(_model_proposed(e) if e.ref == gf.CO_13600 else e for e in f.evidence)
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(f, evidence=ev)                                 # its step stays verified_rule: refused


def test_a_figure_computed_from_an_unconfirmed_model_change_is_never_presented():
    from runtime_contracts.graph.resolved import (BasisKind, ChainStep, EvidenceKind, EvidenceRole, FactStatus,
                                                  ResolutionBasis, ResolvedFactError, VerificationState)
    from runtime_contracts.graph.typed_value import parse_money, parse_percent
    co = _model_proposed(gf.item(gf.CO_13600, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CHANGE,
                                 value=parse_money("USD 13,600"), superseded_by=gf.SUPP_5600, effective_from="2023-01-12"))
    rel = gf.item(gf.SUPP_5600, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
                  value=TypedValue.percent("-10", raw="less 10%"), effective_from="2023-01-13")
    with pytest.raises(ResolvedFactError):
        gf._fact(gf.FEE, FactStatus.IN_FORCE, [co, rel, *gf.membership()],
                 value=TypedValue.money("12240", "USD", raw="USD 12240"),
                 chain=(ChainStep(gf.CO_13600, "set", VerificationState.VERIFIED_RULE, (gf.SCOPE_A,), "2023-01-12"),
                        ChainStep(gf.SUPP_5600, "relative", VerificationState.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B),
                                  "2023-01-13")),
                 basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))
    assert parse_percent is not None


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_no_graph_read_returns_an_unconfirmed_model_edge(kind, tmp_path):
    """Closure, neighbourhood, explanation, snapshot sources and export never return an edge extracted by a model; writing one
    active, or activating one by review, is refused."""
    from runtime_contracts.graph import (Direction, Edge, EvidenceSpan, Extractor, ExtractorKind, GraphContractError, GraphScope,
                                         InMemoryGraphProvider, ItemStatus, Node, Provenance, ScopeKind, TraversalRequest)
    from runtime_contracts.graph.sqlite_provider import SqliteGraphProvider
    p = InMemoryGraphProvider() if kind == "memory" else SqliteGraphProvider(tmp_path / "g")
    scope = GraphScope("t1", ScopeKind.SESSION_DOCUMENT, registration_id="r1")
    p.open_scope(scope)
    at = "2026-12-06T00:00:00Z"

    def edge(ex, st, dst):
        prov = Provenance("r1", "v1", "rcv1:" + "a" * 64, EvidenceSpan.of_quote("x", "q"), Extractor(ex, "x", "1"), "0.9", at,
                          scope.ref)
        return Edge("core.depends_on", "a", dst, prov, st)
    tx = p.begin(scope)
    with pytest.raises(GraphContractError):
        tx.upsert_edges([edge(ExtractorKind.MODEL, ItemStatus.ACTIVE, "b")])
    tx.rollback()
    tx = p.begin(scope)
    tx.upsert_nodes([Node(r, "entity", scope.ref, at, r) for r in ("a", "b", "c")])
    tx.upsert_edges([edge(ExtractorKind.MODEL, ItemStatus.DISABLED, "b"), edge(ExtractorKind.HUMAN, ItemStatus.ACTIVE, "c")])
    tx.commit()
    res = p.traverse(scope, TraversalRequest(seeds=("a",), relation_types=("core.depends_on",), direction=Direction.OUT,
                                             max_depth=2, max_nodes=50, timeout_ms=5000))
    assert {h.node_ref for h in res.hits} >= {"c"} and "b" not in {h.node_ref for h in res.hits}
    _nodes, pack_edges = p.export_pack(scope).verify()
    assert all(e.provenance.extractor.kind is not ExtractorKind.MODEL for e in pack_edges)
    model_id = edge(ExtractorKind.MODEL, ItemStatus.DISABLED, "b").id
    with pytest.raises(GraphContractError):
        p.activate(scope, [model_id], reason="review")
