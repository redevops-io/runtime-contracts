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


def test_revocation_by_customer_agent_or_tenant_person_with_a_verified_role_only():
    g = grant(ceiling())
    assert may_revoke(g, PrincipalRef("cust-42", "user", "shop-1"))
    assert may_revoke(g, PrincipalRef("agent:dlg:g-1", "agent", "shop-1"))
    assert may_revoke(g, PrincipalRef("person-ops-1", "user", "shop-1"), role="merchant_operator")
    assert not may_revoke(g, PrincipalRef("person-ops-1", "user", "shop-1"))                       # no verified role
    assert not may_revoke(g, PrincipalRef("person-ops-1", "user", "shop-1"), role="  ")
    assert not may_revoke(g, PrincipalRef("person-ops-1", "user", "shop-1", roles=("merchant_admin",)))   # asserted, not verified
    assert not may_revoke(g, PrincipalRef("cust-43", "user", "shop-1"))                            # another customer of the tenant
    assert not may_revoke(g, PrincipalRef("cust-42", "user", "shop-2"))                            # the same id at another tenant
    assert not may_revoke(g, PrincipalRef("person-ops-1", "user", "shop-2"), role="merchant_operator")
    assert not may_revoke(g, PrincipalRef("agent:support-bot", "agent", "shop-1"), role="merchant_operator")
    assert not may_revoke(g, PrincipalRef("agent:x", "user", "shop-1"), role="merchant_operator")


MONEY_NAMES = ("BILLING.REFUND", "Payments.charge", "retail.Refund.create", "refund.issue", "retail.claim.issue_refund",
               "retail.order.cash_payout", "payout.create", "transfer.funds", "retail.claim.wire_transfer", "retail.payments.capture",
               "billing", "payments", "orders.pay", "retail.claim.store_credit", "Retail.Claim.Issue_Refund")


@pytest.mark.parametrize("name", MONEY_NAMES)
def test_a_money_name_is_refused_however_it_is_spelled(name):
    from runtime_contracts.delegation import is_money_action
    assert is_money_action(name)
    with pytest.raises(DelegationContractError) as e:
        ceiling(actions=ACTIONS + (name,))
    assert e.value.code == "forbidden_action"
    with pytest.raises(DelegationContractError) as e:
        grant(ceiling(), actions=(name,))
    assert e.value.code == "forbidden_action"
    d = evaluate_delegation(grant(ceiling()), ceiling(), tenant="shop-1", action=name, arguments={}, now=NOW)
    assert not d.allowed and d.reason is DelegationReason.FORBIDDEN


def _golden_money_names():
    from golden.delegation import MONEY_NAMES as GOLDEN_MONEY, MONEY_TEXT
    return GOLDEN_MONEY + MONEY_TEXT


@pytest.mark.parametrize("name", _golden_money_names())
def test_other_money_words_spellings_and_languages_are_money(name):
    from runtime_contracts.delegation import is_money_action
    assert is_money_action(name)
    assert is_money_action(name.replace(".", "-"))
    if name != "orders.sendPay":                                   # upper case hides the camel-case segment boundary
        assert is_money_action(name.upper())


@pytest.mark.parametrize("name", ["retail.claim.make-whole", "retail.claim.MakeWhole", "retail.claim.MAKE_WHOLE", "retail.claim.r3fund",
                                  "retail.claim.Rückerstattung", "retail.claim.re­fund", "orders.sendPay", "retail.claim.ｍａｋｅ－ｗｈｏｌｅ"])
def test_separators_camel_case_accents_and_lookalike_digits_do_not_hide_a_money_word(name):
    from runtime_contracts.delegation import is_money_action
    assert is_money_action(name)


@pytest.mark.parametrize("name", ACTIONS + ("retail.claim.withdraw", "retail.claim.fundamental_check", "retail.catalog.display",
                                            "retail.claim.replay_status", "retail.order.track_parcel", "retail.loyalty.rewards"))
def test_the_customer_facing_names_move_no_money(name):
    from runtime_contracts.delegation import is_money_action
    assert not is_money_action(name)


@pytest.mark.parametrize("pattern,name", [("billing.*", "BILLING.refund"), ("*.refund*", "orders.REFUND"),
                                          ("*.charge.create*", "stripe.Charge.Create")])
def test_forbidden_patterns_match_without_regard_to_case(pattern, name):
    from runtime_contracts.delegation._common import matches_any
    assert matches_any(name, (pattern,))


def test_non_text_is_money_and_an_agent():
    from runtime_contracts.delegation import is_money_action
    assert is_money_action(None) and is_money_action(42) and is_agent_principal(None)
    assert is_agent_principal("AGENT:x") and is_agent_principal(" agent:x")


@pytest.mark.parametrize("value", ["g-1\n", "g-1\r", "g 1", " g-1", "", "x" * 201])
def test_an_identifier_is_the_whole_value(value):
    with pytest.raises(DelegationContractError):
        grant(ceiling(), grant_id=value)


def test_the_integration_identifier_rule_matches_the_whole_value():
    from runtime_contracts.integration._common import IntegrationContractError, require_ident
    assert require_ident("ord-1001", what="x") == "ord-1001"
    with pytest.raises(IntegrationContractError):
        require_ident("ord-1001\n", what="x")


def test_readers_refuse_unknown_versions_and_rebuild_known_ones():
    from runtime_contracts.delegation import DelegationRevocation, ceiling_from_record, grant_from_record, revocation_from_record
    c = ceiling()
    g = grant(c)
    assert grant_from_record(g.canonical_form()) == g and ceiling_from_record(c.canonical_form()) == c
    r = DelegationRevocation("g-1", "shop-1", "cust-42", NOW, "lost phone")
    assert revocation_from_record(r.canonical_form()) == r
    for fn, rec in ((grant_from_record, {**g.canonical_form(), "version": "delegation-grant/v2"}),
                    (ceiling_from_record, {**c.canonical_form(), "version": None}),
                    (revocation_from_record, {**r.canonical_form(), "version": "delegation-revocation/v0"}),
                    (grant_from_record, "not a record")):
        with pytest.raises(DelegationContractError) as e:
            fn(rec)
        assert e.value.code == "unsupported_version"
    broken = g.canonical_form()
    del broken["consent"]
    with pytest.raises(DelegationContractError) as e:
        grant_from_record(broken)
    assert e.value.code == "invalid_record"
    with pytest.raises(DelegationContractError):
        grant_from_record({**g.canonical_form(), "grant_id": "g-1\n"})          # rebuilt: every construction rule applies


def test_narrowing_keeps_the_consent_and_stays_inside_the_calls_left():
    c = ceiling()
    p = grant(c)
    sv = ConsentEvidence("support_verified", "cust-42", "2026-12-09T23:59:00Z", "t-1", witnessed_by="person-ops-1")
    with pytest.raises(DelegationContractError) as e:
        check_narrow(p, _child(p, c, consent=sv), c, requested_by="agent:dlg:g-1")
    assert e.value.code == "consent_changed"
    with pytest.raises(DelegationContractError) as e:
        check_narrow(p, _child(p, c), c, requested_by="agent:dlg:g-1", parent_calls_used=1)    # 20 > 20 - 1
    assert e.value.code == "delegation_not_narrowing"
    check_narrow(p, _child(p, c, max_calls=19), c, requested_by="agent:dlg:g-1", parent_calls_used=1)
    with pytest.raises(DelegationContractError):
        check_narrow(p, _child(p, c, max_calls=1), c, requested_by="agent:dlg:g-1", parent_calls_used=-1)
    with pytest.raises(DelegationContractError) as e:
        check_narrow(p, _child(p, c, issued_at="2026-12-09T23:59:30Z"), c, requested_by="cust-42")
    assert e.value.code == "delegation_not_narrowing"
    with pytest.raises(DelegationContractError) as e:
        check_narrow(p, grant(c, parent_grant_id="g-1", parent_digest=p.content_hash), c, requested_by="cust-42")
    assert e.value.code == "duplicate_grant"


@pytest.mark.parametrize("arguments,reason", [
    ({"customer_ref": ["cust-42"], "order_id": "ord-1001"}, "resource_out_of_scope"),
    ({"customer_ref": "cust-42", "order_id": "ord-1001", "Customer_Ref": "cust-43"}, "resource_out_of_scope"),
    ({"customer_ref": "cust-42", "order_id": "ord-1001", "ORDER-ID": "ord-2001"}, "resource_out_of_scope"),
    ({"customer_ref": "cust-42", "order_id": "ord-1001", "amount": 99999}, "amount_invalid"),
    ({"customer_ref": "cust-42", "order_id": "ord-1001", "requestedAmountMinor": 1}, "amount_invalid"),
])
def test_a_lax_schema_cannot_widen_the_resources_or_rename_the_amount(arguments, reason):
    d = evaluate_delegation(grant(ceiling()), ceiling(), tenant="shop-1", action="retail.claim.submit", arguments=arguments, now=NOW)
    assert not d.allowed and d.reason.value == reason


def test_a_missing_amount_is_refused_only_where_the_action_asks_for_money():
    args = {"customer_ref": "cust-42", "order_id": "ord-1001"}
    g, c = grant(ceiling()), ceiling()
    assert evaluate_delegation(g, c, tenant="shop-1", action="retail.claim.submit", arguments=args, now=NOW).allowed
    d = evaluate_delegation(g, c, tenant="shop-1", action="retail.claim.submit", arguments=args, now=NOW, amount_required=True)
    assert d.reason is DelegationReason.AMOUNT_INVALID
    uncapped = grant(c, max_amount_minor=None, currency="")
    assert evaluate_delegation(uncapped, c, tenant="shop-1", action="retail.claim.submit", arguments=args, now=NOW,
                               amount_required=True).allowed


def test_approver_ids_are_compared_canonically():
    g = grant(ceiling(), consent=ConsentEvidence("support_verified", "cust-42", "2026-12-09T00:00:00Z", "t", witnessed_by="person-3"))
    for who in ("Cust-42", " cust-42", "PERSON-3", "person-3 ", "AGENT:x", " agent:dlg:g-1", "cust-42\n"):
        assert not may_approve(g, who), who
    assert may_approve(g, "person-9")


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
