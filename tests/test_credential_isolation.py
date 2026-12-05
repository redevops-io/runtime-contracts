"""Credential isolation in the local floor: unguessable grant handles, namespace-scoped environment store,
registries that refuse a silent overwrite. Every secret here is synthetic."""
from __future__ import annotations

import dataclasses
import re
from datetime import datetime, timezone

import pytest

from runtime_contracts import (
    AuthorityContext,
    CredentialDenied,
    CredentialRequest,
    CredentialRequirement,
    EnvironmentSecretStore,
    LocalCredentialBroker,
    PrincipalRef,
    SecretAccessError,
    SecretRef,
    available_brokers,
    available_secret_stores,
    open_broker,
    open_secret_store,
    register_broker,
    register_secret_store,
)
from runtime_contracts.secrets_local import registry as _registry
from runtime_contracts.secrets_local import BackendAlreadyRegistered

SYNTHETIC = "synthetic-not-a-secret-0001"


def _authority(tenant="acme"):
    return AuthorityContext(authority_id="a1", principal=PrincipalRef(id="p1", tenant=tenant),
                            purpose="deploy", scope=("repo:deploy",))


def _request(ref, tenant="acme"):
    req = CredentialRequirement(name="github-deployer", required_scopes=("repo:deploy",), secret_ref=ref)
    return CredentialRequest(request_id="r1", mission_id="m1", node_id="n1", capability_id="deploy.github",
                             tenant_id=tenant, authority_context_id="a1", requirement=req)


def _clock():
    return lambda: datetime(2026, 1, 1, tzinfo=timezone.utc)


def _grants(monkeypatch, n):
    monkeypatch.setenv("RC_ISO_TOKEN", SYNTHETIC)
    broker = LocalCredentialBroker(EnvironmentSecretStore(), clock=_clock())
    ref = SecretRef(provider="env", key="RC_ISO_TOKEN", namespace="acme")
    return broker, [broker.grant(_request(ref), authority_context=_authority()) for _ in range(n)]


# ── grant handles ─────────────────────────────────────────────────────────────────────────────────────

def test_grant_ids_handles_and_lease_ids_are_unique_over_many(monkeypatch):
    _, grants = _grants(monkeypatch, 2000)
    for field in ("grant_id", "handle", "lease_id"):
        values = [getattr(g, field) for g in grants]
        assert len(set(values)) == len(values), field


def test_identifiers_carry_no_issue_order(monkeypatch):
    _, grants = _grants(monkeypatch, 50)
    for g in grants:
        assert re.fullmatch(r"grant-[0-9a-f]{32}", g.grant_id), g.grant_id
        assert re.fullmatch(r"lease-[0-9a-f]{32}", g.lease_id), g.lease_id
        assert len(g.handle) >= 43 and re.fullmatch(r"[A-Za-z0-9_-]+", g.handle)
    # no counter: consecutive ids are not numerically adjacent and not ordered
    nums = [int(g.grant_id.split("-", 1)[1], 16) for g in grants]
    assert sorted(nums) != nums or sorted(nums, reverse=True) != nums
    assert all(abs(b - a) > 1 for a, b in zip(nums, nums[1:]))
    # nothing in the old sequential form
    assert not any(re.fullmatch(r"(grant|lease)-\d{6}", v) for g in grants for v in (g.grant_id, g.lease_id))


def test_handle_is_distinct_from_identity(monkeypatch):
    _, grants = _grants(monkeypatch, 20)
    for g in grants:
        assert g.handle != g.grant_id and g.handle not in g.grant_id
        assert g.handle not in repr(g.canonical_form())        # the live token stays out of identity


def test_redeem_requires_the_live_handle(monkeypatch):
    broker, (grant,) = _grants(monkeypatch, 1)
    # a grant rebuilt from evidence (grant_id known, handle absent or guessed) cannot redeem
    for forged in (dataclasses.replace(grant, handle=""), dataclasses.replace(grant, handle=grant.grant_id),
                   dataclasses.replace(grant, handle=grant.handle[:-1] + ("A" if grant.handle[-1] != "A" else "B"))):
        with pytest.raises(CredentialDenied):
            broker.redeem(forged, capability_id="deploy.github", mission_id="m1")
    with broker.redeem(grant, capability_id="deploy.github", mission_id="m1") as m:
        assert m.bytes() == SYNTHETIC.encode()


def test_revoke_by_grant_id_still_works(monkeypatch):
    broker, (grant,) = _grants(monkeypatch, 1)
    broker.revoke_grant(grant.grant_id, reason="done")
    with pytest.raises(CredentialDenied):
        broker.redeem(grant, capability_id="deploy.github", mission_id="m1")


# ── namespace-aware environment store ─────────────────────────────────────────────────────────────────

def test_unscoped_store_keeps_the_existing_lookup(monkeypatch):
    monkeypatch.setenv("RC_ISO_TOKEN", SYNTHETIC)
    store = EnvironmentSecretStore()
    assert store.namespace is None
    for ns in ("", "acme"):
        assert store._read(SecretRef(provider="env", key="RC_ISO_TOKEN", namespace=ns)) == SYNTHETIC.encode()
    monkeypatch.setenv("PFX_RC_ISO_TOKEN", "prefixed")
    assert EnvironmentSecretStore(prefix="PFX_")._read(SecretRef(provider="env", path="RC_ISO_TOKEN")) == b"prefixed"


def test_secret_in_namespace_a_is_not_readable_via_namespace_b(monkeypatch):
    a = EnvironmentSecretStore(namespace="tenant-a")
    b = EnvironmentSecretStore(namespace="tenant-b")
    monkeypatch.setenv("tenant_2Da__DB_PASSWORD", "synthetic-a")
    ref_a = SecretRef(provider="env", namespace="tenant-a", key="DB_PASSWORD")
    ref_b = SecretRef(provider="env", namespace="tenant-b", key="DB_PASSWORD")
    assert a._read(ref_a) == b"synthetic-a"
    a.describe(ref_a)
    # B's store refuses A's reference outright, and B's own reference does not reach A's variable
    with pytest.raises(SecretAccessError):
        b._read(ref_a)
    with pytest.raises(SecretAccessError):
        b.describe(ref_a)
    with pytest.raises(SecretAccessError):
        b._read(ref_b)
    # A's store refuses B's and an empty-namespace reference (fail closed)
    with pytest.raises(SecretAccessError):
        a._read(ref_b)
    with pytest.raises(SecretAccessError):
        a._read(SecretRef(provider="env", key="DB_PASSWORD"))
    # a flat variable of the same key is not served by a scoped store
    monkeypatch.setenv("DB_PASSWORD", "synthetic-flat")
    with pytest.raises(SecretAccessError):
        b._read(ref_b)


@pytest.mark.parametrize("ns_a,key_a,ns_b,key_b", [
    ("a", "B__C", "a__b", "C"),
    ("a_b", "C", "a-b", "C"),
    ("Acme", "K", "acme", "K"),
    ("a.b", "K", "a_2Eb", "K"),
])
def test_namespace_encoding_never_collides(ns_a, key_a, ns_b, key_b):
    va = EnvironmentSecretStore(namespace=ns_a)._var(SecretRef(provider="env", namespace=ns_a, key=key_a))
    vb = EnvironmentSecretStore(namespace=ns_b)._var(SecretRef(provider="env", namespace=ns_b, key=key_b))
    assert va != vb


def test_broker_over_a_scoped_store_redeems_only_its_namespace(monkeypatch):
    monkeypatch.setenv("acme__RC_ISO_TOKEN", SYNTHETIC)
    monkeypatch.setenv("RC_ISO_TOKEN", "synthetic-flat")
    broker = LocalCredentialBroker(EnvironmentSecretStore(namespace="acme"), clock=_clock())
    grant = broker.grant(_request(SecretRef(provider="env", key="RC_ISO_TOKEN", namespace="acme")),
                         authority_context=_authority())
    with broker.redeem(grant, capability_id="deploy.github", mission_id="m1") as m:
        assert m.bytes() == SYNTHETIC.encode()


def test_registry_env_factory_passes_the_namespace():
    store = open_secret_store("env", namespace="acme")
    assert store.namespace == "acme"


def test_empty_namespace_is_rejected():
    with pytest.raises(ValueError):
        EnvironmentSecretStore(namespace="")


# ── registries refuse a silent overwrite ──────────────────────────────────────────────────────────────

@pytest.fixture
def clean_registries():
    stores, brokers = dict(_registry._SECRET_BACKENDS), dict(_registry._BROKER_BACKENDS)
    yield
    _registry._SECRET_BACKENDS.clear(); _registry._SECRET_BACKENDS.update(stores)
    _registry._BROKER_BACKENDS.clear(); _registry._BROKER_BACKENDS.update(brokers)


def test_builtin_backends_cannot_be_shadowed(clean_registries):
    before_env, before_local = _registry._SECRET_BACKENDS["env"], _registry._BROKER_BACKENDS["local"]
    with pytest.raises(BackendAlreadyRegistered) as e:
        register_secret_store("env", lambda **cfg: object())
    assert "env" in str(e.value) and "replace=True" in str(e.value)
    with pytest.raises(BackendAlreadyRegistered):
        register_broker("local", lambda **cfg: object())
    assert _registry._SECRET_BACKENDS["env"] is before_env
    assert _registry._BROKER_BACKENDS["local"] is before_local
    assert isinstance(open_broker("local", store=EnvironmentSecretStore()), LocalCredentialBroker)


def test_overwrite_refused_same_factory_idempotent_replace_explicit(clean_registries):
    first, second = (lambda **cfg: "first"), (lambda **cfg: "second")
    register_secret_store("rc-iso-test", first)
    register_secret_store("rc-iso-test", first)          # same factory again: no-op
    with pytest.raises(BackendAlreadyRegistered):
        register_secret_store("rc-iso-test", second)
    assert open_secret_store("rc-iso-test") == "first"
    register_secret_store("rc-iso-test", second, replace=True)
    assert open_secret_store("rc-iso-test") == "second"
    assert "rc-iso-test" in available_secret_stores()

    register_broker("rc-iso-test", first)
    with pytest.raises(BackendAlreadyRegistered):
        register_broker("rc-iso-test", second)
    register_broker("rc-iso-test", second, replace=True)
    assert open_broker("rc-iso-test") == "second" and "rc-iso-test" in available_brokers()


def test_already_registered_is_a_value_error(clean_registries):
    with pytest.raises(ValueError):
        register_broker("local", lambda **cfg: None)
