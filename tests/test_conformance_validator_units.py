"""Single-rule tests for the consumer-facing validator entry points (present, presentable_value, check_decision, FactVerdict,
Presentation.value, validate_fact / validate_context with ``verifiers``, require_analysis). Each pins one rule the
answer-level pack cannot isolate, so a mutant that weakens only that rule fails here."""
from __future__ import annotations

import copy
import dataclasses

import pytest

from golden import graph_facts as gf
from golden.conformance import build as b
from golden.conformance import fixtures as fx
from runtime_contracts.graph.analysis import DocumentAnalysis
from runtime_contracts.graph.decision import (ContradictoryDecision, DecisionError, IncompleteInputs, ResolutionInputs,
                                              check_decision, decide, presentable_value)
from runtime_contracts.graph.resolved import ResolvedContext, ResolvedFact
from runtime_contracts.graph.typed_value import parse_duration
from runtime_contracts.graph.validate_resolved import (REASON_CLASSES, FactVerdict, Presentation, ResolvedValidationError,
                                                       present, require_analysis, validate_context, validate_fact)

V = b.VERIFIER


def _fact(name="in_force_later_effective"):
    return b.base_facts()[name]


def _decision(f, **inputs_kw):
    i = b.inputs_of(f)
    return decide(f, dataclasses.replace(i, **inputs_kw) if inputs_kw else i)


# ---------------------------------------------------------------------------------------------- FactVerdict / Presentation
def test_fact_verdict_presentable_only_when_everything_holds():
    f = _fact()
    d = _decision(f)
    ok = FactVerdict(f.slot.ref, True, f.value, (), d)
    assert ok.presentable is True and ok.value == f.value
    for args in ((f.slot.ref, False, f.value, (), d), (f.slot.ref, None, f.value, (), d), (f.slot.ref, 1, f.value, (), d),
                 (f.slot.ref, True, None, (), d), (f.slot.ref, True, f.value, (), None),
                 (f.slot.ref, True, f.value, ("conflict",), d), (f.slot.ref, True, f.value, ("malformed", "x"), d),
                 ("unreadable:3", True, f.value, (), d)):
        v = FactVerdict(*args)
        assert v.presentable is False and v.value is None, args
    for cls in REASON_CLASSES:
        assert FactVerdict(f.slot.ref, True, f.value, (cls,), d).presentable is False
    assert FactVerdict(f.slot.ref, True, f.value, ("condition_state_unknown",), d).presentable is True


def test_presentation_value():
    f = _fact()
    d = _decision(f)
    shown = FactVerdict(f.slot.ref, True, f.value, (), d)
    hidden = FactVerdict("x#slot:y", False, None, ("malformed",), None)
    p = Presentation(None, {f.slot.ref: shown, "x#slot:y": hidden})
    assert p.value(f.slot.ref) == f.value
    assert p.value("x#slot:y") is None
    assert p.value("absent") is None
    assert Presentation("malformed", {f.slot.ref: shown}).value(f.slot.ref) is None


def test_present_answers_with_its_verdicts_keyed_by_fact_ref():
    r = b.base_response()
    p = present(r, verifier_version=V)
    assert p.withheld_all is None
    assert p.value(fx.W) is not None and p.value(fx.W).to_dict() == fx.fact(r, fx.W)["value"]
    assert p.value(fx.CURE) is None
    assert set(p.facts) == {b.fact_ref_of(f) for f in r["context"]["facts"]}
    with pytest.raises(TypeError):
        present(r)
    assert present(r, verifiers=[V]).value(fx.W) is not None
    assert present(r, verifiers=["verifier-qd"]).value(fx.W) is None
    assert present(r, verifier_version="verifier-qd", verifiers=[V]).value(fx.W) is not None


@pytest.mark.parametrize("bad", ["facts", "passages", "line_annotations", "analysis"])
def test_present_refuses_a_context_missing_one_list(bad):
    r = b.base_response()
    r["context"][bad] = {}
    assert present(r, verifier_version=V).withheld_all == "malformed"


def test_present_refuses_bad_context_identity_and_gaps():
    for k, v in (("snapshot_id", 5), ("as_of", 5)):
        r = b.base_response()
        r["context"][k] = v
        assert present(r, verifier_version=V).withheld_all == "malformed"
    r = b.base_response()
    r["decisions"] = {}
    assert present(r, verifier_version=V).withheld_all == "malformed"
    r = b.base_response()
    r["context"]["gaps"] = ["clause 4 was read in part"]          # a figure in free text
    assert present(r, verifier_version=V).withheld_all == "malformed"
    r["context"]["gaps"] = "none"
    assert present(r, verifier_version=V).withheld_all == "malformed"


def test_present_keeps_going_after_an_unreadable_fact():
    r = b.base_response()
    r["context"]["facts"].insert(0, "not a fact")
    r["context"]["facts"].insert(3, {"slot": 5})
    p = present(r, verifier_version=V)
    assert p.value(fx.W) is not None and p.value(fx.FEE) is not None and p.value(fx.SC) is not None
    assert {k for k in p.facts if k.startswith("unreadable:")} == {"unreadable:0", "unreadable:3"}
    assert all(not p.facts[k].presentable for k in p.facts if k.startswith("unreadable:"))


def test_present_classes_a_schemaless_fact_malformed_and_an_unknown_schema_unsupported():
    for schema, cls in (("", "malformed"), (None, "malformed"), ("aos.resolved-fact/v9", "unsupported_version")):
        r = b.base_response()
        f = fx.fact(r, fx.W)
        if schema is None:
            f.pop("schema")
        else:
            f["schema"] = schema
        assert cls in present(r, verifier_version=V).facts[fx.W].reasons


# ---------------------------------------------------------------------------------------------- presentable_value
def test_presentable_value_needs_everything():
    f = _fact()
    d = _decision(f)
    assert presentable_value(d, f, verifier_version=V) == f.value
    assert presentable_value(None, f, verifier_version=V) is None
    assert presentable_value("decision", f, verifier_version=V) is None
    assert presentable_value(d, None, verifier_version=V) is None
    v1 = gf.facts()["in_force_later_effective"]
    assert presentable_value(d, v1, verifier_version=V) is None
    assert presentable_value(d, f, verifier_version="") is None
    assert presentable_value(d, f, verifier_version=5) is None
    assert presentable_value(d, f, verifier_version="verifier-qd") is None
    # the decision's verifier and the analysis's verifier must both be the approved one
    g = dataclasses.replace(f, analysis=dataclasses.replace(f.analysis, verifier_version="verifier-qd"))
    assert presentable_value(_decision(g), g, verifier_version=V) is None
    assert presentable_value(_decision(g), g, verifier_version="verifier-qd") == g.value
    withheld = b.base_facts()["conditional"]
    assert presentable_value(_decision(withheld), withheld, verifier_version=V) is None


def test_presentable_value_reads_the_context_documents():
    f = _fact()
    extra = "e" * 64
    d = _decision(f, documents=tuple(sorted({*b.inputs_of(f).documents, extra})))
    assert presentable_value(d, f, verifier_version=V) is None                       # covered by no analysis
    assert presentable_value(d, f, verifier_version=V, context_documents=[extra]) == f.value


def test_presentable_value_runs_the_approvals_check():
    f = fx.fact(fx._confirmed_response(), fx.W)
    g = ResolvedFact.from_dict(f)
    d = _decision(g)
    assert presentable_value(d, g, verifier_version=V) is None
    assert presentable_value(d, g, verifier_version=V, confirmation_verifier=lambda c, x: True) == g.value
    assert presentable_value(d, g, verifier_version=V, confirmation_verifier=lambda c, x: 1) is None


# ---------------------------------------------------------------------------------------------- check_decision
def test_check_decision_accepts_a_v1_fact_without_analysis():
    v1 = gf.facts()["in_force_later_effective"]
    d = decide(v1, b.inputs_of(v1))
    check_decision(d, v1)


def test_check_decision_inputs_and_coverage():
    f = _fact()
    check_decision(_decision(f), f)
    # the inputs must name every document of the fact, its analysis's included
    g = b.analysed(gf.facts()["in_force_later_effective"], extra_docs=())
    short = ResolutionInputs((gf.SHA_VAR,), b.EXTRACTOR_VERSION, b.LINKER_VERSION, V, ())
    with pytest.raises(IncompleteInputs):
        check_decision(decide(g, short), g)
    # an input document covered only by the context's analysis
    extra = "e" * 64
    d = _decision(f, documents=tuple(sorted({*b.inputs_of(f).documents, extra})))
    with pytest.raises(IncompleteInputs):
        check_decision(d, f)
    check_decision(d, f, context_documents=[extra])
    # the verifier the inputs name is the analysis's
    with pytest.raises(ContradictoryDecision):
        check_decision(_decision(f, verifier_version="verifier-qd"), f)


def test_check_decision_reads_an_analysis_only_family_document():
    """A family document the fact's analysis lists (not its evidence) is part of what the inputs must name and covers what
    they name."""
    resp = fx._confirmed_with_family_doc(False)
    f = ResolvedFact.from_dict(fx.fact(resp, fx.W))
    d = _decision(f)
    check_decision(d, f)
    newdoc = "f" * 64
    assert newdoc in d.inputs.documents
    without = ResolutionInputs(tuple(x for x in d.inputs.documents if x != newdoc), d.inputs.extractor_version,
                               d.inputs.linker_version, d.inputs.verifier_version, d.inputs.confirmations)
    with pytest.raises(DecisionError):
        check_decision(decide(f, without), f)


# ---------------------------------------------------------------------------------------------- validate_* / require_analysis
def test_validate_fact_and_context_with_verifiers():
    r = b.base_response()
    w = fx.fact(r, fx.W)
    validate_fact(w, verifiers=[V])
    with pytest.raises(ResolvedValidationError):
        validate_fact(w, verifiers=["verifier-qd"])
    validate_context(r["context"], verifiers={V})
    with pytest.raises(ResolvedValidationError):
        validate_context(r["context"], verifiers={"verifier-qd"})
    with pytest.raises(ResolvedValidationError):
        validate_fact(gf.facts()["in_force_later_effective"].to_dict())
    validate_fact(gf.facts()["in_force_later_effective"].to_dict(), require_analysis=False)
    altered = copy.deepcopy(w)
    altered["gaps"] = list(reversed(altered["gaps"])) + ["the schedule"]
    validate_fact(altered)  # still canonical: a free-text gap is allowed


def test_require_analysis():
    f = _fact()
    require_analysis(f)
    with pytest.raises(ResolvedValidationError):
        require_analysis(gf.facts()["in_force_later_effective"])
    ctx = ResolvedContext.from_dict(b.base_response()["context"])
    require_analysis(ctx)
    v1ctx = gf.context(gf.facts())
    with pytest.raises(ResolvedValidationError):
        require_analysis(v1ctx)
    # a v2 context whose own analysis is present but one fact lacks its analysis: refused for that fact (object.__setattr__,
    # as an in-process producer bug would leave it)
    broken = copy.copy(ctx)
    object.__setattr__(broken, "facts", (gf.facts()["in_force_later_effective"],))
    with pytest.raises(ResolvedValidationError):
        require_analysis(broken)
    no_analysis = copy.copy(ctx)
    object.__setattr__(no_analysis, "analysis", None)
    with pytest.raises(ResolvedValidationError):
        require_analysis(no_analysis)
    with pytest.raises(ResolvedValidationError):
        require_analysis("a fact")
