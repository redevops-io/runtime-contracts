"""Helpers shared by the business contracts: one refusal type, and the date check."""
from __future__ import annotations

from datetime import date

from ..integration._common import IntegrationContractError, instant as _instant, require_ident as _ident, require_text as _text


class BusinessContractError(IntegrationContractError):
    """A business record that does not satisfy its contract. Raised at construction, so an invalid record never exists."""


def date_or_instant(value: str, *, what: str) -> str:
    """``value`` is empty (not stated), an ISO 8601 calendar date, or an ISO 8601 instant with a UTC offset."""
    if value == "":
        return value
    if isinstance(value, str):
        try:
            date.fromisoformat(value)
            return value
        except ValueError:
            pass
    try:
        _instant(value, what=what)
    except IntegrationContractError as exc:
        raise BusinessContractError(f"{what} {value!r} is neither an ISO 8601 date nor an instant with an offset") from exc
    return value


def _wrap(fn):
    def inner(*a, **k):
        try:
            return fn(*a, **k)
        except BusinessContractError:
            raise
        except IntegrationContractError as exc:
            raise BusinessContractError(str(exc)) from None
    inner.__name__ = fn.__name__
    inner.__doc__ = fn.__doc__
    return inner


#: The foundation's checks, raising this package's error type.
instant = _wrap(_instant)
require_ident = _wrap(_ident)
require_text = _wrap(_text)
