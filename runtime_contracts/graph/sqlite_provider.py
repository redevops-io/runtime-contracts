"""``SqliteGraphProvider``: a durable, stdlib-only :class:`~runtime_contracts.graph.provider.GraphProvider`.

One SQLite file per scope under a private directory (mode ``0700``; files ``0600``). The edge table carries the
full provenance columns, review status and a coverage table; traversal is a **bounded recursive CTE** that is
consumed row by row, so the depth, node, edge and time bounds are enforced by the provider and not by the
caller. What it claims, and what it does not, is in ``docs/graph-sqlite-provider.md``. In short:

* Durable and crash-safe by SQLite's own guarantees (``journal_mode=WAL``, ``synchronous=FULL``): a batch is
  committed whole or not at all, and a committed batch survives ``SIGKILL``.
* The statement text is assembled **only from module constants** chosen by the traversal direction. Values
  (seeds, relation types, timestamps, limits) are bound parameters; the relation types are additionally
  validated against the vocabulary before they are bound. There is no Cypher, no Gremlin, no free SQL.
* Read paths use their own connection opened read-only, with an authorizer that denies everything but
  ``SELECT`` and a progress handler that enforces the timeout.
* ``drop(scope)`` closes every connection, deletes the database file and its ``-wal``/``-shm``/``-journal``
  and verifies that nothing of the scope remains in the directory. It is file deletion, not a secure wipe
  of the storage medium.

Only the stdlib is imported. The module is registered as ``sqlite`` in the provider registry.
"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic as _monotonic
from typing import (Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple)

from ..canonical import canonical_json, content_hash
from ._util import format_ts, parse_ts, req_str
from .errors import (ExplainError, GraphContractError, PackError, ProvenanceError, ScopeError, ScopeNotFound,
                     TransactionError, UndeclaredRelationType, UnknownNamedQuery)
from .memory import default_named_queries
from .models import ExtractorKind, traversable
from .models import (MAX_DEPTH_HARD_CAP, MAX_EDGES_HARD_CAP, MAX_NODES_HARD_CAP, MAX_TIMEOUT_MS_HARD_CAP,
                     SNAPSHOT_SCHEMA, ActivationResult, CommitResult, Completeness, CoverageRecord,
                     CoverageStatus, DeletionResult, DeletionSemantics, Direction, DropStatus, Edge,
                     EffectiveBounds, EvidenceSpan, Explanation, ExplainStep, Extractor, GraphHit, GraphScope,
                     ImportResult, ItemStatus, Node, Provenance, Retention, ScopeInfo, ScopeRef, ScopeStats,
                     TraversalRequest, TraversalResult, TruncationReason, estimate_node_tokens)
from .pack import GraphPack
from .typed_value import TypedValue
from .queries import NamedQuerySpec, parameters_digest
from .vocabulary import Vocabulary

Clock = Callable[[], datetime]

STORE_SCHEMA = "aos.graph-sqlite/v1"
_MIN_SQLITE = (3, 34, 0)     # several recursive terms in one CTE
_NO_CUTOFF = -(1 << 62)      # "nothing has expired" for scopes without retention
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

#: Work cap for the recursive CTE: the number of (edge, depth) expansions one traversal may consume. Reaching it
#: is reported as the ``max_edges`` truncation (the traversal did not finish its work), never as a result.
ROW_WORK_CAP = MAX_EDGES_HARD_CAP * MAX_DEPTH_HARD_CAP

# SQLite authorizer action codes (numeric so that an older ``sqlite3`` module lacking a constant still works).
_AUTH_OK, _AUTH_DENY = 0, 1
_AUTH_READ_ACTIONS = frozenset({20, 21, 22, 31, 33})   # READ, SELECT, TRANSACTION, FUNCTION, RECURSIVE


class GraphStoreError(RuntimeError):
    """The store cannot be used: not a graph store of this scope, corrupt, or the directory is unsafe."""


def _us(ts: str) -> int:
    d = parse_ts(ts) - _EPOCH
    return (d.days * 86_400 + d.seconds) * 1_000_000 + d.microseconds


def _dt_us(moment: datetime) -> int:
    d = moment.astimezone(timezone.utc) - _EPOCH
    return (d.days * 86_400 + d.seconds) * 1_000_000 + d.microseconds


# ---------------------------------------------------------------------------------------------------- SQL
# Every statement below is a constant. Nothing a caller supplies is ever concatenated into one.
#: ``Node.value`` (additive): the canonical JSON of a node's TypedValue, keyed by the node's **id** (which covers the
#: value). A value can therefore only attach to the node it was written with: a row left behind by a writer that does
#: not know the table (v0.3.18 ``expire`` deletes ``nodes`` rows only) never attaches to a later node with the same
#: ref. A store gains the table on its first valued write; reads of a store without it see no values, so a
#: read-only store still opens. ``STORE_SCHEMA`` does not change.
_NODE_VALUES_TABLE = ("CREATE TABLE IF NOT EXISTS node_values (id TEXT PRIMARY KEY, value_json TEXT NOT NULL) "
                      "WITHOUT ROWID")
_HAS_VALUES_SQL = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'node_values'"
_VALUES_BY_REF_SQL = ("SELECT n.ref, n.id, v.value_json FROM nodes n JOIN node_values v ON v.id = n.id "
                      "WHERE n.ref IN (SELECT value FROM json_each(:refs))")
_VALUED_NODES_SQL = ("SELECT n.id, n.status FROM nodes n JOIN node_values v ON v.id = n.id "
                     "WHERE n.recorded_us > ?")
_ORPHAN_VALUES_SQL = "DELETE FROM node_values WHERE id NOT IN (SELECT id FROM nodes)"
_SCHEMA: Tuple[str, ...] = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID",
    """CREATE TABLE nodes (
        ref TEXT PRIMARY KEY, id TEXT NOT NULL, node_type TEXT NOT NULL, label TEXT NOT NULL,
        recorded_at TEXT NOT NULL, recorded_us INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('active', 'disabled'))) WITHOUT ROWID""",
    "CREATE UNIQUE INDEX ix_nodes_id ON nodes (id)",
    """CREATE TABLE edges (
        id TEXT PRIMARY KEY, relation_type TEXT NOT NULL, src TEXT NOT NULL, dst TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('active', 'disabled')), imported_from TEXT NOT NULL,
        source_id TEXT NOT NULL, source_version TEXT NOT NULL, content_hash TEXT NOT NULL,
        locator TEXT NOT NULL, quote_hash TEXT NOT NULL,
        extractor_kind TEXT NOT NULL, extractor_id TEXT NOT NULL, extractor_version TEXT NOT NULL,
        confidence TEXT NOT NULL, recorded_at TEXT NOT NULL, recorded_us INTEGER NOT NULL,
        valid_from TEXT NOT NULL, valid_to TEXT NOT NULL, valid_from_us INTEGER, valid_to_us INTEGER)""",
    # Covering indexes for the two traversal directions: every column the recursive step reads is in the index.
    """CREATE INDEX ix_edges_out ON edges (src, relation_type, status, dst, id, recorded_us,
                                          valid_from_us, valid_to_us)""",
    """CREATE INDEX ix_edges_in ON edges (dst, relation_type, status, src, id, recorded_us,
                                         valid_from_us, valid_to_us)""",
    "CREATE INDEX ix_edges_source ON edges (source_id, source_version, status, recorded_us)",
    """CREATE TABLE coverage (
        source_id TEXT NOT NULL, source_version TEXT NOT NULL, relation_type TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('complete', 'partial', 'unknown')),
        PRIMARY KEY (source_id, source_version, relation_type)) WITHOUT ROWID""",
    """CREATE TABLE tombstones (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('node', 'edge')), deleted_at TEXT NOT NULL
        ) WITHOUT ROWID""",
    _NODE_VALUES_TABLE,
)

_EDGE_COLUMNS = ("id, relation_type, src, dst, status, imported_from, source_id, source_version, content_hash, "
                 "locator, quote_hash, extractor_kind, extractor_id, extractor_version, confidence, recorded_at, "
                 "valid_from, valid_to")
_NODE_COLUMNS = "ref, node_type, label, recorded_at, status"

#: What makes an edge eligible for a traversal. ``:as_of`` is NULL when no valid-time filter is requested.
_ELIGIBLE = (
    "e.status = 'active' AND e.relation_type IN (SELECT value FROM json_each(:types)) "
    "AND e.recorded_us > :cutoff "
    "AND (:as_of IS NULL OR ((e.valid_from_us IS NULL OR e.valid_from_us <= :as_of) "
    "AND (e.valid_to_us IS NULL OR :as_of < e.valid_to_us)))")
_SYMMETRIC_ONLY = "AND e.relation_type IN (SELECT value FROM json_each(:sym))"


def _live(column: str) -> str:
    """The node at ``column`` is active and not expired."""
    return (f"EXISTS (SELECT 1 FROM nodes n WHERE n.ref = {column} AND n.status = 'active' "
            "AND n.recorded_us > :cutoff)")


# (column the walker stands on, column it moves to, only for symmetric types) per direction
_TERMS: Mapping[Direction, Tuple[Tuple[str, str, bool], ...]] = {
    Direction.OUT: (("src", "dst", False), ("dst", "src", True)),
    Direction.IN: (("dst", "src", False), ("src", "dst", True)),
    Direction.BOTH: (("src", "dst", False), ("dst", "src", False)),
}


def _reach_sql(direction: Direction) -> str:
    """Breadth-first reachability as a recursive CTE. ``UNION`` deduplicates (depth, node, via, edge) rows, so
    a cycle or a dense graph is bounded by edges x depth; ``ORDER BY`` makes the queue a priority queue, so rows
    come out by (depth, node, via, edge) and the first row of a node is its shortest, deterministic path."""
    terms = []
    for stand, move, symmetric_only in _TERMS[direction]:
        terms.append(
            f"SELECT r.depth + 1, e.{move}, e.{stand}, e.id FROM reach r JOIN edges e ON e.{stand} = r.node "
            f"WHERE r.depth < :max_depth AND {_ELIGIBLE} {_SYMMETRIC_ONLY if symmetric_only else ''} "
            f"AND {_live('e.' + move)}")
    return ("WITH RECURSIVE reach (depth, node, via, eid) AS ("
            "SELECT 0, n.ref, NULL, NULL FROM nodes n WHERE n.ref IN (SELECT value FROM json_each(:seeds)) "
            "AND n.status = 'active' AND n.recorded_us > :cutoff "
            "UNION " + " UNION ".join(terms) + " ORDER BY 1, 2, 3, 4) "
            "SELECT depth, node, via, eid FROM reach")


def _beyond_depth_sql(direction: Direction) -> str:
    """Is there an eligible edge from the frontier to a node that was not visited? (the ``max_depth`` cut)"""
    parts = []
    for stand, move, symmetric_only in _TERMS[direction]:
        parts.append(
            f"SELECT 1 FROM edges e WHERE e.{stand} IN (SELECT value FROM json_each(:frontier)) AND {_ELIGIBLE} "
            f"{_SYMMETRIC_ONLY if symmetric_only else ''} AND {_live('e.' + move)} "
            f"AND e.{move} NOT IN (SELECT value FROM json_each(:visited))")
    return " UNION ALL ".join(parts) + " LIMIT 1"


_REACH_SQL = {d: _reach_sql(d) for d in Direction}
_BEYOND_SQL = {d: _beyond_depth_sql(d) for d in Direction}

# The visited set is the OUTER loop and ``+e.dst`` keeps the second IN from becoming an index driver: with two
# IN lists on the same index SQLite would probe the cross product of both lists (|visited|^2 lookups).
_EDGES_AMONG_SQL = (
    f"SELECT {', '.join('e.' + c.strip() for c in _EDGE_COLUMNS.split(','))} "
    "FROM json_each(:visited) v CROSS JOIN edges e ON e.src = v.value "
    f"WHERE +e.dst IN (SELECT value FROM json_each(:visited)) AND {_ELIGIBLE} ORDER BY e.id LIMIT :cap")
_LIVE_SEEDS_SQL = ("SELECT n.ref FROM nodes n WHERE n.ref IN (SELECT value FROM json_each(:seeds)) "
                   "AND n.status = 'active' AND n.recorded_us > :cutoff")
_NODES_BY_REF_SQL = f"SELECT {_NODE_COLUMNS} FROM nodes WHERE ref IN (SELECT value FROM json_each(:refs))"
_SOURCES_SQL = ("SELECT source_id, source_version FROM edges WHERE status = 'active' AND recorded_us > :cutoff "
                "GROUP BY source_id, source_version UNION SELECT source_id, source_version FROM coverage")
_COVERAGE_SQL = ("SELECT source_id, source_version, relation_type, status FROM coverage "
                 "WHERE relation_type IN (SELECT value FROM json_each(:types))")


def sql_templates() -> Dict[str, str]:
    """The constant statements a traversal can run, by name, for review and audit. Nothing is ever appended
    to them: every value is a bound parameter."""
    out = {f"reach.{d.value}": _REACH_SQL[d] for d in Direction}
    out.update({f"beyond_depth.{d.value}": _BEYOND_SQL[d] for d in Direction})
    out.update({"edges_among": _EDGES_AMONG_SQL, "live_seeds": _LIVE_SEEDS_SQL, "nodes_by_ref": _NODES_BY_REF_SQL,
                "sources": _SOURCES_SQL, "coverage": _COVERAGE_SQL})
    return out


# ------------------------------------------------------------------------------------------ row mapping
def _edge_values(e: Edge) -> Tuple[Any, ...]:
    p = e.provenance
    return (e.id, e.relation_type, e.src, e.dst, e.status.value, e.imported_from, p.source_id, p.source_version,
            p.content_hash, p.evidence_span.locator, p.evidence_span.quote_hash, p.extractor.kind.value,
            p.extractor.id, p.extractor.version, p.confidence, p.recorded_at, _us(p.recorded_at), p.valid_from,
            p.valid_to, _us(p.valid_from) if p.valid_from else None, _us(p.valid_to) if p.valid_to else None)


_INSERT_EDGE = ("INSERT INTO edges (id, relation_type, src, dst, status, imported_from, source_id, source_version, "
                "content_hash, locator, quote_hash, extractor_kind, extractor_id, extractor_version, confidence, "
                "recorded_at, recorded_us, valid_from, valid_to, valid_from_us, valid_to_us) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
_INSERT_NODE = ("INSERT INTO nodes (ref, id, node_type, label, recorded_at, recorded_us, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)")


def _edge_from_row(row: Sequence[Any], scope: ScopeRef) -> Edge:
    (_id, rel, src, dst, status, imported, sid, sver, chash, loc, qh, xk, xid, xver, conf, rec, vf, vt) = row
    prov = Provenance(sid, sver, chash, EvidenceSpan(loc, qh), Extractor(xk, xid, xver), conf, rec, scope, vf, vt)
    return Edge(rel, src, dst, prov, ItemStatus(status), imported)


def _node_from_row(row: Sequence[Any], scope: ScopeRef,
                   values: Optional[Mapping[str, Tuple[str, str]]] = None) -> Node:
    ref, node_type, label, rec, status = row
    stored = values.get(ref) if values else None
    if stored is None:
        return Node(ref, node_type, scope, rec, label, ItemStatus(status))
    node_id, raw = stored
    node = Node(ref, node_type, scope, rec, label, ItemStatus(status), TypedValue.from_dict(json.loads(raw)))
    if node.id != node_id:   # a tampered or corrupted value row
        raise GraphStoreError(f"the stored value of node {ref!r} does not match the node's id")
    return node


def _has_values(conn: sqlite3.Connection) -> bool:
    return conn.execute(_HAS_VALUES_SQL).fetchone() is not None


def _values_of(conn: sqlite3.Connection, refs: Iterable[str]) -> Dict[str, Tuple[str, str]]:
    """``ref -> (node id, value JSON)`` for each of ``refs`` that has a value (joined on the node id, never on the ref
    alone)."""
    refs = list(refs)
    if not refs or not _has_values(conn):
        return {}
    return {r: (i, v) for r, i, v in conn.execute(_VALUES_BY_REF_SQL, {"refs": json.dumps(refs)}).fetchall()}


# ---------------------------------------------------------------------------------------------- handles
class _Handle:
    """Per-scope runtime state: the one writer connection, the set of live reader connections, locks."""

    def __init__(self, path: Path, scope: ScopeRef) -> None:
        self.path, self.scope = path, scope
        self.write_lock = threading.RLock()
        self.cv = threading.Condition(threading.Lock())
        self.readers: Set[sqlite3.Connection] = set()
        self.writer: Optional[sqlite3.Connection] = None
        self.closed = False
        self.verified = False
        self.retention: Optional[Retention] = None
        self.snapshot_cache: Optional[Tuple[int, str]] = None

    def shutdown(self) -> None:
        """Stop new readers, interrupt and wait for running ones, close the writer."""
        with self.cv:
            self.closed = True
            for r in list(self.readers):
                try:
                    r.interrupt()
                except sqlite3.Error:
                    pass
            deadline = time.monotonic() + 10.0
            while self.readers and time.monotonic() < deadline:
                self.cv.wait(timeout=0.05)
            stuck = list(self.readers)
        for r in stuck:                      # a reader that ignored the interrupt: close it under its feet
            try:
                r.close()
            except sqlite3.Error:
                pass
        with self.write_lock:
            if self.writer is not None:
                try:
                    self.writer.close()
                except sqlite3.Error:
                    pass
                self.writer = None


class _Plan:
    def __init__(self) -> None:
        self.nodes: Dict[str, Node] = {}
        self.edges: Dict[str, Edge] = {}
        self.nodes_unchanged = 0
        self.edges_unchanged = 0
        self.coverage_changed = 0
        self.rejected: List[Tuple[str, str]] = []


class _Transaction:
    """Stages writes in memory; ``commit`` applies them in one ``BEGIN IMMEDIATE`` transaction."""

    def __init__(self, provider: "SqliteGraphProvider", scope: GraphScope) -> None:
        self._p, self._scope = provider, scope
        self._nodes: List[Node] = []
        self._edges: List[Edge] = []
        self._coverage: List[CoverageRecord] = []
        self._open = True

    def _check(self) -> None:
        if not self._open:
            raise TransactionError("the transaction has ended")

    def upsert_nodes(self, nodes: Iterable[Node]) -> None:
        self._check()
        staged = []
        for n in nodes:
            if not isinstance(n, Node):
                raise GraphContractError("upsert_nodes takes Node values")
            if n.scope != self._scope.ref:
                raise ScopeError("a node belongs to a different scope than the transaction")
            staged.append(n)
        self._nodes.extend(staged)

    def upsert_edges(self, edges: Iterable[Edge]) -> None:
        self._check()
        staged = []
        for e in edges:
            if not isinstance(e, Edge):
                raise ProvenanceError("upsert_edges takes Edge values, and every Edge carries provenance")
            if e.provenance.scope != self._scope.ref:
                raise ScopeError("an edge's provenance names a different scope than the transaction")
            if e.imported_from and e.status is ItemStatus.ACTIVE:
                raise GraphContractError("an imported claim cannot be written active; import it and review it")
            if e.status is ItemStatus.ACTIVE and not traversable(e):
                raise GraphContractError("a model-extracted edge is never active by itself: a person's confirmed "
                                         "relationship is written as the confirming person's edge")
            staged.append(self._p._vocab.normalize_edge(e))
        self._edges.extend(staged)

    def record_coverage(self, records: Iterable[CoverageRecord]) -> None:
        self._check()
        staged = []
        for r in records:
            if not isinstance(r, CoverageRecord):
                raise GraphContractError("record_coverage takes CoverageRecord values")
            staged.append(replace(r, relation_type=self._p._vocab.resolve(r.relation_type).name))
        self._coverage.extend(staged)

    def commit(self) -> CommitResult:
        self._check()
        self._open = False
        nodes, edges, coverage = self._nodes, self._edges, self._coverage
        self._nodes, self._edges, self._coverage = [], [], []
        return self._p._commit(self._scope, nodes, edges, coverage)

    def rollback(self) -> None:
        self._open = False
        self._nodes, self._edges, self._coverage = [], [], []

    def __enter__(self) -> "_Transaction":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Optional[bool]:
        if self._open:
            self.rollback()
        return None


# -------------------------------------------------------------------------------------------- the provider
class SqliteGraphProvider:
    """A durable graph store: one SQLite file per scope under ``directory``.

    ``directory`` is created ``0700`` if absent; an existing directory is tightened to ``0700`` when this
    process owns it and refused otherwise. Databases are created ``0600`` (SQLite gives the ``-wal`` and ``-shm``
    files the same mode). ``clock`` and ``monotonic`` are injectable so retention and timeouts can be tested.
    """

    provider_id = "sqlite"

    def __init__(self, directory: "str | os.PathLike[str]", *, vocabulary: Optional[Vocabulary] = None,
                 clock: Optional[Clock] = None, monotonic: Optional[Callable[[], float]] = None,
                 queries: Optional[Iterable[NamedQuerySpec]] = None, busy_timeout_ms: int = 5_000) -> None:
        if sqlite3.sqlite_version_info < _MIN_SQLITE:
            raise GraphStoreError(f"SQLite {'.'.join(map(str, _MIN_SQLITE))} or newer is required "
                                  f"(found {sqlite3.sqlite_version})")
        self._probe_json()
        self._vocab = vocabulary or Vocabulary.core()
        self._clock: Clock = clock or (lambda: datetime.now(timezone.utc))
        self._mono = monotonic or _monotonic
        self._busy_ms = int(busy_timeout_ms)
        self._dir = self._prepare_directory(Path(directory))
        self._admin = threading.RLock()
        self._handles: Dict[str, _Handle] = {}
        self._queries: Dict[str, NamedQuerySpec] = {}
        for q in (default_named_queries() if queries is None else queries):
            self.register_named_query(q)
        #: Test seam, called inside the write transaction after every statement and before ``COMMIT``.
        self._commit_hook: Optional[Callable[[], None]] = None

    # ------------------------------------------------------------------ setup
    @staticmethod
    def _probe_json() -> None:
        probe = sqlite3.connect(":memory:")
        try:
            probe.execute("SELECT value FROM json_each('[1]')").fetchall()
        except sqlite3.Error as exc:           # pragma: no cover - SQLite built without JSON1
            raise GraphStoreError("this SQLite build has no JSON1 functions") from exc
        finally:
            probe.close()

    @staticmethod
    def _prepare_directory(path: Path) -> Path:
        path = path.expanduser()
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name == "posix":
            st = path.stat()
            if st.st_uid != os.getuid():
                raise GraphStoreError(f"the graph directory {path} is not owned by this user")
            if stat.S_IMODE(st.st_mode) & 0o077:
                os.chmod(path, 0o700)
        return path.resolve()

    @property
    def directory(self) -> Path:
        return self._dir

    def vocabulary(self) -> Vocabulary:
        return self._vocab

    def register_named_query(self, spec: NamedQuerySpec) -> None:
        """Add a declarative query (not part of the port). Its relation types are validated against the
        vocabulary; its direction selects one of the constant statements, so no statement text is involved."""
        spec = replace(spec, relation_types=tuple(self._vocab.resolve(t).name for t in spec.relation_types))
        self._queries[spec.name] = spec

    def named_queries(self) -> Tuple[NamedQuerySpec, ...]:
        return tuple(self._queries[k] for k in sorted(self._queries))

    # ------------------------------------------------------------------ files and connections
    def _prefix(self, scope: "GraphScope | ScopeRef") -> str:
        return "scope-" + scope.key().split(":", 1)[1]

    def _path(self, scope: "GraphScope | ScopeRef") -> Path:
        return self._dir / (self._prefix(scope) + ".graph.sqlite")

    def _connect(self, path: Path, *, readonly: bool) -> sqlite3.Connection:
        uri = path.as_uri() + ("?mode=ro" if readonly else "?mode=rw")
        try:
            conn = sqlite3.connect(uri, uri=True, isolation_level=None, check_same_thread=False,
                                   timeout=self._busy_ms / 1000.0)
        except sqlite3.OperationalError as exc:
            raise ScopeNotFound("the scope is not open on this provider (never opened, or dropped)") from exc
        try:
            conn.execute(f"PRAGMA busy_timeout = {int(self._busy_ms)}")
            conn.execute("PRAGMA temp_store = MEMORY")          # no temp file can hold graph content
            conn.execute("PRAGMA trusted_schema = OFF")
            conn.execute("PRAGMA mmap_size = 0")
            if readonly:
                conn.execute("PRAGMA query_only = ON")
                conn.set_authorizer(lambda action, *_: _AUTH_OK if action in _AUTH_READ_ACTIONS else _AUTH_DENY)
            else:
                conn.execute("PRAGMA synchronous = FULL")
                conn.execute("PRAGMA fullfsync = ON")
                conn.execute("PRAGMA checkpoint_fullfsync = ON")
                conn.execute("PRAGMA secure_delete = ON")
        except sqlite3.DatabaseError:
            conn.close()
            raise
        return conn

    def _init_store(self, path: Path, scope: GraphScope) -> bool:
        """Create (or finish creating) the store file. Returns True if this call created the file."""
        created = False
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            created = True
        except FileExistsError:
            pass
        conn = self._connect(path, readonly=False)
        try:
            mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if str(mode).lower() != "wal":
                raise GraphStoreError(f"the store could not enter WAL mode (got {mode!r})")
            conn.execute("BEGIN IMMEDIATE")
            try:
                have = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'").fetchone()
                if have is None:
                    for stmt in _SCHEMA:
                        conn.execute(stmt)
                    retention = json.dumps(scope.retention.to_dict(), sort_keys=True) if scope.retention else ""
                    conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", [
                        ("schema", STORE_SCHEMA), ("scope", json.dumps(scope.ref.to_dict(), sort_keys=True)),
                        ("retention", retention), ("rev", "0"), ("created_at", format_ts(self._clock()))])
                conn.execute("COMMIT")
            except BaseException:
                self._rollback(conn)
                raise
        finally:
            conn.close()
        if os.name == "posix":
            os.chmod(path, 0o600)
        return created

    @staticmethod
    def _rollback(conn: sqlite3.Connection) -> None:
        try:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass

    def _verify(self, handle: _Handle) -> None:
        """Check, once per handle, that the file is a graph store of exactly this scope."""
        if handle.verified:
            return
        conn = self._connect(handle.path, readonly=True)
        try:
            try:
                meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            except sqlite3.DatabaseError as exc:
                raise ScopeNotFound("the scope is not open on this provider (never opened, or dropped)") from exc
        finally:
            conn.close()
        if meta.get("schema") != STORE_SCHEMA:
            raise GraphStoreError(f"{handle.path.name} is not a {STORE_SCHEMA} store")
        if json.loads(meta["scope"]) != handle.scope.to_dict():
            raise GraphStoreError("the store belongs to a different scope than its file name says")
        r = meta.get("retention", "")
        handle.retention = Retention(**json.loads(r)) if r else None
        handle.verified = True

    def _handle(self, scope: GraphScope) -> _Handle:
        path = self._path(scope)
        with self._admin:
            h = self._handles.get(scope.key())
            if h is not None and (h.closed or not path.exists()):
                self._handles.pop(scope.key(), None)
                h.shutdown()
                h = None
            if h is None:
                if not path.exists():
                    raise ScopeNotFound("the scope is not open on this provider (never opened, or dropped)")
                h = _Handle(path, scope.ref)
                self._handles[scope.key()] = h
        self._verify(h)
        return h

    @contextmanager
    def _reading(self, scope: GraphScope) -> Iterator[Tuple[_Handle, sqlite3.Connection]]:
        """A read-only connection inside one read transaction: everything read through it is one snapshot."""
        h = self._handle(scope)
        conn = self._connect(h.path, readonly=True)
        with h.cv:
            if h.closed:
                conn.close()
                raise ScopeNotFound("the scope is not open on this provider (never opened, or dropped)")
            h.readers.add(conn)
        try:
            conn.execute("BEGIN")
            yield h, conn
        except sqlite3.OperationalError as exc:
            if h.closed:
                raise ScopeNotFound("the scope was dropped while it was being read") from exc
            raise
        finally:
            self._rollback(conn)
            with h.cv:
                h.readers.discard(conn)
                h.cv.notify_all()
            try:
                conn.close()
            except sqlite3.Error:
                pass

    @contextmanager
    def _writing(self, scope: GraphScope) -> Iterator[Tuple[_Handle, sqlite3.Connection]]:
        h = self._handle(scope)
        with h.write_lock:
            if h.closed:
                raise ScopeNotFound("the scope is not open on this provider (never opened, or dropped)")
            if h.writer is None:
                h.writer = self._connect(h.path, readonly=False)
            yield h, h.writer

    def close(self) -> None:
        """Close every connection this provider holds. The stores stay on disk."""
        with self._admin:
            handles, self._handles = list(self._handles.values()), {}
        for h in handles:
            h.shutdown()

    def __enter__(self) -> "SqliteGraphProvider":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ time and retention helpers
    def _cutoff(self, h: _Handle, now: datetime) -> int:
        r = h.retention
        return _NO_CUTOFF if r is None else _dt_us(now) - r.period_seconds * 1_000_000

    @staticmethod
    def _rev(conn: sqlite3.Connection) -> int:
        return int(conn.execute("SELECT value FROM meta WHERE key = 'rev'").fetchone()[0])

    @staticmethod
    def _bump(conn: sqlite3.Connection) -> None:
        conn.execute("UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'rev'")

    # ------------------------------------------------------------------ scopes
    def open_scope(self, scope: GraphScope) -> ScopeInfo:
        path = self._path(scope)
        with self._admin:
            existed = path.exists()
            created = self._init_store(path, scope)
            h = self._handles.get(scope.key())
            if h is None or h.closed:
                h = _Handle(path, scope.ref)
                self._handles[scope.key()] = h
            self._verify(h)
            if h.retention != scope.retention:
                if created:           # pragma: no cover - we just wrote it
                    raise GraphStoreError("a freshly created store disagrees with its scope")
                raise ScopeError("the scope is already open with a different retention")
            return ScopeInfo(scope.ref, created and not existed, scope.retention)

    def stats(self, scope: GraphScope) -> ScopeStats:
        try:
            with self._reading(scope) as (h, conn):
                cutoff = self._cutoff(h, self._clock())
                n = conn.execute("SELECT COALESCE(SUM(status = 'active'), 0), COALESCE(SUM(status = 'disabled'), 0) "
                                 "FROM nodes WHERE recorded_us > ?", (cutoff,)).fetchone()
                e = conn.execute("SELECT COALESCE(SUM(status = 'active'), 0), COALESCE(SUM(status = 'disabled'), 0) "
                                 "FROM edges WHERE recorded_us > ?", (cutoff,)).fetchone()
                cov = conn.execute("SELECT COUNT(*) FROM coverage").fetchone()[0]
                tomb = conn.execute("SELECT COUNT(*) FROM tombstones").fetchone()[0]
                return ScopeStats(True, n[0], n[1], e[0], e[1], cov, tomb)
        except ScopeNotFound:
            return ScopeStats(False)

    def drop(self, scope: GraphScope) -> DeletionResult:
        """Revocation. Close every connection, delete the database and its ``-wal``/``-shm``/``-journal``, and
        verify that no file of the scope remains. ``shared`` is never returned: a store is never shared
        between scopes. ``drop_failed`` says why the scope could not be removed."""
        path, prefix = self._path(scope), self._prefix(scope)
        with self._admin:
            h = self._handles.pop(scope.key(), None)
            if h is not None:
                h.shutdown()
            present = [p for p in self._dir.iterdir() if p.name.startswith(prefix)]
            if not present:
                return DeletionResult(scope.ref, DropStatus.NONE)
            nodes = edges = cov = 0
            if path.exists():
                try:
                    probe = self._connect(path, readonly=True)
                    try:
                        nodes = probe.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
                        edges = probe.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
                        cov = probe.execute("SELECT COUNT(*) FROM coverage").fetchone()[0]
                    finally:
                        probe.close()
                except (sqlite3.Error, ScopeNotFound):
                    pass                      # an unreadable store is still deleted; the counts are just unknown
            errors: List[str] = []
            for suffix in ("-wal", "-shm", "-journal", ""):
                target = Path(str(path) + suffix)
                try:
                    target.unlink()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    errors.append(f"{target.name}: {exc.strerror or exc}")
            self._fsync_directory()
            remnants = sorted(p.name for p in self._dir.iterdir() if p.name.startswith(prefix))
            if errors or remnants:
                why = "; ".join(errors) if errors else f"files remain after deletion: {', '.join(remnants)}"
                return DeletionResult(scope.ref, DropStatus.DROP_FAILED, nodes, edges, cov, reason=why)
            return DeletionResult(scope.ref, DropStatus.DROPPED, nodes, edges, cov)

    def _fsync_directory(self) -> None:
        if os.name != "posix":
            return
        try:
            fd = os.open(self._dir, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:                        # pragma: no cover - not all filesystems allow it
            pass

    def remnants(self, scope: GraphScope) -> Tuple[str, ...]:
        """Names of files in the store directory that belong to ``scope`` (empty after a successful drop)."""
        prefix = self._prefix(scope)
        return tuple(sorted(p.name for p in self._dir.iterdir() if p.name.startswith(prefix)))

    # ------------------------------------------------------------------ retention
    def expire(self, scope: GraphScope) -> DeletionResult:
        try:
            ctx = self._writing(scope)
            with ctx as (h, conn):
                if h.retention is None:
                    return DeletionResult(scope.ref, DropStatus.NONE)
                now = self._clock()
                cutoff, stamp = self._cutoff(h, now), format_ts(now)
                tombstone = h.retention.deletion is DeletionSemantics.TOMBSTONE
                conn.execute("BEGIN IMMEDIATE")
                try:
                    dead_nodes = conn.execute("SELECT ref, id FROM nodes WHERE recorded_us <= ?", (cutoff,)).fetchall()
                    dead_edges = [r[0] for r in conn.execute(
                        "SELECT id FROM edges WHERE recorded_us <= :c OR src IN (SELECT ref FROM nodes WHERE "
                        "recorded_us <= :c) OR dst IN (SELECT ref FROM nodes WHERE recorded_us <= :c)",
                        {"c": cutoff}).fetchall()]
                    kept = 0
                    if tombstone:
                        conn.executemany("INSERT OR REPLACE INTO tombstones (id, kind, deleted_at) VALUES (?, 'edge', ?)",
                                         [(i, stamp) for i in dead_edges])
                        conn.executemany("INSERT OR REPLACE INTO tombstones (id, kind, deleted_at) VALUES (?, 'node', ?)",
                                         [(nid, stamp) for _, nid in dead_nodes])
                        kept = len(dead_edges) + len(dead_nodes)
                    conn.executemany("DELETE FROM edges WHERE id = ?", [(i,) for i in dead_edges])
                    conn.executemany("DELETE FROM nodes WHERE ref = ?", [(r,) for r, _ in dead_nodes])
                    if _has_values(conn):
                        conn.executemany("DELETE FROM node_values WHERE id = ?", [(i,) for _, i in dead_nodes])
                    if dead_nodes or dead_edges:
                        self._bump(conn)
                    conn.execute("COMMIT")
                except BaseException:
                    self._rollback(conn)
                    raise
                if dead_nodes or dead_edges:
                    try:   # best effort: do not leave the removed rows in the write-ahead log
                        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                    except sqlite3.Error:
                        pass
                status = DropStatus.DROPPED if (dead_nodes or dead_edges) else DropStatus.NONE
                return DeletionResult(scope.ref, status, len(dead_nodes), len(dead_edges), 0, kept)
        except ScopeNotFound:
            return DeletionResult(scope.ref, DropStatus.NONE)

    # ------------------------------------------------------------------ writes
    def begin(self, scope: GraphScope) -> _Transaction:
        self._handle(scope)
        return _Transaction(self, scope)

    def _apply(self, conn: sqlite3.Connection, nodes: Sequence[Node], edges: Sequence[Edge],
               coverage: Sequence[CoverageRecord]) -> _Plan:
        """Validate a batch against the stored graph without changing it (same rules as the reference)."""
        plan = _Plan()
        for n in nodes:
            row = conn.execute("SELECT node_type, id FROM nodes WHERE ref = ?", (n.ref,)).fetchone()
            if row is None and n.ref in plan.nodes:
                row = (plan.nodes[n.ref].node_type, plan.nodes[n.ref].id)
            have_type = row[0] if row else None
            if have_type is None:
                plan.nodes[n.ref] = n
            elif have_type != n.node_type:
                plan.rejected.append((n.id, f"node {n.ref!r} already exists with type {have_type!r}"))
            elif row[1] != n.id:
                plan.rejected.append((n.id, f"node {n.ref!r} already exists with a different value"))
            else:
                plan.nodes_unchanged += 1

        def known(ref: str) -> bool:
            return ref in plan.nodes or conn.execute("SELECT 1 FROM nodes WHERE ref = ?", (ref,)).fetchone() is not None

        for e in edges:
            eid = e.id
            if eid in plan.edges or conn.execute("SELECT 1 FROM edges WHERE id = ?", (eid,)).fetchone():
                plan.edges_unchanged += 1
            elif not known(e.src) or not known(e.dst):
                plan.rejected.append((eid, "an endpoint is not a node of this scope"))
            else:
                plan.edges[eid] = e
        for c in coverage:
            row = conn.execute("SELECT status FROM coverage WHERE source_id = ? AND source_version = ? "
                               "AND relation_type = ?", c.key).fetchone()
            if row is None or row[0] != c.status.value:
                plan.coverage_changed += 1
        return plan

    @staticmethod
    def _persist(conn: sqlite3.Connection, plan: _Plan, coverage: Sequence[CoverageRecord]) -> None:
        conn.executemany(_INSERT_NODE, [(n.ref, n.id, n.node_type, n.label, n.recorded_at, _us(n.recorded_at),
                                         n.status.value) for n in plan.nodes.values()])
        valued = [(n.id, canonical_json(n.value.to_dict())) for n in plan.nodes.values() if n.value is not None]
        if valued or _has_values(conn):
            conn.execute(_NODE_VALUES_TABLE)
            conn.execute(_ORPHAN_VALUES_SQL)
            # keyed by node id, and an id covers its value: a row already there holds this very value
            conn.executemany("INSERT OR REPLACE INTO node_values (id, value_json) VALUES (?, ?)", valued)
        conn.executemany(_INSERT_EDGE, [_edge_values(e) for e in plan.edges.values()])
        conn.executemany(
            "INSERT INTO coverage (source_id, source_version, relation_type, status) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (source_id, source_version, relation_type) DO UPDATE SET status = excluded.status",
            [(c.source_id, c.source_version, c.relation_type, c.status.value) for c in coverage])

    def _commit(self, scope: GraphScope, nodes: List[Node], edges: List[Edge],
                coverage: List[CoverageRecord]) -> CommitResult:
        with self._writing(scope) as (h, conn):
            conn.execute("BEGIN IMMEDIATE")
            try:
                plan = self._apply(conn, nodes, edges, coverage)
                if plan.rejected:
                    raise TransactionError("commit refused, nothing was written: "
                                           + "; ".join(f"{i[:19]}...: {why}" for i, why in plan.rejected))
                self._persist(conn, plan, coverage)
                if plan.nodes or plan.edges or plan.coverage_changed:
                    self._bump(conn)
                snap = self._snapshot(h, conn, self._clock(), cacheable=False)
                if self._commit_hook is not None:
                    self._commit_hook()
                conn.execute("COMMIT")
            except BaseException:
                self._rollback(conn)
                raise
            return CommitResult(len(plan.nodes), plan.nodes_unchanged, len(plan.edges), plan.edges_unchanged,
                                plan.coverage_changed, snap)

    def activate(self, scope: GraphScope, ids: Sequence[str], *, reason: str) -> ActivationResult:
        req_str(reason, "reason", max_len=1000)
        with self._writing(scope) as (h, conn):
            conn.execute("BEGIN IMMEDIATE")
            try:
                done: List[str] = []
                already: List[str] = []
                unknown: List[str] = []
                for i in ids:
                    e = conn.execute("SELECT status, src, dst, extractor_kind FROM edges WHERE id = ?", (i,)).fetchone()
                    if e is not None:
                        if e[0] == "active":
                            already.append(i)
                            continue
                        if e[3] == ExtractorKind.MODEL.value:
                            raise GraphContractError("a model-extracted edge is never activated by review alone")
                        conn.execute("UPDATE edges SET status = 'active' WHERE id = ?", (i,))
                        conn.executemany("UPDATE nodes SET status = 'active' WHERE ref = ?", [(e[1],), (e[2],)])
                        done.append(i)
                        continue
                    n = conn.execute("SELECT status FROM nodes WHERE id = ?", (i,)).fetchone()
                    if n is None:
                        unknown.append(i)
                    elif n[0] == "active":
                        already.append(i)
                    else:
                        conn.execute("UPDATE nodes SET status = 'active' WHERE id = ?", (i,))
                        done.append(i)
                if done:
                    self._bump(conn)
                snap = self._snapshot(h, conn, self._clock(), cacheable=False)
                conn.execute("COMMIT")
            except BaseException:
                self._rollback(conn)
                raise
            return ActivationResult(tuple(done), tuple(already), tuple(unknown), snap)

    # ------------------------------------------------------------------ reads
    def get_edge(self, scope: GraphScope, edge_id: str) -> Optional[Edge]:
        with self._reading(scope) as (h, conn):
            cutoff = self._cutoff(h, self._clock())
            row = conn.execute(f"SELECT {_EDGE_COLUMNS} FROM edges WHERE id = ? AND recorded_us > ?",
                               (edge_id, cutoff)).fetchone()
            return None if row is None else _edge_from_row(row, h.scope)

    def get_node(self, scope: GraphScope, ref: str) -> Optional[Node]:
        with self._reading(scope) as (h, conn):
            cutoff = self._cutoff(h, self._clock())
            row = conn.execute(f"SELECT {_NODE_COLUMNS} FROM nodes WHERE ref = ? AND recorded_us > ?",
                               (ref, cutoff)).fetchone()
            return None if row is None else _node_from_row(row, h.scope, _values_of(conn, [ref]))

    def _snapshot(self, h: _Handle, conn: sqlite3.Connection, now: datetime, *, cacheable: bool = True) -> str:
        """The contract's snapshot id (``compute_snapshot_id``) of what ``conn`` sees. Cached by the store
        revision for scopes without retention (their live set cannot change with the clock)."""
        cutoff = self._cutoff(h, now)
        use_cache = cacheable and h.retention is None
        rev = self._rev(conn) if use_cache else -1
        cached = h.snapshot_cache
        if use_cache and cached is not None and cached[0] == rev:
            return cached[1]
        edges = sorted([i, s] for i, s in conn.execute("SELECT id, status FROM edges WHERE recorded_us > ?", (cutoff,)))
        cov = sorted([a, b, c, d] for a, b, c, d in conn.execute(
            "SELECT source_id, source_version, relation_type, status FROM coverage"))
        values = sorted([i, s] for i, s in conn.execute(_VALUED_NODES_SQL, (cutoff,))) if _has_values(conn) else []
        snap = content_hash({"schema": SNAPSHOT_SCHEMA, "scope": h.scope.canonical_form(), "edges": edges,
                             "coverage": cov, "values": values or None})
        if use_cache:
            h.snapshot_cache = (rev, snap)
        return snap

    def snapshot_id(self, scope: GraphScope) -> str:
        with self._reading(scope) as (h, conn):
            return self._snapshot(h, conn, self._clock())

    # ------------------------------------------------------------------ traversal
    def traverse(self, scope: GraphScope, request: TraversalRequest) -> TraversalResult:
        with self._reading(scope) as (h, conn):
            return self._traverse(h, conn, request)

    def _traverse(self, h: _Handle, conn: sqlite3.Connection, req: TraversalRequest) -> TraversalResult:
        started = self._mono()
        now = self._clock()
        types: Dict[str, Any] = {}
        for t in req.relation_types:
            d = self._vocab.resolve(t)
            types[d.name] = d
        clamped = [n for n, asked, cap in (("max_depth", req.max_depth, MAX_DEPTH_HARD_CAP),
                                           ("max_nodes", req.max_nodes, MAX_NODES_HARD_CAP),
                                           ("timeout_ms", req.timeout_ms, MAX_TIMEOUT_MS_HARD_CAP)) if asked > cap]
        eff = EffectiveBounds(min(req.max_depth, MAX_DEPTH_HARD_CAP), min(req.max_nodes, MAX_NODES_HARD_CAP),
                              min(req.timeout_ms, MAX_TIMEOUT_MS_HARD_CAP))
        deadline = started + eff.timeout_ms / 1000.0
        cutoff = self._cutoff(h, now)
        base: Dict[str, Any] = {
            "types": json.dumps(sorted(types)),
            "sym": json.dumps(sorted(n for n, d in types.items() if d.symmetric)),
            "cutoff": cutoff, "as_of": _us(req.as_of) if req.as_of else None,
        }
        reasons: Set[TruncationReason] = set()
        scope_ref = h.scope

        live_seeds = {r[0] for r in conn.execute(_LIVE_SEEDS_SQL, {"seeds": json.dumps(list(req.seeds)),
                                                                   "cutoff": cutoff})}
        unresolved = [s for s in req.seeds if s not in live_seeds]

        # ---- phase 1: the bounded recursive CTE, consumed lazily. Every cut stops the consumption.
        tripped = {"flag": False}

        def on_progress() -> int:
            if self._mono() >= deadline:
                tripped["flag"] = True
                return 1
            return 0

        admitted: Dict[str, Tuple[int, str, Tuple[str, ...]]] = {}
        order: List[str] = []
        spent = rows = 0
        if live_seeds:
            conn.set_progress_handler(on_progress, 1000)
            cur = None
            try:
                cur = conn.execute(_REACH_SQL[req.direction], {**base, "seeds": json.dumps(sorted(live_seeds)),
                                                               "max_depth": eff.max_depth})
                for depth, node, via, eid in cur:
                    if self._mono() >= deadline:
                        reasons.add(TruncationReason.TIMEOUT)
                        break
                    rows += 1
                    if rows > ROW_WORK_CAP:
                        reasons.add(TruncationReason.MAX_EDGES)
                        break
                    if node in admitted:
                        continue
                    if len(admitted) >= eff.max_nodes:
                        reasons.add(TruncationReason.MAX_NODES)
                        break
                    if req.token_budget is not None:
                        cost = self._node_tokens(conn, scope_ref, node)
                        if spent + cost > req.token_budget:
                            reasons.add(TruncationReason.TOKEN_BUDGET)
                            break
                        spent += cost
                    if depth == 0:
                        admitted[node] = (0, node, ())
                    else:
                        _, seed, path = admitted[via]
                        admitted[node] = (depth, seed, path + (eid,))
                    order.append(node)
            except sqlite3.OperationalError:
                if not tripped["flag"]:
                    raise
                reasons.add(TruncationReason.TIMEOUT)
            finally:
                if cur is not None:
                    cur.close()
                conn.set_progress_handler(None, 0)

        # ---- phase 2: what the CTE cannot say. Guarded by the real clock so a runaway scan is interruptible.
        guard = {"until": time.monotonic() + max(1.0, eff.timeout_ms / 1000.0)}
        conn.set_progress_handler(lambda: 1 if time.monotonic() >= guard["until"] else 0, 1000)
        edges: List[Edge] = []
        coverage: Tuple[CoverageRecord, ...] = ()
        try:
            visited_json = json.dumps(order)
            frontier = [r for r in order if admitted[r][0] == eff.max_depth]
            if frontier and TruncationReason.TIMEOUT not in reasons:
                beyond = conn.execute(_BEYOND_SQL[req.direction], {**base, "frontier": json.dumps(frontier),
                                                                   "visited": visited_json}).fetchone()
                if beyond is not None:
                    reasons.add(TruncationReason.MAX_DEPTH)
            if order:
                rows_e = conn.execute(_EDGES_AMONG_SQL, {**base, "visited": visited_json,
                                                         "cap": MAX_EDGES_HARD_CAP + 1}).fetchall()
                if len(rows_e) > MAX_EDGES_HARD_CAP:
                    rows_e = rows_e[:MAX_EDGES_HARD_CAP]
                    reasons.add(TruncationReason.MAX_EDGES)
                edges = [_edge_from_row(r, scope_ref) for r in rows_e]
            node_rows = {r[0]: r for r in conn.execute(_NODES_BY_REF_SQL, {"refs": visited_json})}
            node_values = _values_of(conn, order)
            nodes = tuple(_node_from_row(node_rows[r], scope_ref, node_values) for r in order)
            sources = sorted(conn.execute(_SOURCES_SQL, {"cutoff": cutoff}).fetchall())
            recorded = {(a, b, c): CoverageStatus(d) for a, b, c, d in conn.execute(
                _COVERAGE_SQL, {"types": base["types"]})}
            coverage = tuple(CoverageRecord(sid, ver, t, recorded.get((sid, ver, t), CoverageStatus.UNKNOWN))
                             for sid, ver in sources for t in sorted(types))
            snapshot = self._snapshot(h, conn, now)
        except sqlite3.OperationalError as exc:
            if time.monotonic() < guard["until"]:
                raise
            raise GraphStoreError("a traversal's result assembly was interrupted by the store's own time guard"
                                  ) from exc
        finally:
            conn.set_progress_handler(None, 0)

        return TraversalResult(
            scope=scope_ref, snapshot_id=snapshot,
            hits=tuple(GraphHit(r, admitted[r][1], admitted[r][0], admitted[r][2]) for r in order),
            nodes=nodes, edges=tuple(edges), truncation_reasons=tuple(reasons),
            completeness=Completeness(coverage, not reasons, tuple(unresolved)),
            effective=eff, clamped=tuple(clamped))

    @staticmethod
    def _node_tokens(conn: sqlite3.Connection, scope: ScopeRef, ref: str) -> int:
        row = conn.execute("SELECT node_type, label, recorded_at FROM nodes WHERE ref = ?", (ref,)).fetchone()
        stored = _values_of(conn, [ref]).get(ref)
        value = TypedValue.from_dict(json.loads(stored[1])) if stored is not None else None
        return estimate_node_tokens(Node(ref, row[0], scope, row[2], row[1], value=value))

    def run_named_query(self, scope: GraphScope, name: str, params: Mapping[str, Any]) -> TraversalResult:
        spec = self._queries.get(name) if isinstance(name, str) else None
        if spec is None:
            raise UnknownNamedQuery(f"no named query {name!r}; registered: {sorted(self._queries)}")
        request = spec.bind(params)
        result = self.traverse(scope, request)
        return replace(result, query_name=spec.name, parameters_digest=parameters_digest(spec.validate_params(params)))

    def explain(self, scope: GraphScope, hit: GraphHit) -> Explanation:
        with self._reading(scope) as (h, conn):
            cutoff = self._cutoff(h, self._clock())
            here, steps = hit.seed, []
            for eid in hit.path:
                row = conn.execute(f"SELECT {_EDGE_COLUMNS} FROM edges WHERE id = ? AND recorded_us > ? "
                                   "AND status = 'active'", (eid, cutoff)).fetchone()
                if row is None:
                    raise ExplainError(f"edge {eid} is no longer in the graph")
                e = _edge_from_row(row, h.scope)
                if e.id != eid or e.src != here and e.dst != here:
                    raise ExplainError("the edge chain is not connected")
                nxt = e.dst if e.src == here else e.src
                steps.append(ExplainStep(e, here, nxt))
                here = nxt
            if here != hit.node_ref:
                raise ExplainError("the edge chain does not end at the hit")
            return Explanation(hit, tuple(steps))

    # ------------------------------------------------------------------ portability
    def export_pack(self, scope: GraphScope) -> GraphPack:
        with self._reading(scope) as (h, conn):
            now = self._clock()
            cutoff = self._cutoff(h, now)
            rows = conn.execute(
                f"SELECT {_NODE_COLUMNS} FROM nodes WHERE status = 'active' AND recorded_us > ?", (cutoff,)).fetchall()
            node_values = _values_of(conn, [r[0] for r in rows])
            nodes = tuple(_node_from_row(r, h.scope, node_values) for r in rows)
            edges = tuple(_edge_from_row(r, h.scope) for r in conn.execute(
                f"SELECT {_EDGE_COLUMNS} FROM edges WHERE status = 'active' AND recorded_us > ?", (cutoff,)))
            return GraphPack.build(scope.ref, nodes, edges, snapshot_id=self._snapshot(h, conn, now))

    def import_pack(self, scope: GraphScope, pack: GraphPack) -> ImportResult:
        p_nodes, p_edges = pack.verify()
        if pack.scope.kind is not scope.kind:
            raise PackError("a pack of one scope kind cannot be imported into another")
        with self._writing(scope) as (h, conn):
            stamp = format_ts(self._clock())
            nodes = [Node(n.ref, n.node_type, scope.ref, stamp, n.label, ItemStatus.DISABLED, n.value)
                     for n in p_nodes]
            edges: List[Edge] = []
            rejected: List[Tuple[str, str]] = []
            for e in p_edges:
                try:
                    prov = replace(e.provenance, scope=scope.ref, recorded_at=stamp)
                    edges.append(self._vocab.normalize_edge(
                        Edge(e.relation_type, e.src, e.dst, prov, ItemStatus.DISABLED, pack.digest)))
                except UndeclaredRelationType as exc:
                    rejected.append((e.id, str(exc)))
            conn.execute("BEGIN IMMEDIATE")
            try:
                plan = self._apply(conn, nodes, edges, ())
                self._persist(conn, plan, ())
                if plan.nodes or plan.edges:
                    self._bump(conn)
                snap = self._snapshot(h, conn, self._clock(), cacheable=False)
                conn.execute("COMMIT")
            except BaseException:
                self._rollback(conn)
                raise
            bad = dict(plan.rejected)
            return ImportResult(pack.digest, len(plan.nodes), len(plan.edges),
                                plan.nodes_unchanged + plan.edges_unchanged, tuple(rejected + plan.rejected), snap,
                                tuple(sorted(n.id for n in nodes)),
                                tuple(sorted(e.id for e in edges if e.id not in bad)))
