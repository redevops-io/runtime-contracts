"""Single-rule tests for the text and parse helpers the validator reads evidence with (raw_states_value, raw_in_text,
match_lifecycle, resolve_title, free_text_problem, ...). Each pins one rule the answer-level pack does not isolate, so a
mutant that weakens only that rule fails here."""
from __future__ import annotations

from datetime import timezone
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from runtime_contracts.graph import resolved as R
from runtime_contracts.graph.analysis import parse_utc
from runtime_contracts.graph.resolved import ResolvedFactError
from runtime_contracts.graph.typed_value import TypedValue, parse_duration, parse_money, parse_percent


def _money(amount, cur="USD", raw=None, exp=None):
    return TypedValue.money(amount, cur, raw=raw or f"{cur} {amount}", minor_exponent=exp)


def _rate(amount, per, raw, cur="USD"):
    return TypedValue.rate(_money(amount, cur, raw=f"{cur} {amount}"), per, raw=raw)


# ---------------------------------------------------------------------------------------------- dates and times
def test_parse_utc_is_aware_utc():
    assert parse_utc("2023-06-01T10:00:00Z", "t").tzinfo is timezone.utc


def test_req_date_refuses_empty_unless_allowed_and_reads_leap_days():
    with pytest.raises(ResolvedFactError):
        R._req_date("", "effective_from")
    assert R._req_date("", "effective_from", allow_empty=True) == ""
    assert R._req_date("2024-02-29", "effective_from") == "2024-02-29"
    with pytest.raises(ResolvedFactError):
        R._req_date("2023-02-29", "effective_from")


def test_parse_date_template_forms():
    assert R.parse_date("1st June 2023") == "2023-06-01"
    assert R.parse_date("1 Jun. 2023") == "2023-06-01"
    assert R.parse_date("1 Jun 2023") == "2023-06-01"
    assert R.parse_date("June 1, 2023") == "2023-06-01"
    assert R.parse_date("2023-06-01") == "2023-06-01"
    assert R.parse_date("June x, 2023") == ""
    assert R.parse_date("1 Smarch 2023") == ""
    assert R.parse_date("1 June") == ""


def test_date_states_both_written_forms():
    assert R._date_states("13 January 2023", "2023-01-13")
    assert R._date_states("January 13, 2023", "2023-01-13")
    assert not R._date_states("January 13, 2023", "2023-01-14")
    assert not R._date_states("January 13, 2024", "2023-01-13")
    assert not R._date_states("13 Smarch 2023", "2023-01-13")
    assert not R._date_states("Smarch 13, 2023", "2023-01-13")
    assert not R._date_states("١٣ January 2023", "2023-01-13")      # Arabic-Indic digits are not read
    assert not R._date_states("January 13 2023", "2023-01-13")
    assert not R._date_states("January \u0661\u0663, 2023", "2023-01-13")


def test_stated_effect():
    assert R._stated_effect("This applies with immediate effect.") == "immediate"
    assert R._stated_effect("This applies with effect from 1 June 2023.") == "2023-06-01"
    assert R._stated_effect("with effect from 1 June 2023 and as of 2 June 2023") == "conflict"
    assert R._stated_effect("with effect from 31 February 2023") == "conflict"
    assert R._stated_effect("no date here") == ""


# ---------------------------------------------------------------------------------------------- signing order
def _ch(doc, eff, signed):
    return NS(source_version=doc, effective_from=eff, signed=signed)


def test_signing_order_incomplete_compares_every_pair():
    x, y = "a" * 64, "b" * 64
    # only the first and third changes are unordered (same signing day, different effective dates)
    four = [_ch(x, "2023-01-01", "2022-12-01"), _ch(x, "2023-03-01", "2022-11-01"), _ch(y, "2023-03-01", "2022-12-01"),
            _ch(x, "2023-03-01", "2022-10-01")]
    assert R.signing_order_incomplete(four)


def test_signing_order_incomplete_skips_a_same_document_pair_without_stopping():
    x, y = "a" * 64, "b" * 64
    three = [_ch(x, "2023-01-01", "2022-12-01"), _ch(x, "2023-03-01", "2022-11-01"), _ch(y, "2023-03-01", "2022-12-01")]
    assert R.signing_order_incomplete(three)


def test_signing_order_incomplete_skips_a_same_day_pair_without_stopping():
    x, y = "a" * 64, "b" * 64
    three = [_ch(x, "2023-01-01", "2022-12-01"), _ch(y, "2023-01-01", "2022-11-01"), _ch(y, "2023-03-01", "2022-12-01")]
    assert R.signing_order_incomplete(three)


# ---------------------------------------------------------------------------------------------- titles and templates
def test_instrument_title():
    assert R.instrument_title("This Variation") == "variation"
    assert R.instrument_title("DEED between A and B") == "deed"
    assert R.instrument_title("ABC between A and B") == ""


def test_match_lifecycle_fields_exactly():
    assert R.match_lifecycle("The revocation of the Variation by the Deed of Release is withdrawn.") == (
        "void_revocation", {"t": "variation", "d": "", "e": "", "by": "deed of release"})
    assert R.match_lifecycle("With effect from 1 June 2023, the Variation is revoked.") == (
        "revocation", {"t": "variation", "d": "", "e": "2023-06-01"})
    assert R.match_lifecycle("The Variation is revoked as of 1 June 2023.") == (
        "revocation", {"t": "variation", "d": "", "e": "2023-06-01"})
    assert R.match_lifecycle("This Variation remains in force until 1 June 2023.") == (
        "expiry", {"t": "variation", "e": "2023-06-01"})
    assert R.match_lifecycle("The Variation shall be revoked with effect from 1 June 2023.") == (
        "revocation", {"t": "variation", "d": "", "e": "2023-06-01"})
    assert R.match_lifecycle("This Variation expires on 1 June 2023.") == ("expiry", {"t": "variation", "e": "2023-06-01"})


def test_match_lifecycle_refuses_two_effective_dates():
    assert R.match_lifecycle("With effect from 1 June 2023, the Variation is revoked with effect from 2 June 2023.") is None


def test_match_lifecycle_refuses_a_look_alike_letter_in_either_title():
    assert R.match_lifecycle("The Varıation is revoked.") is None
    assert R.match_lifecycle("The revocation of the Variation by the Deed of Varıation is withdrawn.") is None


def test_resolve_title_by_full_title_before_kind_word():
    d = "2023-01-01"
    heads = {"A": ("variation", d), "B": ("second variation", d)}
    assert R.resolve_title("variation", d, heads) == "A"


def test_resolve_title_kind_word_with_its_date():
    d = "2023-01-01"
    heads = {"A": ("amendment no one to the master services agreement", d), "M": ("master services agreement", d)}
    assert R.resolve_title("amendment", d, heads) == "A"
    assert R.resolve_title("amendment", "2023-02-02", heads) is None
    assert R.resolve_title("agreement", d, {"A": ("amendment to the master services agreement", d)}) is None
    assert R.resolve_title("agreement", d, {"A": ("amendment to master agreement", d)}) is None


def test_resolve_title_a_plain_word_never_resolves_through_kinds():
    assert R.resolve_title("second", "", {"A": ("second variation", "")}) is None


def test_refers_to_instrument():
    assert R.refers_to_instrument("the Variation", [], base=False)
    assert R.refers_to_instrument("all prior Amendments", [], base=False)
    assert R.refers_to_instrument("the amendment this agreement", [], base=True)
    assert not R.refers_to_instrument("under this Agreement", [], base=True)


# ---------------------------------------------------------------------------------------------- free text
def test_free_text_problem_names_the_problem():
    assert R.free_text_problem(5) == "not a string"
    assert R.free_text_problem("a € sign") == "a currency symbol"
    assert R.free_text_problem("ten apples") == "a number word"
    assert R.free_text_problem("in dollars") == "a currency"
    assert R.free_text_problem("IV days") == "a roman numeral with a unit"
    assert R.free_text_problem("plain words") == ""


def test_strip_figures():
    assert R.strip_figures("a​b") == "ab"
    assert R.strip_figures("a\tb") == "a\tb"
    assert R.strip_figures("ten apples", replacement="one") == "one one"


def test_states_value_figure():
    assert R.states_value_figure("10 Percent")
    assert not R.states_value_figure("within the days agreed")
    assert R.states_value_figure("for ten days")
    assert R.states_value_figure("pay ten dollars each")


def test_digit_spelled_keeps_a_trailing_q():
    assert R.digit_spelled("abq") == "abq"
    assert R.digit_spelled("verifier-qc") == "verifier-2"


# ---------------------------------------------------------------------------------------------- signs
def test_sign_word_reads_a_no_break_space():
    assert R.sign_word("reduced by 10%") == "reduced by"


# ---------------------------------------------------------------------------------------------- raw_in_text
def test_raw_in_text_bounds():
    assert not R.raw_in_text("", "abc")
    assert not R.raw_in_text("36 months", "twelve weeks")
    assert R.raw_in_text("36 months", "36 months apply")
    assert R.raw_in_text("36 months", "36 months, not 36 months")
    assert not R.raw_in_text("36 months", "x36 months")
    assert R.raw_in_text("36 months", "x,36 months")
    assert not R.raw_in_text("36 months", "1,36 months")
    assert R.raw_in_text("36 months", "-36 months, clause 5")
    assert not R.raw_in_text("36 months", "36 months,5 days")
    assert not R.raw_in_text("36 months", "36 months,5")
    assert R.raw_in_text("36 months", "5 36 months")
    assert not R.raw_in_text("36 months", "€ 36 months")
    assert not R.raw_in_text("36 months", "no 36 months")
    assert R.raw_in_text("36 months", "not 36 months, 36 months, not 36 months")
    assert R.raw_in_text("..", "no ...")
    assert R.raw_in_text("36 months", "36 months" + "." * 51 + "is deleted")
    assert not R.raw_in_text("36 months", "36 months" + "." * 50 + "is deleted")


# ---------------------------------------------------------------------------------------------- raw_states_value
def test_raw_states_value_rates():
    assert R.raw_states_value(_rate("50", "hour", "USD 50 per hour"))
    assert not R.raw_states_value(_rate("50", "hour", "USD 50 per day"))
    assert R.raw_states_value(_rate("50", "hour", "USD 50 hourly"))
    assert not R.raw_states_value(_rate("50", "hour", "USD 50"))
    assert R.raw_states_value(_rate("50", "hour", "plus USD 50 per hour"))


def _pct_rate(amount, raw):
    return TypedValue.rate(TypedValue.percent(amount, raw=amount + "%"), "year", raw=raw)


def test_raw_states_value_signed_rates():
    assert R.raw_states_value(_pct_rate("-5", "minus 5% per year"))
    assert R.raw_states_value(_pct_rate("5", "plus 5% per year"))
    assert not R.raw_states_value(_pct_rate("5", "minus 5% per year"))
    assert not R.raw_states_value(_pct_rate("-5", "plus 5% per year"))
    assert R.raw_states_value(_pct_rate("-5", "5% per year adjustment (decreased)"))
    assert not R.raw_states_value(_pct_rate("5", "5% per year adjustment (decreased)"))


def test_raw_states_value_counts():
    c = TypedValue.count
    assert R.raw_states_value(c(3, raw="three (3) sites"))
    assert not R.raw_states_value(c(3, raw="four (3) sites"))
    assert not R.raw_states_value(c(3, raw="3 usd"))
    assert not R.raw_states_value(c(3, raw="3 aed"))           # a currency code that is no currency name
    assert not R.raw_states_value(c(22, raw="twenty-two (22) sites"))
    assert not R.raw_states_value(c(21, raw="twenty-one (21) sites"))
    assert not R.raw_states_value(c(4, raw="3 sites"))
    assert R.raw_states_value(c(0, raw="0 sites"))
    assert not R.raw_states_value(c(3, raw="3 days"))


def test_raw_states_value_refuses_a_raw_that_is_not_plain():
    assert not R.raw_states_value(_money("500", raw="USD 500"))


# ---------------------------------------------------------------------------------------------- arithmetic
def test_scale_and_is_negative():
    three = TypedValue.count(3, raw="3")
    assert R._scale(three, Decimal("0.5")) is None
    assert R._scale(three, Decimal(2)).value_key() == {"n": 6} or R._scale(three, Decimal(2)).n == 6
    assert not R._is_negative(TypedValue.count(0, raw="0"))
    assert R._is_negative(_pct_rate("-5", "minus 5% per year"))
    assert not R._is_negative(_rate("50", "hour", "USD 50 per hour"))


def test_apply_relative_money_minor_units():
    base = _money("1.00", "XTS", exp=2)
    delta = _money("5", "XTS", raw="XTS 5", exp=0)
    got = R.apply_relative(base, delta)
    assert got is not None and got.amount_minor == 600
    assert R.apply_relative(_money("5", "XTS", raw="XTS 5", exp=0), base) is None
