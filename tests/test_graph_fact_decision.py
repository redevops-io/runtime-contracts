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
    with pytest.raises(DecisionError, match="another fact"):
        dataclasses.replace(d, citations=(*d.citations, other))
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
