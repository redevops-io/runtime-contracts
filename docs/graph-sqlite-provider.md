# SQLite graph provider

Code: `runtime_contracts/graph/sqlite_provider.py` (`SqliteGraphProvider`, registered as `sqlite`). Tests:
`tests/test_graph_sqlite_conformance.py` (the unchanged, shared conformance suite) and
`tests/test_graph_sqlite_provider.py` (what the suite does not measure). It implements the `aos.graph/v1` port
([graph-contracts.md](graph-contracts.md)); this page says what the *provider* adds and where it stops.

```python
from runtime_contracts.graph import open_provider
p = open_provider("sqlite", directory="/var/lib/app/graphs")     # or SqliteGraphProvider(directory)
```

## What it is

* One SQLite file per scope under `directory`, named from the scope key. The directory is created `0700` (an
  existing one that this user owns is tightened to `0700`; one owned by someone else is refused). Database files
  are created `0600`; SQLite gives the `-wal` and `-shm` files the same mode.
* `journal_mode=WAL`, `synchronous=FULL` (and `fullfsync` where the platform has it), explicit
  `BEGIN IMMEDIATE` write transactions. A batch is committed whole or not at all. Writes of one scope are
  serialised; any number of readers run on their own read-only connections and each reads one snapshot.
* Tables: `nodes`, `node_values` (the canonical JSON of each valued node's `TypedValue`, keyed by node id; a store
  gains it on its first valued write, and a store without it reads as having no values; stored values are
  re-checked against the node id on read),
  `edges` (every provenance column, review `status`, `imported_from`, validity
  window as text and as integer microseconds), `coverage`, `tombstones`, `meta`. Two covering indexes (`ix_edges_out`,
  `ix_edges_in`) serve the two traversal directions; `ix_edges_source` serves the contributing-source scan.
* Traversal is a bounded recursive CTE (`UNION` deduplicates rows, so a cycle or a dense graph costs at most
  edges x depth; `ORDER BY` makes the queue a priority queue, so rows arrive by (depth, node, via, edge)). The
  provider consumes the cursor lazily and stops at the first cut, so `max_nodes` and `token_budget` are enforced
  inside the query loop, not on a finished result. Hits are therefore a **prefix** of the full result in
  (depth, ref) order. `max_depth` and the hard caps are the contract's; the work cap (`ROW_WORK_CAP`, edge
  expansions) is reported as `max_edges`.
* The timeout uses the injected monotonic clock twice: between rows and in a SQLite progress handler (every 1000
  VM steps), so a statement that scans a large neighbourhood and emits nothing is interrupted by the engine.
  Result assembly (the edges among the visited nodes, coverage, snapshot) runs under a separate real-clock guard.
* `completeness` is derived from the `coverage` table exactly as the contract defines: every source version that
  has an active edge or a coverage record in the scope, times every requested relation type, `unknown` where
  nothing was recorded.
* `snapshot_id` is the contract's `compute_snapshot_id` (verified equal to the reference provider's). It is
  recomputed in O(edges) after each commit and cached by store revision for scopes without retention.
* Retention and expiry follow the reference provider; `expire` deletes with `secure_delete=ON` and truncates the
  write-ahead log (best effort), so expired content does not linger in the file.
* Export/import use `aos.graph-pack/v1`; imported claims arrive `disabled`, and nothing activates them but
  `activate`. Coverage is not transferred.

## Named queries and injection

There is no query language. The statements are **module constants** chosen by the direction enum
(`sql_templates()` returns every one for audit); the only things that vary are bound parameters: the seed list,
the relation types, the instant, the limits. Relation types are resolved against the vocabulary first, so an
undeclared or hostile type raises `UndeclaredRelationType` before anything is bound. Read connections are opened
`mode=ro`, `query_only=ON`, with an authorizer that denies every action except `SELECT`/`READ`/`FUNCTION`/
`RECURSIVE`/`TRANSACTION`. Cypher, Gremlin and free SQL are not implemented and not advertised.

## drop(scope)

Closes the writer, interrupts and waits for running readers, deletes the database file and its `-wal`, `-shm`
and `-journal`, fsyncs the directory, then lists the directory and returns `dropped` only if nothing with the
scope's name remains. `drop_failed` carries the reason (for example a read-only directory); `none` means nothing
existed. `shared` is never returned: a store is never shared between scopes.

This is **file deletion**, the same guarantee as the knowledge index's drop. It is not a secure wipe of the
medium: blocks freed by a file system, snapshots and backups of the directory are outside what a provider can
reach.

## What it does not claim

* Not exactly-once or distributed: one writer per scope at a time (a second process waits up to
  `busy_timeout_ms`), no replication, no cross-host revocation.
* Not fast by contract. Indicative numbers on one laptop (100 000 edges, 20 000 nodes, random): a depth-8
  traversal bounded at 1 000 nodes returns in about 30 ms, at 10 000 nodes in about 0.5 s; a commit recomputes
  the snapshot id in about 0.17 s at that size. Measure on your own data.
* No encryption at rest, no per-principal authorisation (Enterprise).
* No downgrade of a store that holds node values: a v0.3.18 provider reads its nodes without values and its
  `expire` leaves value rows behind (they never re-attach, being keyed by node id, and the next write removes them).
* `exact` and `complete` keep the contract's meaning; `semantic_verification` is `not_claimed`.
* The valid-time filter compares instants as integers; the reference provider compares the timestamp strings, so
  the two can differ for instants with fractional seconds. The contract's own examples are unaffected.
