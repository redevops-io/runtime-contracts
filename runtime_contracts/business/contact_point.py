"""``ContactPoint`` — how a person or organisation can be reached, in the one normalised form identity is keyed on.

Three kinds, each with one spelling:

* ``email``: trimmed and case-folded (NFC). The local part is **not** otherwise rewritten (no dot or ``+tag`` removal: that
  is a provider's rule, not ours, and guessing it would merge two people). Same rule as consent's ``normalize_subject``, so an
  address that is opted out in one place is the same address in the other.
* ``phone``: E.164 only. Spaces, dots, hyphens and parentheses are removed; a leading ``00`` is read as ``+``. A number with
  no country code is **refused**, never guessed from a region: a wrong country code is a wrong person.
* ``handle``: a channel plus that channel's own identifier (an Instagram or Telegram username, a Messenger page-scoped id).
  A leading ``@`` is removed; the identifier is case-folded only on channels whose handles are case-insensitive.

``key`` is the single string identity stores index (``email:pat@example.org``, ``phone:+14155550100``,
``handle:instagram:pat``). It is a function of the normalised value and nothing else, so the same point always has the same key.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ._common import BusinessContractError


class ContactPointError(BusinessContractError):
    """A value that cannot be normalised into a contact point. The message never repeats the value in full."""


class ContactKind(str, Enum):
    EMAIL = "email"
    PHONE = "phone"
    HANDLE = "handle"


#: Channels whose handles are matched case-insensitively. Anything else is compared exactly.
CASEFOLDED_HANDLE_CHANNELS = frozenset({"instagram", "telegram", "x", "twitter", "tiktok"})

_PHONE = re.compile(r"^\+[1-9][0-9]{7,14}$")
_HANDLE = re.compile(r"^\S{1,128}$")
_CHANNEL = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


def _hint(raw: str) -> str:
    return f"{len(raw)} characters" if isinstance(raw, str) else type(raw).__name__


def normalize_email(raw: str) -> str:
    if not isinstance(raw, str):
        raise ContactPointError("an email address must be a string")
    s = unicodedata.normalize("NFC", raw).strip().casefold()
    local, sep, domain = s.partition("@")
    if not sep or not local or "@" in domain or "." not in domain.strip(".") or domain.startswith(".") or domain.endswith("."):
        raise ContactPointError(f"not an email address ({_hint(raw)})")
    if any(ch.isspace() or ch in "<>(),;:\\\"" for ch in s) or len(s) > 254:
        raise ContactPointError(f"not an email address ({_hint(raw)})")
    return s


def normalize_phone(raw: str) -> str:
    if not isinstance(raw, str):
        raise ContactPointError("a phone number must be a string")
    s = unicodedata.normalize("NFKC", raw).strip()
    s = re.sub(r"[\s.\-()]", "", s)
    if s.startswith("00"):
        s = "+" + s[2:]
    if not _PHONE.match(s):
        raise ContactPointError(
            f"not an E.164 phone number ({_hint(raw)}): it needs a leading + and country code, 8 to 15 digits; none is guessed")
    return s


def normalize_handle(channel: str, raw: str) -> tuple[str, str]:
    if not isinstance(channel, str) or not _CHANNEL.match(channel.strip().lower()):
        raise ContactPointError("a handle needs a channel (lower-case letters, digits, underscore)")
    ch = channel.strip().lower()
    if not isinstance(raw, str):
        raise ContactPointError("a handle must be a string")
    s = unicodedata.normalize("NFC", raw).strip().lstrip("@")
    if ch in CASEFOLDED_HANDLE_CHANNELS:
        s = s.casefold()
    if not _HANDLE.match(s):
        raise ContactPointError(f"not a {ch} handle ({_hint(raw)})")
    return ch, s


@dataclass(frozen=True)
class ContactPoint:
    kind: ContactKind
    value: str                       # the normalised value
    channel: str = ""                # handles only: the channel the identifier belongs to

    def __post_init__(self) -> None:
        if not isinstance(self.kind, ContactKind):
            raise ContactPointError("kind must be a ContactKind")
        if self.kind is ContactKind.EMAIL:
            ok = normalize_email(self.value) == self.value and self.channel == ""
        elif self.kind is ContactKind.PHONE:
            ok = normalize_phone(self.value) == self.value and self.channel == ""
        else:
            ok = normalize_handle(self.channel, self.value) == (self.channel, self.value)
        if not ok:
            raise ContactPointError("a ContactPoint holds the normalised form; build it with ContactPoint.email/phone/handle")

    @classmethod
    def email(cls, raw: str) -> "ContactPoint":
        return cls(ContactKind.EMAIL, normalize_email(raw))

    @classmethod
    def phone(cls, raw: str) -> "ContactPoint":
        return cls(ContactKind.PHONE, normalize_phone(raw))

    @classmethod
    def handle(cls, channel: str, raw: str) -> "ContactPoint":
        ch, v = normalize_handle(channel, raw)
        return cls(ContactKind.HANDLE, v, ch)

    @property
    def key(self) -> str:
        return f"handle:{self.channel}:{self.value}" if self.kind is ContactKind.HANDLE else f"{self.kind.value}:{self.value}"

    @classmethod
    def from_key(cls, key: str) -> "ContactPoint":
        kind, _, rest = key.partition(":")
        if kind == "email":
            return cls.email(rest)
        if kind == "phone":
            return cls.phone(rest)
        if kind == "handle":
            channel, _, value = rest.partition(":")
            return cls.handle(channel, value)
        raise ContactPointError("not a contact-point key")

    def canonical_form(self) -> dict[str, Any]:
        d: dict[str, Any] = {"kind": self.kind.value, "value": self.value}
        if self.channel:
            d["channel"] = self.channel
        return d
