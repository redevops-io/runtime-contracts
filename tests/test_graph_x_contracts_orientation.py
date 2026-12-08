"""The x-contracts orientation table: every closure relation of the vocabulary has an orientation, and a derived slot's
dependencies reach its inputs (P5c task 5)."""
from runtime_contracts.graph import x_contracts as X


def test_every_x_contracts_closure_relation_has_an_orientation():
    v = X.contracts_vocabulary()
    closure = {t for t in v.closure_types() if t.startswith("x-contracts.")} | {"core.derived_from"}
    assert closure <= set(X.CLOSURE_ORIENTATION)
    assert set(X.CLOSURE_ORIENTATION.values()) <= {"forward", "reverse", "symmetric"}
    assert "core.unknown" not in X.CLOSURE_ORIENTATION


def test_derived_from_joins_two_slots_only():
    rule = X.EDGE_RULES["core.derived_from"]
    assert rule.src == frozenset({"slot"}) and rule.dst == frozenset({"slot"})
    assert X.CLOSURE_ORIENTATION["core.derived_from"] == "forward"     # the derived slot depends on its input
