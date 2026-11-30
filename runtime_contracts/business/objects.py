"""The ``BusinessObject`` family — provider-neutral records of the things a business keeps in its CRM, billing, support and
commerce systems, promoted into the shared contracts.

Rules (each one removes a place the four older copies of this vocabulary disagreed):

* **One kind vocabulary.** Every object has an ``entity_kind`` that is a ``world.EntityKind`` value (plus an optional
  ``subtype`` for a dependent record such as an invoice line, a charge or a refund). Lead, Message, Order, Campaign,
  Appointment and Consent were added to ``EntityKind`` for this.
* **Money is ``Money``**: integer minor units and a currency, or absent. Never a float, never an amount without a currency.
* **Vendor fields are typed extensions** (``Extension``): a namespace starting ``x-`` (``x-twenty``), a name and a scalar
  value. They are part of the object's identity, and they are never forced into one universal schema.
* **Tenant is part of the object.** An object without a tenant is not a business object.
* **Provenance is not identity.** ``identity()`` hashes the facts (kind, tenant, typed fields, extensions), so the same
  facts seen twice, by two providers or on two days, compare equal. ``content_hash`` also covers provenance.
* **A message is not a ``BusinessObject``.** A message is an ``InteractionEvent`` (``protocol.interaction``); there is one
  message model.

Hashes are ``rcv1`` over the canonical form; ``contract_version`` is ``business-object/v1``.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields as dc_fields
from enum import Enum
from typing import Any, ClassVar, Mapping, Optional, Tuple

from ..canonical import content_hash, decimal_string
from ._common import BusinessContractError, date_or_instant, instant, require_ident, require_text
from ..protocol.interaction import Channel
from ..world.event import EntityKind, RealismClass
from .contact_point import ContactPoint, ContactPointError, normalize_phone
from .money import Money

BUSINESS_OBJECT_CONTRACT_VERSION = "business-object/v1"


# ── typed vendor extensions ─────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Extension:
    """A vendor field kept as a typed pair under a namespace, so provider detail survives without a universal schema."""
    namespace: str                   # "x-" + a short name: "x-twenty", "x-chatwoot"
    name: str
    value: "str | int | bool"        # a scalar. No float (rcv1), no None (absent and null are the same thing), no container.

    def __post_init__(self) -> None:
        if not isinstance(self.namespace, str) or not self.namespace.startswith("x-") or len(self.namespace) < 3:
            raise BusinessContractError("an extension namespace starts with 'x-' (for example 'x-twenty')")
        require_ident(self.namespace, what="extension namespace")
        require_ident(self.name, what="extension name")
        if isinstance(self.value, float) or self.value is None or not isinstance(self.value, (str, int, bool)):
            raise BusinessContractError(
                f"extension {self.namespace}.{self.name} must be a string, an integer or a boolean (got {type(self.value).__name__})")

    def canonical_form(self) -> dict[str, Any]:
        return {"namespace": self.namespace, "name": self.name, "value": self.value}


def _ext(values: Any) -> Tuple[Extension, ...]:
    out = []
    for e in values:
        out.append(e if isinstance(e, Extension) else Extension(**e) if isinstance(e, Mapping) else Extension(*e))
    seen = set()
    for e in out:
        if (e.namespace, e.name) in seen:
            raise BusinessContractError(f"extension {e.namespace}.{e.name} appears twice")
        seen.add((e.namespace, e.name))
    return tuple(sorted(out, key=lambda e: (e.namespace, e.name)))


# ── provenance ──────────────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Provenance:
    """Where an object came from and when. Carries no credential and is not part of ``identity()``."""
    provider: str
    provider_ref: str = ""               # the provider's own id (what verification re-reads)
    evidence_refs: Tuple[str, ...] = ()  # refs to the raw payload kept as evidence (never inlined)
    observed_at: str = ""                # when this system saw it (ISO 8601 instant)
    known_at: str = ""                   # the provider's own fact time (ISO 8601 instant)
    realism: str = ""                    # a RealismClass value when the data is not live customer data

    def __post_init__(self) -> None:
        require_ident(self.provider, what="provider")
        object.__setattr__(self, "evidence_refs", tuple(self.evidence_refs))
        for n in ("observed_at", "known_at"):
            if getattr(self, n):
                instant(getattr(self, n), what=n)
        if self.realism:
            _enum(RealismClass, self.realism, "realism")

    def canonical_form(self) -> dict[str, Any]:
        d: dict[str, Any] = {"provider": self.provider}
        for n in ("provider_ref", "observed_at", "known_at", "realism"):
            if getattr(self, n):
                d[n] = getattr(self, n)
        if self.evidence_refs:
            d["evidence_refs"] = sorted(self.evidence_refs)
        return d

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Provenance":
        return cls(provider=d["provider"], provider_ref=d.get("provider_ref", ""),
                   evidence_refs=tuple(d.get("evidence_refs", ())), observed_at=d.get("observed_at", ""),
                   known_at=d.get("known_at", ""), realism=d.get("realism", ""))


# ── fields with a declared kind, so a record can be read back from its dict ─────────────────────────────
def _money() -> Any:
    return field(default=None, metadata={"k": "money"})


def _strs() -> Any:
    return field(default=(), metadata={"k": "strs"})


def _pairs() -> Any:
    return field(default=(), metadata={"k": "pairs"})


def _pairs_of(values: Any) -> Tuple[Tuple[str, str], ...]:
    items = values.items() if isinstance(values, Mapping) else values
    out = {}
    for k, v in items:
        k, v = str(k).lower(), str(v)
        if k in out and out[k] != v:
            raise BusinessContractError(f"external id {k!r} is given two different values")
        out[k] = v
    return tuple(sorted(out.items()))


def _enum(cls: Any, value: Any, what: str) -> None:
    try:
        cls(value)
    except ValueError:
        raise BusinessContractError(f"{what} {value!r} is not one of {', '.join(m.value for m in cls)}") from None


def _check_money(name: str, m: Any) -> None:
    if m is not None and not isinstance(m, Money):
        raise BusinessContractError(f"{name} must be Money or absent")


def _check_phone(value: str) -> None:
    if value:
        try:
            ok = normalize_phone(value) == value
        except ContactPointError as exc:
            raise BusinessContractError(f"phone: {exc}") from exc
        if not ok:
            raise BusinessContractError("phone must be stored in E.164 form (ContactPoint.phone(...).value)")


def _check_consent_refs(refs: Tuple[str, ...]) -> None:
    for r in refs:
        if not isinstance(r, str) or not r.startswith("rcv1:"):
            raise BusinessContractError("a consent reference is a ConsentRecord.record_id (an rcv1 hash)")


# ── the base ────────────────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True, kw_only=True)
class BusinessObject:
    tenant: str
    provenance: Provenance
    extensions: Tuple[Extension, ...] = ()

    ENTITY_KIND: ClassVar[Optional[EntityKind]] = None
    SUBTYPE: ClassVar[str] = ""

    def __post_init__(self) -> None:
        require_ident(self.tenant, what="tenant")
        if not isinstance(self.provenance, Provenance):
            raise BusinessContractError("provenance must be a Provenance")
        object.__setattr__(self, "extensions", _ext(self.extensions))
        self._normalize()
        self._validate()

    # subclasses override
    def _normalize(self) -> None:
        pass

    def _validate(self) -> None:
        pass

    @property
    def entity_kind(self) -> EntityKind:
        if self.ENTITY_KIND is None:
            raise NotImplementedError
        return self.ENTITY_KIND

    @property
    def subtype(self) -> str:
        return self.SUBTYPE

    def _typed(self) -> list:
        base = {"tenant", "provenance", "extensions"}
        return [f for f in dc_fields(self) if f.name not in base]

    def _field_values(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for f in self._typed():
            v = getattr(self, f.name)
            k = f.metadata.get("k")
            if v is None:
                continue
            if k == "money":
                out[f.name] = v.canonical_form()
            elif k in ("strs", "pairs"):
                out[f.name] = [list(x) if k == "pairs" else x for x in v]
            elif isinstance(v, Enum):
                out[f.name] = v.value
            else:
                out[f.name] = v
        return out

    def canonical_form(self) -> dict[str, Any]:
        """The facts: kind, tenant, typed fields, extensions. No provenance."""
        d: dict[str, Any] = {
            "contract_version": BUSINESS_OBJECT_CONTRACT_VERSION, "tenant": self.tenant,
            "entity_kind": self.entity_kind.value, "fields": self._field_values(),
        }
        if self.SUBTYPE:
            d["subtype"] = self.SUBTYPE
        if self.extensions:
            d["extensions"] = [e.canonical_form() for e in self.extensions]
        return d

    def identity(self) -> str:
        """``rcv1`` hash of the facts: the same facts from two providers or two observations are the same identity."""
        return content_hash(self.canonical_form())

    def to_dict(self) -> dict[str, Any]:
        return {**self.canonical_form(), "provenance": self.provenance.canonical_form()}

    @property
    def content_hash(self) -> str:
        """``rcv1`` hash of the facts and the provenance."""
        return content_hash(self.to_dict())

    def contact_points(self) -> Tuple[ContactPoint, ...]:
        """The reachable points this object states, normalised. A value that does not normalise is left out (identity
        cannot be keyed on it); use :func:`rejected_contact_values` to see what was left out."""
        out = []
        for raw, make in self._contact_values():
            try:
                out.append(make(raw))
            except ContactPointError:
                continue
        return tuple(dict.fromkeys(out))

    def rejected_contact_values(self) -> Tuple[str, ...]:
        bad = []
        for raw, make in self._contact_values():
            try:
                make(raw)
            except ContactPointError:
                bad.append(raw)
        return tuple(bad)

    def _contact_values(self) -> list:
        out = []
        for name, make in (("email", ContactPoint.email), ("phone", ContactPoint.phone)):
            v = getattr(self, name, "")
            if v:
                out.append((v, make))
        return out

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "BusinessObject":
        """Read back a ``to_dict()`` record: the class is chosen from ``entity_kind`` and ``subtype``."""
        raw = dict(d.get("fields", {}))
        if "of_kind" in raw:
            target = BusinessEntity
        elif "kind_of" in raw:
            target = Party
        else:
            target = object_type(d["entity_kind"], d.get("subtype", ""))
        kw: dict[str, Any] = {}
        for f in dc_fields(target):
            if f.name in ("tenant", "provenance", "extensions") or f.name not in raw:
                continue
            v, k = raw[f.name], f.metadata.get("k")
            if k == "money":
                v = Money.from_dict(v)
            elif k == "strs":
                v = tuple(v)
            elif k == "pairs":
                v = tuple((a, b) for a, b in v)
            kw[f.name] = v
        unknown = set(raw) - {f.name for f in dc_fields(target)}
        if unknown:
            raise BusinessContractError(f"unknown fields for {target.__name__}: {sorted(unknown)}")
        return target(tenant=d["tenant"], provenance=Provenance.from_dict(d["provenance"]),
                      extensions=tuple(Extension(**e) for e in d.get("extensions", ())), **kw)


# ── identity / customer ─────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True, kw_only=True)
class Party(BusinessObject):
    """A person or an organisation."""
    kind_of: str = "person"              # person | organization
    name: str = ""
    email: str = ""
    phone: str = ""
    external_ids: Tuple[Tuple[str, str], ...] = _pairs()

    def _normalize(self) -> None:
        object.__setattr__(self, "external_ids", _pairs_of(self.external_ids))

    def _validate(self) -> None:
        if self.kind_of not in ("person", "organization"):
            raise BusinessContractError("kind_of must be 'person' or 'organization'")
        _check_phone(self.phone)

    @property
    def entity_kind(self) -> EntityKind:
        return EntityKind.PERSON if self.kind_of == "person" else EntityKind.ORGANIZATION


@dataclass(frozen=True, kw_only=True)
class Customer(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.CUSTOMER
    name: str = ""
    email: str = ""
    phone: str = ""
    account_ref: str = ""

    def _validate(self) -> None:
        _check_phone(self.phone)


# ── CRM ─────────────────────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True, kw_only=True)
class Account(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.ACCOUNT
    name: str = ""
    domain: str = ""
    owner_ref: str = ""


@dataclass(frozen=True, kw_only=True)
class Contact(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.CONTACT
    email: str = ""
    phone: str = ""
    first_name: str = ""
    last_name: str = ""
    account_ref: str = ""

    def _validate(self) -> None:
        _check_phone(self.phone)


@dataclass(frozen=True, kw_only=True)
class Lead(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.LEAD
    email: str = ""
    phone: str = ""
    name: str = ""
    source: str = ""
    status: str = ""
    campaign_ref: str = ""
    consent_refs: Tuple[str, ...] = _strs()    # ConsentRecord.record_id values this lead's contact was captured under

    def _normalize(self) -> None:
        object.__setattr__(self, "consent_refs", tuple(self.consent_refs))

    def _validate(self) -> None:
        _check_phone(self.phone)
        _check_consent_refs(self.consent_refs)


@dataclass(frozen=True, kw_only=True)
class Opportunity(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.OPPORTUNITY
    name: str = ""
    account_ref: str = ""
    stage: str = ""
    amount: Optional[Money] = _money()
    close_date: str = ""

    def _validate(self) -> None:
        _check_money("amount", self.amount)
        date_or_instant(self.close_date, what="close_date")


# ── invoices / receivables ──────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True, kw_only=True)
class InvoiceLine(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.INVOICE
    SUBTYPE: ClassVar[str] = "line"
    description: str = ""
    quantity: str = "1"                  # a decimal string (rcv1 has no float)
    unit_amount: Optional[Money] = _money()
    amount: Optional[Money] = _money()

    def _normalize(self) -> None:
        object.__setattr__(self, "quantity", decimal_string(self.quantity))

    def _validate(self) -> None:
        _check_money("unit_amount", self.unit_amount)
        _check_money("amount", self.amount)


@dataclass(frozen=True, kw_only=True)
class Invoice(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.INVOICE
    number: str = ""
    customer_ref: str = ""
    amount: Optional[Money] = _money()
    amount_paid: Optional[Money] = _money()
    status: str = ""                     # draft | open | paid | void | uncollectible (a provider may say more)
    issued_date: str = ""
    due_date: str = ""
    line_digests: Tuple[str, ...] = _strs()   # InvoiceLine.identity() values; lines are their own objects

    def _normalize(self) -> None:
        object.__setattr__(self, "line_digests", tuple(self.line_digests))

    def _validate(self) -> None:
        _check_money("amount", self.amount)
        _check_money("amount_paid", self.amount_paid)
        date_or_instant(self.issued_date, what="issued_date")
        date_or_instant(self.due_date, what="due_date")
        if self.amount and self.amount_paid and self.amount.currency != self.amount_paid.currency:
            raise BusinessContractError("amount and amount_paid must be in one currency")


@dataclass(frozen=True, kw_only=True)
class Payment(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.PAYMENT
    invoice_ref: str = ""
    amount: Optional[Money] = _money()
    method: str = ""
    status: str = ""

    def _validate(self) -> None:
        _check_money("amount", self.amount)


@dataclass(frozen=True, kw_only=True)
class Receivable(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.INVOICE
    SUBTYPE: ClassVar[str] = "receivable"
    invoice_ref: str = ""
    customer_ref: str = ""
    amount_outstanding: Optional[Money] = _money()
    days_overdue: int = 0

    def _validate(self) -> None:
        _check_money("amount_outstanding", self.amount_outstanding)
        if isinstance(self.days_overdue, bool) or not isinstance(self.days_overdue, int):
            raise BusinessContractError("days_overdue must be an integer")


# ── payments (gateway) ──────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True, kw_only=True)
class Charge(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.PAYMENT
    SUBTYPE: ClassVar[str] = "charge"
    amount: Optional[Money] = _money()
    status: str = ""
    payment_intent_ref: str = ""
    refunded: bool = False
    amount_refunded: Optional[Money] = _money()

    def _validate(self) -> None:
        _check_money("amount", self.amount)
        _check_money("amount_refunded", self.amount_refunded)


@dataclass(frozen=True, kw_only=True)
class Refund(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.PAYMENT
    SUBTYPE: ClassVar[str] = "refund"
    charge_ref: str = ""
    amount: Optional[Money] = _money()
    status: str = ""
    reason: str = ""

    def _validate(self) -> None:
        _check_money("amount", self.amount)


# ── support, commerce ───────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True, kw_only=True)
class Ticket(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.TICKET
    subject: str = ""
    status: str = ""
    priority: str = ""
    requester_ref: str = ""
    order_refs: Tuple[str, ...] = _strs()

    def _normalize(self) -> None:
        object.__setattr__(self, "order_refs", tuple(self.order_refs))


@dataclass(frozen=True, kw_only=True)
class Order(BusinessObject):
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.ORDER
    number: str = ""
    customer_ref: str = ""
    total: Optional[Money] = _money()
    status: str = ""
    item_count: int = 0

    def _validate(self) -> None:
        _check_money("total", self.total)
        if isinstance(self.item_count, bool) or not isinstance(self.item_count, int) or self.item_count < 0:
            raise BusinessContractError("item_count must be a non-negative integer")


# ── new in the promoted family ──────────────────────────────────────────────────────────────────────────
class CampaignStatus(str, Enum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, kw_only=True)
class Campaign(BusinessObject):
    """An outreach or promotion run. ``purpose`` is the consent purpose every recipient must have granted on ``channel``:
    the campaign never states consent, it names what must be checked at send time."""
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.CAMPAIGN
    name: str = ""
    channel: str = ""                    # a Channel value
    purpose: str = ""
    status: str = CampaignStatus.DRAFT.value
    audience_ref: str = ""
    budget: Optional[Money] = _money()
    starts_at: str = ""
    ends_at: str = ""

    def _validate(self) -> None:
        require_text(self.name, what="campaign name")
        _enum(Channel, self.channel, "channel")
        require_ident(self.purpose, what="purpose")
        _enum(CampaignStatus, self.status, "status")
        _check_money("budget", self.budget)
        for n in ("starts_at", "ends_at"):
            if getattr(self, n):
                instant(getattr(self, n), what=n)
        if self.starts_at and self.ends_at and instant(self.ends_at, what="ends_at") <= instant(self.starts_at, what="starts_at"):
            raise BusinessContractError("ends_at must be after starts_at")


class AppointmentStatus(str, Enum):
    REQUESTED = "requested"
    SCHEDULED = "scheduled"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    NO_SHOW = "no_show"


@dataclass(frozen=True, kw_only=True)
class Appointment(BusinessObject):
    """A booked time with a contact. ``consent_refs`` names the consent records under which reminders may be sent."""
    ENTITY_KIND: ClassVar[EntityKind] = EntityKind.APPOINTMENT
    contact_ref: str = ""
    title: str = ""
    status: str = AppointmentStatus.REQUESTED.value
    starts_at: str = ""
    ends_at: str = ""
    owner_ref: str = ""
    location: str = ""
    consent_refs: Tuple[str, ...] = _strs()

    def _normalize(self) -> None:
        object.__setattr__(self, "consent_refs", tuple(self.consent_refs))

    def _validate(self) -> None:
        require_ident(self.contact_ref, what="contact_ref")
        _enum(AppointmentStatus, self.status, "status")
        a, b = instant(self.starts_at, what="starts_at"), instant(self.ends_at, what="ends_at")
        if b <= a:
            raise BusinessContractError("ends_at must be after starts_at")
        _check_consent_refs(self.consent_refs)


@dataclass(frozen=True, kw_only=True)
class BusinessEntity(BusinessObject):
    """The generic carrier for an entity kind that has no class of its own (an employee, a contract, a subscription ...).
    Everything beyond the name rides as typed extensions."""
    of_kind: str = EntityKind.ORGANIZATION.value
    name: str = ""
    external_ids: Tuple[Tuple[str, str], ...] = _pairs()

    def _normalize(self) -> None:
        object.__setattr__(self, "external_ids", _pairs_of(self.external_ids))

    def _validate(self) -> None:
        _enum(EntityKind, self.of_kind, "of_kind")

    @property
    def entity_kind(self) -> EntityKind:
        return EntityKind(self.of_kind)


#: (entity_kind, subtype) -> class, for reading a record back. Kinds shared by several classes are told apart by subtype;
#: ``person``/``organization`` read back as Party, and any other kind without a class of its own as BusinessEntity.
_REGISTRY = {(c.ENTITY_KIND.value, c.SUBTYPE): c for c in (
    Customer, Account, Contact, Lead, Opportunity, InvoiceLine, Invoice, Payment, Receivable, Charge, Refund, Ticket,
    Order, Campaign, Appointment)}
OBJECT_CLASSES = tuple(_REGISTRY.values()) + (Party, BusinessEntity)


def object_type(entity_kind: str, subtype: str = "") -> type:
    if (entity_kind, subtype) in _REGISTRY:
        return _REGISTRY[(entity_kind, subtype)]
    if subtype:
        raise BusinessContractError(f"no business object for kind {entity_kind!r} subtype {subtype!r}")
    if entity_kind in ("person", "organization"):
        return Party
    _enum(EntityKind, entity_kind, "entity kind")
    return BusinessEntity
