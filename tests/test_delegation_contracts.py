"""Conformance tests for the delegation contracts: external principal, ceiling, grant, revocation, and the mint / narrow /
revoke / approve / evaluate rules. Pins the invariants an implementation relies on and reproduces the golden vectors."""
from __future__ import annotations

import json
import pathlib
from dataclasses import replace

import pytest

import runtime_contracts
from golden.delegation import ACTIONS, cases, ceiling, grant
from runtime_contracts.delegation import (
    AGENT_CLAIM_EVIDENCE, MONEY_MOVEMENT, SUPPORTED_VERSIONS, ConsentEvidence, DelegationContractError, DelegationReason,
    ExternalPrincipal, PrincipalKind, check_mint, check_narrow, evaluate_delegation, is_agent_principal, may_approve,
    may_revoke,
)
from runtime_contracts.protocol.security import PrincipalRef

GOLDEN = json.loads((pathlib.Path(__file__).parent.parent / "golden" / "delegation.json").read_text())
NOW = "2026-12-12T00:00:00Z"


def test_committed_vectors_reproduce():
    assert cases() == GOLDEN["cases"]


def test_the_top_level_surface_is_unchanged():
    import runtime_contracts.delegation as d
    assert not set(d.__all__) & set(runtime_contracts.__all__)          # nothing re-exported at top level


def test_versions_are_named():
    assert SUPPORTED_VERSIONS == {"external-principal/v1", "delegation-ceiling/v1", "delegation-grant/v1", "delegation-revocation/v1"}
    c = ceiling()
    g = grant(c)
    assert c.canonical_form()["version"] == "delegation-ceiling/v1" and g.canonical_form()["version"] == "delegation-grant/v1"


# ── principals ──
def test_every_agent_kind_is_an_agent_and_a_person_is_not():
    assert is_agent_principal("agent:dlg:g-1") and is_agent_principal("agent:support-bot") and is_agent_principal(None)
    assert not is_agent_principal("cust-42") and not is_agent_principal("person-ops-1")


def test_a_customer_agent_is_bound_to_its_grant_and_customer():
    g = grant(ceiling())
    p = ExternalPrincipal.for_grant(g)
    assert p.principal_id == "agent:dlg:g-1" and p.acting_for == g.subject and p.owner.id == "cust-42"
    with pytest.raises(DelegationContractError) as e:
        replace(p, principal_id="agent:dlg:g-2")
    assert e.value.code == "principal_mismatch"
    with pytest.raises(DelegationContractError):
        replace(p, acting_for="")
    with pytest.raises(DelegationContractError) as e:
        ExternalPrincipal("agent:dlg:g-1", PrincipalKind.TENANT_AGENT, "shop-1", "x")       # the prefix is reserved
    assert e.value.code == "principal_mismatch"
    with pytest.raises(DelegationContractError) as e:
        ExternalPrincipal("support-bot", PrincipalKind.TENANT_AGENT, "shop-1", "x")
    assert e.value.code == "not_an_agent"


def test_the_execution_identity_view_names_the_customer_as_human_subject():
    p = ExternalPrincipal.for_grant(grant(ceiling()))
    ei = p.to_execution_identity(authority_ref="rcv1:x", mission_id="m-1")
    assert ei.agent_actor.id == "agent:dlg:g-1" and ei.agent_actor.kind == "agent" and ei.human_subject.id == "cust-42"


# ── ceiling ──
@pytest.mark.parametrize("pattern", MONEY_MOVEMENT)
def test_a_ceiling_must_forbid_every_money_pattern(pattern):
    with pytest.raises(DelegationContractError) as e:
        ceiling(forbidden=tuple(p for p in MONEY_MOVEMENT if p != pattern))
    assert e.value.code == "money_not_forbidden"


@pytest.mark.parametrize("action", ["orders.refund", "billing.refund.execute", "payments.capture", "shop.payout.create",
                                    "wallet.transfer.send", "stripe.charge.create"])
def test_no_ceiling_can_list_a_money_action(action):
    with pytest.raises(DelegationContractError) as e:
        ceiling(actions=ACTIONS + (action,))
    assert e.value.code == "forbidden_action"


# ── grant ──
def test_a_grant_is_bound_to_its_customer_and_their_consent():
    c = ceiling()
    for kw, code in (({"resources": (("order_id", ("ord-1",)),)}, "customer_not_bound"),
                     ({"resources": (("customer_ref", ("cust-42", "cust-43")),)}, "customer_not_bound"),
                     ({"consent": ConsentEvidence("signed_link", "cust-43", "2026-12-01T00:00:00Z", "l")}, "consent_not_subject"),
                     ({"consent": ConsentEvidence("signed_link", "cust-42", "2026-12-11T00:00:00Z", "l")}, "consent_after_issue"),
                     ({"minted_by": "agent:assistant-app"}, "mint_by_agent"),
                     ({"expires_at": "2026-12-10T00:00:00Z"}, "invalid_field"),
                     ({"max_amount_minor": 10, "currency": ""}, "invalid_field"),
                     ({"max_amount_minor": True, "currency": "EUR"}, "invalid_field"),
                     ({"resources": (("customer_ref", ("cust-42",)), ("order_id", ("ord-*",)))}, "invalid_field")):
        with pytest.raises(DelegationContractError) as e:
            grant(c, **kw)
        assert e.value.code == code, kw


def test_support_verified_consent_needs_a_person_witness_who_is_not_the_customer():
    with pytest.raises(DelegationContractError):
        ConsentEvidence("support_verified", "cust-42", NOW, "t")
    for witness, code in (("agent:helper", "witness_is_agent"), ("cust-42", "witness_is_subject")):
        with pytest.raises(DelegationContractError) as e:
            ConsentEvidence("support_verified", "cust-42", NOW, "t", witnessed_by=witness)
        assert e.value.code == code
    with pytest.raises(DelegationContractError):
        ConsentEvidence("customer_session", "cust-42", NOW, "t", witnessed_by="person-3")


def test_a_tenant_may_switch_support_verified_consent_off():
    c = ceiling(consent_methods=("customer_session", "signed_link"))
    g = grant(c, consent=ConsentEvidence("support_verified", "cust-42", "2026-12-09T00:00:00Z", "t", witnessed_by="person-3"))
    with pytest.raises(DelegationContractError) as e:
        check_mint(g, c, requested_by="cust-42")
    assert e.value.code == "consent_method_disabled"


# ── who may mint, narrow, revoke, approve ──
@pytest.mark.parametrize("who,code", [("agent:dlg:g-1", "mint_by_agent"), ("agent:support-bot", "mint_by_agent"),
                                      ("person-ops-1", "mint_not_by_subject"), ("cust-43", "mint_not_by_subject")])
def test_only_the_customer_asks_for_a_grant(who, code):
    c = ceiling()
    with pytest.raises(DelegationContractError) as e:
        check_mint(grant(c), c, requested_by=who)
    assert e.value.code == code
    check_mint(grant(c), c, requested_by="cust-42")


def _child(parent, c, **kw):
    return grant(c, grant_id="g-2", parent_grant_id=parent.grant_id, parent_digest=parent.content_hash, **kw)


@pytest.mark.parametrize("kw", [
    {"actions": ACTIONS},                                                                          # equal is allowed
    {"actions": ("retail.claim.status",), "max_calls": 1},
    {"resources": (("customer_ref", ("cust-42",)), ("order_id", ("ord-1001",)))},
    {"expires_at": "2026-12-11T00:00:00Z", "max_amount_minor": 100, "currency": "EUR"},
])
def test_narrowing_is_accepted(kw):
    c = ceiling()
    p = grant(c)
    check_narrow(p, _child(p, c, **kw), c, requested_by="agent:dlg:g-1")
    check_narrow(p, _child(p, c, **kw), c, requested_by="cust-42")


@pytest.mark.parametrize("kw", [
    {"max_calls": 21},
    {"expires_at": "2026-12-25T00:00:00Z"},
    {"resources": (("customer_ref", ("cust-42",)), ("order_id", ("ord-1001", "ord-3")))},
    {"resources": (("customer_ref", ("cust-42",)),)},                                             # dropping a restriction widens
    {"max_amount_minor": 50001, "currency": "EUR"},
    {"max_amount_minor": 100, "currency": "USD"},
    {"agent_client_id": "other-app"},
])
def test_nothing_widens(kw):
    c = ceiling()
    p = grant(c)
    with pytest.raises(DelegationContractError) as e:
        check_narrow(p, _child(p, c, **kw), c, requested_by="cust-42")
    assert e.value.code == "delegation_not_narrowing"


def test_a_narrowed_grant_must_name_its_parent_and_a_stranger_cannot_narrow():
    c = ceiling()
    p = grant(c)
    with pytest.raises(DelegationContractError) as e:
        check_narrow(p, grant(c, grant_id="g-2", parent_grant_id="g-1", parent_digest="rcv1:" + "0" * 64), c, requested_by="cust-42")
    assert e.value.code == "parent_mismatch"
    with pytest.raises(DelegationContractError) as e:
        check_narrow(p, _child(p, c), c, requested_by="agent:support-bot")
    assert e.value.code == "narrow_not_permitted"


def test_revocation_by_customer_agent_or_tenant_person_only():
    g = grant(ceiling())
    assert may_revoke(g, PrincipalRef("cust-42", "user", "shop-1"))
    assert may_revoke(g, PrincipalRef("agent:dlg:g-1", "agent", "shop-1"))
    assert may_revoke(g, PrincipalRef("person-ops-1", "user", "shop-1"))
    assert not may_revoke(g, PrincipalRef("person-ops-1", "user", "shop-2"))
    assert not may_revoke(g, PrincipalRef("agent:support-bot", "agent", "shop-1"))
    assert not may_revoke(g, PrincipalRef("agent:x", "user", "shop-1"))


def test_no_agent_the_customer_or_the_witness_approves():
    g = grant(ceiling(), consent=ConsentEvidence("support_verified", "cust-42", "2026-12-09T00:00:00Z", "t", witnessed_by="person-3"))
    for who in ("agent:support-bot", "agent:dlg:g-1", "cust-42", "person-3", "", "person-9"):
        assert may_approve(g, who, requester="person-9") is False, who
    assert may_approve(g, "person-4", requester="agent:dlg:g-1")


def test_agent_submissions_are_claims_never_verification():
    assert AGENT_CLAIM_EVIDENCE == "agent_claim"


# ── evaluate ──
def test_evaluation_order_revocation_first():
    c = ceiling()
    g = grant(c)
    d = evaluate_delegation(g, c, tenant="shop-2", action="orders.refund", arguments={}, now="2030-01-01T00:00:00Z", revoked=True)
    assert d.reason is DelegationReason.REVOKED


def test_a_list_argument_is_inside_only_when_every_element_is():
    c = ceiling()
    g = grant(c)
    args = {"customer_ref": "cust-42", "order_id": ["ord-1001", "ord-1002"]}
    assert evaluate_delegation(g, c, tenant="shop-1", action="retail.order.read_own", arguments=args, now=NOW).allowed
    for bad in ([], ["ord-1001", 7], "ord-1001 ", ["ord-1001", "ord-1001\n"]):
        d = evaluate_delegation(g, c, tenant="shop-1", action="retail.order.read_own",
                                arguments={**args, "order_id": bad}, now=NOW)
        assert d.reason is DelegationReason.RESOURCE_OUT_OF_SCOPE and d.argument == "order_id", bad


def test_an_action_outside_the_ceiling_is_refused_even_if_the_grant_names_it():
    c = ceiling()
    g = grant(c)
    narrower = ceiling(actions=("retail.claim.status",))
    d = evaluate_delegation(g, narrower, tenant="shop-1", action="retail.claim.submit",
                            arguments={"customer_ref": "cust-42", "order_id": "ord-1001"}, now=NOW)
    assert d.reason is DelegationReason.CEILING_CHANGED                  # digest pinned: a changed ceiling stops the grant
