"""Conformance tests for the business contracts: the BusinessObject family, Money, ContactPoint, IdentityRecord, the
channel-neutral send, and the additive extension of the interaction protocol. Reproduces the committed golden vectors."""
from __future__ import annotations

import json
import pathlib

import pytest

import runtime_contracts
from golden.business import CONSENT, PROV, USD, _binding, _objects, _send, cases
from runtime_contracts.business import (
    OBJECT_CLASSES, Account, Appointment, BusinessContractError, BusinessEntity, BusinessObject, Campaign, ContactKind,
    ContactPoint, ContactPointError, Contact, Customer, Extension, IdentityRecord, Invoice, InvoiceLine, Lead, Money,
    Opportunity, Order, Party, Provenance, ResolutionState, SendFailure, SendMessageRef, SendProvider, SendReceipt,
    SendRequest, object_type,
)
from runtime_contracts.integration import ConnectivityMode, ConsentRecord, ConsentState, HolderKind
from runtime_contracts.protocol.email_delivery import (
    EmailDeliveryReceipt, EmailDeliveryStatus, EmailMessageRef, EmailSendRequest, EmailSubmitFailure,
)
from runtime_contracts.protocol.interaction import (
    Channel, ChannelRef, ConversationRef, DeliveryReceipt, DeliveryStatus, Direction, InteractionEvent, Modality,
    normalize_delivery_status,
)
from runtime_contracts.world import EntityKind

GOLDEN = json.loads((pathlib.Path(__file__).parent.parent / "golden" / "business.json").read_text())


def test_committed_vectors_reproduce():
    assert cases() == GOLDEN["cases"]


def test_the_top_level_surface_is_unchanged():
    new = {"Money", "ContactPoint", "Lead", "Campaign", "Appointment", "SendRequest", "SendReceipt", "IdentityRecord",
           "BusinessObject", "Extension", "DeliveryStatus", "Direction"}
    assert not new & set(runtime_contracts.__all__)


# ── the interaction protocol is extended, not changed ──
def test_events_built_the_old_way_keep_their_hash():
    e = InteractionEvent(interaction_id="i1", conversation_id="c1", channel=Channel.WHATSAPP, modality=Modality.TEXT,
                         participant_ref="p1", text="hello", timestamp="2026-11-01T10:00:00Z", reply_to="i0", confidence="0.9",
                         provenance="adapter", derived_artifact_refs=("b", "a"))
    assert e.content_hash == "rcv1:442431dea84f0a1708f3f21dff8e50618357465f42a67ae235139986d5ef9aed"      # value at v0.3.17
    r = DeliveryReceipt(interaction_id="i1", channel=Channel.WHATSAPP, status="delivered", provider_ref="wamid.1",
                        observed_at="2026-11-01T10:00:05Z")
    assert r.content_hash == "rcv1:e1823639f6ff7e1063a52923c2c2d8a5f0bb5104e8a73e27f2b343a1e7e196db"
    c = ConversationRef("c1", "s1", (ChannelRef(Channel.EMAIL, "x@y", "X"),))
    assert c.content_hash == "rcv1:d2ed2dee1e225aa2a3f2643567481ae35dcb825350291378f5a65a3506109a82"
    assert {"phone", "whatsapp", "telegram", "slack", "discord", "web", "email", "app_event", "scheduled"} <= {c.value for c in Channel}


def test_existing_entity_kinds_are_unchanged_and_the_new_ones_exist():
    old = ["organization", "person", "employee", "customer", "account", "contact", "opportunity", "contract", "subscription",
           "invoice", "payment", "expense", "ledger_entry", "ticket", "conversation", "document", "asset", "identity",
           "permission", "finding", "incident", "deployment", "repository", "service", "property", "vendor", "product", "task",
           "approval"]
    assert [k.value for k in EntityKind][:len(old)] == old
    assert {k.value for k in EntityKind} - set(old) == {"lead", "message", "order", "campaign", "appointment", "consent"}


def test_the_business_message_fields_change_the_hash_and_are_order_stable():
    base = dict(interaction_id="i", conversation_id="c", channel=Channel.SMS, modality=Modality.TEXT, text="hi")
    plain = InteractionEvent(**base)
    for extra in ({"tenant": "acme"}, {"direction": Direction.INBOUND}, {"sender_ref": "phone:+14155550100"},
                  {"recipient_refs": ("a",)}, {"subject": "s"}, {"evidence_refs": ("e",)}, {"received_at": "2026-11-01T00:00:00Z"}):
        assert InteractionEvent(**base, **extra).content_hash != plain.content_hash
    assert InteractionEvent(**base, direction="outbound").direction is Direction.OUTBOUND
    with pytest.raises(ValueError):
        InteractionEvent(**base, direction="sideways")
    a = InteractionEvent(**base, evidence_refs=("e2", "e1"))
    assert a.content_hash == InteractionEvent(**base, evidence_refs=("e1", "e2")).content_hash
    assert (InteractionEvent(**base, recipient_refs=("a", "b")).content_hash
            != InteractionEvent(**base, recipient_refs=("b", "a")).content_hash)          # recipients keep the sender's order


def test_delivery_status_is_a_closed_vocabulary_over_an_open_receipt_string():
    assert normalize_delivery_status(" Delivered ") is DeliveryStatus.DELIVERED
    with pytest.raises(ValueError):
        normalize_delivery_status("teleported")
    r = DeliveryReceipt(interaction_id="i", channel=Channel.SMS, status="read")
    assert r.delivery_status is DeliveryStatus.READ
    assert DeliveryReceipt(interaction_id="i", channel=Channel.SMS, status="whatever").status == "whatever"   # still accepted


# ── money and contact points ──
@pytest.mark.parametrize("amount,currency", [(-1, "USD"), (1.5, "USD"), (True, "USD"), (1, "usd"), (1, ""), (1, "US")])
def test_money_is_integer_minor_units_and_a_currency(amount, currency):
    with pytest.raises(BusinessContractError):
        Money(amount, currency)


@pytest.mark.parametrize("raw,key", [
    (" Pat@Example.ORG ", "email:pat@example.org"), ("pat+tag@example.org", "email:pat+tag@example.org"),
    ("p.a.t@example.org", "email:p.a.t@example.org")])
def test_email_is_case_folded_and_otherwise_left_alone(raw, key):
    assert ContactPoint.email(raw).key == key


@pytest.mark.parametrize("raw", ["", "pat", "pat@", "@example.org", "pat@example", "a b@example.org", "a@b@example.org", "pat@.org", None, 5])
def test_a_malformed_email_is_refused(raw):
    with pytest.raises(ContactPointError):
        ContactPoint.email(raw)


@pytest.mark.parametrize("raw,key", [("+1 (415) 555-0100", "phone:+14155550100"), ("+44 20.7946.0958", "phone:+442079460958"),
                                      ("0044 20 7946 0958", "phone:+442079460958"), ("+１４１５５５５０１００", "phone:+14155550100")])
def test_phone_is_e164(raw, key):
    assert ContactPoint.phone(raw).key == key


@pytest.mark.parametrize("raw", ["4155550100", "(415) 555-0100", "+0155550100", "+1415", "+14155550100x12", "", "+1 415 555 01009999999"])
def test_a_phone_number_without_a_country_code_is_refused_not_guessed(raw):
    with pytest.raises(ContactPointError):
        ContactPoint.phone(raw)


def test_handles_are_channel_scoped_and_case_folded_only_where_the_channel_is_case_insensitive():
    assert ContactPoint.handle("Instagram", "@Pat_Doe").key == "handle:instagram:pat_doe"
    assert ContactPoint.handle("messenger", "AbC123").key == "handle:messenger:AbC123"
    assert ContactPoint.handle("instagram", "pat") != ContactPoint.handle("telegram", "pat")
    with pytest.raises(ContactPointError):
        ContactPoint.handle("instagram", "two words")


def test_a_contact_point_holds_only_the_normalised_form_and_keys_round_trip():
    with pytest.raises(ContactPointError):
        ContactPoint(ContactKind.EMAIL, "Pat@Example.org")
    for cp in (ContactPoint.email("a@b.co"), ContactPoint.phone("+14155550100"), ContactPoint.handle("telegram", "x")):
        assert ContactPoint.from_key(cp.key) == cp


def test_email_normalisation_agrees_with_consents_subject_rule():
    from runtime_contracts.integration import normalize_subject
    for raw in ("Pat@Example.ORG", "  pat@example.org", "PAT@EXAMPLE.ORG "):
        assert ContactPoint.email(raw).value == normalize_subject(raw)


# ── objects ──
@pytest.mark.parametrize("name", sorted(_objects()))
def test_every_object_reads_back_from_its_dict_and_hashes_the_same(name):
    o = _objects()[name]
    back = BusinessObject.from_dict(json.loads(json.dumps(o.to_dict())))
    assert back == o and type(back) is type(o)
    assert back.identity() == o.identity() and back.content_hash == o.content_hash


def test_every_class_is_registered_under_a_kind_of_the_shared_vocabulary():
    for cls in OBJECT_CLASSES:
        if cls.ENTITY_KIND is not None:
            assert isinstance(cls.ENTITY_KIND, EntityKind)
    assert {c.__name__ for c in OBJECT_CLASSES} >= {"Lead", "Order", "Campaign", "Appointment", "BusinessEntity", "Party"}
    assert object_type("lead") is Lead and object_type("invoice", "line") is InvoiceLine and object_type("employee") is BusinessEntity
    with pytest.raises(BusinessContractError):
        object_type("lead", "nonsense")


def test_identity_is_the_facts_not_the_observation():
    a = _objects()["lead"]
    b = Lead(tenant="acme", provenance=Provenance("hubspot", "x"), email=a.email, phone=a.phone, source=a.source, status=a.status,
             consent_refs=a.consent_refs, extensions=list(reversed(a.extensions)))
    assert a.identity() == b.identity() and a.content_hash != b.content_hash
    assert Lead(tenant="acme", provenance=PROV, email="x@y.co").identity() != Lead(tenant="acme", provenance=PROV, email="z@y.co").identity()
    assert (Lead(tenant="acme", provenance=PROV).identity() != Lead(tenant="other", provenance=PROV).identity())


def test_a_tenant_and_a_provenance_are_required():
    with pytest.raises(TypeError):
        Lead(provenance=PROV)
    with pytest.raises(BusinessContractError):
        Lead(tenant="", provenance=PROV)
    with pytest.raises(BusinessContractError):
        Lead(tenant="acme", provenance="twenty")


@pytest.mark.parametrize("value", [1.5, None, [1], {"a": 1}, b"x"])
def test_an_extension_is_a_scalar_and_never_a_float(value):
    with pytest.raises(BusinessContractError):
        Extension("x-twenty", "k", value)


def test_extensions_need_a_vendor_namespace_and_are_unique_and_sorted():
    with pytest.raises(BusinessContractError):
        Extension("twenty", "k", "v")
    with pytest.raises(BusinessContractError):
        Lead(tenant="acme", provenance=PROV, extensions=[("x-a", "k", "1"), ("x-a", "k", "2")])
    l = Lead(tenant="acme", provenance=PROV, extensions=[("x-b", "k", 1), ("x-a", "z", True), ("x-a", "k", "v")])
    assert [(e.namespace, e.name) for e in l.extensions] == [("x-a", "k"), ("x-a", "z"), ("x-b", "k")]


def test_money_fields_are_money_and_currencies_agree_within_an_invoice():
    with pytest.raises(BusinessContractError):
        Opportunity(tenant="acme", provenance=PROV, amount=100)
    with pytest.raises(BusinessContractError):
        Invoice(tenant="acme", provenance=PROV, amount=Money(10, "USD"), amount_paid=Money(5, "EUR"))
    assert Opportunity(tenant="acme", provenance=PROV).amount is None            # absent, never "0 of nothing"


def test_quantity_is_a_decimal_string_in_canonical_form_and_a_float_is_refused_by_canonicalization():
    assert InvoiceLine(tenant="acme", provenance=PROV, quantity="2.500").quantity == "2.5"
    with pytest.raises(Exception):
        InvoiceLine(tenant="acme", provenance=PROV, quantity="x")


def test_phone_on_an_object_must_be_e164():
    with pytest.raises(BusinessContractError):
        Lead(tenant="acme", provenance=PROV, phone="415 555 0100")
    assert Lead(tenant="acme", provenance=PROV, phone="+14155550100").phone == "+14155550100"


def test_contact_points_of_an_object_are_normalised_and_rejects_are_reported():
    l = Lead(tenant="acme", provenance=PROV, email="Pat@Example.org", phone="+14155550100")
    assert [p.key for p in l.contact_points()] == ["email:pat@example.org", "phone:+14155550100"]
    bad = Lead(tenant="acme", provenance=PROV, email="not-an-email")
    assert bad.contact_points() == () and bad.rejected_contact_values() == ("not-an-email",)


def test_party_kind_follows_kind_of_and_external_ids_are_a_sorted_mapping():
    assert Party(tenant="a", provenance=PROV).entity_kind is EntityKind.PERSON
    assert Party(tenant="a", provenance=PROV, kind_of="organization").entity_kind is EntityKind.ORGANIZATION
    with pytest.raises(BusinessContractError):
        Party(tenant="a", provenance=PROV, kind_of="robot")
    assert Party(tenant="a", provenance=PROV, external_ids={"B": "2", "a": "1"}).external_ids == (("a", "1"), ("b", "2"))
    with pytest.raises(BusinessContractError):
        Party(tenant="a", provenance=PROV, external_ids=[("a", "1"), ("A", "2")])


def test_campaign_and_appointment_rules():
    kw = dict(tenant="acme", provenance=PROV)
    with pytest.raises(BusinessContractError):
        Campaign(**kw, name="n", channel="carrier_pigeon", purpose="marketing")
    with pytest.raises(BusinessContractError):
        Campaign(**kw, name="n", channel="email", purpose="")
    with pytest.raises(BusinessContractError):
        Campaign(**kw, name="n", channel="email", purpose="marketing", starts_at="2026-12-02T00:00:00Z", ends_at="2026-12-01T00:00:00Z")
    with pytest.raises(BusinessContractError):
        Appointment(**kw, contact_ref="p", starts_at="2026-12-02T10:00:00Z", ends_at="2026-12-02T10:00:00Z")
    with pytest.raises(BusinessContractError):
        Appointment(**kw, contact_ref="p", starts_at="2026-12-02T10:00:00", ends_at="2026-12-02T11:00:00Z")      # no offset
    with pytest.raises(BusinessContractError):
        Appointment(**kw, contact_ref="p", starts_at="2026-12-02T10:00:00Z", ends_at="2026-12-02T11:00:00Z", consent_refs=("nope",))


def test_dates_are_iso_dates_or_instants():
    with pytest.raises(BusinessContractError):
        Opportunity(tenant="acme", provenance=PROV, close_date="12/15/2026")
    Opportunity(tenant="acme", provenance=PROV, close_date="2026-12-15T00:00:00+02:00")


def test_consent_refs_reference_a_real_consent_record_id():
    rec = ConsentRecord(tenant="acme", subject="pat@example.org", channel="email", purpose="marketing", state=ConsentState.GRANTED,
                        recorded_at="2026-11-01T10:00:00Z", source="web_form", evidence_ref="f-1")
    Lead(tenant="acme", provenance=PROV, consent_refs=(rec.record_id,))


# ── identity record ──
def test_identity_record_orders_points_and_canonicalizes_confidence():
    a = IdentityRecord(tenant="t", entity_id="e", contact_points=(ContactPoint.phone("+14155550100"), ContactPoint.email("a@b.co")),
                       bindings=(("z", "1"), ("a", "2")), confidence="0.90")
    b = IdentityRecord(tenant="t", entity_id="e", contact_points=(ContactPoint.email("A@b.co"), ContactPoint.phone("+14155550100")),
                       bindings=(("a", "2"), ("z", "1")), confidence="0.9")
    assert a == b and a.content_hash == b.content_hash and a.confidence == "0.9"
    with pytest.raises(BusinessContractError):
        IdentityRecord(tenant="t", entity_id="e", confidence="1.5")
    assert ResolutionState.RESOLVED.may_drive_action and not ResolutionState.PROBABLE.may_drive_action


# ── the channel-neutral send ──
def test_a_send_goes_to_a_contact_point_that_suits_the_channel():
    b = _binding()
    def mk(channel, recipient):
        return SendRequest(tenant="acme", channel=channel, purpose="support", campaign_id="c", message=SendMessageRef(recipient=recipient),
                           idempotency_key="k", max_cost=USD(0), binding_id=b.binding_id, binding_fingerprint=b.authority_fingerprint())
    mk(Channel.EMAIL, ContactPoint.email("a@b.co"))
    mk(Channel.SMS, ContactPoint.phone("+14155550100"))
    mk(Channel.INSTAGRAM, ContactPoint.handle("instagram", "pat"))
    for bad in ((Channel.EMAIL, ContactPoint.phone("+14155550100")), (Channel.SMS, ContactPoint.email("a@b.co")),
                (Channel.INSTAGRAM, ContactPoint.handle("telegram", "pat")), (Channel.WEB, ContactPoint.email("a@b.co")),
                (Channel.SCHEDULED, ContactPoint.email("a@b.co"))):
        with pytest.raises(BusinessContractError):
            mk(*bad)


def test_the_send_identity_covers_everything_a_retry_must_not_change():
    r = _send()
    assert r.identity() == _send().identity()
    from dataclasses import replace
    assert replace(r, idempotency_key="idem-2").identity() != r.identity()
    assert replace(r, max_cost=USD(1)).identity() != r.identity()
    assert replace(r, purpose="marketing").identity() != r.identity()
    # the same number written two ways is the same recipient
    other = replace(r, message=SendMessageRef(recipient=ContactPoint.phone("+14155550100"), sender_ref="page-1", body_ref="body-1",
                                              template_class="utility", conversation_id="conv-1"))
    assert other.identity() == r.identity()


def test_a_request_is_for_one_binding_and_one_authority():
    r, b = _send(), _binding()
    assert r.binding_matches(b)
    from dataclasses import replace
    assert not r.binding_matches(replace(b, mode=ConnectivityMode.MANAGED, holder_kind=HolderKind.MANAGED_SERVICE, holder_id="svc"))
    assert not r.binding_matches(replace(b, credential_ref="vault:acme/other"))
    assert not r.binding_matches(replace(b, tenant="other"))
    assert not r.binding_matches(replace(b, binding_id="bind-2"))


def test_consent_is_decided_for_the_exact_key_by_the_foundation_contract():
    r = _send()
    grant = ConsentRecord(tenant="acme", subject="+14155550100", channel="whatsapp", purpose="support", state=ConsentState.GRANTED,
                          recorded_at="2026-11-01T10:00:00Z", source="inbound_message", evidence_ref="msg-1")
    at = "2026-11-02T00:00:00Z"
    assert r.check_consent([grant], at=at).allowed
    assert not r.check_consent([], at=at).allowed                                   # silence is not consent
    other_purpose = ConsentRecord(**{**grant.__dict__, "purpose": "marketing"})
    assert not r.check_consent([other_purpose], at=at).allowed
    revoked = ConsentRecord(tenant="acme", subject="+14155550100", channel="whatsapp", purpose="support", state=ConsentState.REVOKED,
                            recorded_at="2026-11-01T12:00:00Z", source="inbound_message")
    assert not r.check_consent([grant, revoked], at=at).allowed


def test_max_cost_is_money_and_a_float_is_refused():
    from dataclasses import replace
    with pytest.raises(BusinessContractError):
        replace(_send(), max_cost=0.5)


def _email_request(cost=0.0):
    return EmailSendRequest(tenant="acme", campaign_id="camp", idempotency_key="idem", max_cost=cost,
                            message=EmailMessageRef(recipient="Pat@Example.org", sender_domain="mail.acme.example", subject_ref="s",
                                                    body_ref="b", stream="broadcast"), metadata=(("list_id", "l1"),))


def test_an_email_request_converts_to_a_send_and_back_without_loss():
    b = _binding()
    legacy = _email_request(0.05)
    s = SendRequest.from_email(legacy, purpose="marketing", binding_id=b.binding_id, binding_fingerprint=b.authority_fingerprint(), currency="USD")
    assert s.channel is Channel.EMAIL and s.max_cost == Money(5, "USD") and s.message.recipient.value == "pat@example.org"
    back = s.to_email()
    assert back.message.recipient == "pat@example.org"            # normalised: the one deliberate difference
    assert (back.tenant, back.campaign_id, back.idempotency_key, back.max_cost, back.metadata) == \
           (legacy.tenant, legacy.campaign_id, legacy.idempotency_key, legacy.max_cost, legacy.metadata)
    assert (back.message.sender_domain, back.message.subject_ref, back.message.body_ref, back.message.stream) == \
           (legacy.message.sender_domain, legacy.message.subject_ref, legacy.message.body_ref, legacy.message.stream)


def test_a_fractional_minor_unit_cost_is_refused_not_rounded():
    b = _binding()
    with pytest.raises(BusinessContractError):
        SendRequest.from_email(_email_request(0.005), purpose="m", binding_id=b.binding_id, binding_fingerprint="f", currency="USD")


def test_a_non_email_send_does_not_convert_to_an_email_request():
    with pytest.raises(BusinessContractError):
        _send().to_email()


@pytest.mark.parametrize("status", list(EmailDeliveryStatus))
def test_receipt_semantics_agree_with_the_email_contract_for_every_email_status(status):
    legacy = EmailDeliveryReceipt(provider="ses", tenant="acme", idempotency_key="k", status=status, provider_message_id="m",
                                  submit_failure=EmailSubmitFailure.REJECTED if status is EmailDeliveryStatus.FAILED else None)
    new = SendReceipt.from_email_receipt(legacy, currency="USD")
    assert (new.is_terminal(), new.is_success(), new.should_suppress(), new.has_provenance()) == \
           (legacy.is_terminal(), legacy.is_success(), legacy.should_suppress(), legacy.has_provenance())


def test_the_email_failure_vocabulary_is_a_subset_of_the_send_failures():
    assert {f.value for f in EmailSubmitFailure} <= {f.value for f in SendFailure}


def test_an_unknown_outcome_is_neither_success_nor_failure_and_asks_for_reconciliation():
    r = SendReceipt(provider="p", tenant="t", channel=Channel.SMS, idempotency_key="k", status=DeliveryStatus.UNKNOWN)
    assert not r.is_success() and not r.is_terminal() and not r.should_suppress() and r.needs_reconciliation()


def test_a_failure_belongs_to_a_failed_receipt():
    with pytest.raises(BusinessContractError):
        SendReceipt(provider="p", tenant="t", channel=Channel.SMS, idempotency_key="k", status=DeliveryStatus.DELIVERED,
                    failure=SendFailure.REJECTED)


def test_a_receipt_projects_onto_the_message_models_delivery_receipt():
    r = SendReceipt(provider="p", tenant="t", channel=Channel.WHATSAPP, idempotency_key="k", status=DeliveryStatus.READ,
                    provider_message_id="wamid", observed_at="2026-11-01T10:00:05Z", interaction_id="i1")
    d = r.to_delivery_receipt()
    assert (d.interaction_id, d.channel, d.status, d.provider_ref) == ("i1", Channel.WHATSAPP, "read", "wamid")
    with pytest.raises(BusinessContractError):
        SendReceipt(provider="p", tenant="t", channel=Channel.SMS, idempotency_key="k", status=DeliveryStatus.SENT).to_delivery_receipt()


def test_send_provider_is_a_structural_protocol():
    class P:
        provider_id = "p"
        def check_entitlement(self, tenant): return True
        def cost_estimate(self, request): return USD(0)
        def send(self, request): ...
        def poll(self, tenant, provider_message_id): return None
    assert isinstance(P(), SendProvider) and not isinstance(object(), SendProvider)
