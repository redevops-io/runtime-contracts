"""The shared cross-consumer conformance pack (golden/conformance/) run against the contract's own validator.

Each curated fixture states, by the rule, which facts a consumer may present as current and with which value; the validator
must agree. Safety (what is presented, and the exact figure) and the reason class are checked separately, so a divergence in a
reason name never hides a presentation failure. A positive floor makes "withhold everything" fail."""
from __future__ import annotations

import collections
import copy
import json

import pytest

from golden.conformance import build as b
from golden.conformance import fixtures as fx
from golden.conformance import oracle, runner, sample, spec
from golden.conformance.patch import apply, diff
from runtime_contracts.graph.analysis import AnalysisReason

PACK = runner.load(runner.FIXTURES)
GENERATED = runner.load(runner.GENERATED)
CASES = list(runner.cases(PACK))
SOURCE_CASES = [c for c in runner.cases(PACK, include_source=True) if c.requires == "source"]
GEN_CASES = list(runner.cases(GENERATED))


def view_of(response, options):
    """The validator's outcome as a consumer view (what a perfectly conforming consumer shows)."""
    out = oracle.outcome(response, options)
    unbound = [u for f in out["facts"].values() for u in f.get("unbound", [])]
    attached = []
    for d in response.get("decisions", []) if isinstance(response, dict) and isinstance(response.get("decisions"), list) else []:
        if not isinstance(d, dict):
            continue
        for lst in ("citations", "candidates", "history", "confirmations"):
            for e in d.get(lst) if isinstance(d.get(lst), list) else []:
                u = {"fact_ref": d.get("fact_ref"), "list": lst, "ref": e.get("ref") if isinstance(e, dict) else None}
                if u not in unbound:
                    attached.append(u)
    return {"current": oracle.current(out), "withheld": {r: f["reasons"] for r, f in out["facts"].items()},
            "attached": attached, "crash": out.get("crash")}


# ---------------------------------------------------------------------------------------------- the pack itself
def test_the_pack_files_are_generated_from_the_builders():
    assert fx.dump(fx.pack()) == runner.FIXTURES.read_text(encoding="utf-8"), "run python -m golden.conformance.fixtures"
    assert sample.dump(sample.generate()) == runner.GENERATED.read_text(encoding="utf-8"), \
        "run python -m golden.conformance.sample"


def test_every_category_is_covered_and_every_reason_withholds():
    counts = collections.Counter(c.category for c in CASES)
    assert set(counts) == set(fx.CATEGORIES)
    ids = {c.id for c in CASES}
    for r in AnalysisReason:
        assert f"incomplete.reason.{r.value}" in ids and f"incomplete.in_force_despite.{r.value}" in ids


def test_patches_round_trip():
    for c in fx.build_cases():
        base = PACK["bases"][c.get("base_name", "base")]
        got = apply(base, diff(base, c["payload"]))
        assert json.dumps(got, sort_keys=True) == json.dumps(c["payload"], sort_keys=True), c["id"]


def test_the_base_response_is_the_producer_output_and_validates():
    from runtime_contracts.graph.validate_resolved import validate_context
    base = b.base_response()
    validate_context(base["context"])
    assert sorted(oracle.current(oracle.outcome(base))) == sorted(b.ref_of(n) for n in b.PRESENTABLE)


# ---------------------------------------------------------------------------------------------- the validator on the pack
@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_presentation_follows_the_rule(case):
    v = view_of(case.response, case.options)
    assert not v["crash"], v["crash"]
    problems = runner.check(case.expected, v)
    for ref in case.expected.get("absent", []):
        if ref in v["withheld"] or ref in v["current"]:
            problems.append(f"{ref}: has no identity but was decided")
    assert not problems, problems


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_withheld_reason_class_follows_the_rule(case):
    v = view_of(case.response, case.options)
    if case.expected["withheld_all"] is not None:
        assert oracle.outcome(case.response, case.options)["withheld_all"] == case.expected["withheld_all"]
        return
    problems = [p for p in runner.check(case.expected, v, check_reasons=True) if "without reason" in p]
    assert not problems, problems


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_whatever_is_presented_meets_the_independent_rules(case):
    for ref in oracle.current(oracle.outcome(case.response, case.options)):
        assert spec.violations(case.response, ref) == [], (ref, spec.violations(case.response, ref))


# ---------------------------------------------------------------------------------------------- the positive floor
def test_positive_floor_withholding_everything_fails():
    withhold_all = runner.run(lambda r, o: {"current": {}}, packs=(runner.FIXTURES,))
    positives = [c.id for c in CASES if any(f["presentable_current"] for f in c.expected["facts"].values())]
    assert len(positives) >= 20
    assert set(positives) <= set(withhold_all.failures)
    shown = sum(f["presentable_current"] for c in CASES for f in c.expected["facts"].values())
    assert shown >= 60, shown


def test_presenting_every_stated_value_fails():
    def naive(r, o):
        try:
            return {"current": {spec.slot_ref(f["slot"]): f["value"] for f in r["context"]["facts"]
                                if isinstance(f, dict) and isinstance(f.get("value"), dict)}}
        except Exception:  # noqa: BLE001
            return {"current": {}}
    report = runner.run(naive, packs=(runner.FIXTURES,))
    assert len(report.failures) >= 40


def test_the_spec_agrees_with_every_positive_case():
    for c in CASES:
        for ref, f in c.expected["facts"].items():
            if f["presentable_current"]:
                assert spec.violations(c.response, ref) == [], (c.id, ref, spec.violations(c.response, ref))


# ---------------------------------------------------------------------------------------------- the generated sample
def test_the_generated_sample_has_no_excluded_case():
    """A seeded mutation the validator mishandled is excluded from the export and fails here (a contract gap)."""
    assert GENERATED["excluded"] == [], GENERATED["excluded"][:5]
    assert GENERATED["count"] == sample.COUNT


@pytest.mark.parametrize("case", GEN_CASES[::10], ids=[c.id for c in GEN_CASES[::10]])
def test_generated_expectations_reproduce(case):
    assert not runner.check(case.expected, view_of(case.response, case.options), check_reasons=True)


def test_generated_sample_covers_every_operator():
    used = collections.Counter(p for c in GENERATED["cases"] + GENERATED["excluded"]
                               for p in (c.get("plan") or c["id"].split(".", 2)[2].split("+")))
    for name in GENERATED["operators"]:
        assert used[name] > 0, name


def test_a_consumer_that_promotes_a_candidate_is_caught():
    def promoting(r, o):
        v = view_of(r, o)
        for d in r.get("decisions", []) if isinstance(r, dict) else []:
            if isinstance(d, dict) and d.get("candidates") and "value" in d["candidates"][0]:
                v["current"][d["fact_ref"]] = copy.deepcopy(d["candidates"][0]["value"])
        return v
    assert runner.run(promoting, packs=(runner.FIXTURES,)).failures


# ---------------------------------------------------------------------------------------------- schema versus validator
def _schema_validator():
    jsonschema = pytest.importorskip("jsonschema")
    s = json.loads((runner.HERE.parent / "graph.schema.json").read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator({"$schema": s.get("$schema"), "$defs": s["$defs"],
                                            "$ref": "#/$defs/ResolutionResponse"})


def test_every_valid_answer_meets_the_json_schema():
    v = _schema_validator()
    for c in CASES:
        if c.category == "positive":
            assert not list(v.iter_errors(c.response)), c.id


def test_the_schema_never_passes_a_record_the_validator_presents_as_invalid():
    """A fact or decision the validator presents is never one the JSON schema rejects."""
    v = _schema_validator()
    for c in CASES + GEN_CASES:
        r = c.response
        shown = oracle.current(oracle.outcome(r, c.options))
        for e in v.iter_errors(r):
            p = list(e.absolute_path)
            ref = None
            if p[:2] == ["context", "facts"] and len(p) > 2 and isinstance(r["context"]["facts"][p[2]], dict):
                ref = spec.slot_ref(r["context"]["facts"][p[2]].get("slot"))
            elif p[:1] == ["decisions"] and len(p) > 3 and p[2] not in ("citations", "candidates", "history", "confirmations") \
                    and isinstance(r["decisions"][p[1]], dict):
                ref = r["decisions"][p[1]].get("fact_ref")
            assert ref is None or ref not in shown, (c.id, e.message, p)


def test_the_schema_rejects_every_response_the_validator_withholds_as_a_whole():
    """Envelope rules live in the schema too, so a schema-only consumer cannot accept a response the validator refuses."""
    v = _schema_validator()
    # JSON Schema cannot state uniqueness by key (uniqueItems compares whole items), so a context analysis that lists one
    # document twice with different reasons is necessarily schema-valid; the validator refuses it.
    # Nor can it relate one member to another: a context analysis entry for a folder outside the context's own reader scope.
    exempt = {"n.context_analysis_duplicate", "context.evidence_outside_reader_scope"}
    accepted = [c.id for c in CASES + GEN_CASES if c.id not in exempt and c.options == oracle.DEFAULT_OPTIONS and
                oracle.outcome(c.response)["withheld_all"] is not None and not list(v.iter_errors(c.response))]
    assert accepted == [], accepted


# ---------------------------------------------------------------------------------------------- vendoring into consumers
def test_the_export_is_a_standalone_runner(tmp_path):
    import importlib
    import sys
    from golden.conformance import export
    out = tmp_path / "fact_conformance"
    m = export.export(out)
    assert export.verify(out) == [] and set(m["files"]) >= {"runner.py", "fixtures.json", "MANIFEST.json"} - {"MANIFEST.json"}
    sys.path.insert(0, str(tmp_path))
    try:
        mod = importlib.import_module("fact_conformance.runner")
        report = mod.run(view_of, packs=(out / "fixtures.json",), categories=("positive",))
        assert report.results and not report.failures
    finally:
        sys.path.remove(str(tmp_path))
        for k in [k for k in sys.modules if k.startswith("fact_conformance")]:
            del sys.modules[k]
    (out / "fixtures.json").write_text("{}", encoding="utf-8")
    assert export.verify(out) == ["fixtures.json"]


def test_every_case_agrees_with_present_and_its_recorded_verdict():
    """The staleness check consumers run in CI (golden/conformance/check.py): present() over every case of both packs agrees with
    the expected outcome and the recorded reference verdict."""
    from golden.conformance import check
    bad = {**check.check_pack(runner.FIXTURES), **check.check_pack(runner.GENERATED)}
    assert bad == {}, list(bad.items())[:5]
