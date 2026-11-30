"""Language-neutral golden vectors for the integration-foundation contracts (consent, binding, provider policy, standing grant).

A port reproduces these hashes and decisions from the same inputs, or it does not conform. Deterministic: no clocks,
no randomness. Regenerate with `python -m golden.integration`. The values are invented for the fixture.
"""
from __future__ import annotations

import json
import pathlib

from runtime_contracts.integration import (
    ConnectivityBinding, ConnectivityMode, ConsentRecord, ConsentState, CostModel, DataClass, DataUsePolicy,
    Environment, HolderKind, MeteredBy, ProviderPolicy, QuotaRule, StandingGrantTerms, TemplateClassRule,
    WindowRule, consent_decision, default_data_use, evaluate_grant, requires_reauthorization,
)

HERE = pathlib.Path(__file__).parent


def _grant(**kw) -> ConsentRecord:
    base = dict(tenant="acme", subject="Pat@Example.org", channel="email", purpose="marketing",
                state=ConsentState.GRANTED, recorded_at="2026-11-01T10:00:00Z", source="web_form",
                evidence_ref="form-submission-0001")
    base.update(kw)
    return ConsentRecord(**base)


def _binding(**kw) -> ConnectivityBinding:
    base = dict(binding_id="bind-1", tenant="acme", provider="whatsapp", mode=ConnectivityMode.DIRECT,
                credential_ref="vault:acme/whatsapp", holder_kind=HolderKind.CUSTOMER, holder_id="acme-owner")
    base.update(kw)
    return ConnectivityBinding(**base)


def _policy() -> ProviderPolicy:
    du = tuple(DataUsePolicy(c, retention_days=30 if c is DataClass.CACHES else None) for c in DataClass)
    return ProviderPolicy(
        provider="whatsapp", policy_version="2026-11", supported_operations=("chat.message.send", "chat.template.send"),
        restricted=True, window=WindowRule(24), template_classes=(TemplateClassRule("utility", 5), TemplateClassRule("marketing", 12)),
        quotas=(QuotaRule("tier", 1000, 86400),), cost=CostModel("USD", MeteredBy.PROVIDER, 0), data_use=du,
        terms_ref="provider-terms/2026-09-23")


def cases() -> dict:
    out: dict = {}
    g = _grant()
    r = _grant(state=ConsentState.REVOKED, recorded_at="2026-11-02T10:00:00Z", source="inbound_message", evidence_ref="")
    out["consent_grant_id"] = {"why": "record_id is the rcv1 hash of the canonical form; the subject address is case-folded", "hash": g.record_id}
    out["consent_revocation_id"] = {"why": "a revocation is a new record, never an edit", "hash": r.record_id}
    out["consent_key_ignores_captured_via"] = {
        "why": "captured_via is provenance: the key is (tenant, subject, channel, purpose)",
        "same_key": _grant(captured_via="bind-1").key() == _grant(captured_via="bind-2").key(),
    }
    for name, recs, kw in (
        ("silence", [], {}),
        ("granted", [g], {}),
        ("revoked_after", [g, r], {}),
        ("other_purpose", [g], {"purpose": "support"}),
        ("other_channel", [g], {"channel": "sms"}),
    ):
        args = dict(tenant="acme", subject="pat@example.org", channel="email", purpose="marketing", at="2026-11-03T00:00:00Z")
        args.update(kw)
        out[f"consent_decision_{name}"] = {"why": f"consent decision: {name}", **consent_decision(recs, **args).canonical_form()}
    same = _grant(state=ConsentState.GRANTED, recorded_at="2026-11-02T10:00:00Z")
    out["consent_revocation_wins_a_tie"] = {
        "why": "a grant and a revocation at the same instant decide as revoked",
        **consent_decision([r, same], tenant="acme", subject="pat@example.org", channel="email",
                           purpose="marketing", at="2026-11-03T00:00:00Z").canonical_form(),
    }

    b = _binding()
    out["binding_fingerprint"] = {"why": "hash of every field whose change needs a fresh authorization", "hash": b.authority_fingerprint()}
    out["binding_hash"] = {"why": "full canonical form", "hash": b.content_hash}
    for name, other in (
        ("mode", _binding(mode=ConnectivityMode.MANAGED, holder_kind=HolderKind.MANAGED_SERVICE, holder_id="svc")),
        ("credential_ref", _binding(credential_ref="vault:acme/other")),
        ("holder", _binding(holder_id="someone-else")),
        ("provider", _binding(provider="telegram")),
        ("environment", _binding(environment=Environment.SANDBOX)),
        ("metering_terms", _binding(cost_model_ref="terms-1")),
    ):
        out[f"binding_change_{name}"] = {"why": f"changing {name}", "requires_reauthorization": requires_reauthorization(b, other)}

    p = _policy()
    out["provider_policy_hash"] = {"why": "restricted provider policy, canonical", "hash": p.content_hash}
    out["default_data_use_excludes_learning"] = {
        "why": "by default no class allows learning or training",
        "learning_or_training": any(d.learning_allowed or d.training_allowed for d in default_data_use()),
    }

    t = StandingGrantTerms.for_binding(b, grant_id="grant-1", operations=("chat.message.send",), spend_limit_minor=500,
                                       currency="USD", expires_at="2026-12-01T00:00:00Z", granted_by="acme-owner", max_calls=10)
    out["standing_grant_hash"] = {"why": "terms bound to the binding fingerprint", "hash": t.content_hash}
    now = "2026-11-10T00:00:00Z"
    common = dict(operation="chat.message.send", cost_minor=100, spent_minor=0, calls_made=0, now=now)
    for name, kw, bind in (
        ("allowed", {}, b),
        ("revoked", {"revoked": True}, b),
        ("expired", {"now": "2026-12-02T00:00:00Z"}, b),
        ("binding_changed", {}, _binding(mode=ConnectivityMode.SELF_HOSTED, holder_kind=HolderKind.OPERATOR)),
        ("operation", {"operation": "chat.template.send"}, b),
        ("spend", {"spent_minor": 450}, b),
        ("calls", {"calls_made": 10}, b),
    ):
        out[f"standing_grant_{name}"] = {"why": f"evaluate_grant: {name}", **evaluate_grant(t, bind, **{**common, **kw}).canonical_form()}
    return out


if __name__ == "__main__":
    payload = {"contract_version": "0.3.x", "cases": cases()}
    (HERE / "integration.json").write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    print(len(payload["cases"]), "cases")
