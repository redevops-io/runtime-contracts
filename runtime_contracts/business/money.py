"""``Money`` — an integer count of a currency's minor units, plus the currency.

There is no float and no decimal here: ``rcv1`` refuses floats, and a decimal amount needs the currency's exponent
(JPY has none, BHD has three) that this contract does not own. The producer converts at its edge and the contract carries
the result. Amounts are non-negative: a refund, a credit or a payment out is a different record with its own kind, not a
negative amount.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ._common import BusinessContractError

_CURRENCY = re.compile(r"^[A-Z]{3}$")


@dataclass(frozen=True)
class Money:
    amount_minor: int
    currency: str                    # ISO 4217 alphabetic code, upper case

    def __post_init__(self) -> None:
        if isinstance(self.amount_minor, bool) or not isinstance(self.amount_minor, int) or self.amount_minor < 0:
            raise BusinessContractError("amount_minor must be a non-negative integer number of minor units")
        if not isinstance(self.currency, str) or not _CURRENCY.match(self.currency):
            raise BusinessContractError(f"currency {self.currency!r} must be three upper-case letters (ISO 4217)")

    def canonical_form(self) -> dict[str, Any]:
        return {"amount_minor": self.amount_minor, "currency": self.currency}

    @classmethod
    def from_dict(cls, d: dict) -> "Money":
        return cls(amount_minor=d["amount_minor"], currency=d["currency"])

    @property
    def is_zero(self) -> bool:
        return self.amount_minor == 0
