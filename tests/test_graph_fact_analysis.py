"""Analysis completeness and person confirmation (``aos.resolved-fact/v2``). Every probe of the #55 review is a regression
here (``test_probe_*``), next to property tests over reasons, documents, wire tampering and the status rules."""
from __future__ import annotations

import dataclasses
import json
import random

import pytest

from golden import graph_facts as gf
from runtime_contracts.graph import Extractor, ExtractorKind
from runtime_contracts.graph.analysis import (DISCLOSABLE_REASONS, AnalysisError, AnalysisReason, DocumentAnalysis,
                                              FactAnalysis, HumanConfirmation, binding_of)
from runtime_contracts.graph.errors import GraphContractError
from runtime_contracts.graph.resolved import (CONTEXT_SCHEMA_V2, FACT_SCHEMA, FACT_SCHEMA_V2, RENDERING, VALUE_STATUSES,
                                              ConditionState, FactStatus, ResolvedContext, ResolvedFact, ResolvedFactError,
                                              VerificationState, binding_of_item, step_content)
from runtime_contracts.graph.schema_export import DEFAULT_PATH
from runtime_contracts.graph.validate_resolved import (ResolvedValidationError, require_analysis, validate_context,
                                                       validate_fact)

FACTS = gf.facts()
GOLDEN = json.loads(gf.PATH.read_text())
F = FACTS["in_force_later_effective"]
MODEL = Extractor(ExtractorKind.MODEL, "context_runtime.contracts.relations/Qwen/Qwen3.8-27B-FP8", "p5+rev+art")
R = AnalysisReason
V = VerificationState
VER = "verifier-2"
AT = "2026-12-06T22:00:00Z"
SEED = 55


def doc(*reasons, cand=0, pending=0, src="registration-2", sha=gf.SHA_VAR, path="variation-amendment.txt"):
    if cand and R.UNREAD_CANDIDATES not in reasons:
        reasons = (*reasons, R.UNREAD_CANDIDATES)
    if pending and R.UNCONFIRMED not in reasons:
        reasons = (*reasons, R.UNCONFIRMED)
    return DocumentAnalysis(src, sha, path, tuple(reasons), cand, pending)


def evidence_docs(f, **reasons_by_sha):
    """One DocumentAnalysis per evidence document of ``f`` (complete unless reasons are given for its version)."""
    keys = sorted({(e.source_id, e.source_version) for e in f.evidence})
    return tuple(DocumentAnalysis(s, v, "", tuple(reasons_by_sha.get(v, ()))) for s, v in keys)


def analysed(f, *, reasons=(), docs=None, **kw):
    f = gf.bind(f)
    return dataclasses.replace(f, analysis=FactAnalysis(docs if docs is not None else evidence_docs(f), tuple(reasons),
                                                        kw.get("verifier", VER), kw.get("at", AT)))


def confirm(f, ref, *, person="Dana Reviewer", at="2026-12-06T21:00:00Z", verifier=VER, documents=None, extractor=MODEL,
            binding=None, approval="approvals:rec-alpha", analysis_docs=None, relation=None):
    """``f`` with evidence ``ref`` model-extracted and person-verified under a correctly bound confirmation (unless
    ``binding`` overrides it), and its chain step carrying the same record. The record confirms the item and the relationship
    its chain step applies (binding v3)."""
    f = gf.bind(f)
    e = next(x for x in f.evidence if x.ref == ref)
    docs = tuple(documents) if documents is not None else tuple(sorted({x.source_version for x in f.evidence}))
    step = next((s for s in f.chain if s.change == ref), None)
    rel = relation if relation is not None else (step_content(step) if step is not None else None)
    b = binding or binding_of_item(f.slot, {**e.to_dict(), "extractor": extractor.to_dict()}, relation=rel,
                                   verifier_version=verifier, documents=docs)
    c = HumanConfirmation(person, at, b, verifier, docs, approval, "approvals:sig-alpha", rel)
    ev = tuple(dataclasses.replace(x, extractor=extractor, verification=V.VERIFIED_HUMAN, confirmation=c) if x.ref == ref else x
               for x in f.evidence)
    chain = tuple(dataclasses.replace(s, verification=V.VERIFIED_HUMAN, confirmation=c) if s.change == ref else s for s in f.chain)
    if analysis_docs is not None:
        return dataclasses.replace(f, evidence=ev, chain=chain, analysis=FactAnalysis(analysis_docs, (), VER, AT)), c
    return dataclasses.replace(f, evidence=ev, chain=chain), c


# ============================================================================================== probes of the #55 review
def test_probe_P1_a_missing_analysis_never_passes_the_required_profile():
    assert F.analysis is None and F.to_dict()["schema"] == FACT_SCHEMA            # v1 stays readable as v1
    with pytest.raises(ResolvedValidationError):
        validate_fact(F.to_dict())                                               # the profile refuses v1
    w = analysed(F).to_dict()
    assert w["schema"] == FACT_SCHEMA_V2
    w.pop("analysis")
    with pytest.raises(ResolvedFactError):
        ResolvedFact.from_dict(w)                                                # a v2 fact stripped of its analysis
    with pytest.raises(ResolvedFactError):
        ResolvedFact.from_dict({**analysed(F).to_dict(), "schema": FACT_SCHEMA})   # relabelled v1 with an analysis
    with pytest.raises(ResolvedValidationError):
        require_analysis(F)


def test_probe_P2_no_documents_is_not_complete_and_unrelated_documents_are_refused():
    a = FactAnalysis((), (), VER, AT)
    assert not a.complete
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(F, analysis=a)
    with pytest.raises(ResolvedFactError, match="does not cover"):
        analysed(F, docs=(doc(src="other", sha="f" * 64, path="x"),))
    with pytest.raises(ResolvedFactError, match="not evidence"):
        analysed(F, docs=(*evidence_docs(F), DocumentAnalysis("other", "f" * 64)))
    with pytest.raises(ResolvedFactError, match="complete analysis"):     # a partial family document withholds the value
        analysed(F, docs=(*evidence_docs(F), doc(R.TRUNCATED, src="other", sha="f" * 64)))


@pytest.mark.parametrize("reason", list(R))
def test_probe_P3_no_reason_is_disclosable(reason):
    assert DISCLOSABLE_REASONS == frozenset()
    with pytest.raises(ResolvedFactError, match="complete analysis"):
        analysed(F, docs=evidence_docs(F, **{gf.SHA_VAR: (reason,)}))
    with pytest.raises(ResolvedFactError, match="complete analysis"):
        dataclasses.replace(analysed(F), analysis=FactAnalysis(evidence_docs(F), (reason,), VER, AT), gaps=("any text",))


def test_probe_P4_a_fact_cannot_be_complete_over_a_document_the_context_says_is_partial():
    ctx = ResolvedContext.from_dict(GOLDEN["context"]["wire"])
    facts = tuple(analysed(f) for f in ctx.facts if f.status in VALUE_STATUSES) + \
        tuple(analysed(f, reasons=(R.TRUNCATED,)) for f in ctx.facts if f.status not in VALUE_STATUSES)
    cited = sorted({(e.source_id, e.source_version) for f in facts for e in f.evidence} |
                   {(p.source_id, p.source_version) for p in ctx.passages})
    clean = tuple(DocumentAnalysis(s, v) for s, v in cited)
    ok = dataclasses.replace(ctx, facts=facts, analysis=clean)
    assert ResolvedContext.from_dict(ok.to_dict()) == ok and ok.to_dict()["schema"] == CONTEXT_SCHEMA_V2
    assert validate_context(ok.to_dict()) == ok
    timed_out = tuple(DocumentAnalysis(s, v, reasons=(R.TIMEOUT,)) if v == gf.SHA_VAR else DocumentAnalysis(s, v)
                      for s, v in cited)
    with pytest.raises(ResolvedFactError, match="analysed in part"):
        dataclasses.replace(ctx, facts=facts, analysis=timed_out)
    with pytest.raises(ResolvedFactError, match="does not cover"):
        dataclasses.replace(ctx, facts=facts, analysis=clean[1:])            # M3: every cited document is listed
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(ctx, facts=facts, analysis=None)                 # analysed facts need a v2 context


def test_probe_P5_a_confirmation_is_bound_to_one_slot_and_value():
    a, c = confirm(analysed(F), gf.VAR_36)
    assert validate_fact(a.to_dict(), verifier_version=VER) == a
    G = analysed(FACTS["in_force_by_precedence"])
    with pytest.raises(ResolvedFactError, match="bound to something else"):
        confirm(G, gf.SUPP_5600, binding=c.binding, documents=c.documents)     # reused on another slot and value
    with pytest.raises(ResolvedFactError, match="bound to something else"):
        confirm(analysed(F), gf.VAR_36, binding="0" * 64)                       # P5b: an arbitrary digest


@pytest.mark.parametrize("at", ["2026-13-45T99:99:99Z", "2026-02-30T10:00:00Z", "2026-12-06 21:00:00", "2026-12-06T21:00:00+01:00"])
def test_probe_P5c_timestamps_are_real_utc_instants(at):
    with pytest.raises(AnalysisError):
        HumanConfirmation("x", at, "0" * 64, VER, (gf.SHA_VAR,), "r", "s")


def test_probe_P5d_a_confirmation_is_never_later_than_the_analysis():
    with pytest.raises(ResolvedFactError, match="after the analysis"):
        confirm(analysed(F), gf.VAR_36, at="2099-01-01T00:00:00Z")


def test_probe_P5e_the_binding_covers_the_span_and_the_document_content():
    a, c = confirm(analysed(F), gf.VAR_36)
    e = next(x for x in a.evidence if x.ref == gf.VAR_36)
    with pytest.raises(ResolvedFactError, match="controlling text"):      # the span no longer digests the bound text
        dataclasses.replace(e, span=dataclasses.replace(e.span, quote_hash="rcv1:" + "1" * 64))
    other_doc = dataclasses.replace(e, content_hash="rcv1:" + "2" * 64)
    with pytest.raises(ResolvedFactError, match="bound to something else"):
        dataclasses.replace(a, evidence=tuple(other_doc if x.ref == gf.VAR_36 else x for x in a.evidence))


def test_CE4_the_binding_covers_the_raw_form_and_the_controlling_text():
    """A consistent rewrite of the confirmed item (its raw form, its text and the span's hash changed together) is a different
    binding: the confirmation is void. Moving the text to other offsets is too."""
    from runtime_contracts.graph.models import EvidenceSpan
    from runtime_contracts.graph.resolved import EvidenceText
    from runtime_contracts.graph.typed_value import TypedValue
    a, c = confirm(analysed(F), gf.VAR_36)
    e = next(x for x in a.evidence if x.ref == gf.VAR_36)
    raw = TypedValue.duration("36", "month", raw="36 Months")
    text = e.text.text.replace(e.value.raw, raw.raw)
    moved = dataclasses.replace(e, value=raw, span=EvidenceSpan.of_quote(e.span.locator, text),
                                text=EvidenceText(e.text.start, e.text.start + len(text), text))
    with pytest.raises(ResolvedFactError, match="bound to something else"):
        dataclasses.replace(a, evidence=tuple(moved if x.ref == gf.VAR_36 else x for x in a.evidence), value=raw)
    shifted = dataclasses.replace(e, text=EvidenceText(e.text.start + 1, e.text.end + 1, e.text.text))
    with pytest.raises(ResolvedFactError, match="bound to something else"):
        dataclasses.replace(a, evidence=tuple(shifted if x.ref == gf.VAR_36 else x for x in a.evidence))


def test_probe_P5f_a_confirmation_under_another_verifier_is_void():
    with pytest.raises(ResolvedFactError, match="another verifier"):
        confirm(analysed(F), gf.VAR_36, verifier="999")
    a, _ = confirm(analysed(F), gf.VAR_36)
    with pytest.raises(ResolvedValidationError, match="void|verifier"):
        validate_fact(a.to_dict(), verifier_version="verifier-3")


@pytest.mark.parametrize("kind", [ExtractorKind.HUMAN, ExtractorKind.IMPORT, ExtractorKind.MODEL, ExtractorKind.RULE])
def test_probe_P6_verified_human_needs_a_record_whatever_the_extractor(kind):
    e = next(x for x in F.evidence if x.ref == gf.VAR_36)
    with pytest.raises(ResolvedFactError, match="recorded confirmation"):
        dataclasses.replace(e, extractor=Extractor(kind, "x", "1"), verification=V.VERIFIED_HUMAN)


def test_probe_P6_a_relabelled_item_does_not_match_its_record():
    a, c = confirm(analysed(F), gf.VAR_36)
    relabelled = tuple(dataclasses.replace(x, extractor=Extractor(ExtractorKind.HUMAN, "x", "1")) if x.ref == gf.VAR_36 else x
                       for x in a.evidence)
    with pytest.raises(ResolvedFactError, match="bound to something else"):
        dataclasses.replace(a, evidence=relabelled)


def test_probe_P6b_a_person_verified_relationship_needs_the_record():
    with pytest.raises(ResolvedFactError, match="recorded confirmation"):
        dataclasses.replace(F, chain=tuple(dataclasses.replace(s, verification=V.VERIFIED_HUMAN) for s in F.chain))
    a, c = confirm(analysed(F), gf.VAR_36)
    other = HumanConfirmation("Eve", c.at, "e" * 64, VER, c.documents, "approvals:rec-2", "approvals:sig-2")
    with pytest.raises(ResolvedFactError, match="does not carry|bound record"):
        dataclasses.replace(a, chain=tuple(dataclasses.replace(s, confirmation=other) for s in a.chain))


def test_probe_P7_withholding_statuses_may_carry_any_analysis():
    for name, f in FACTS.items():
        if f.status in VALUE_STATUSES:
            continue
        g = analysed(f, reasons=(R.TRUNCATED,), docs=tuple(DocumentAnalysis(s, v, "", (R.MODEL_NEGATIVE, R.UNREAD_CANDIDATES), 3)
                                                          for s, v in sorted({(e.source_id, e.source_version) for e in f.evidence})))
        assert ResolvedFact.from_dict(g.to_dict()) == g, name
        assert not g.presents_value_as_current and RENDERING[g.status].may_present_value_as_current is False


def test_probe_P8_a_mutated_object_fails_the_shared_validator():
    a = analysed(F)
    w = a.to_dict()
    object.__setattr__(a.analysis, "reasons", (R.TRUNCATED,))       # Python cannot forbid this; the validator catches it
    with pytest.raises(ResolvedFactError):
        validate_fact(a.to_dict())
    assert validate_fact(w) is not None


@pytest.mark.parametrize("wire", [
    {"source_id": "s", "source_version": "v", "reasons": ["timeout", "timeout"], "complete": False},   # duplicate
    {"source_id": "s", "source_version": "v", "reasons": ["ok"], "complete": True},                   # unknown
    {"source_id": "s", "source_version": "v", "reasons": "timeout", "complete": False},               # a string
    {"source_id": "s", "source_version": "v", "reasons": None, "complete": True},                     # null
    {"source_id": "s", "source_version": "v", "reasons": "", "complete": True},                       # empty string
    {"source_id": "s", "source_version": "v", "reasons": [], "complete": 1},                          # int, not bool
    {"source_id": "s", "source_version": "v", "reasons": [], "complete": False},                      # does not follow
    {"source_id": "s", "source_version": "v", "reasons": [], "complete": True, "unresolved_candidates": 2},   # H1
])
def test_probe_P9_strict_wire_types(wire):
    with pytest.raises(AnalysisError):
        DocumentAnalysis.from_dict(wire)


def test_probe_P9_nulls_and_identity():
    with pytest.raises(ResolvedFactError):
        ResolvedFact.from_dict({**analysed(F).to_dict(), "analysis": None})
    with pytest.raises(ResolvedFactError):
        ResolvedContext.from_dict({**GOLDEN["context"]["wire"], "schema": CONTEXT_SCHEMA_V2, "analysis": None})
    with pytest.raises(AnalysisError):                                         # L3: (source_id, source_version) is the key
        FactAnalysis((doc(path=""), doc(R.TIMEOUT, path="x")), (), VER, AT)


def test_probe_P10_rendering_has_no_disclosable_exception():
    assert RENDERING[FactStatus.INCOMPLETE].may_present_value_as_current is False
    assert all(not r.may_present_value_as_current for s, r in RENDERING.items() if s not in VALUE_STATUSES)


def test_a_confirmed_fact_may_list_the_family_documents_its_confirmation_depended_on():
    fam = DocumentAnalysis("registration-1", "f" * 64)
    with pytest.raises(ResolvedFactError, match="not evidence"):
        analysed(F, docs=(*evidence_docs(F), fam))
    docs = tuple(sorted({e.source_version for e in F.evidence} | {fam.source_version}))
    a, c = confirm(F, gf.VAR_36, documents=docs, analysis_docs=(*evidence_docs(F), fam))
    assert fam.source_version in c.documents and a.analysis.complete and validate_fact(a.to_dict()) == a


def test_probe_p2_stale_family_document_and_late_confirmation():
    base = analysed(F)
    with pytest.raises(ResolvedFactError, match="not current"):
        confirm(base, gf.VAR_36, documents=(gf.SHA_VAR, "9" * 64))           # an old version of another family document
    a, c = confirm(base, gf.VAR_36)
    late = tuple(dataclasses.replace(x, effective_from="2030-01-01") if x.ref == gf.VAR_36 else x for x in a.evidence)
    with pytest.raises(ResolvedFactError):                                    # confirmation does not bypass time
        dataclasses.replace(a, evidence=late, chain=(dataclasses.replace(a.chain[0], effective_from="2030-01-01"),))


# ============================================================================================== properties (M2)
def test_property_every_single_reason_and_every_mixture_withholds_a_value():
    rng = random.Random(SEED)
    reasons = list(R)
    for i in range(300):
        doc_r = tuple(rng.sample(reasons, rng.randint(0, 3)))
        fact_r = tuple(rng.sample(reasons, rng.randint(0, 2)))
        docs = evidence_docs(F, **{gf.SHA_VAR: doc_r})
        a = FactAnalysis(docs, fact_r, VER, AT)
        assert a.complete == (not doc_r and not fact_r), (SEED, i)
        if a.complete:
            assert dataclasses.replace(gf.bind(F), analysis=a).analysis.complete
        else:
            with pytest.raises(ResolvedFactError, match="complete analysis"):
                dataclasses.replace(gf.bind(F), analysis=a)
            for name in ("unresolved_proposed", "incomplete"):
                g = gf.bind(FACTS[name])
                gd = tuple(DocumentAnalysis(s, v, "", doc_r) for s, v in sorted({(e.source_id, e.source_version)
                                                                                   for e in g.evidence}))
                assert dataclasses.replace(g, analysis=FactAnalysis(gd, fact_r, VER, AT)).analysis is not None


def test_property_wire_tampering_is_refused():
    rng = random.Random(SEED)
    a, _ = confirm(analysed(F), gf.VAR_36)
    w = a.to_dict()
    assert validate_fact(w, verifier_version=VER) == a
    tampers = [
        lambda d: d["analysis"].__setitem__("complete", False),
        lambda d: d["analysis"]["documents"][0].__setitem__("reasons", ["timeout"]),
        lambda d: d["analysis"].__setitem__("documents", []),
        lambda d: d["analysis"].__setitem__("verifier_version", "x"),
        lambda d: next(e for e in d["evidence"] if "confirmation" in e)["confirmation"].__setitem__("person", "Mallory"),
        lambda d: next(e for e in d["evidence"] if "confirmation" in e)["confirmation"].__setitem__("documents", [gf.SHA_VAR]),
        lambda d: next(e for e in d["evidence"] if "confirmation" in e).__setitem__("verification", "verified_rule"),
        lambda d: d.__setitem__("schema", FACT_SCHEMA),
        lambda d: d["chain"][0].pop("confirmation"),
    ]
    for i in rng.sample(range(len(tampers)), len(tampers)):
        d = json.loads(json.dumps(w))
        tampers[i](d)
        with pytest.raises((GraphContractError, ResolvedValidationError)):
            if validate_fact(d, verifier_version=VER).to_dict() == w:      # a change the rules accept must still show
                raise ResolvedValidationError("unchanged")                  # pragma: no cover


@pytest.mark.parametrize("case", ["condition", "conflict"])
def test_a_confirmation_does_not_bypass_conditions_or_conflicts(case):
    a, c = confirm(analysed(F), gf.VAR_36)
    if case == "condition":
        with pytest.raises(ResolvedFactError, match="conditional|another relationship"):
            dataclasses.replace(a, chain=(dataclasses.replace(a.chain[0], condition_state=ConditionState.UNKNOWN),))
    else:
        conflicted = FACTS["conflicted"]
        assert conflicted.status is FactStatus.CONFLICTED and conflicted.value is None
        with pytest.raises(ResolvedFactError):
            dataclasses.replace(conflicted, status=FactStatus.IN_FORCE, value=a.value)


def test_confirmation_records_are_complete():
    base = dict(person="A. Reviewer", at="2026-12-06T20:00:00Z", binding="e" * 64, verifier_version="2",
                documents=(gf.SHA_VAR,), approval_ref="approvals:1", signature_ref="approvals:sig-1")
    for kw in (dict(person=""), dict(binding="E" * 64), dict(documents=()), dict(verifier_version=""), dict(approval_ref=""),
               dict(signature_ref=""),
               dict(documents=(gf.SHA_VAR, gf.SHA_VAR))):
        with pytest.raises(GraphContractError):
            HumanConfirmation(**{**base, **kw})


def test_v1_facts_and_contexts_keep_their_ids():
    for name, f in GOLDEN["facts"].items():
        fact = ResolvedFact.from_dict(f["wire"])
        assert fact.to_dict() == f["wire"] and fact.id == f["id"], name
        assert validate_fact(f["wire"], require_analysis=False).id == f["id"]
    ctx = ResolvedContext.from_dict(GOLDEN["context"]["wire"])
    assert ctx.id == GOLDEN["context"]["id"] and "analysis" not in ctx.to_dict()


def test_schema_lists_the_new_records():
    defs = json.loads(DEFAULT_PATH.read_text())["$defs"]
    assert {"DocumentAnalysis", "FactAnalysis", "HumanConfirmation"} <= set(defs)
    assert defs["ResolvedFact"]["properties"]["schema"]["enum"] == [FACT_SCHEMA, FACT_SCHEMA_V2]
    assert "confirmation" in defs["EvidenceItem"]["properties"] and "confirmation" in defs["ChainStep"]["properties"]
    assert "approval_ref" in defs["HumanConfirmation"]["required"]
    assert defs["DocumentAnalysis"]["properties"]["reasons"]["items"]["enum"] == [r.value for r in R]
