"""A channel-neutral send: ``SendRequest``, ``SendReceipt``, ``SendProvider``.

Generalises ``EmailSendRequest`` / ``EmailDeliveryReceipt`` / ``EmailDeliveryProvider`` (which keep working, and convert to and
from these) to every channel that ``InteractionEvent`` names. What is kept from the email contract, because it is what makes a
retry safe:

* ``idempotency_key``: stable per logical message; a retry reuses it and a provider must not deliver the same key twice.
* **Suppression is a governed side effect**: a receipt that bounced, complained, unsubscribed or was dropped
  (``SendReceipt.should_suppress``) must suppress the recipient, and a send to a suppressed recipient is refused
  (``SendFailure.SUPPRESSED``), not attempted.
* ``max_cost``: a ceiling in :class:`Money` (``0`` means free only), never a float.

What is added:

* The recipient is a normalised :class:`ContactPoint`, and its kind has to suit the channel (an email channel takes an email).
* ``purpose``: the consent purpose the send relies on. ``check_consent`` answers with I-1's ``consent_decision`` for the
  exact key (tenant, recipient, channel, purpose); a request never states that consent exists, it names what must be checked.
* ``binding_id`` and ``binding_fingerprint``: the I-1 ``ConnectivityBinding`` the send goes through and its authority
  fingerprint when the request was made. ``binding_matches`` is false after a change of provider, mode, credential reference
  or holder: authority does not follow work to another connection.
* The receipt links back to the message model: ``interaction_id`` names the ``InteractionEvent`` of the outbound message and
  ``to_delivery_receipt`` produces the protocol's ``DeliveryReceipt``.
* ``SendFailure.OUTSIDE_WINDOW`` / ``TEMPLATE_REQUIRED``: the provider-policy refusals (a free-form message outside a
  conversation window) that email had no need of.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Any, Iterable, Optional, Protocol, Tuple, runtime_checkable

from ..canonical import content_hash
from ._common import BusinessContractError, require_ident, require_text
from ..integration.connectivity import ConnectivityBinding
from ..integration.consent import ConsentDecision, ConsentRecord, consent_decision
from ..protocol.email_delivery import EmailDeliveryReceipt, EmailDeliveryStatus, EmailMessageRef, EmailSendRequest, EmailSubmitFailure
from ..protocol.interaction import (
    SUPPRESSING_DELIVERY_STATUSES, TERMINAL_DELIVERY_STATUSES, Channel, DeliveryReceipt, DeliveryStatus,
)
from .contact_point import ContactKind, ContactPoint
from .money import Money

SEND_CONTRACT_VERSION = "send/v1"

#: Which kinds of contact point each sendable channel takes. A channel that is not here is not a destination
#: (``web``, ``app_event``, ``scheduled`` are where things arrive from, not where a message is sent).
CHANNEL_CONTACT_KINDS = {
    Channel.EMAIL: frozenset({ContactKind.EMAIL}),
    Channel.SMS: frozenset({ContactKind.PHONE}),
    Channel.PHONE: frozenset({ContactKind.PHONE}),
    Channel.WHATSAPP: frozenset({ContactKind.PHONE, ContactKind.HANDLE}),
    Channel.TELEGRAM: frozenset({ContactKind.HANDLE}),
    Channel.INSTAGRAM: frozenset({ContactKind.HANDLE}),
    Channel.MESSENGER: frozenset({ContactKind.HANDLE}),
    Channel.SLACK: frozenset({ContactKind.HANDLE}),
    Channel.DISCORD: frozenset({ContactKind.HANDLE}),
}


class SendFailure(str, Enum):
    """Why a submission did not happen or was refused (not a delivery-time bounce)."""
    UNAVAILABLE = "unavailable"
    RATE_LIMITED = "rate_limited"
    QUOTA_EXCEEDED = "quota_exceeded"
    NOT_ENTITLED = "not_entitled"
    SUPPRESSED = "suppressed"               # the recipient is suppressed: refused by policy, not an error
    NO_CONSENT = "no_consent"               # consent_decision for the exact key did not allow
    INVALID_RECIPIENT = "invalid_recipient"
    REJECTED = "rejected"
    OUTSIDE_WINDOW = "outside_window"       # a free-form message outside the provider's conversation window
    TEMPLATE_REQUIRED = "template_required"
    COST_EXCEEDED = "cost_exceeded"         # the estimate is above max_cost
    BINDING_CHANGED = "binding_changed"     # the connection is no longer the one the request was authorised for


@dataclass(frozen=True, kw_only=True)
class SendMessageRef:
    """A non-secret reference to the message. The content and the personal data live behind refs."""
    recipient: ContactPoint
    sender_ref: str = ""                # the sending identity: a verified domain, a number, a page id (reputation attaches here)
    subject_ref: str = ""
    body_ref: str = ""
    template_class: str = ""            # a provider-policy template class, when the send is a template
    stream: str = ""                    # provider message stream / pool
    conversation_id: str = ""           # the conversation this belongs to (an InteractionEvent's conversation_id)
    reply_to: str = ""                  # interaction_id this replies to

    def __post_init__(self) -> None:
        if not isinstance(self.recipient, ContactPoint):
            raise BusinessContractError("recipient must be a ContactPoint")

    def canonical_form(self) -> dict[str, Any]:
        return {"recipient": self.recipient.canonical_form(), "sender_ref": self.sender_ref, "subject_ref": self.subject_ref,
                "body_ref": self.body_ref, "template_class": self.template_class, "stream": self.stream,
                "conversation_id": self.conversation_id, "reply_to": self.reply_to}


@dataclass(frozen=True, kw_only=True)
class SendRequest:
    tenant: str
    channel: Channel
    purpose: str                        # the consent purpose this send relies on
    campaign_id: str
    message: SendMessageRef
    idempotency_key: str
    max_cost: Money                     # ceiling for this send; amount 0 means free only
    binding_id: str                     # the I-1 ConnectivityBinding it goes through
    binding_fingerprint: str            # that binding's authority_fingerprint() when the request was made
    consent_ref: str = ""               # the ConsentRecord.record_id the requester saw as deciding (a hint, re-checked at send)
    metadata: Tuple[Tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        require_ident(self.tenant, what="tenant")
        if not isinstance(self.channel, Channel):
            raise BusinessContractError("channel must be a Channel")
        kinds = CHANNEL_CONTACT_KINDS.get(self.channel)
        if kinds is None:
            raise BusinessContractError(f"{self.channel.value} is not a channel a message can be sent to")
        r = self.message.recipient
        if r.kind not in kinds:
            raise BusinessContractError(f"a {self.channel.value} send cannot go to a {r.kind.value} contact point")
        if r.kind is ContactKind.HANDLE and r.channel != self.channel.value:
            raise BusinessContractError(f"a {self.channel.value} send cannot go to a {r.channel} handle")
        require_ident(self.purpose, what="purpose")
        require_ident(self.campaign_id, what="campaign_id")
        require_ident(self.idempotency_key, what="idempotency_key")
        if not isinstance(self.max_cost, Money):
            raise BusinessContractError("max_cost must be Money (0 means free only)")
        require_ident(self.binding_id, what="binding_id")
        require_text(self.binding_fingerprint, what="binding_fingerprint")
        object.__setattr__(self, "metadata", tuple(sorted((str(a), str(b)) for a, b in self.metadata)))

    def canonical_form(self) -> dict[str, Any]:
        return {
            "contract_version": SEND_CONTRACT_VERSION, "tenant": self.tenant, "channel": self.channel.value,
            "purpose": self.purpose, "campaign_id": self.campaign_id, "message": self.message.canonical_form(),
            "idempotency_key": self.idempotency_key, "max_cost": self.max_cost.canonical_form(),
            "binding_id": self.binding_id, "binding_fingerprint": self.binding_fingerprint,
            "consent_ref": self.consent_ref, "metadata": [list(p) for p in self.metadata],
        }

    def identity(self) -> str:
        return content_hash(self.canonical_form())

    def binding_matches(self, binding: ConnectivityBinding) -> bool:
        """True only for the very binding (and the very authority) this request was made for."""
        return (binding.tenant == self.tenant and binding.binding_id == self.binding_id
                and binding.authority_fingerprint() == self.binding_fingerprint)

    def check_consent(self, records: Iterable[ConsentRecord], *, at: str) -> ConsentDecision:
        """I-1's decision for the exact key (tenant, recipient, channel, purpose). Silence is not consent."""
        return consent_decision(records, tenant=self.tenant, subject=self.message.recipient.value,
                                channel=self.channel.value, purpose=self.purpose, at=at)

    # ── the email contract, both ways ──
    @classmethod
    def from_email(cls, req: EmailSendRequest, *, purpose: str, binding_id: str, binding_fingerprint: str, currency: str,
                   minor_per_unit: int = 100, consent_ref: str = "") -> "SendRequest":
        """Generalise an ``EmailSendRequest``. Its float ``max_cost`` becomes Money; a value that is not a whole number
        of minor units is refused rather than rounded."""
        m = req.message
        return cls(
            tenant=req.tenant, channel=Channel.EMAIL, purpose=purpose, campaign_id=req.campaign_id,
            message=SendMessageRef(recipient=ContactPoint.email(m.recipient), sender_ref=m.sender_domain,
                                   subject_ref=m.subject_ref, body_ref=m.body_ref, stream=m.stream),
            idempotency_key=req.idempotency_key, max_cost=_to_money(req.max_cost, currency, minor_per_unit),
            binding_id=binding_id, binding_fingerprint=binding_fingerprint, consent_ref=consent_ref, metadata=req.metadata)

    def to_email(self, *, minor_per_unit: int = 100) -> EmailSendRequest:
        if self.channel is not Channel.EMAIL:
            raise BusinessContractError("only an email send converts to an EmailSendRequest")
        m = self.message
        return EmailSendRequest(
            tenant=self.tenant, campaign_id=self.campaign_id,
            message=EmailMessageRef(recipient=m.recipient.value, sender_domain=m.sender_ref, subject_ref=m.subject_ref,
                                    body_ref=m.body_ref, stream=m.stream),
            idempotency_key=self.idempotency_key, max_cost=float(Decimal(self.max_cost.amount_minor) / minor_per_unit),
            metadata=self.metadata)


def _to_money(value: float, currency: str, minor_per_unit: int) -> Money:
    minor = Decimal(repr(value)) * minor_per_unit
    if minor != minor.to_integral_value() or minor < 0:
        raise BusinessContractError(f"{value!r} is not a whole number of minor units at {minor_per_unit} per unit")
    return Money(int(minor), currency)


@dataclass(frozen=True, kw_only=True)
class SendReceipt:
    """The governed result of a send. A submission that never reached the provider has status ``failed`` and a ``failure``;
    one whose outcome is not known has status ``unknown`` and must be reconciled, never retried blindly."""
    provider: str
    tenant: str
    channel: Channel
    idempotency_key: str
    status: DeliveryStatus
    provider_message_id: str = ""
    failure: Optional[SendFailure] = None
    bounce_type: str = ""               # "hard" | "soft" | "" when not applicable
    reason: str = ""                    # the provider's reason; never a secret
    cost: Optional[Money] = None
    accepted_at: str = ""
    delivered_at: str = ""
    observed_at: str = ""
    raw_response_digest: str = ""       # content hash of the raw provider payload
    interaction_id: str = ""            # the InteractionEvent of the outbound message

    def __post_init__(self) -> None:
        require_ident(self.provider, what="provider")
        require_ident(self.tenant, what="tenant")
        if not isinstance(self.status, DeliveryStatus):
            raise BusinessContractError("status must be a DeliveryStatus")
        if self.failure is not None and self.status not in (DeliveryStatus.FAILED, DeliveryStatus.DROPPED):
            raise BusinessContractError("a failure belongs to a failed or dropped receipt")
        if self.cost is not None and not isinstance(self.cost, Money):
            raise BusinessContractError("cost must be Money or absent")

    def canonical_form(self) -> dict[str, Any]:
        return {
            "contract_version": SEND_CONTRACT_VERSION, "provider": self.provider, "tenant": self.tenant,
            "channel": self.channel.value, "idempotency_key": self.idempotency_key, "status": self.status.value,
            "provider_message_id": self.provider_message_id, "failure": self.failure.value if self.failure else None,
            "bounce_type": self.bounce_type, "reason": self.reason,
            "cost": self.cost.canonical_form() if self.cost else None, "accepted_at": self.accepted_at,
            "delivered_at": self.delivered_at, "observed_at": self.observed_at,
            "raw_response_digest": self.raw_response_digest, "interaction_id": self.interaction_id,
        }

    def identity(self) -> str:
        return content_hash(self.canonical_form())

    def is_terminal(self) -> bool:
        return self.status in TERMINAL_DELIVERY_STATUSES

    def is_success(self) -> bool:
        return self.status in (DeliveryStatus.ACCEPTED, DeliveryStatus.SENT, DeliveryStatus.DELIVERED, DeliveryStatus.READ)

    def needs_reconciliation(self) -> bool:
        return self.status is DeliveryStatus.UNKNOWN

    def should_suppress(self) -> bool:
        """Whether this receipt must add the recipient to the suppression list (a governed side effect)."""
        return self.status in SUPPRESSING_DELIVERY_STATUSES

    def has_provenance(self) -> bool:
        if self.status in (DeliveryStatus.FAILED, DeliveryStatus.UNKNOWN):
            return True
        return bool(self.provider_message_id) or bool(self.raw_response_digest)

    def to_delivery_receipt(self) -> DeliveryReceipt:
        """The interaction protocol's receipt for the message model (needs ``interaction_id``)."""
        if not self.interaction_id:
            raise BusinessContractError("the receipt names no interaction_id")
        return DeliveryReceipt(interaction_id=self.interaction_id, channel=self.channel, status=self.status.value,
                               provider_ref=self.provider_message_id, observed_at=self.observed_at)

    @classmethod
    def from_email_receipt(cls, r: EmailDeliveryReceipt, *, currency: str, minor_per_unit: int = 100,
                           interaction_id: str = "") -> "SendReceipt":
        return cls(
            provider=r.provider, tenant=r.tenant, channel=Channel.EMAIL, idempotency_key=r.idempotency_key,
            status=DeliveryStatus(r.status.value),
            provider_message_id=r.provider_message_id, failure=SendFailure(r.submit_failure.value) if r.submit_failure else None,
            bounce_type=r.bounce_type, reason=r.reason,
            cost=_to_money(r.cost, currency, minor_per_unit) if r.cost else None,
            accepted_at=r.accepted_at, delivered_at=r.delivered_at, observed_at=r.observed_at,
            raw_response_digest=r.raw_response_digest, interaction_id=interaction_id)


@runtime_checkable
class SendProvider(Protocol):
    """A delivery adapter for one or more channels. Bring your own credential: an unentitled provider is not registered."""
    provider_id: str

    def check_entitlement(self, tenant: str) -> bool: ...

    def cost_estimate(self, request: SendRequest) -> Money: ...

    def send(self, request: SendRequest) -> SendReceipt: ...

    def poll(self, tenant: str, provider_message_id: str) -> Optional[SendReceipt]:
        """Fetch the latest delivery state of an already-submitted message (webhook-free reconciliation)."""
        ...
