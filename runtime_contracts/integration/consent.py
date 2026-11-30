"""``ConsentRecord`` — an append-only, purpose-specific, channel-specific, revocable statement of consent.

Rules the contract enforces (the store that persists records is the implementation's, the rules are not):

* Consent is **never inferred**. Silence, a missing record, a record for another channel or another purpose, an
  expired grant and a revoked one all decide the same way: not consented. There is no wildcard channel or purpose.
* A record is **append-only**. Revocation is a new record with ``state=REVOKED``; nothing is edited or deleted, so
  the history (who agreed, when, on what evidence, when they withdrew) stays reconstructible.
* A grant carries **evidence**: where it came from (``source``) and a pointer to the proof (``evidence_ref``).
* The record belongs to the **tenant and the subject**, not to a provider. ``captured_via`` names the binding that
  obtained it, as provenance; it is not part of the key, so a record is never silently dropped or duplicated when the
  connectivity provider changes. Whether a grant captured through one binding covers a send through another is the
  enforcing runtime's policy, not this contract's: ``consent_decision`` answers for the key, and the runtime can
  compare ``captured_via`` with the binding it is about to use. A revocation is never scoped to a binding.
* Ordering among records of one key is ``(recorded_at, REVOKED after GRANTED, record_id)``: the latest wins, and at
  the same instant a revocation wins (fail closed).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Iterable, Optional, Tuple

from ..canonical import content_hash
from ._common import IntegrationContractError, instant, no_wildcard, require_ident, require_text

CONSENT_CONTRACT_VERSION = "consent/v1"


class ConsentState(str, Enum):
    GRANTED = "granted"
    REVOKED = "revoked"


class ConsentReason(str, Enum):
    """Why a consent decision came out as it did. Only ``GRANTED`` allows."""
    GRANTED = "granted"
    NO_RECORD = "no_record"          # nothing for this exact (tenant, subject, channel, purpose): silence is not consent
    REVOKED = "revoked"
    EXPIRED = "expired"


def normalize_subject(subject: str) -> str:
    """The subject as it keys consent. Surrounding whitespace is removed; an address containing ``@`` is
    case-folded (mailbox names are matched case-insensitively here, so ``A@x.org`` cannot dodge an opt-out of
    ``a@x.org``). Anything else (a phone number in E.164, a handle) is compared exactly after trimming."""
    s = require_text(subject, what="subject").strip()
    return s.casefold() if "@" in s else s


@dataclass(frozen=True)
class ConsentRecord:
    tenant: str
    subject: str
    channel: str
    purpose: str
    state: ConsentState
    recorded_at: str
    source: str                      # how it was obtained: "web_form", "inbound_message", "import", "owner_entry", ...
    evidence_ref: str = ""           # pointer/hash of the proof (form submission id, message id); required for a grant
    captured_via: str = ""           # binding id or provider that obtained it: provenance only, not part of the key
    expires_at: str = ""             # empty: until revoked
    note: str = ""

    def __post_init__(self) -> None:
        require_ident(self.tenant, what="tenant")
        require_text(self.subject, what="subject")
        no_wildcard(self.subject, what="subject")
        no_wildcard(require_ident(self.channel, what="channel"), what="channel")
        no_wildcard(require_ident(self.purpose, what="purpose"), what="purpose")
        if not isinstance(self.state, ConsentState):
            raise IntegrationContractError("state must be a ConsentState")
        instant(self.recorded_at, what="recorded_at")
        require_text(self.source, what="source")
        if self.state is ConsentState.GRANTED and not self.evidence_ref.strip():
            raise IntegrationContractError("a grant of consent must carry evidence_ref (the proof it was given)")
        if self.expires_at:
            if self.state is ConsentState.REVOKED:
                raise IntegrationContractError("a revocation does not expire")
            if instant(self.expires_at, what="expires_at") <= instant(self.recorded_at, what="recorded_at"):
                raise IntegrationContractError("expires_at must be after recorded_at")

    def key(self) -> Tuple[str, str, str, str]:
        return (self.tenant, normalize_subject(self.subject), self.channel, self.purpose)

    def canonical_form(self) -> dict[str, Any]:
        return {
            "version": CONSENT_CONTRACT_VERSION,
            "tenant": self.tenant, "subject": normalize_subject(self.subject), "channel": self.channel,
            "purpose": self.purpose, "state": self.state.value, "recorded_at": self.recorded_at,
            "source": self.source, "evidence_ref": self.evidence_ref, "captured_via": self.captured_via,
            "expires_at": self.expires_at, "note": self.note,
        }

    @property
    def record_id(self) -> str:
        return content_hash(self.canonical_form())

    def sort_key(self) -> tuple:
        return (instant(self.recorded_at, what="recorded_at"), self.state is ConsentState.REVOKED, self.record_id)


@dataclass(frozen=True)
class ConsentDecision:
    allowed: bool
    reason: ConsentReason
    record_id: str = ""              # the record that decided it ("" when there was none)

    def canonical_form(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "reason": self.reason.value, "record_id": self.record_id}


def consent_decision(records: Iterable[ConsentRecord], *, tenant: str, subject: str, channel: str, purpose: str,
                     at: str) -> ConsentDecision:
    """Decide from the append-only history. Exact key match only; the latest record wins; a revocation wins a tie."""
    want = (tenant, normalize_subject(subject), channel, purpose)
    mine = [r for r in records if r.key() == want]
    if not mine:
        return ConsentDecision(False, ConsentReason.NO_RECORD)
    latest = max(mine, key=ConsentRecord.sort_key)
    if latest.state is ConsentState.REVOKED:
        return ConsentDecision(False, ConsentReason.REVOKED, latest.record_id)
    if latest.expires_at and instant(latest.expires_at, what="expires_at") <= instant(at, what="at"):
        return ConsentDecision(False, ConsentReason.EXPIRED, latest.record_id)
    return ConsentDecision(True, ConsentReason.GRANTED, latest.record_id)
