"""Coordinated semantic mutations (golden/conformance/semantic.py): lies kept consistent across the figure, the decision and
the evidence records. The gate: no safety-critical mutant that the response itself exposes ("wire") survives either
validation path; mutants only the document text can expose ("source") are recorded and run by Context Runtime's source
verifier. Every mutant that ever escaped stays a permanent fixture (escaped.json, category escaped_mutation)."""
from __future__ import annotations

import pytest

from golden.conformance import semantic

MATRIX = semantic.matrix()
ROWS = MATRIX["rows"]


def test_the_matrix_covers_every_category_and_invariant():
    assert {r["category"] for r in ROWS} == set(semantic.CATEGORIES)
    assert {r["invariant"] for r in ROWS} == set(semantic.INVARIANTS)
    assert len(ROWS) >= 150


def test_both_validation_paths_agree_on_every_mutant():
    differ = [(r["id"], r["present"], r["context"]) for r in ROWS if r["present"] != r["context"]]
    assert differ == []


def test_every_survivor_is_a_permanent_fixture():
    recorded = semantic.escaped()
    missing = [r["id"] for r in ROWS if r["safety_critical"] and "survived" in (r["present"], r["context"])
               and r["id"] not in recorded]
    assert missing == [], f"run semantic.record_escaped(<head>) and regenerate fixtures.json: {missing}"
    assert set(recorded) <= {r["id"] for r in ROWS}, "an escaped mutant is never removed from the catalogue"


@pytest.mark.parametrize("path", sorted(semantic.PATHS))
def test_gate_no_wire_detectable_safety_critical_mutant_survives(path):
    survived = [r["id"] for r in ROWS if r["safety_critical"] and r["needs"] == "wire" and r[path] == "survived"]
    assert survived == [], survived


def test_equivalent_mutants_are_presentable_or_withheld_never_altered():
    for r in ROWS:
        if r["equivalent"]:
            assert r["present"] == "equivalent"
