# Graph contracts

Contract identity `aos.graph/v1`. Code: `runtime_contracts/graph/` (import from there; the top-level export list of
`runtime_contracts` is unchanged). Conformance suite: `runtime_contracts/testing/graph_conformance.py`. Vectors:
[`golden/graph.json`](../golden/graph.json). Wire schema: [`golden/graph.schema.json`](../golden/graph.schema.json).
Hashing is `rcv1` ([canonicalization](canonicalization.md)), unchanged.

## Purpose

One small port, `GraphProvider`, that a graph backend implements (an edge table in SQLite or DuckDB, an embedded graph
engine, an Enterprise authorised graph), and the data a consumer can rely on across all of them: typed edges that
carry provenance, bounded traversal that says when it was cut short, a statement of how completely the sources were
extracted, and an identity for the stored graph. The package ships the port, the models, one relation vocabulary, the
pack schema, a pure-Python reference provider and a durable SQLite provider ([graph-sqlite-provider.md](graph-sqlite-provider.md)). It does not ship a planner or an extractor.

## What is claimed, and what is not

| A result says | It means | It does not mean |
|---|---|---|
| `exact` | The traversal was exhaustive within its effective bounds over the edges **stored**. Nothing was cut by `max_nodes`, `max_depth` (with unfollowed edges left), the timeout, the token budget or the edge cap. | That the stored edges are right, or that all edges in the sources were extracted. |
| `completeness.complete` | `exact`, no seed is unknown to the graph, and **every** contributing source version reports `complete` extraction for **every** requested relation type. A missing record is `unknown`, never `complete`. | That the extractor's `complete` is true. Coverage is the extractor's claim; it is recorded and counted, not verified. |
| `semantic_verification` | Always `"not_claimed"`. The field exists so that exact traversal is never presented as semantic correctness, and the type refuses any other value. | Anything about whether an edge is true. Re-grounding an edge against its verbatim quote (`EvidenceSpan.matches`) checks that the text is there, not that the reading is right. |

A small traversal over an incompletely extracted graph is therefore `exact` and **not** `complete`. A consumer that
needs "all the dependencies" must check `complete`; one that needs "everything reachable in what we have" checks
`exact`; neither may say "verified".

"Contributing sources" is deliberately wide: every `(source_id, source_version)` that has an active edge or a coverage
record in the scope, not only the sources of the edges the traversal happened to follow. A document nobody extracted
can hide an edge into the traversed region; counting only followed edges would hide that.

What the contract does not provide: authorization (see Edition boundary), durability or crash safety (a provider
property), a query language (below), or any claim that a provider is fast.

## Scopes

`GraphScope` is the only thing that says whose graph it is. Two kinds, never visible from each other:

| Kind | Needs | Lifetime |
|---|---|---|
| `session_document` | `registration_id` (the source authorisation it derives from) | Ends with the registration; `drop(scope)` is revocation. No retention. |
| `user_memory` | `owner` and an explicit `Retention(period_seconds, deletion)` | A person's own relationship memory (preferences, decisions, workflow history, runtime learning). Items expire `period_seconds` after `recorded_at`. `deletion` is `purge` (nothing kept) or `tombstone` (content removed, the id and deletion time kept). Expired items are invisible to reads before `expire()` removes them. |

The scope identity is `(tenant, kind, subject)`; retention is a property of the scope, not part of its identity, and
opening an existing scope with a different retention is refused. `drop(scope)` removes every node, edge, coverage
record, tombstone and id held for the scope and returns `dropped`, `drop_failed`, `shared` or `none`.

## Edges, provenance, identity

An `Edge` is `src --relation_type--> dst` and **requires** `Provenance`: `source_id`, `source_version`,
`content_hash` (the document version the claim was read from), `evidence_span` (`locator` + `quote_hash`),
`extractor` (`rule | model | human | import`, id, version), `confidence` (decimal string in [0, 1]), `recorded_at`,
`scope`, and optional `valid_from` / `valid_to`. An edge without it cannot be constructed, and a provider refuses an
edge whose scope is not its transaction's scope.

The edge id is the `rcv1` hash of the claim and its origin: type, endpoints, scope, source, source version, content
hash, evidence span, extractor, validity window. `confidence`, `recorded_at`, review `status` and the import marker are
custody and excluded, so re-extracting the same claim is idempotent and a different quote, extractor version or source
version is a different claim. A symmetric type orders its endpoints, so both orientations are one claim. Nodes carry
no free properties (`ref`, `node_type`, `label`); the label is display text and not identity. A node may carry one
closed `value` (`TypedValue`), which is part of its identity when present and absent from every form when not; see
[contract facts](graph-contract-facts.md).

Because edge identity includes the extractor, two extractors asserting the same edge are two claims, each explainable.

## Vocabulary

One registry, `Vocabulary`, replaces three unconnected lists.

* `core.<name>`: the six `RelationKind` members (`core.supersedes`, `core.refines`, `core.depends_on`,
  `core.conflicts_with`, `core.derived_from`, `core.duplicates`), the closure benchmarks' `RelationType` members
  (`core.calls`, `core.instantiates`, `core.implements`, `core.type_of`, `core.covered_by_test`, `core.defines`,
  `core.uses_defined_term`, `core.cross_references`, `core.exception_to`, `core.condition_of`, `core.survives`,
  `core.semantic_effect`, `core.unknown`) and the relationship-memory types (`core.decided`, `core.preceded`,
  `core.caused_failure`, `core.observed_outcome`, `core.prefers`).
* The legacy upper-case spellings (`"DEPENDS_ON"`, `"CALLS"`, a `RelationKind` member) are **aliases**: they resolve
  to the core name and nothing existing changes meaning.
* A domain declares `x-<domain>.<name>` types in an `aos.graph-vocabulary/v1` document (directionality, transitive,
  participates in closure). A domain may not declare core types or another domain's types; re-declaring a type
  differently is refused; an **undeclared type is refused** by `upsert`, coverage, requests and pack import.

Each type states `directionality` (`directed` or `symmetric`), `transitive` (informational; traversal never infers
edges) and `closure` (takes part in closure resolution). `closure` is true for dependency-like types
(`depends_on`, `derived_from`, the code and document closure types, `semantic_effect`) and false for supersession,
refinement, conflict, duplication, `unknown` and the memory types.

## Traversal

`TraversalRequest` has **required** `seeds`, `relation_types`, `direction` (`out | in | both`), `max_depth`,
`max_nodes`, `timeout_ms`; optional `token_budget` (charged with `estimate_node_tokens`) and `as_of` (valid-time
filter, end exclusive). Providers enforce the hard caps whatever the request says and list what they lowered in
`result.clamped`:

| Cap | Value |
|---|---|
| `MAX_DEPTH_HARD_CAP` | 8 |
| `MAX_NODES_HARD_CAP` | 10 000 |
| `MAX_TIMEOUT_MS_HARD_CAP` | 10 000 |
| `MAX_SEEDS` | 100 |
| `MAX_EDGES_HARD_CAP` | 50 000 |

`truncation_reasons` is a subset of `max_depth` (eligible edges beyond the bound were not followed), `max_nodes`,
`max_edges`, `timeout`, `token_budget`. A disabled or expired item is absent from traversal. Hits are ordered by
(depth, ref) and carry one shortest edge chain; `explain(scope, hit)` returns that chain with each edge's provenance
and refuses a chain that is broken or no longer present.

`snapshot_id` is the digest of the committed edge set (each id with its review status) plus the coverage records of
the scope, computed by `compute_snapshot_id`, plus the ids of valued nodes when the scope has any. It changes **iff**
an edge, an edge's review status, a coverage record or a node value changes; node labels, confidences and insertion order do not move it, and two providers holding the same claims
compute the same id. Every result names the snapshot it read, so a plan cache can key on it.

## Named queries

There is no query language. A `NamedQuerySpec` is data: name, typed parameters (JSON-schema export), fixed relation
types and direction, `max_depth` (within the cap), `read_only` (a type-level `True`), and `declares_exact`. Binding
parameters can only fill the seed list and an `as_of` instant of a `TraversalRequest`; there is no statement text for
a value to be interpolated into, so a payload such as `x'; DROP TABLE edges; --` is an opaque seed name that matches
nothing. A result for a named query carries `query_name` and `parameters_digest` (a digest, not the parameters), for
receipts. **Cypher, Gremlin, SQL and any free-form query string are not part of this contract and are not advertised
by it.**

## Graph packs (`aos.graph-pack/v1`)

A directory of `manifest.json` (schema, scope, counts, digest, relation types, snapshot id), `nodes.jsonl`,
`edges.jsonl`: canonical JSON, one item per line, sorted by id, provenance included. The digest covers every line,
every line's id is recomputed on read, and the same claims give the same digest on any provider.

Import is review first. `import_pack(scope, pack)` verifies the pack, requires the same scope kind, rebases the items
onto the target scope and stores **every node and edge `disabled`**, marked with the pack digest. Nothing is activated
by an import; `activate(scope, ids, reason=...)` is the only way an imported claim becomes visible, and **coverage is not
transferred**: an imported graph is `unknown` until its new owner records coverage. Edges with a type the importing
provider does not declare are rejected individually and reported. Recording time is reset to the import instant, so a
`user_memory` retention counts from import.

## Edition boundary

Community: local graph, governance (provenance, review, revocation, retention) and basic source authorisation: the
scope. The port takes a `GraphScope` and no principal; `PORT_FORBIDDEN_PARAMETERS` names the parameter names that must
not appear, and `tests/test_graph_edition_guard.py` plus the conformance check `port_is_scope_only` enforce it.

Enterprise: per-node and per-edge authorisation, permission-aware retrieval (a traversal that does not reveal the
existence of an edge a principal cannot see, with filtered explanations), shared and cross-user graphs, organisation
sharing, cross-host revocation. They implement this same port in their own tree with their own parameters; nothing
here designs them.

## Conformance

```python
from runtime_contracts.testing.graph_conformance import GraphProviderConformance

class TestMyProvider(GraphProviderConformance):
    def make_provider(self, *, clock, monotonic, vocabulary):
        return MyProvider(clock=clock, monotonic=monotonic, vocabulary=vocabulary)
```

`run_conformance(factory)` does the same without pytest. The checks: `provenance_required`, `idempotent_upsert`,
`transactions`, `vocabulary_enforced`, `traversal_semantics`, `hard_caps_and_truncation`, `completeness_semantics`,
`snapshot_identity`, `scope_isolation`, `drop_removes_everything`, `retention`, `pack_round_trip`, `named_queries`,
`explain`, `valid_time`, `port_is_scope_only`, `node_values`. `tests/test_graph_reference_provider.py` breaks the reference
provider one rule at a time (fourteen mutants) and requires the named check to fail. What the suite does not measure:
durability, crash recovery, performance, memory, concurrency across processes, or erasure at the storage layer
(bytes left in a write-ahead log or a page cache). Those are provider properties and need their own qualification.

## What a Go port needs

This repository holds no Go code and has no `PARITY.md`; the Go ports live in repositories that are not public, so
nothing about Go is implemented or claimed here. For parity a port needs: the `rcv1` canonicalization it already has
(sorted keys, null dropped, NFC, floats refused); the identity forms in `golden/graph.json` reproduced digest for
digest (scope, node, edge, quote, snapshot, pack, vocabulary) including the relations that must be equal or different;
the sorting rules (`snapshot`: `[edge id, status]` pairs and `[source, version, type, status]` rows, code-point order;
pack lines by id); decimal-string confidence in [0, 1]; the UTC timestamp spelling (`Z`, fractional zeros dropped);
the alias table and core type definitions; the hard-cap constants; and the `GraphProvider` / `GraphTransaction`
interfaces. A Go provider that talks to a Python sidecar needs only the wire schema in `golden/graph.schema.json`.

## Decisions to review

1. Contributing sources for `complete` are every source version in the scope, not only the followed ones.
2. `max_depth` counts as truncation when eligible edges lie beyond it; asking for more than a hard cap is clamped
   and reported, not refused.
3. Edge identity includes the extractor; custody (confidence, time, status) does not.
4. Nodes have no free properties; the snapshot covers edges, coverage and node values, not labels.
5. `closure` flags on core types (which relations a closure must follow).
6. Coverage is not transferred by a pack; import resets recording time.
7. `drop` always purges, whatever the retention's deletion semantics.
