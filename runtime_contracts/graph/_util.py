"""Small validators shared by the graph contract modules (private)."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable, Mapping

from ..canonical import CanonicalizationError, decimal_string
from .errors import GraphContractError

HASH_RE = re.compile(r"^rcv1:[0-9a-f]{64}$")
_TS = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?Z$", re.ASCII)
MAX_REF_LEN = 512


def req_str(value: Any, name: str, *, max_len: int = MAX_REF_LEN, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise GraphContractError(f"{name} must be a string, got {type(value).__name__}")
    if not allow_empty and not value.strip():
        raise GraphContractError(f"{name} must not be empty")
    if len(value) > max_len:
        raise GraphContractError(f"{name} is longer than {max_len} characters")
    if any(ord(c) < 0x20 for c in value):
        raise GraphContractError(f"{name} contains a control character")
    return value


def req_hash(value: Any, name: str) -> str:
    if not isinstance(value, str) or not HASH_RE.match(value):
        raise GraphContractError(f"{name} must be an rcv1 digest ('rcv1:' + 64 lowercase hex), got {value!r}")
    return value


def req_pos_int(value: Any, name: str, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise GraphContractError(f"{name} must be an integer, got {type(value).__name__}")
    if value < minimum:
        raise GraphContractError(f"{name} must be >= {minimum}, got {value}")
    return value


def normalize_ts(value: Any, name: str, *, allow_empty: bool = False) -> str:
    """A UTC instant ``YYYY-MM-DDTHH:MM:SS[.ffffff]Z``; trailing fractional zeros are dropped so one instant
    has one spelling. An offset other than ``Z`` is refused rather than silently converted."""
    if value == "" and allow_empty:
        return ""
    if not isinstance(value, str):
        raise GraphContractError(f"{name} must be a UTC timestamp string")
    m = _TS.match(value)
    if not m:
        raise GraphContractError(f"{name} must look like 2026-01-31T12:00:00Z (UTC, 'Z' suffix), got {value!r}")
    try:
        y, mo, d, h, mi, sec = (int(g) for g in m.groups()[:6])
        datetime(y, mo, d, h, mi, sec)
    except ValueError as exc:
        raise GraphContractError(f"{name} is not a real instant: {value!r}") from exc
    frac = (m.group(7) or "").rstrip("0")
    base = f"{m.group(1)}-{m.group(2)}-{m.group(3)}T{m.group(4)}:{m.group(5)}:{m.group(6)}"
    return f"{base}.{frac}Z" if frac else f"{base}Z"


def parse_ts(value: str) -> datetime:
    m = _TS.match(value)
    if not m:  # pragma: no cover - callers normalize first
        raise GraphContractError(f"not a UTC timestamp: {value!r}")
    y, mo, d, h, mi, sec = (int(g) for g in m.groups()[:6])
    micro = int((m.group(7) or "0").ljust(6, "0"))
    return datetime(y, mo, d, h, mi, sec, micro, tzinfo=timezone.utc)


def format_ts(moment: datetime) -> str:
    moment = moment.astimezone(timezone.utc)
    return normalize_ts(moment.strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z", "timestamp")


def confidence_str(value: Any) -> str:
    """Confidence is a decimal string in [0, 1] (floats are refused everywhere in canonical form)."""
    if isinstance(value, float) or isinstance(value, bool):
        raise GraphContractError("confidence must be a decimal string such as '0.85', not a float")
    try:
        text = decimal_string(value)
    except (CanonicalizationError, TypeError) as exc:
        raise GraphContractError(f"confidence is not a decimal: {value!r}") from exc
    if not (Decimal("0") <= Decimal(text) <= Decimal("1")):
        raise GraphContractError(f"confidence must be within [0, 1], got {text}")
    return text


def only_keys(data: Any, *, required: Iterable[str], optional: Iterable[str] = (), ctx: str) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise GraphContractError(f"{ctx} must be an object")
    req, opt = set(required), set(optional)
    missing = sorted(req - set(data))
    extra = sorted(set(data) - req - opt)
    if missing:
        raise GraphContractError(f"{ctx} is missing required field(s): {', '.join(missing)}")
    if extra:
        raise GraphContractError(f"{ctx} has unknown field(s): {', '.join(extra)}")
    return data
