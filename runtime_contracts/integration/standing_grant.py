"""``StandingGrantTerms`` — the fields a standing grant needs beyond a plain capability grant.

A standing grant lets routine, bounded work run without a per-action approval. This contract holds only the
terms; the authority engine that compiles them into its own grant type stays the implementation's. The terms are:
an explicit list of operations (no patterns), a spend limit in minor units, an expiry (a standing grant that
never expires is refused), and the binding it was given against.

The grant is bound to the **binding's authority fingerprint**, not only to a provider name. When the provider,
mode, credential reference, credential holder, environment or endpoint changes, the fingerprint changes and
``evaluate_grant`` answers ``BINDING_CHANGED``: the grant does not follow the work to another connection. It has to
be granted again.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional, Tuple

from ..canonical import content_hash
from ._common import IntegrationContractError, instant, no_wildcard, require_ident, require_minor
from .connectivity import ConnectivityBinding

STANDING_GRANT_CONTRACT_VERSION = "standing-grant-terms/v1"


class GrantReason(str, Enum):
    ALLOWED = "allowed"
    REVOKED = "revoked"
    EXPIRED = "expired"
    BINDING_CHANGED = "binding_changed"
    TENANT_MISMATCH = "tenant_mismatch"
    OPERATION_NOT_GRANTED = "operation_not_granted"
    SPEND_LIMIT_EXCEEDED = "spend_limit_exceeded"
    CALL_LIMIT_EXCEEDED = "call_limit_exceeded"


@dataclass(frozen=True)
class StandingGrantTerms:
    grant_id: str
    tenant: str
    binding_id: str
    binding_fingerprint: str         # ConnectivityBinding.authority_fingerprint() at the time of the grant
    operations: Tuple[str, ...]
    spend_limit_minor: int
    currency: str
    expires_at: str
    granted_by: str                  # who authorized it: an identity, recorded for the audit
    max_calls: Optional[int] = None

    def __post_init__(self) -> None:
        require_ident(self.grant_id, what="grant_id")
        require_ident(self.tenant, what="tenant")
        require_ident(self.binding_id, what="binding_id")
        require_ident(self.granted_by, what="granted_by")
        if not self.binding_fingerprint.startswith("rcv1:"):
            raise IntegrationContractError("binding_fingerprint must be an rcv1 digest of the binding's authority scope")
        ops = tuple(sorted(set(self.operations)))
        if not ops:
            raise IntegrationContractError("a standing grant must list the operations it covers")
        for o in ops:
            no_wildcard(require_ident(o, what="operation"), what="operation")
        object.__setattr__(self, "operations", ops)
        require_minor(self.spend_limit_minor, what="spend_limit_minor")
        if not (isinstance(self.currency, str) and len(self.currency) == 3 and self.currency.isupper()):
            raise IntegrationContractError("currency must be a three-letter upper-case code")
        instant(self.expires_at, what="expires_at")
        if self.max_calls is not None:
            require_minor(self.max_calls, what="max_calls")

    @classmethod
    def for_binding(cls, binding: ConnectivityBinding, **kw: Any) -> "StandingGrantTerms":
        return cls(tenant=binding.tenant, binding_id=binding.binding_id,
                   binding_fingerprint=binding.authority_fingerprint(), **kw)

    def canonical_form(self) -> dict[str, Any]:
        return {
            "version": STANDING_GRANT_CONTRACT_VERSION,
            "grant_id": self.grant_id, "tenant": self.tenant, "binding_id": self.binding_id,
            "binding_fingerprint": self.binding_fingerprint, "operations": list(self.operations),
            "spend_limit_minor": self.spend_limit_minor, "currency": self.currency,
            "expires_at": self.expires_at, "granted_by": self.granted_by, "max_calls": self.max_calls,
        }

    @property
    def content_hash(self) -> str:
        return content_hash(self.canonical_form())


@dataclass(frozen=True)
class GrantDecision:
    allowed: bool
    reason: GrantReason

    def canonical_form(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "reason": self.reason.value}


def evaluate_grant(terms: StandingGrantTerms, binding: ConnectivityBinding, *, operation: str, cost_minor: int,
                   spent_minor: int, calls_made: int, now: str, revoked: bool = False) -> GrantDecision:
    """Whether ``terms`` cover one more ``operation`` costing ``cost_minor`` on ``binding``. Checks run in a fixed
    order and the first failing one names the reason. Revocation and a changed binding come before everything else."""
    def no(r: GrantReason) -> GrantDecision:
        return GrantDecision(False, r)

    if revoked:
        return no(GrantReason.REVOKED)
    if binding.tenant != terms.tenant:
        return no(GrantReason.TENANT_MISMATCH)
    if binding.binding_id != terms.binding_id or binding.authority_fingerprint() != terms.binding_fingerprint:
        return no(GrantReason.BINDING_CHANGED)
    if instant(terms.expires_at, what="expires_at") <= instant(now, what="now"):
        return no(GrantReason.EXPIRED)
    if operation not in terms.operations:
        return no(GrantReason.OPERATION_NOT_GRANTED)
    require_minor(cost_minor, what="cost_minor")
    if spent_minor + cost_minor > terms.spend_limit_minor:
        return no(GrantReason.SPEND_LIMIT_EXCEEDED)
    if terms.max_calls is not None and calls_made + 1 > terms.max_calls:
        return no(GrantReason.CALL_LIMIT_EXCEEDED)
    return GrantDecision(True, GrantReason.ALLOWED)
