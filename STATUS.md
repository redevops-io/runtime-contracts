# Status

Last verification date: **2026-11-30**. Package `0.3.18` (`pyproject.toml`), contract identity `v0.1`, commit
`91876276689927398fb00546699d3c69bed2f4b9` (the commit the qualification below was measured on).

**Maturity: proposed specification (alpha) with one in-repo reference adapter.** Not a service, not
independently validated.

## Shipped and tested (this repository's own tests)

| Item | Evidence |
|---|---|
| Schema types, canonical serialization and hashing (`rcv1`) | `tests/test_canonicalization.py`, `tests/test_contracts.py`, `golden/` |
| Golden fixtures (context view, investigation lifecycle, security, geospatial) | `tests/test_golden.py` |
| Seal vectors | `tests/golden_seal_vectors.json`, `tests/test_seal.py` |
| Adoption manifest and CLI (`status`, `verify`) | `tests/test_adoption.py`, `tests/test_release_discipline.py` |
| Quantify adapter reproduces golden hashes (`ADAPTER_STARTED`) | `adapters/quantify`, `tests/test_quantify_adapter.py` |
| Credential gate: tenant binding (request tenant must equal authority tenant; empty tenants and tenant-less authority denied), authority expiry | `tests/test_secret_contracts.py`, `tests/credential_tenant_vectors.json` |
| `qa/v1` contracts: frozen-assertion types, plan, run records, fault detection/recovery, manifest accounting, adapter and blob protocols | `tests/test_qa_*.py`, `golden/qa.json`, `golden/qa_canon_vectors.json`, `golden/qa.schema.json`, `docs/QA_V1.md` |
| `qa/v1` clarifications (additive): predicate `expected_hash`, value digests, idempotency key, set ordering, distinct integrity refusal codes, `FaultRecovery.reason_code`; existing goldens byte-identical | `tests/test_qa_clarifications.py`, `golden/qa_canon_vectors_addendum.json`, `golden/qa_clarifications.json`, `docs/QA_V1_COMPATIBILITY_REVIEW.md` |
| `authz/v1` contract: decision envelope (`AuthorizationDecision`, `parse_envelope`, `validate_envelope`, canonical `roles_hash`), qualification vocabulary (`PASS` / `FAIL` / `UNSUPPORTED` / `BLOCKED`), the seven cross-edition invariants and the runner that classifies them | `runtime_contracts/authz/`, `tests/authz_contract/test_envelope.py`, `tests/authz_contract/test_invariants.py`, `tests/authz_contract/test_negative_controls.py`, `docs/AUTHZ_QUALIFICATION.md` |
| `authz/v1` qualification of the RAG retrieval lane through its own seams, verdicts pinned so a verdict cannot move silently; the lane measured as a property and proved by mutation (control + four mutants). Scope limits, stated rather than implied: kernel and enterprise cells are **BLOCKED** without sibling checkouts, and the PostgreSQL / pgvector legs are **unverified** — every figure here is the DuckDB path | `docs/evidence/authz_qualification_matrix.json`, `docs/evidence/authz_production_matrix.json`, `tests/authz_contract/qualification.json`, `tests/authz_contract/test_provenance.py`, `tests/authz_contract/test_retrieval_baseline.py`, `scripts/authz_matrix.py`, `docs/AUTHZ_QUALIFICATION.md` (the DuckDB-path limit stated in "#627 retrieval baseline", and "What is out of scope here") |
| Graph contracts: `GraphProvider` port, scoped provenance-carrying edges, bounded traversal with truncation and coverage-derived completeness (`exact` is not `complete`; `semantic_verification` is always `not_claimed`), unified relation vocabulary, `aos.graph-pack/v1`, reference provider and a reusable conformance suite whose checks are shown to fail on fourteen broken providers. No storage engine, durability or performance claim | `runtime_contracts/graph/`, `runtime_contracts/testing/graph_conformance.py`, `tests/test_graph_*.py`, `golden/graph.json`, `golden/graph.schema.json`, `docs/graph-contracts.md` |
| Contract facts on the graph: closed `TypedValue` (`Node.value`, covered by node identity and the snapshot), the `x-contracts` vocabulary, node types, edge and membership rules, reader scopes and cross-scope relations, `ResolvedFact` / `ResolvedContext` with normative status and rendering rules. Structure only: no extractor, resolver or correctness claim | `runtime_contracts/graph/typed_value.py`, `runtime_contracts/graph/x_contracts.py`, `runtime_contracts/graph/resolved.py`, `tests/test_graph_contract_facts.py`, `golden/graph_facts.json`, `docs/graph-contract-facts.md` |
| Integration-foundation contracts (`ConsentRecord`, `ConnectivityBinding`, `ProviderPolicy`, `StandingGrantTerms`) with golden vectors; unreleased | `runtime_contracts/integration/`, `tests/test_integration_contracts.py`, `golden/integration.json`, `docs/INTEGRATION_FOUNDATION.md` |
| Business contracts (`BusinessObject` family, `Money`, `ContactPoint`, `IdentityRecord`, channel-neutral `SendRequest`/`SendReceipt`, additive `InteractionEvent` extension) with golden vectors; unreleased | `runtime_contracts/business/`, `tests/test_business_contracts.py`, `golden/business.json`, `docs/BUSINESS_CONTRACTS.md` |
| Whole suite | `python -m pytest -q` -> 2227 passed, 54 skipped, 5 failed on a development machine (2026-11-30, Python 3.12.15, pytest 9.1.1; the 5 are `tests/authz_contract` kernel cells that fail only where the AGPL kernel is installed in the same environment). The gate is the clean-environment CI run of the release commit: `.github/workflows/tests.yml` |

## Conformance: proposed vs implemented

| | State |
|---|---|
| Proposed specification | All contract types listed in the README ("v0.1 scope" and the `0.3.x` additions). |
| Implemented adapters passing conformance tests | `quantify` only, and only to `ADAPTER_STARTED` (translation, not adoption). |
| Implementations at `CONFORMANT` or `DEPLOYED_CONFORMANT` | **none** |
| Conformance reports published | **none yet** |
| Open gates | `RAG_COMMIT_OBSERVABLE`, `BUILD_MANIFEST_EMITTED` (see `status` output) |

## Limitations

- Cross-language claims (Go, Kotlin) refer to private repositories; not checkable here.
- `adoption/implementations.yaml` was observed on 2026-07-31; some rows are stale (`agentic-os`,
  `discovery-runtime`, `mission-runtime` read `NOT_LOCATED`). The data file is intentionally not edited in this
  documentation change.
- Some referenced implementations are in repositories that are not public.
- Licence: see `LICENSE.md` (titled "source-available, not open source").

## Known gaps

- No conformance report artifact; no external review.
- Tag history has no stable `v0.1.0` (tags `v0.1.0-alpha.1..3`, `v0.2.x`, `v0.3.0..v0.3.18`); there are no GitHub releases.

## Evidence

[docs/evidence/](docs/evidence/) · [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) · [adoption/implementations.yaml](adoption/implementations.yaml)
