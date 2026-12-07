"""Analysis completeness and person confirmation (additive to ``aos.resolved-fact/v1``): a value is shown only on a complete
analysis, or on one partial for a disclosable reason with the limit stated; a model item verified by a person carries the
recorded confirmation; facts and contexts without the new fields keep their ids."""
from __future__ import annotations

import dataclasses
import json

import pytest

from golden import graph_facts as gf
from runtime_contracts.graph import Extractor, ExtractorKind
from runtime_contracts.graph.analysis import (DISCLOSABLE_REASONS, AnalysisError, AnalysisReason, DocumentAnalysis,
                                              FactAnalysis, HumanConfirmation)
from runtime_contracts.graph.resolved import (ChainStep, EvidenceKind, EvidenceRole, FactStatus, ResolvedContext,
                                              ResolvedFact, ResolvedFactError, VerificationState)
from runtime_contracts.graph.schema_export import DEFAULT_PATH

FACTS = gf.facts()
GOLDEN = json.loads(gf.PATH.read_text())
MODEL = Extractor(ExtractorKind.MODEL, "context_runtime.contracts.relations/Qwen/Qwen3.8-27B-FP8", "p5-relations-1+vllm-x")
R = AnalysisReason


def doc(*reasons, cand=0, pending=0, sha=gf.SHA_VAR):
    return DocumentAnalysis("registration-2", sha, "variation-second.txt", tuple(reasons), cand, pending)


def test_facts_without_analysis_keep_their_ids_and_wire_form():
    for name, f in GOLDEN["facts"].items():
        fact = ResolvedFact.from_dict(f["wire"])
        assert "analysis" not in fact.to_dict() and fact.id == f["id"], name
    ctx = ResolvedContext.from_dict(GOLDEN["context"]["wire"])
    assert "analysis" not in ctx.to_dict() and ctx.id == GOLDEN["context"]["id"]


def test_complete_is_derived_from_the_reasons():
    assert FactAnalysis((doc(),)).complete
    for r in R:
        a = FactAnalysis((doc(r, cand=1, pending=1 if r is R.UNCONFIRMED else 0),))
        assert not a.complete and a.all_reasons == (r,)
    assert not FactAnalysis((doc(),), (R.NOT_PROCESSED,)).complete
    wire = FactAnalysis((doc(R.TRUNCATED),)).to_dict()
    wire["complete"] = True
    with pytest.raises(AnalysisError):
        FactAnalysis.from_dict(wire)


def test_counts_need_a_reason():
    with pytest.raises(AnalysisError):
        doc(cand=2)                                    # unresolved candidates are partial analysis
    with pytest.raises(AnalysisError):
        doc(R.UNREAD_CANDIDATES, cand=1, pending=1)    # a pending confirmation is 'unconfirmed'
    with pytest.raises(AnalysisError):
        DocumentAnalysis("r", "v", reasons=("silently_complete",))


@pytest.mark.parametrize("reason", [r for r in R if r not in DISCLOSABLE_REASONS])
def test_a_value_is_never_shown_on_a_partial_analysis(reason):
    f = FACTS["in_force_later_effective"]
    a = FactAnalysis((doc(reason, cand=1, pending=1 if reason is R.UNCONFIRMED else 0),))
    with pytest.raises(ResolvedFactError, match="complete analysis"):
        dataclasses.replace(f, analysis=a, gaps=("stated",))
    for name in ("deleted",):
        with pytest.raises(ResolvedFactError):
            dataclasses.replace(FACTS[name], analysis=a, gaps=("stated",))


@pytest.mark.parametrize("reason", sorted(DISCLOSABLE_REASONS, key=lambda r: r.value))
def test_a_disclosable_reason_shows_the_value_only_with_the_limit_stated(reason):
    f = FACTS["in_force_later_effective"]
    a = FactAnalysis((doc(reason, cand=1),))
    with pytest.raises(ResolvedFactError, match="states the limit"):
        dataclasses.replace(f, analysis=a, gaps=())
    ok = dataclasses.replace(f, analysis=a, gaps=("read by the rules only",))
    assert ResolvedFact.from_dict(ok.to_dict()) == ok and ok.to_dict()["analysis"]["complete"] is False


def test_a_withholding_fact_may_carry_any_analysis():
    for name in ("unresolved_proposed", "incomplete", "conditional", "conflicted"):
        f = FACTS[name]
        g = dataclasses.replace(f, analysis=FactAnalysis((doc(R.MODEL_NEGATIVE, cand=3),), (R.TRUNCATED,)))
        assert ResolvedFact.from_dict(g.to_dict()) == g


def test_context_analysis_round_trips_and_is_listed_once():
    ctx = ResolvedContext.from_dict(GOLDEN["context"]["wire"])
    c2 = dataclasses.replace(ctx, analysis=(doc(R.TIMEOUT), doc(sha=gf.SHA_MSA)))
    assert ResolvedContext.from_dict(c2.to_dict()) == c2 and c2.id != ctx.id
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(ctx, analysis=(doc(), doc()))


def _confirmed_in_force(conf):
    f = FACTS["in_force_later_effective"]
    ev = []
    for e in f.evidence:
        if e.ref == gf.VAR_36:
            e = dataclasses.replace(e, extractor=MODEL, verification=VerificationState.VERIFIED_HUMAN, confirmation=conf)
        ev.append(e)
    chain = tuple(dataclasses.replace(s, verification=VerificationState.VERIFIED_HUMAN) for s in f.chain)
    return dataclasses.replace(f, evidence=tuple(ev), chain=chain)


def test_a_model_item_controls_only_with_a_recorded_person_confirmation():
    conf = HumanConfirmation("A. Reviewer", "2026-12-06T20:00:00Z", "e" * 64, "2", (gf.SHA_VAR, gf.SHA_MSA))
    f = _confirmed_in_force(conf)
    assert ResolvedFact.from_dict(f.to_dict()) == f
    with pytest.raises(ResolvedFactError, match="recorded confirmation"):
        _confirmed_in_force(None)
    stale = HumanConfirmation("A. Reviewer", "2026-12-06T20:00:00Z", "e" * 64, "2", (gf.SHA_MSA,))
    with pytest.raises(ResolvedFactError, match="does not cover"):
        _confirmed_in_force(stale)          # confirmed against another version of the document
    proposed = gf.item(gf.VAR_36, EvidenceRole.CANDIDATE, FactStatus.UNRESOLVED, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
                       verification=VerificationState.PROPOSED, extractor=MODEL)
    with pytest.raises(ResolvedFactError, match="verified_human"):
        dataclasses.replace(proposed, confirmation=conf)     # a confirmation makes the item person-verified, nothing less


def test_a_confirmation_does_not_bypass_the_status_rules():
    """A person-confirmed change still obeys time: taking effect after as_of, it cannot control."""
    conf = HumanConfirmation("A. Reviewer", "2026-12-06T20:00:00Z", "e" * 64, "2", (gf.SHA_VAR,))
    f = _confirmed_in_force(conf)
    late = [dataclasses.replace(e, effective_from="2030-01-01") if e.ref == gf.VAR_36 else e for e in f.evidence]
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(f, evidence=tuple(late),
                            chain=(dataclasses.replace(f.chain[0], effective_from="2030-01-01"),))
    assert isinstance(f.chain[0], ChainStep)


@pytest.mark.parametrize("kw", [dict(person=""), dict(at="2026-12-06 20:00"), dict(binding="E" * 64),
                                dict(documents=()), dict(verifier_version="")])
def test_confirmation_records_are_complete(kw):
    base = dict(person="A. Reviewer", at="2026-12-06T20:00:00Z", binding="e" * 64, verifier_version="2",
                documents=(gf.SHA_VAR,))
    with pytest.raises(Exception):
        HumanConfirmation(**{**base, **kw})


def test_schema_lists_the_new_records():
    defs = json.loads(DEFAULT_PATH.read_text())["$defs"]
    assert {"DocumentAnalysis", "FactAnalysis", "HumanConfirmation"} <= set(defs)
    assert "analysis" in defs["ResolvedFact"]["properties"] and "analysis" not in defs["ResolvedFact"]["required"]
    assert "confirmation" in defs["EvidenceItem"]["properties"]
    assert defs["DocumentAnalysis"]["properties"]["reasons"]["items"]["enum"] == [r.value for r in R]
