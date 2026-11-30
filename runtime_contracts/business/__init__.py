"""Business contracts (opt-in: ``import runtime_contracts.business``).

The shared vocabulary business integrations speak, promoted out of four older copies:

* the ``BusinessObject`` family (Party, Customer, Account, Contact, Lead, Opportunity, Invoice and its parts, Payment,
  Charge, Refund, Ticket, Order, plus the new Campaign and Appointment) with :class:`Money` in minor units, typed vendor
  :class:`Extension`\\ s and :class:`Provenance`;
* :class:`ContactPoint`: email, E.164 phone and channel handle in one normalised key form;
* :class:`IdentityRecord` and :class:`ResolutionState`: the shape of a resolved identity;
* :class:`SendRequest`, :class:`SendReceipt`, :class:`SendProvider`: a channel-neutral send that generalises the email one.

A message is **not** a business object: it is the existing ``InteractionEvent`` (``protocol.interaction``), which this release
extends additively (more channels, a delivery-status vocabulary, direction/sender/recipients/subject/evidence fields that are
left out of the hash while empty).

Additive: ``runtime_contracts.__all__`` and every existing golden file are unchanged.
"""
from ._common import BusinessContractError
from .contact_point import (
    CASEFOLDED_HANDLE_CHANNELS, ContactKind, ContactPoint, ContactPointError, normalize_email, normalize_handle,
    normalize_phone,
)
from .identity import IDENTITY_RECORD_CONTRACT_VERSION, IdentityRecord, ResolutionState
from .money import Money
from .objects import (
    BUSINESS_OBJECT_CONTRACT_VERSION, OBJECT_CLASSES, Account, Appointment, AppointmentStatus, BusinessEntity,
    BusinessObject, Campaign, CampaignStatus, Charge, Contact, Customer, Extension, Invoice, InvoiceLine, Lead,
    Opportunity, Order, Party, Payment, Provenance, Receivable, Refund, Ticket, object_type,
)
from .send import (
    CHANNEL_CONTACT_KINDS, SEND_CONTRACT_VERSION, SendFailure, SendMessageRef, SendProvider, SendReceipt, SendRequest,
)

__all__ = [
    "BusinessContractError",
    "CASEFOLDED_HANDLE_CHANNELS", "ContactKind", "ContactPoint", "ContactPointError", "normalize_email",
    "normalize_handle", "normalize_phone",
    "IDENTITY_RECORD_CONTRACT_VERSION", "IdentityRecord", "ResolutionState",
    "Money",
    "BUSINESS_OBJECT_CONTRACT_VERSION", "OBJECT_CLASSES", "Account", "Appointment", "AppointmentStatus",
    "BusinessEntity", "BusinessObject", "Campaign", "CampaignStatus", "Charge", "Contact", "Customer", "Extension",
    "Invoice", "InvoiceLine", "Lead", "Opportunity", "Order", "Party", "Payment", "Provenance", "Receivable", "Refund",
    "Ticket", "object_type",
    "CHANNEL_CONTACT_KINDS", "SEND_CONTRACT_VERSION", "SendFailure", "SendMessageRef", "SendProvider", "SendReceipt",
    "SendRequest",
]
