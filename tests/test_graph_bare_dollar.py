"""A bare ``$`` states a money value only with an explicit choice of a dollar currency (P5c task 4)."""
import pytest

from runtime_contracts.graph.resolved import raw_states_value
from runtime_contracts.graph.typed_value import DOLLAR_CURRENCIES, TypedValue, TypedValueError, parse_money


def test_a_bare_dollar_is_refused_without_a_currency():
    with pytest.raises(TypedValueError):
        parse_money("$24,100")


@pytest.mark.parametrize("cur", sorted(DOLLAR_CURRENCIES))
def test_a_bare_dollar_with_an_explicit_dollar_currency(cur):
    v = parse_money("$24,100.50", dollar=cur)
    assert v.currency == cur and v.amount_minor == 2410050 and v.raw == "$24,100.50"
    assert raw_states_value(v)


@pytest.mark.parametrize("cur", ["EUR", "GBP", "JPY", "XXX"])
def test_a_bare_dollar_never_states_another_currency(cur):
    with pytest.raises(TypedValueError):
        parse_money("$5", dollar=cur)
    if cur in ("EUR", "GBP"):
        assert not raw_states_value(TypedValue.money("5", cur, raw="$5"))


def test_an_explicit_marker_still_wins_and_must_agree():
    assert parse_money("US$ 5", dollar="AUD").currency == "USD"            # the text's own marker, not the family's choice
    assert not raw_states_value(TypedValue.money("5", "AUD", raw="US$ 5"))
    assert not raw_states_value(TypedValue.money("6", "USD", raw="$5"))    # the amount must be the one written
    assert not raw_states_value(TypedValue.money("5", "USD", raw="$5 per month"))
