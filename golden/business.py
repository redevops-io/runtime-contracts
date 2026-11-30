"""Language-neutral golden vectors for the business contracts (objects, money, contact points, identity record, send).

A port reproduces these hashes and decisions from the same inputs, or it does not conform. Deterministic: no clocks, no
randomness. Regenerate with `python -m golden.business`. The values are invented for the fixture.
"""
from __future__ import annotations

import json
import pathlib

from runtime_contracts.business import (
    Account, Appointment, BusinessEntity, Campaign, Charge, Contact, ContactPoint, ContactPointError, Customer,
    IdentityRecord, Invoice, InvoiceLine, Lead, Money, Opportunity, Order, Party, Payment, Provenance, Receivable,
    Refund, ResolutionState, SendMessageRef, SendReceipt, SendRequest, Ticket,
)
from runtime_contracts.integration import ConnectivityBinding, ConnectivityMode, HolderKind
from runtime_contracts.protocol.interaction import (
    Channel, DeliveryReceipt, DeliveryStatus, Direction, InteractionEvent, Modality,
)

HERE = pathlib.Path(__file__).parent

PROV = Provenance("twenty", "rec-1", ("evidence/raw-1",), "2026-11-01T10:00:00Z", "2026-11-01T09:59:00Z")
USD = lambda n: Money(n, "USD")  # noqa: E731
CONSENT = "rcv1:" + "0" * 64


def _objects() -> dict:
    kw = dict(tenant="acme", provenance=PROV)
    return {
        "party_person": Party(**kw, name="Pat Doe", email="pat@example.org", phone="+14155550100", external_ids={"crm": "c-1"}),
        "party_organization": Party(**kw, kind_of="organization", name="Acme Roofing", external_ids={"lei": "L-1"}),
        "customer": Customer(**kw, name="Pat Doe", email="pat@example.org", account_ref="acct-1"),
        "account": Account(**kw, name="Acme Roofing", domain="acme.example"),
        "contact": Contact(**kw, email="pat@example.org", first_name="Pat", last_name="Doe"),
        "lead": Lead(**kw, email="pat@example.org", phone="+14155550100", source="web_form", status="new", consent_refs=(CONSENT,),
                     extensions=[("x-twenty", "stage", "NEW"), ("x-twenty", "score", 7)]),
        "opportunity": Opportunity(**kw, name="Roof", stage="proposal", amount=USD(1250000), close_date="2026-12-15"),
        "invoice_line": InvoiceLine(**kw, description="Labour", quantity="2.50", unit_amount=USD(4000), amount=USD(10000)),
        "invoice": Invoice(**kw, number="INV-1", amount=USD(10000), amount_paid=USD(2500), status="open",
                           issued_date="2026-11-01", due_date="2026-12-01"),
        "payment": Payment(**kw, invoice_ref="INV-1", amount=USD(2500), method="card", status="succeeded"),
        "receivable": Receivable(**kw, invoice_ref="INV-1", amount_outstanding=USD(7500), days_overdue=3),
        "charge": Charge(**kw, amount=USD(2500), status="succeeded", payment_intent_ref="pi_1", amount_refunded=USD(0)),
        "refund": Refund(**kw, charge_ref="ch_1", amount=USD(500), status="succeeded", reason="requested"),
        "ticket": Ticket(**kw, subject="Leak", status="open", priority="high", requester_ref="pat", order_refs=("o-1",)),
        "order": Order(**kw, number="O-1", total=USD(9900), status="paid", item_count=3),
        "campaign": Campaign(**kw, name="Winter promo", channel="email", purpose="marketing", status="scheduled",
                             budget=USD(50000), starts_at="2026-12-01T09:00:00Z", ends_at="2026-12-08T09:00:00Z"),
        "appointment": Appointment(**kw, contact_ref="pat", title="Roof survey", status="confirmed",
                                   starts_at="2026-12-03T10:00:00Z", ends_at="2026-12-03T11:00:00Z", consent_refs=(CONSENT,)),
        "business_entity": BusinessEntity(**kw, of_kind="employee", name="Sam Roe", extensions=[("x-erpnext", "grade", "L2")]),
    }


def _binding() -> ConnectivityBinding:
    return ConnectivityBinding(binding_id="bind-1", tenant="acme", provider="whatsapp", mode=ConnectivityMode.DIRECT,
                               credential_ref="vault:acme/whatsapp", holder_kind=HolderKind.CUSTOMER, holder_id="acme-owner")


def _send() -> SendRequest:
    b = _binding()
    return SendRequest(tenant="acme", channel=Channel.WHATSAPP, purpose="support", campaign_id="flow-1",
                       message=SendMessageRef(recipient=ContactPoint.phone("+1 (415) 555-0100"), sender_ref="page-1",
                                              body_ref="body-1", template_class="utility", conversation_id="conv-1"),
                       idempotency_key="idem-1", max_cost=USD(0), binding_id=b.binding_id,
                       binding_fingerprint=b.authority_fingerprint(), consent_ref=CONSENT)


def cases() -> dict:
    out: dict = {}
    for name, o in _objects().items():
        out[f"object_{name}"] = {"why": f"{o.entity_kind.value}/{o.subtype or '-'}: identity covers the facts, content_hash adds provenance",
                                 "identity": o.identity(), "content_hash": o.content_hash}
    lead = _objects()["lead"]
    other = Lead(tenant="acme", provenance=Provenance("hubspot", "other-9"), email="pat@example.org", phone="+14155550100",
                 source="web_form", status="new", consent_refs=(CONSENT,),
                 extensions=[("x-twenty", "score", 7), ("x-twenty", "stage", "NEW")])
    out["identity_ignores_provenance_and_extension_order"] = {
        "why": "same facts from another provider, extensions given in another order: same identity",
        "same": lead.identity() == other.identity(), "content_hash_differs": lead.content_hash != other.content_hash}
    out["tenant_is_part_of_identity"] = {
        "why": "the same facts in another tenant are another object",
        "same": lead.identity() == Lead(tenant="other", provenance=PROV, email="pat@example.org", phone="+14155550100",
                                        source="web_form", status="new", consent_refs=(CONSENT,),
                                        extensions=[("x-twenty", "stage", "NEW"), ("x-twenty", "score", 7)]).identity()}

    vectors = {}
    for raw in ("Pat@Example.ORG ", "+1 (415) 555-0100", "00442079460958", "4155550100", "@Pat_Doe", "not an address"):
        for kind in ("email", "phone", "handle"):
            try:
                cp = (ContactPoint.email(raw) if kind == "email" else ContactPoint.phone(raw) if kind == "phone"
                      else ContactPoint.handle("instagram", raw))
                vectors[f"{kind}:{raw!r}"] = cp.key
            except ContactPointError:
                vectors[f"{kind}:{raw!r}"] = None
    out["contact_point_normalisation"] = {"why": "input -> key (null = refused; no country code is ever guessed)", "vectors": vectors}

    out["money_canonical_form"] = {"why": "integer minor units and an upper-case currency", "form": USD(1250).canonical_form()}

    # interaction protocol: additive
    old = InteractionEvent(interaction_id="i1", conversation_id="c1", channel=Channel.WHATSAPP, modality=Modality.TEXT,
                           participant_ref="p1", text="hello", timestamp="2026-11-01T10:00:00Z", reply_to="i0", confidence="0.9",
                           provenance="adapter", derived_artifact_refs=("b", "a"))
    out["interaction_event_pre_extension_hash"] = {
        "why": "an event built without the business-message fields has the hash it had before they existed", "hash": old.content_hash}
    msg = InteractionEvent(interaction_id="i2", conversation_id="c1", channel=Channel.SMS, modality=Modality.TEXT, text="STOP",
                           timestamp="2026-11-01T10:05:00Z", tenant="acme", direction=Direction.INBOUND,
                           sender_ref="phone:+14155550100", recipient_refs=("phone:+14155550199",), subject="",
                           evidence_refs=("evidence/raw-2",), received_at="2026-11-01T10:05:01Z", provenance="twilio")
    out["interaction_event_business_message_hash"] = {"why": "the message model with direction, sender, recipients, evidence", "hash": msg.content_hash}
    out["delivery_receipt_hash"] = {"why": "unchanged shape", "hash": DeliveryReceipt(
        interaction_id="i1", channel=Channel.WHATSAPP, status="delivered", provider_ref="wamid.1", observed_at="2026-11-01T10:00:05Z").content_hash}
    out["delivery_status_vocabulary"] = {"why": "closed vocabulary", "members": sorted(s.value for s in DeliveryStatus)}
    out["channel_vocabulary"] = {"why": "sms, instagram, messenger added", "members": sorted(c.value for c in Channel)}

    req = _send()
    out["send_request_identity"] = {"why": "rcv1 of the canonical form; the recipient is normalised before it is hashed", "hash": req.identity()}
    rec = SendReceipt(provider="meta-cloud", tenant="acme", channel=Channel.WHATSAPP, idempotency_key="idem-1",
                      status=DeliveryStatus.DELIVERED, provider_message_id="wamid.1", observed_at="2026-11-01T10:00:05Z",
                      cost=USD(0), interaction_id="i3")
    out["send_receipt_identity"] = {"why": "receipt canonical form", "hash": rec.identity(), "to_delivery_receipt": rec.to_delivery_receipt().content_hash}
    for st in DeliveryStatus:
        r = SendReceipt(provider="p", tenant="acme", channel=Channel.EMAIL, idempotency_key="k", status=st, provider_message_id="m")
        out[f"send_status_{st.value}"] = {"why": "how a receipt status behaves", "terminal": r.is_terminal(), "success": r.is_success(),
                                          "suppress": r.should_suppress(), "reconcile": r.needs_reconciliation()}

    ident = IdentityRecord(tenant="acme", entity_id="ent-1", contact_points=(ContactPoint.phone("+14155550100"), ContactPoint.email("Pat@Example.org")),
                           aliases=("Pat Doe",), bindings=(("twenty", "p-1"), ("chatwoot", "c-9")), state=ResolutionState.RESOLVED,
                           confidence="0.950", evidence=("email exact",))
    out["identity_record_hash"] = {"why": "points and bindings are sorted; confidence is a canonical decimal", "hash": ident.content_hash}
    return out


if __name__ == "__main__":
    payload = {"contract_version": "0.3.x", "cases": cases()}
    (HERE / "business.json").write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    print(len(payload["cases"]), "cases")
