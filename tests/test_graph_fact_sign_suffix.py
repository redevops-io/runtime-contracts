"""A sign stated after the figure ("50% adjustment (decreased)") is a stated sign: the strict parser reads it, it agrees with
the value, and it is a sign word for every rule that keeps deltas off set values."""
from __future__ import annotations

import pytest

from runtime_contracts.graph.resolved import SIGN_SUFFIXES, raw_states_value, sign_word
from runtime_contracts.graph.typed_value import TypedValue


@pytest.mark.parametrize("raw,amount,ok", [
    ("50% adjustment (decreased)", "-50", True),
    ("50% adjustment (reduced)", "-50", True),
    ("50% adjustment (lowered)", "-50", True),
    ("50% adjustment (increased)", "50", True),
    ("50% adjustment (raised)", "50", True),
    ("50% adjustment (decreased)", "50", False),      # the stated sign disagrees with the value
    ("50% adjustment (increased)", "-50", False),
    ("50%", "-50", False),                             # a negative value needs a stated sign
    ("50% adjustment", "-50", False),
    ("50% adjustment (decreased) or more", "-50", False),
])
def test_a_suffix_states_the_sign(raw, amount, ok):
    assert raw_states_value(TypedValue.percent(amount, raw=raw)) is ok


def test_a_suffix_is_a_sign_word():
    for w in SIGN_SUFFIXES:
        assert sign_word(f"10% {w}") == w
    assert sign_word("10%") == ""


def test_a_money_delta_with_a_suffix():
    v = TypedValue.money("-500", "USD", raw="USD 500 adjustment (decreased)")
    assert raw_states_value(v)
