# Integration-foundation contracts

`runtime_contracts.integration` (opt-in import; `runtime_contracts.__all__` and every existing golden file are unchanged) holds the four records that business integrations share, whatever the provider and whatever the connectivity mode. Purpose and implementation only: the enforcement lives in the runtime that uses them.

| Record | Module | What it fixes |
|---|---|---|
| `ConsentRecord`, `consent_decision` | `consent.py` | Append-only, purpose-specific, channel-specific, revocable consent; never inferred |
| `ConnectivityBinding`, `requires_reauthorization` | `connectivity.py` | Provider + mode + credential reference + who holds it |
| `ProviderPolicy`, `select_policy` | `provider_policy.py` | Window, template classes, quotas, cost, operations, sandbox/production, data-use classes |
| `StandingGrantTerms`, `evaluate_grant` | `standing_grant.py` | Operations, spend limit, expiry, bound to a binding |

All hashes are `rcv1` over the canonical form (strict canonicalization: floats refused, money in integer minor units). Golden vectors: `golden/integration.json` (regenerate with `python -m golden.integration`); conformance tests: `tests/test_integration_contracts.py`. Versions: `consent/v1`, `connectivity-binding/v1`, `provider-policy/v1`, `standing-grant-terms/v1`.

## ConsentRecord

Key: `(tenant, subject, channel, purpose)`. Fields: `state` (`granted` | `revoked`), `recorded_at`, `source`, `evidence_ref`, `captured_via`, `expires_at`, `note`.

* Exact-match only. A different channel, a different purpose, another tenant, a missing record, silence and an expired grant all decide *not consented*. Channel and purpose cannot be wildcards.
* Append-only. A revocation is a new record. The latest record of a key wins; at the same instant a revocation wins.
* A grant must carry `evidence_ref`. `captured_via` names the binding that obtained it as provenance; it is not part of the key, so a record is never silently dropped or duplicated when the connectivity provider changes. Whether a grant captured through one binding covers a send through another is the enforcing runtime's policy (the reference runtime refuses until an explicit, recorded carry-over); a revocation is never scoped to a binding.
* An address containing `@` is case-folded in the key, so `A@x.org` cannot dodge an opt-out of `a@x.org`.

## ConnectivityBinding

`mode` is `direct`, `self_hosted` or `managed`. No mode is the default (the field has none), none is preferred, and `managed` is only a value. `credential_ref` is a reference to a secret, never the secret; `holder_kind`/`holder_id` record whose credential it is. `authority_fingerprint()` hashes every field whose change must need a fresh authorization: tenant, binding id, provider, mode, credential reference, holder, environment, base URL and metering terms.

## ProviderPolicy

A policy with no `mode` describes the provider's own rules and applies to every mode. A policy with a mode adds that mode's limits and fees; `select_policy` prefers the exact mode and otherwise falls back to the mode-less one.

Data use: six classes (`raw_messages`, `derived_relationships`, `embeddings`, `caches`, `execution_traces`, `runtime_learning`), each stated exactly once. The default (`default_data_use()`) allows neither learning nor training for any class. `learning_allowed` needs a `learning_basis`; a `restricted` provider's policy is refused at construction if any class allows training.

## StandingGrantTerms

Explicit operations (no patterns), integer spend limit, mandatory expiry, optional call limit, and the binding's authority fingerprint. `evaluate_grant` answers in a fixed order: revoked, tenant mismatch, binding changed, expired, operation not granted, spend limit, call limit. A changed binding answers `binding_changed`: a grant does not follow work to another connection.

## Not in scope

Persistence, enforcement and the approval flow (implementation side); per-user ACLs and tenant resolution (Enterprise).
