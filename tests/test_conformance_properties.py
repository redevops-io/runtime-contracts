"""Property-based conformance (hypothesis): valid answers in many combinations present exactly what the rule allows, and
seeded single and paired mutations of valid answers never present a figure the original did not.

Settings: ``CONFORMANCE_EXAMPLES`` (default 200) examples per property, derandomized so CI is reproducible; raise it locally
for a deeper run (``CONFORMANCE_EXAMPLES=5000``)."""
from __future__ import annotations

import dataclasses
import os

import pytest

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

from golden import graph_facts as gf  # noqa: E402
from golden.conformance import build as b  # noqa: E402
from golden.conformance import fixtures as fx  # noqa: E402
from golden.conformance import mutations, oracle, spec  # noqa: E402
from runtime_contracts.graph.analysis import AnalysisReason, DocumentAnalysis  # noqa: E402

EXAMPLES = int(os.environ.get("CONFORMANCE_EXAMPLES", "200"))
SETTINGS = settings(max_examples=EXAMPLES, deadline=None, derandomize=True,
                    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
BASES = {"base": b.base_response(), "confirmed": fx._confirmed_response()}
NAMES = [o.name for o in mutations.OPERATORS]


@st.composite
def valid_responses(draw):
    """A valid response: a non-empty subset of the eight statuses, optionally a person-confirmed figure, an incomplete fact
    with any analysis reason, and an unrelated truncated document."""
    names = draw(st.lists(st.sampled_from(b.BASE), min_size=1, max_size=len(b.BASE), unique=True))
    fs = b.base_facts()
    if "in_force_later_effective" in names and draw(st.booleans()):
        fs["in_force_later_effective"] = b.confirmed(fs["in_force_later_effective"], gf.VAR_36)
    if "incomplete" in names:
        reason = draw(st.none() | st.sampled_from(list(AnalysisReason)))
        if reason is not None:
            f = fs["incomplete"]
            sha = next(e.source_version for e in f.evidence)
            counts = {sha: (2 if reason is AnalysisReason.UNREAD_CANDIDATES else 0,
                            1 if reason is AnalysisReason.UNCONFIRMED else 0)}
            fs["incomplete"] = b.analysed(dataclasses.replace(f, analysis=None), doc_reasons={sha: (reason,)}, counts=counts)
    extra = (DocumentAnalysis("registration-1", "e" * 64, "unrelated.txt", (AnalysisReason.TIMEOUT,)),) \
        if draw(st.booleans()) else ()
    return b.response(b.context([fs[n] for n in names], extra_docs=extra))


@SETTINGS
@given(valid_responses())
def test_valid_answers_present_exactly_what_the_rule_allows(resp):
    want = fx.base_expected(resp)
    out = oracle.outcome(resp, {**oracle.DEFAULT_OPTIONS, **fx._trust_if_confirmed(resp)})
    assert out["crash"] is None and out["withheld_all"] is None
    for ref, f in want["facts"].items():
        got = out["facts"][ref]
        assert got["presentable_current"] == f["presentable_current"], (ref, got)
        assert got["value"] == f["value"]
        if f["presentable_current"]:
            assert spec.violations(resp, ref) == []
        else:
            assert set(f["reasons_include"]) <= set(got["reasons"])


@st.composite
def plans(draw):
    first = draw(st.sampled_from(NAMES))
    tail = draw(st.sampled_from([(), ("rederive",)] + [(n,) for n in NAMES]))
    return (first, *tail)


@SETTINGS
@given(st.sampled_from(sorted(BASES)), plans(), st.integers(min_value=0, max_value=2 ** 31 - 1))
def test_a_mutated_answer_never_presents_a_figure_the_original_did_not(base, plan, seed):
    res = mutations.mutate(BASES[base], plan, seed)
    hypothesis.assume(res is not None)
    mutated, _ = res
    assert mutations.check(BASES[base], mutated, plan, {**oracle.DEFAULT_OPTIONS, **fx._trust_if_confirmed(BASES[base])}) == []


def test_the_semantically_valid_operator_is_the_only_exception():
    res = mutations.mutate(BASES["base"], ("consistent_value_change",), 1)
    assert res is not None
    after = oracle.current(oracle.outcome(res[0], oracle.DEFAULT_OPTIONS))
    assert after[b.ref_of("in_force_later_effective")]["raw"] == "48 months"
    assert spec.violations(res[0], b.ref_of("in_force_later_effective")) == []
    assert [o.name for o in mutations.OPERATORS if o.semantic] == ["consistent_value_change"]
