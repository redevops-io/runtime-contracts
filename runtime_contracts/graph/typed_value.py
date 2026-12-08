"""``TypedValue``: the closed value type a graph node may carry (``Node.value``).

A contract states facts such as "the Monthly Fee is USD 13,600", "the Warranty Period is 24 months" or "no fee is
payable". To decide which statement is current, a resolver must be able to tell whether two statements give the
same value. ``TypedValue`` makes that decision deterministic and closed:

* **Closed kinds**: ``money``, ``duration``, ``date``, ``count``, ``rate``, ``percent``, ``none`` and ``text``. There
  is no free-form property bag. A value that does not parse into a typed kind is ``text``.
* **One canonical spelling per value.** Amounts are decimal strings in ``rcv1`` decimal form or integers of minor
  units; ``"USD 13,600"`` and ``"13600 USD"`` both become ``{amount_minor: 1360000, currency: USD,
  minor_exponent: 2}``. Durations fold ``week`` into ``7 day`` and ``year`` into ``12 month``; nothing else is
  converted (a month is not a fixed number of days, a business day is not a calendar day, an hour is not a
  fraction of a contractual day).
* **Equality ignores ``raw``** (the verbatim surface text) and nothing else. :func:`compare` returns ``equal``,
  ``different`` or ``incomparable``; ``text`` is never comparable, so it can never make two statements "the same".
* **A value has no identity of its own.** Two equal values in different slots stay two facts. Nothing in these
  contracts relates, merges or links items because their values are equal; the slot a value is stated for is
  what identifies the fact.

The parsing helpers (:func:`parse_money`, :func:`parse_duration`, :func:`parse_percent`) accept a deliberately
small set of digit forms and refuse everything else. They exist so every producer and consumer normalises the
same surface the same way; they are not an extractor (words, other languages and ambiguous symbols are refused).
"""
from __future__ import annotations

import enum
import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date as _date
from decimal import Context, Decimal, Inexact, Rounded
from typing import Any, Dict, FrozenSet, Mapping, Optional

from ..canonical import CanonicalizationError
from ._util import only_keys
from .errors import GraphContractError

TYPED_VALUE_SCHEMA = "aos.typed-value/v1"

MAX_RAW_LEN = 1000
MAX_TEXT_LEN = 2000
MAX_MINOR_EXPONENT = 4
#: Largest number of significant digits an amount may have (a bound on hostile input). Beyond it an amount is
#: refused, never rounded. Below it every amount is exact: the canonical decimal string is formatted from the exact
#: digits (no 28-digit context is involved) and arithmetic runs under :data:`_EXACT`, which traps any rounding.
MAX_SIGNIFICANT_DIGITS = 60
#: An amount's magnitude is bounded too (``|adjusted exponent| <= MAX_SIGNIFICANT_DIGITS``), and so is its text.
MAX_AMOUNT_TEXT = 200
#: Exact arithmetic: any rounding raises instead of changing a value.
_EXACT = Context(prec=80, traps=[Inexact, Rounded])


class TypedValueError(GraphContractError):
    """A typed value is malformed, or a surface string does not normalise unambiguously."""


class ValueKind(str, enum.Enum):
    MONEY = "money"
    DURATION = "duration"
    DATE = "date"
    COUNT = "count"
    RATE = "rate"
    PERCENT = "percent"
    NONE = "none"       # "no fee", "nil", "not applicable": a stated absence, comparable with other ``none``
    TEXT = "text"       # a value that is not typed; never comparable


class DurationUnit(str, enum.Enum):
    HOUR = "hour"
    DAY = "day"                    # calendar day
    BUSINESS_DAY = "business_day"
    WEEK = "week"                  # accepted on input, stored as 7 day
    MONTH = "month"
    YEAR = "year"                  # accepted on input, stored as 12 month


#: Units a canonical duration may carry (``week`` and ``year`` are folded on construction).
CANONICAL_DURATION_UNITS = (DurationUnit.HOUR, DurationUnit.DAY, DurationUnit.BUSINESS_DAY, DurationUnit.MONTH)

#: Periods a rate may be stated per. Not folded: "12% per year" is not "1% per month" in a contract.
RATE_PERIODS = (DurationUnit.HOUR, DurationUnit.DAY, DurationUnit.BUSINESS_DAY, DurationUnit.WEEK,
                DurationUnit.MONTH, DurationUnit.YEAR)


class Comparison(str, enum.Enum):
    EQUAL = "equal"
    DIFFERENT = "different"
    INCOMPARABLE = "incomparable"   # at least one side is ``text``


#: ISO 4217 minor-unit exponents that are not 2. Every other three-letter code needs an explicit exponent unless it
#: is in :data:`TWO_DECIMAL_CURRENCIES`; an unknown code with no exponent is refused rather than guessed.
CURRENCY_EXPONENTS: Mapping[str, int] = {
    "BIF": 0, "CLP": 0, "DJF": 0, "GNF": 0, "ISK": 0, "JPY": 0, "KMF": 0, "KRW": 0, "PYG": 0, "RWF": 0,
    "UGX": 0, "UYI": 0, "VND": 0, "VUV": 0, "XAF": 0, "XOF": 0, "XPF": 0,
    "BHD": 3, "IQD": 3, "JOD": 3, "KWD": 3, "LYD": 3, "OMR": 3, "TND": 3,
    "CLF": 4, "UYW": 4,
}
TWO_DECIMAL_CURRENCIES = frozenset({
    "AED", "ARS", "AUD", "BGN", "BRL", "CAD", "CHF", "CNY", "COP", "CZK", "DKK", "EGP", "EUR", "GBP", "HKD", "HUF",
    "IDR", "ILS", "INR", "KES", "MAD", "MXN", "MYR", "NGN", "NOK", "NZD", "PEN", "PHP", "PKR", "PLN", "QAR", "RON",
    "RSD", "RUB", "SAR", "SEK", "SGD", "THB", "TRY", "TWD", "UAH", "USD", "ZAR",
})
#: Currency symbols that name exactly one currency. ``$`` and ``¥`` name several and are refused.
CURRENCY_SYMBOLS: Mapping[str, str] = {"€": "EUR", "£": "GBP", "US$": "USD", "A$": "AUD", "C$": "CAD",
                                       "NZ$": "NZD", "HK$": "HKD", "S$": "SGD", "₹": "INR", "₩": "KRW"}

#: Currencies written with a bare ``$``. A bare ``$`` names none of them on its own: it states one only together with an explicit
#: choice of currency (``parse_money(raw, dollar=...)``), which the producer takes from the currency its contract family states
#: and a consumer re-derives from the same documents.
DOLLAR_CURRENCIES: FrozenSet[str] = frozenset({"USD", "AUD", "CAD", "NZD", "HKD", "SGD", "MXN", "ARS", "COP", "TWD"})

_CURRENCY = re.compile(r"^[A-Z]{3}$", re.ASCII)
_DATE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$", re.ASCII)


def _norm_text(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split())


def _req_raw(raw: Any) -> str:
    """The verbatim surface, NFC-normalised (one spelling, whichever provider stores it)."""
    if not isinstance(raw, str) or not raw.strip():
        raise TypedValueError("a typed value needs its verbatim surface text in 'raw'")
    raw = unicodedata.normalize("NFC", raw)
    if len(raw) > MAX_RAW_LEN:
        raise TypedValueError(f"raw is longer than {MAX_RAW_LEN} characters")
    if any(ord(c) < 0x20 and c not in "\t\n\r" for c in raw):
        raise TypedValueError("raw contains a control character")
    return raw


def _digits(d: Decimal) -> int:
    return len(d.as_tuple().digits) if d else 0


def _dec(value: Any, name: str) -> str:
    """The canonical decimal string of ``value``: ASCII digits only, at most :data:`MAX_SIGNIFICANT_DIGITS`
    significant digits (refused beyond, never rounded)."""
    if isinstance(value, (float, bool)):
        raise TypedValueError(f"{name} must be a decimal string or an integer, not {type(value).__name__}")
    if isinstance(value, str) and not value.isascii():
        raise TypedValueError(f"{name} must be written with ASCII digits, got {value!r}")
    if isinstance(value, str) and len(value) > MAX_AMOUNT_TEXT:
        raise TypedValueError(f"{name} is longer than {MAX_AMOUNT_TEXT} characters")
    if isinstance(value, str) and (value.strip().startswith(".") or value.strip().endswith(".")):
        raise TypedValueError(f"{name} has an empty integer or fraction part: {value!r}")
    try:
        d = Decimal(value) if isinstance(value, (str, int)) else value
        if not isinstance(d, Decimal) or not d.is_finite():
            raise TypeError
        if d and abs(d.adjusted()) > MAX_SIGNIFICANT_DIGITS:
            raise TypedValueError(f"{name} has a magnitude beyond 10^±{MAX_SIGNIFICANT_DIGITS}; refused")
        if _digits(d.normalize(_EXACT)) > MAX_SIGNIFICANT_DIGITS:
            raise TypedValueError(f"{name} has more than {MAX_SIGNIFICANT_DIGITS} significant digits; refused, "
                                  "not rounded")
        return _exact_decimal_string(d)
    except TypedValueError:
        raise
    except (CanonicalizationError, TypeError, ArithmeticError, ValueError) as exc:
        raise TypedValueError(f"{name} is not a decimal: {value!r}") from exc


def _exact_decimal_string(d: Decimal) -> str:
    """The ``rcv1`` canonical decimal spelling of ``d``, computed from its exact digits (``decimal_string`` would
    round beyond 28 significant digits). Agrees with ``decimal_string`` wherever that one is exact."""
    if d == 0:
        return "0"
    text = format(d, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    sign = "-" if text.startswith("-") else ""
    body = text.lstrip("+-").lstrip("0") or "0"
    if body.startswith("."):
        body = "0" + body
    return sign + body


def _minor_bound(n: int, name: str) -> int:
    if abs(n) >= 10 ** MAX_SIGNIFICANT_DIGITS:
        raise TypedValueError(f"{name} has more than {MAX_SIGNIFICANT_DIGITS} digits; refused, not rounded")
    return n


def _int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypedValueError(f"{name} must be an integer, got {type(value).__name__}")
    return value


def currency_exponent(currency: str) -> int:
    """The ISO 4217 minor-unit exponent this contract knows for ``currency``. Raises for an unknown code."""
    if currency in CURRENCY_EXPONENTS:
        return CURRENCY_EXPONENTS[currency]
    if currency in TWO_DECIMAL_CURRENCIES:
        return 2
    raise TypedValueError(f"the minor-unit exponent of {currency!r} is not known here; state minor_exponent")


@dataclass(frozen=True)
class TypedValue:
    """One typed value. Build with the constructors (:meth:`money`, :meth:`duration`, ...) or the parsers; the
    fields not used by ``kind`` must stay empty. ``raw`` is the verbatim surface text and is not part of
    :meth:`value_key`."""

    kind: ValueKind
    raw: str
    amount_minor: Optional[int] = None      # money
    currency: str = ""                      # money
    minor_exponent: Optional[int] = None    # money
    amount: str = ""                        # duration, percent (canonical decimal string)
    unit: Optional[DurationUnit] = None     # duration
    date: str = ""                          # date (YYYY-MM-DD)
    n: Optional[int] = None                 # count
    per: Optional[DurationUnit] = None      # rate
    quantity: Optional["TypedValue"] = None  # rate: a money, percent or count value per ``per``
    text: str = ""                          # text (NFC, whitespace collapsed)

    def __post_init__(self) -> None:
        try:
            kind = ValueKind(self.kind)
        except ValueError:
            raise TypedValueError(f"kind must be one of {[k.value for k in ValueKind]}, got {self.kind!r}") from None
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "raw", _req_raw(self.raw))
        used = _FIELDS[kind]
        for f in _ALL_FIELDS:
            if f not in used and getattr(self, f) not in (None, ""):
                raise TypedValueError(f"a {kind.value} value has no field {f!r}")
        getattr(self, f"_check_{kind.value}")()

    # ------------------------------------------------------------------ per-kind validation (normalises in place)
    def _check_money(self) -> None:
        _minor_bound(_int(self.amount_minor, "amount_minor"), "amount_minor")
        if not isinstance(self.currency, str) or not _CURRENCY.match(self.currency):
            raise TypedValueError(f"currency {self.currency!r} must be three upper-case letters (ISO 4217)")
        exp = _int(self.minor_exponent, "minor_exponent")
        if not 0 <= exp <= MAX_MINOR_EXPONENT:
            raise TypedValueError(f"minor_exponent must be within 0..{MAX_MINOR_EXPONENT}")
        known = CURRENCY_EXPONENTS.get(self.currency, 2 if self.currency in TWO_DECIMAL_CURRENCIES else None)
        if known is not None and known != exp:
            raise TypedValueError(f"{self.currency} has minor_exponent {known}, not {exp}")

    def _check_duration(self) -> None:
        object.__setattr__(self, "amount", _dec(self.amount, "amount"))
        try:
            unit = DurationUnit(self.unit)
        except ValueError:
            raise TypedValueError(f"unit must be one of {[u.value for u in DurationUnit]}") from None
        amount = self.amount
        if unit is DurationUnit.WEEK:
            unit, amount = DurationUnit.DAY, _dec(_EXACT.multiply(Decimal(amount), 7), "amount")
        elif unit is DurationUnit.YEAR:
            unit, amount = DurationUnit.MONTH, _dec(_EXACT.multiply(Decimal(amount), 12), "amount")
        object.__setattr__(self, "unit", unit)
        object.__setattr__(self, "amount", amount)

    def _check_date(self) -> None:
        m = _DATE.match(self.date) if isinstance(self.date, str) else None
        if not m:
            raise TypedValueError(f"date must be YYYY-MM-DD, got {self.date!r}")
        try:
            _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            raise TypedValueError(f"{self.date!r} is not a calendar date") from None

    def _check_count(self) -> None:
        _minor_bound(_int(self.n, "n"), "n")

    def _check_percent(self) -> None:
        object.__setattr__(self, "amount", _dec(self.amount, "amount"))

    def _check_rate(self) -> None:
        try:
            per = DurationUnit(self.per)
        except ValueError:
            raise TypedValueError(f"per must be one of {[u.value for u in RATE_PERIODS]}") from None
        object.__setattr__(self, "per", per)
        q = self.quantity
        if not isinstance(q, TypedValue) or q.kind not in (ValueKind.MONEY, ValueKind.PERCENT, ValueKind.COUNT):
            raise TypedValueError("a rate's quantity must be a money, percent or count TypedValue")
        if q.raw != self.raw:   # the quantity has no surface of its own: the rate's raw is the whole phrase
            object.__setattr__(self, "quantity", replace(q, raw=self.raw))

    def _check_none(self) -> None:
        pass

    def _check_text(self) -> None:
        if not isinstance(self.text, str):
            raise TypedValueError("text must be a string")
        t = _norm_text(self.text)
        if not t:
            raise TypedValueError("a text value must not be empty")
        if len(t) > MAX_TEXT_LEN:
            raise TypedValueError(f"text is longer than {MAX_TEXT_LEN} characters")
        object.__setattr__(self, "text", t)

    # ------------------------------------------------------------------ constructors
    @classmethod
    def money(cls, amount: Any, currency: str, *, raw: str, minor_exponent: Optional[int] = None) -> "TypedValue":
        """Money from an amount in **major** units (decimal string or int). The amount must be representable in
        whole minor units (``USD 1.005`` is refused, not rounded)."""
        if not isinstance(currency, str) or not _CURRENCY.match(currency):
            raise TypedValueError(f"currency {currency!r} must be three upper-case letters (ISO 4217)")
        exp = currency_exponent(currency) if minor_exponent is None else _int(minor_exponent, "minor_exponent")
        if not 0 <= exp <= MAX_MINOR_EXPONENT:
            raise TypedValueError(f"minor_exponent must be within 0..{MAX_MINOR_EXPONENT}")
        scaled = Decimal(_dec(amount, "amount")).scaleb(exp, _EXACT)
        if scaled != scaled.to_integral_value(context=_EXACT):
            raise TypedValueError(f"{amount} {currency} has more decimals than its {exp} minor-unit digits")
        return cls(ValueKind.MONEY, raw, amount_minor=int(scaled), currency=currency, minor_exponent=exp)

    @classmethod
    def duration(cls, amount: Any, unit: Any, *, raw: str) -> "TypedValue":
        return cls(ValueKind.DURATION, raw, amount=amount, unit=unit)

    @classmethod
    def of_date(cls, iso: str, *, raw: str) -> "TypedValue":
        return cls(ValueKind.DATE, raw, date=iso)

    @classmethod
    def count(cls, n: int, *, raw: str) -> "TypedValue":
        return cls(ValueKind.COUNT, raw, n=n)

    @classmethod
    def percent(cls, amount: Any, *, raw: str) -> "TypedValue":
        return cls(ValueKind.PERCENT, raw, amount=amount)

    @classmethod
    def rate(cls, quantity: "TypedValue", per: Any, *, raw: str) -> "TypedValue":
        return cls(ValueKind.RATE, raw, per=per, quantity=quantity)

    @classmethod
    def none(cls, *, raw: str) -> "TypedValue":
        return cls(ValueKind.NONE, raw)

    @classmethod
    def of_text(cls, text: str, *, raw: Optional[str] = None) -> "TypedValue":
        return cls(ValueKind.TEXT, raw if raw is not None else text, text=text)

    # ------------------------------------------------------------------ forms
    @property
    def comparable(self) -> bool:
        return self.kind is not ValueKind.TEXT

    def value_key(self) -> Dict[str, Any]:
        """The value without its surface text: what equality is decided on."""
        k = self.kind
        if k is ValueKind.MONEY:
            body: Dict[str, Any] = {"amount": self.major_amount, "currency": self.currency}
        elif k is ValueKind.DURATION:
            body = {"amount": self.amount, "unit": self.unit.value}
        elif k is ValueKind.DATE:
            body = {"date": self.date}
        elif k is ValueKind.COUNT:
            body = {"n": self.n}
        elif k is ValueKind.PERCENT:
            body = {"amount": self.amount}
        elif k is ValueKind.RATE:
            body = {"per": self.per.value, "quantity": self.quantity.value_key()}
        elif k is ValueKind.TEXT:
            body = {"text": self.text}
        else:
            body = {}
        return {"kind": k.value, **body}

    @property
    def major_amount(self) -> str:
        """A money amount in major units, exact (``amount_minor`` x 10^-``minor_exponent``)."""
        if self.kind is not ValueKind.MONEY:
            raise TypedValueError("only money has a major amount")
        return _exact_decimal_string(Decimal(self.amount_minor).scaleb(-self.minor_exponent, _EXACT))

    def _wire_body(self) -> Dict[str, Any]:
        if self.kind is ValueKind.MONEY:
            return {"kind": "money", "amount_minor": self.amount_minor, "currency": self.currency,
                    "minor_exponent": self.minor_exponent}
        if self.kind is ValueKind.RATE:
            return {"kind": "rate", "per": self.per.value, "quantity": self.quantity._wire_body()}
        return self.value_key()

    def canonical_form(self) -> Dict[str, Any]:
        """The full value, ``raw`` included: what a node's identity covers."""
        return {"schema": TYPED_VALUE_SCHEMA, **self.to_dict()}

    def to_dict(self) -> Dict[str, Any]:
        return {**self._wire_body(), "raw": self.raw}

    @classmethod
    def from_dict(cls, data: Any) -> "TypedValue":
        if not isinstance(data, Mapping) or "kind" not in data:
            raise TypedValueError("a typed value must be an object with a 'kind'")
        try:
            kind = ValueKind(data["kind"])
        except ValueError:
            raise TypedValueError(f"unknown typed value kind {data['kind']!r}") from None
        required = ("kind", "raw", *_WIRE[kind])
        try:
            d = only_keys(data, required=required, ctx=f"{kind.value} value")
        except GraphContractError as exc:
            raise TypedValueError(str(exc)) from None
        if kind is ValueKind.RATE:
            q = d["quantity"]
            if not isinstance(q, Mapping):
                raise TypedValueError("a rate's quantity must be an object")
            quantity = cls.from_dict({**q, "raw": d["raw"]})
            v = cls(kind, d["raw"], per=d["per"], quantity=quantity)
        else:
            v = cls(kind, d["raw"], **{f: d[f] for f in _WIRE[kind]})
        if v.to_dict() != {k: (dict(val) if isinstance(val, Mapping) else val) for k, val in d.items()}:
            raise TypedValueError("the typed value is not in canonical form (normalise it before sending)")
        return v


_FIELDS = {
    ValueKind.MONEY: ("amount_minor", "currency", "minor_exponent"),
    ValueKind.DURATION: ("amount", "unit"),
    ValueKind.DATE: ("date",),
    ValueKind.COUNT: ("n",),
    ValueKind.RATE: ("per", "quantity"),
    ValueKind.PERCENT: ("amount",),
    ValueKind.NONE: (),
    ValueKind.TEXT: ("text",),
}
_WIRE = _FIELDS
_ALL_FIELDS = ("amount_minor", "currency", "minor_exponent", "amount", "unit", "date", "n", "per", "quantity", "text")


def compare(a: TypedValue, b: TypedValue) -> Comparison:
    """``equal`` iff both are typed and their :meth:`~TypedValue.value_key` agree; ``incomparable`` if either is
    ``text``; otherwise ``different``. Different currencies, units or kinds are different (no conversion)."""
    if not isinstance(a, TypedValue) or not isinstance(b, TypedValue):
        raise TypedValueError("compare takes two TypedValue")
    if not (a.comparable and b.comparable):
        return Comparison.INCOMPARABLE
    return Comparison.EQUAL if a.value_key() == b.value_key() else Comparison.DIFFERENT


# ---------------------------------------------------------------------------------------- strict surface parsers
_NUM = r"(?P<num>[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?|[0-9]+(?:\.[0-9]+)?)"
_SYMS = "|".join(re.escape(s) for s in sorted(CURRENCY_SYMBOLS, key=len, reverse=True))
_MONEY_RE = re.compile(
    rf"^(?:(?P<c1>[A-Z]{{3}})\s*|(?P<s1>{_SYMS})\s*)?{_NUM}(?:\s*(?P<c2>[A-Z]{{3}})|\s*(?P<s2>{_SYMS}))?$", re.ASCII)
_PERCENT_RE = re.compile(r"^(?P<num>[0-9]+(?:\.[0-9]+)?)\s*(?:%|per\s*cent|percent)$", re.IGNORECASE | re.ASCII)
_DURATION_RE = re.compile(
    r"^(?P<num>[0-9]+(?:\.[0-9]+)?)\s*(?P<unit>calendar\s+days?|business\s+days?|working\s+days?|days?|weeks?|months?|"
    r"years?|hours?)$", re.IGNORECASE | re.ASCII)
_DURATION_UNITS = {"calendar day": DurationUnit.DAY, "day": DurationUnit.DAY,
                   "business day": DurationUnit.BUSINESS_DAY, "working day": DurationUnit.BUSINESS_DAY,
                   "week": DurationUnit.WEEK, "month": DurationUnit.MONTH, "year": DurationUnit.YEAR,
                   "hour": DurationUnit.HOUR}


_BARE_DOLLAR_RE = re.compile(rf"^\$\s*{_NUM}$", re.ASCII)


def parse_money(raw: str, *, dollar: Optional[str] = None) -> TypedValue:
    """``"USD 13,600"``, ``"13600 USD"``, ``"USD13,600.00"``, ``"€ 1,250.50"`` and ``"1250.5 EUR"``. Exactly one
    currency marker; thousands groups of three separated by commas; ``.`` is the decimal point. ``$`` alone,
    ``¥``, words, signs and European decimal commas are refused.

    ``dollar``: the currency a bare ``$`` stands for, given explicitly (one of :data:`DOLLAR_CURRENCIES`): ``"$24,100"`` with
    ``dollar="USD"`` is USD 24,100. Without it a bare ``$`` is refused."""
    text = _norm_text(_req_raw(raw))
    if dollar is not None:
        if dollar not in DOLLAR_CURRENCIES:
            raise TypedValueError(f"{dollar!r} is not a currency written with a bare $")
        b = _BARE_DOLLAR_RE.match(text)
        if b:
            return TypedValue.money(b.group("num").replace(",", ""), dollar, raw=raw)
    m = _MONEY_RE.match(text)
    if not m:
        raise TypedValueError(f"{raw!r} is not a recognised money form")
    markers = [g for g in ("c1", "s1", "c2", "s2") if m.group(g)]
    if len(markers) != 1:
        raise TypedValueError(f"{raw!r} must name exactly one currency")
    g = markers[0]
    currency = m.group(g) if g.startswith("c") else CURRENCY_SYMBOLS[m.group(g)]
    return TypedValue.money(m.group("num").replace(",", ""), currency, raw=raw)


def parse_percent(raw: str) -> TypedValue:
    """``"5%"``, ``"5.0 %"``, ``"5 per cent"``, ``"5 percent"``."""
    m = _PERCENT_RE.match(_norm_text(_req_raw(raw)))
    if not m:
        raise TypedValueError(f"{raw!r} is not a recognised percent form")
    return TypedValue.percent(m.group("num"), raw=raw)


def parse_duration(raw: str) -> TypedValue:
    """``"30 days"``, ``"24 months"``, ``"2 years"`` (= 24 month), ``"3 weeks"`` (= 21 day), ``"10 business days"``,
    ``"48 hours"``. Words for numbers are refused."""
    m = _DURATION_RE.match(_norm_text(_req_raw(raw)))
    if not m:
        raise TypedValueError(f"{raw!r} is not a recognised duration form")
    unit = " ".join(m.group("unit").lower().split())
    unit = unit[:-1] if unit.endswith("s") else unit
    return TypedValue.duration(m.group("num"), _DURATION_UNITS[unit], raw=raw)
