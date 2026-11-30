"""Conformance tests for the integration-foundation contracts: consent, connectivity binding, provider policy,
standing-grant terms. Pins the invariants the runtime relies on and reproduces the committed golden vectors."""
from __future__ import annotations

import json
import pathlib

import pytest

import runtime_contracts
from golden.integration import cases
from runtime_contracts.integration import (
    ConnectivityBinding, ConnectivityMode, ConsentReason, ConsentRecord, ConsentState, CostModel, DataClass,
    DataUsePolicy, Environment, GrantReason, HolderKind, IntegrationContractError, MeteredBy, ProviderPolicy,
    QuotaRule, StandingGrantTerms, TemplateClassRule, WindowRule, consent_decision, default_data_use,
    evaluate_grant, requires_reauthorization, select_policy,
)

GOLDEN = json.loads((pathlib.Path(__file__).parent.parent / "golden" / "integration.json").read_text())


def test_committed_vectors_reproduce():
    assert cases() == GOLDEN["cases"]


def test_the_top_level_surface_is_unchanged():
    assert not any("Consent" in n or "Binding" in n or "ProviderPolicy" in n for n in runtime_contracts.__all__)


# ── consent ──
def _c(**kw):
    base = dict(tenant="t", subject="pat@example.org", channel="email", purpose="marketing", state=ConsentState.GRANTED,
                recorded_at="2026-11-01T10:00:00Z", source="web_form", evidence_ref="form-1")
    base.update(kw)
    return ConsentRecord(**base)


def _ask(records, **kw):
    a = dict(tenant="t", subject="pat@example.org", channel="email", purpose="marketing", at="2026-11-05T00:00:00Z")
    a.update(kw)
    return consent_decision(records, **a)


def test_silence_is_not_consent():
    d = _ask([])
    assert (d.allowed, d.reason) == (False, ConsentReason.NO_RECORD)


@pytest.mark.parametrize("override", [{"channel": "sms"}, {"purpose": "support"}, {"tenant": "other"}, {"subject": "x@example.org"}])
def test_consent_is_exact_on_tenant_subject_channel_and_purpose(override):
    assert not _ask([_c()], **override).allowed


def test_revocation_is_a_new_record_and_the_latest_wins():
    g, r = _c(), _c(state=ConsentState.REVOKED, recorded_at="2026-11-02T00:00:00Z", source="inbound_message", evidence_ref="")
    assert _ask([g]).allowed
    assert _ask([g, r]).reason is ConsentReason.REVOKED
    again = _c(recorded_at="2026-11-03T00:00:00Z", evidence_ref="form-2")
    assert _ask([g, r, again]).allowed                      # a later, evidenced grant is a fresh consent
    assert _ask([again, r, g]).allowed                      # order of the list does not matter


def test_a_revocation_wins_a_tie():
    g = _c(recorded_at="2026-11-02T00:00:00Z")
    r = _c(state=ConsentState.REVOKED, recorded_at="2026-11-02T00:00:00Z", source="x", evidence_ref="")
    assert not _ask([g, r]).allowed and not _ask([r, g]).allowed


def test_a_grant_expires():
    g = _c(expires_at="2026-11-04T00:00:00Z")
    assert _ask([g], at="2026-11-03T00:00:00Z").allowed
    assert _ask([g]).reason is ConsentReason.EXPIRED


def test_an_address_cannot_dodge_an_opt_out_by_case():
    r = _c(state=ConsentState.REVOKED, subject="PAT@Example.org", recorded_at="2026-11-02T00:00:00Z", source="x", evidence_ref="")
    assert not _ask([_c(), r]).allowed


def test_a_grant_needs_evidence_and_no_wildcards():
    with pytest.raises(IntegrationContractError):
        _c(evidence_ref="")
    for bad in ({"channel": "*"}, {"purpose": "a*"}, {"subject": "*"}):
        with pytest.raises(IntegrationContractError):
            _c(**bad)
    with pytest.raises(IntegrationContractError):
        _c(recorded_at="2026-11-01T10:00:00")             # no offset names no instant


def test_provider_provenance_is_not_part_of_the_key():
    a, b = _c(captured_via="bind-1"), _c(captured_via="bind-2")
    assert a.key() == b.key() and a.record_id != b.record_id
    assert _ask([a], ).allowed


# ── connectivity binding ──
def _b(**kw):
    base = dict(binding_id="b1", tenant="t", provider="whatsapp", mode=ConnectivityMode.DIRECT, credential_ref="vault:t/wa",
                holder_kind=HolderKind.CUSTOMER, holder_id="owner")
    base.update(kw)
    return ConnectivityBinding(**base)


def test_every_mode_is_a_plain_value_and_none_is_a_default():
    assert {m.value for m in ConnectivityMode} == {"direct", "self_hosted", "managed"}
    import inspect
    assert inspect.signature(ConnectivityBinding).parameters["mode"].default is inspect.Parameter.empty


@pytest.mark.parametrize("change", [
    {"provider": "telegram"}, {"mode": ConnectivityMode.SELF_HOSTED}, {"mode": ConnectivityMode.MANAGED},
    {"credential_ref": "vault:t/other"}, {"holder_id": "x"}, {"holder_kind": HolderKind.OPERATOR},
    {"environment": Environment.SANDBOX}, {"base_url": "https://example.org"}, {"cost_model_ref": "m1"},
    {"binding_id": "b2"}, {"tenant": "u"},
])
def test_any_change_of_connection_requires_reauthorization(change):
    assert requires_reauthorization(_b(), _b(**change))


def test_an_identical_binding_does_not():
    assert not requires_reauthorization(_b(), _b())


def test_a_credential_in_the_url_is_refused():
    with pytest.raises(IntegrationContractError):
        _b(base_url="https://user:pw@example.org")


# ── provider policy ──
def test_default_data_use_excludes_learning_and_training_everywhere():
    d = default_data_use()
    assert {x.data_class for x in d} == set(DataClass)
    assert not any(x.learning_allowed or x.training_allowed for x in d)
    p = ProviderPolicy(provider="p", policy_version="1", supported_operations=("a.b",), restricted=True)
    assert not any(p.data_use_for(c).learning_allowed or p.data_use_for(c).training_allowed for c in DataClass)


def test_a_restricted_provider_never_allows_training_and_learning_needs_a_basis():
    for c in DataClass:
        with pytest.raises(IntegrationContractError):
            ProviderPolicy(provider="p", policy_version="1", supported_operations=("a.b",), restricted=True,
                           data_use=tuple(DataUsePolicy(x, learning_allowed=True, training_allowed=True, learning_basis="d")
                                          if x is c else DataUsePolicy(x) for x in DataClass))
    with pytest.raises(IntegrationContractError):
        DataUsePolicy(DataClass.EMBEDDINGS, learning_allowed=True)
    with pytest.raises(IntegrationContractError):
        DataUsePolicy(DataClass.EMBEDDINGS, training_allowed=True)


def test_every_data_class_must_be_stated_once():
    with pytest.raises(IntegrationContractError):
        ProviderPolicy(provider="p", policy_version="1", supported_operations=("a.b",), data_use=default_data_use()[:5])


def test_policy_identity_is_order_independent_and_money_is_integer():
    a = ProviderPolicy(provider="p", policy_version="1", supported_operations=("b.x", "a.x"),
                       template_classes=(TemplateClassRule("utility", 5), TemplateClassRule("marketing", 12)))
    b = ProviderPolicy(provider="p", policy_version="1", supported_operations=("a.x", "b.x"),
                       template_classes=(TemplateClassRule("marketing", 12), TemplateClassRule("utility", 5)))
    assert a.content_hash == b.content_hash
    with pytest.raises(IntegrationContractError):
        TemplateClassRule("utility", 0.5)                 # type: ignore[arg-type]
    with pytest.raises(IntegrationContractError):
        QuotaRule("q", 0, 60)


def test_policy_selection_prefers_the_exact_mode_and_privileges_none():
    base = ProviderPolicy(provider="p", policy_version="1", supported_operations=("a.x",))
    managed = ProviderPolicy(provider="p", policy_version="1", supported_operations=("a.x",), mode=ConnectivityMode.MANAGED,
                             cost=CostModel("USD", MeteredBy.MANAGED_SERVICE, 3))
    ps = [base, managed]
    assert select_policy(ps, provider="p", mode=ConnectivityMode.MANAGED) is managed
    assert select_policy(ps, provider="p", mode=ConnectivityMode.DIRECT) is base
    assert select_policy(ps, provider="p", mode=ConnectivityMode.SELF_HOSTED) is base
    assert select_policy(ps, provider="other", mode=ConnectivityMode.DIRECT) is None


# ── standing grant ──
def _t(binding=None, **kw):
    base = dict(grant_id="g1", operations=("chat.message.send",), spend_limit_minor=500, currency="USD",
                expires_at="2026-12-01T00:00:00Z", granted_by="owner", max_calls=3)
    base.update(kw)
    return StandingGrantTerms.for_binding(binding or _b(), **base)


def _ev(t, binding=None, **kw):
    a = dict(operation="chat.message.send", cost_minor=100, spent_minor=0, calls_made=0, now="2026-11-10T00:00:00Z")
    a.update(kw)
    return evaluate_grant(t, binding or _b(), **a)


def test_the_grant_holds_while_the_binding_is_unchanged():
    assert _ev(_t()).allowed


@pytest.mark.parametrize("change", [{"provider": "telegram"}, {"mode": ConnectivityMode.MANAGED}, {"credential_ref": "vault:t/x"}, {"holder_id": "y"}])
def test_a_changed_binding_voids_the_grant(change):
    d = _ev(_t(), _b(**change))
    assert (d.allowed, d.reason) == (False, GrantReason.BINDING_CHANGED)


@pytest.mark.parametrize("kw,reason", [
    ({"revoked": True}, GrantReason.REVOKED),
    ({"now": "2026-12-01T00:00:00Z"}, GrantReason.EXPIRED),
    ({"operation": "chat.template.send"}, GrantReason.OPERATION_NOT_GRANTED),
    ({"spent_minor": 450}, GrantReason.SPEND_LIMIT_EXCEEDED),
    ({"calls_made": 3}, GrantReason.CALL_LIMIT_EXCEEDED),
])
def test_grant_refusals_name_their_reason(kw, reason):
    assert _ev(_t(), **kw).reason is reason


def test_grants_need_explicit_operations_an_expiry_and_integer_money():
    with pytest.raises(IntegrationContractError):
        _t(operations=("chat.*",))
    with pytest.raises(IntegrationContractError):
        _t(operations=())
    with pytest.raises(IntegrationContractError):
        _t(expires_at="")
    with pytest.raises(IntegrationContractError):
        _t(spend_limit_minor=1.5)                          # type: ignore[arg-type]
