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
from runtime_contracts.graph.validate_resolved import REASON_CLASSES, entry_is_bound, present, response

VER = "verifier-2"
AT = "2026-12-06T22:00:00Z"
GOLDEN = json.loads(gf.PATH.read_text())


def analysed(f, *reasons):
    keys = sorted({(e.source_id, e.source_version) for e in f.evidence})
    return dataclasses.replace(f, analysis=FactAnalysis(tuple(DocumentAnalysis(s, v) for s, v in keys), tuple(reasons), VER, AT))


def inputs_of(f, confirmations=()):
    return ResolutionInputs(tuple(sorted({e.source_version for e in f.evidence})), "rules-1", "linker-1", VER, confirmations)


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
        assert (presentable_value(d) is not None) == d.presentable_current
        check_decision(d, f)
        assert FactDecision.from_dict(d.to_dict()) == d
    v1 = gf.facts()["in_force_later_effective"]
    d = decide(v1, inputs_of(v1))
    assert not d.presentable_current and "no_analysis" in d.reasons and presentable_value(d) is None
    assert presentable_value(None) is None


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
    assert p.withheld_all is None and p.facts[bad["decisions"][0]["fact_ref"]].reasons == ("unsupported_version",)


def test_the_resolution_version_covers_every_input():
    f = analysed(gf.facts()["in_force_later_effective"])
    base = decide(f, inputs_of(f)).resolution_version
    variants = [dataclasses.replace(inputs_of(f), documents=(*inputs_of(f).documents, "f" * 64)),
                dataclasses.replace(inputs_of(f), extractor_version="rules-2"),
                dataclasses.replace(inputs_of(f), linker_version="linker-2"),
                dataclasses.replace(inputs_of(f), verifier_version="verifier-3")]
    assert len({base, *(decide(f, i).resolution_version for i in variants)}) == 5
    w = decide(f, inputs_of(f)).to_dict()
    w["inputs"]["linker_version"] = "linker-9"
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
    assert p.facts[victim].reasons == ("duplicate_slot",) and \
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
    assert presentable_value(d, f) is f.value
    forged = dataclasses.replace(d, value=TypedValue.from_dict({**f.value.to_dict(), "raw": "99 months"}))
    assert presentable_value(forged, f) is None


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
    assert not v.presentable and v.reasons == ("contradictory_status",)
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
    assert present(bad).facts[ref].reasons == ("contradictory_status",)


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
