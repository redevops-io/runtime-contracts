# Changelog

No curated changelog is kept. History:

- Tags: <https://github.com/redevops-io/runtime-contracts/tags> (`v0.1.0-alpha.1..3`, `v0.2.0..v0.2.4`, `v0.3.0..v0.3.20`; never delete or rewrite them).
- GitHub releases: none.
- Release rules and what each version number means: [docs/RELEASE_DISCIPLINE.md](docs/RELEASE_DISCIPLINE.md).
- `git log --oneline v0.3.13..v0.3.14` style ranges give per-release changes.

## Unreleased

- Delegation contracts (additive, opt-in: `runtime_contracts.delegation`, [docs/DELEGATION_CONTRACTS.md](docs/DELEGATION_CONTRACTS.md)): `ExternalPrincipal` (`external-principal/v1`), `DelegationCeiling` (`delegation-ceiling/v1`), `DelegationGrant` with `ConsentEvidence` (`delegation-grant/v1`), `DelegationRevocation` (`delegation-revocation/v1`), and `check_mint`, `check_narrow`, `may_revoke`, `may_approve`, `evaluate_delegation`. New fixture `golden/delegation.json`. No existing export, hash or golden file changed.
  - Money: `is_money_action` matches money words and segments with case and width ignored (`MONEY_TOKENS`, `MONEY_SEGMENTS`), and ceilings and grants refuse such actions when built. The words include reimbursement, settlement, compensation, cashback, rebates, vouchers, gift cards, goodwill, funds and make-whole.
  - Money words: other words and spellings (deposit, top-up, write-off, indemnity, restitution, coupon, award, money back) and the same in French, German, Spanish, Italian and Portuguese. Words are matched with accents and separators dropped and with look-alike digits read as letters; a camel-case boundary separates segments. 115 golden cases added, none changed.
  - Readers `ceiling_from_record`, `grant_from_record` and `revocation_from_record` refuse unknown versions.
  - `may_revoke(..., role=)` takes the verified role. Another customer of the same tenant may not revoke.
  - `check_narrow(..., parent_calls_used=)` keeps the consent and the start, and caps calls at what the parent has left.
  - `evaluate_delegation(..., amount_required=)`. `customer_ref` is scalar. Look-alike argument names are refused.
  - `may_approve` compares canonical ids.
  - Golden vectors pin the order of reasons, the boundaries and the refusal codes.
- `runtime_contracts.integration`: identifiers are matched as whole values (`fullmatch`). A trailing newline was accepted before.

## v0.3.20 (2026-12-08)

- Resolution contract for resolved contract facts (graph, additive): the per-fact `FactDecision`, the `aos.resolution-response/v1` envelope, explicit analysis-completeness states, a `HumanConfirmation` record bound to exactly what was shown, and one shared validator, `validate_resolved.present()`. A `v2` fact or context presents a figure only when the contract derives from admissible evidence that it is current; producer labels are never trusted on their own. Existing `v1` golden ids and wire forms are unchanged; a `v1` object stays readable but never presents a value.
- Resolution validator: a family document analysed only in part withholds only the facts that depend on it; a document with no analysis still withholds every figure of its family.
- Typed values: a bare "$" with an explicit dollar currency (`parse_money(raw, dollar=...)`, `DOLLAR_CURRENCIES`); without the choice it is still refused.
- x-contracts: `CLOSURE_ORIENTATION` and the `core.derived_from` slot -> slot relation.

## v0.3.19 (2026-12-06)

- Contract facts on the graph contracts ([docs/graph-contract-facts.md](docs/graph-contract-facts.md)), additive and opt-in.
  - The closed `TypedValue` (`aos.typed-value/v1`), with canonical normalisation and exact equality (amounts bounded to 60 significant digits and 10^±60).
  - `Node.value`, covered by node identity and, only when present, by `snapshot_id`. Both providers persist it; the SQLite store gains a `node_values` table on first use.
  - The `x-contracts` vocabulary document, node types, edge, membership and ref rules.
  - `ReaderScope` and `CrossScopeRelation`.
  - `ResolvedFact` / `ResolvedContext` (`aos.resolved-fact/v1`, `aos.resolved-context/v1`), with normative status and rendering rules.
  - New conformance check `node_values`.
  - New fixture `golden/graph_facts.json`. `golden/graph.schema.json` gains additions only. `golden/graph.json` and every existing hash are unchanged.

## v0.3.18 (2026-11-30)

- Additive, opt-in modules only: `runtime_contracts.graph` (with the SQLite provider), `runtime_contracts.integration` and `runtime_contracts.business`; `InteractionEvent`, `DeliveryReceipt` and `ConversationRef` gain optional fields that are omitted from the hash while empty (a test pins the v0.3.17 hashes). No existing export, schema or golden hash changed. Suite on a development machine: 2227 passed, 54 skipped, with 5 `tests/authz_contract` kernel-cell failures that appear only where the AGPL kernel is installed in the same environment; the gate is the clean-environment CI run of the release commit.

- Graph contracts ([docs/graph-contracts.md](docs/graph-contracts.md)): `runtime_contracts.graph` (`GraphProvider` and `GraphTransaction` protocols, `GraphScope` with `session_document` and `user_memory` kinds, provenance-carrying `Edge`, `TraversalRequest` / `TraversalResult` with truncation reasons, per-relation-type coverage, a derived `complete` flag distinct from `exact`, `semantic_verification` fixed to `not_claimed`, `snapshot_id`, named-query specs, `aos.graph-pack/v1`, a unified relation `Vocabulary` with namespaced extensions, and `InMemoryGraphProvider`), `runtime_contracts.testing.graph_conformance` (a reusable conformance suite), `golden/graph.json` and `golden/graph.schema.json`. Additive: no existing schema, hash, golden file or top-level export changes.
- `runtime_contracts.integration` ([docs/INTEGRATION_FOUNDATION.md](docs/INTEGRATION_FOUNDATION.md)): `ConsentRecord` (append-only, purpose- and channel-specific, revocable, never inferred), `ConnectivityBinding` (`direct` | `self_hosted` | `managed`, none privileged; credential reference and holder), `ProviderPolicy` (window, template classes, quotas, cost, operations, sandbox/production, data-use classes with learning and training excluded by default) and `StandingGrantTerms` (operations, spend limit, expiry, bound to a binding's authority fingerprint). Additive and opt-in: `runtime_contracts.__all__` and all existing golden files are unchanged. New fixture `golden/integration.json`.

- `SqliteGraphProvider` (`runtime_contracts.graph.sqlite_provider`, registered as `sqlite`, [docs/graph-sqlite-provider.md](docs/graph-sqlite-provider.md)): a stdlib-only, durable provider of the graph port. One SQLite file per scope (`0700`/`0600`), WAL with `synchronous=FULL`, covering indexes, a bounded recursive-CTE traversal that enforces depth, nodes, edges and timeout, statements that are module constants with bound parameters only, `drop` that deletes and verifies the files. Passes `graph_conformance` unchanged. `tests/test_graph_edition_guard.py` now checks the graph package imports against `sys.stdlib_module_names` instead of a hand-kept list.
- `runtime_contracts.business` ([docs/BUSINESS_CONTRACTS.md](docs/BUSINESS_CONTRACTS.md)): the `BusinessObject` family promoted from the applications (`Party`, `Customer`, `Account`, `Contact`, `Lead`, `Opportunity`, `Invoice` and its parts, `Payment`, `Charge`, `Refund`, `Ticket`, `Order`, and the new `Campaign` and `Appointment`) with integer minor-unit `Money`, typed vendor `Extension`s and `rcv1` identity that ignores provenance; `ContactPoint` (email, E.164 phone, channel handle); `IdentityRecord`; and a channel-neutral `SendRequest` / `SendReceipt` / `SendProvider` that generalises the email send and links to the integration foundation's binding and consent. `InteractionEvent` is the message model and is extended additively: `Channel` gains `sms`, `instagram`, `messenger`; new `DeliveryStatus` and `Direction`; new optional `tenant`, `direction`, `sender_ref`, `recipient_refs`, `subject`, `evidence_refs`, `received_at`, left out of the hash while empty. `EntityKind` gains `lead`, `message`, `order`, `campaign`, `appointment`, `consent`. Additive and opt-in: `runtime_contracts.__all__` and all existing golden files are unchanged, and an event built before the new fields keeps its hash. New fixture `golden/business.json`.

## v0.3.17 (2026-11-10)

- `authz/v1` (`runtime_contracts/authz/`, [docs/AUTHZ_QUALIFICATION.md](docs/AUTHZ_QUALIFICATION.md)): the decision envelope both authorization planes emit (`AuthorizationDecision`, `parse_envelope`, `validate_envelope`, `PolicyReason`, canonical `roles_hash`, `EnvelopeError`), the qualification vocabulary (`Qualification`, `Matrix`, `CaseResult`, `Invariant`, `qualification_to_verdict`, where `UNSUPPORTED` maps to `INDETERMINATE` and never to PASS), and the seven cross-edition invariants with a runner (`run_invariant`, `AuthzAdapter`, `AdapterBlocked`, `Unsupported`, `InvariantFailure`) that drives an implementation through its own enforcement seams rather than a mocked decision. Additive and opt-in: import `runtime_contracts.authz` — `runtime_contracts.__all__` is byte-identical to `v0.3.16`, and no golden file, canonicalization rule or `schema_version` changed.
- Qualification evidence with verdicts pinned: `tests/authz_contract/qualification.json` holds the expectation, `python scripts/authz_matrix.py --check` fails if a verdict moves without it. Cards: `docs/evidence/authz_qualification_matrix.json`, `docs/evidence/authz_production_matrix.json`. The reference adapters (kernel, enterprise overlay, RAG lane) live under `adapters/` and are **not in the wheel** — `[tool.setuptools.packages.find] include = ["runtime_contracts*"]` — so re-running a qualification needs a clone, not a pin.
- The #627 retrieval lane is now measured as a property (29 cells, deterministic probe) and proved by mutation: control clean, four mutants each caught, one of them only by a detector that insists the `LIMIT` sits in a statement carrying an authorization predicate. A `ingest(owners=…)` availability defect — a document indexed through the documented ownership path is unreadable even by its owner — is recorded there and left unfixed, because it fails closed and the fix belongs to redevops-rag.
- Downstream: `runtime_contracts/protocol/` is byte-identical to `v0.3.16`, so this release changes no credential decision. The tenant-binding and authority-expiry gate — the one that answers `TENANT_MISMATCH` for a tenant-less authority — arrived in `v0.3.15`. A consumer still pinned to `v0.3.14` meets it on the first upgrade that crosses that boundary, and not here.
- CI: `.github/workflows/tests.yml` now gates `pull_request` on the base branches pull requests are actually opened against. Filtering on `main` alone had silently dropped #42's pytest gate when it was retargeted; the gate was gone for about five hours and nothing failed.
- Suite: 1825 passed / 83 skipped at `918762766899` (Python 3.12.16, pytest 9.2.0, duckdb 2.0.0, full-history clone, no sibling checkouts configured). CI on the same content as a merge: 1817 passed / 91 skipped — the eight-test delta is cells that skip when tags and history are absent, itemised in `docs/AUTHZ_QUALIFICATION.md`.

## v0.3.16 (2026-10-31)

- `qa/v1` clarifications ([docs/QA_V1.md](docs/QA_V1.md), [docs/QA_V1_COMPATIBILITY_REVIEW.md](docs/QA_V1_COMPATIBILITY_REVIEW.md)), additive within `qa/v1`: normative definitions of a predicate's `expected_hash`, value digests, state hashes, the per-step idempotency key and the ordering of every set-valued field; five distinct integrity refusal codes (`ASSERTION_PROGRAM_MISMATCH`, `ASSERTION_PROGRAM_UNREGISTERED`, `ASSERTION_PIN_NOT_FOUND`, `ASSERTION_PIN_MALFORMED`, `BATCH_HALTED`, with `IntegrityRefusalCode` and `classify_refusal`, which fails closed on an unknown code); an optional `FaultRecovery.reason_code` (closed `RecoveryReason` vocabulary); and the statement that engine limits and kill-switch state are not manifest fields. New fixtures `golden/qa_canon_vectors_addendum.json` and `golden/qa_clarifications.json`. `golden/qa.json` and `golden/qa_canon_vectors.json` are byte-identical; `golden/qa.schema.json` and `golden/qa.inventory.json` gain additions only. No version change.

## v0.3.15 (2026-10-31)

- `qa/v1` (`runtime_contracts/qa/`, [docs/QA_V1.md](docs/QA_V1.md)): `TestSpec` and `Step` with a tagged `ui` / `resource` target, frozen assertions referenced by hash (`executor`, `requirement_ref`, `check_program_ref`), `QAPlan` (static lanes, `coverage_contract` `FULL`), run records, `FaultEvent` with separate `detection` and `recovery`, `RunManifest` with `assertions_declared` / `assertions_executed` / `assertions_skipped`, and the `QAAdapter`, `CheckAdapter`, `BlobStore` and `Redactor` protocols. Additive: no existing schema, hash or golden file changes.
- Fixtures for `qa/v1`: `golden/qa.json`, the self-contained `golden/qa_canon_vectors.json`, `golden/qa.schema.json` (JSON Schema) and `golden/qa.inventory.json` (additive-only field inventory).

- Docs: README status section, STATUS, CONTRIBUTING, SECURITY, evidence card, docs check.
- Credential gate: tenant binding and authority expiry enforced in `authorize_request` (vectors in `tests/credential_tenant_vectors.json`).
