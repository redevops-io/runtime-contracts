"""Shared helpers for the integration contracts: one refusal type, instants, and the identifier rule."""
from __future__ import annotations

import re
from datetime import datetime, timezone


class IntegrationContractError(ValueError):
    """A record that does not satisfy its contract. Raised at construction, so an invalid record never exists."""


_IDENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@+\-]{0,199}$")


def instant(value: str, *, what: str) -> datetime:
    """``value`` as a point in time (ISO 8601 with an offset). A value without an offset names no instant and is refused."""
    if not isinstance(value, str) or not value:
        raise IntegrationContractError(f"{what} must be an ISO 8601 instant")
    try:
        at = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value)
    except ValueError:
        raise IntegrationContractError(f"{what} {value!r} is not an ISO 8601 instant") from None
    if at.tzinfo is None or at.utcoffset() is None:
        raise IntegrationContractError(f"{what} {value!r} has no UTC offset, so it names no instant")
    return at.astimezone(timezone.utc)


def require_ident(value: str, *, what: str) -> str:
    """An opaque, non-secret identifier: no whitespace, no wildcard, bounded length. The whole value is matched (``$`` alone
    would accept a trailing newline)."""
    if not isinstance(value, str) or not _IDENT.fullmatch(value):
        raise IntegrationContractError(f"{what} must be a non-empty identifier of 1-200 characters without whitespace")
    return value


def require_text(value: str, *, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise IntegrationContractError(f"{what} must be a non-empty string")
    return value


def no_wildcard(value: str, *, what: str) -> str:
    if "*" in value or "?" in value:
        raise IntegrationContractError(f"{what} must name one thing, not a pattern (got {value!r})")
    return value


def require_minor(value: int, *, what: str) -> int:
    """Money is an integer count of minor units. A float or a bool is refused (rcv1 refuses floats too)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise IntegrationContractError(f"{what} must be a non-negative integer number of minor units")
    return value
