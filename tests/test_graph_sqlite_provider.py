"""Properties of ``SqliteGraphProvider`` that the shared conformance suite does not measure: parity with the
reference provider, durability across process death, file modes, physical removal, bounded recursion on hostile
shapes, the engine-level timeout, concurrency, and injection.

The suite itself runs in ``test_graph_sqlite_conformance.py``.
"""
from __future__ import annotations

import json
import os
import random
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import textwrap
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from runtime_contracts.graph import (DeletionSemantics, DropStatus, GraphScope, InMemoryGraphProvider, ItemStatus,
                                     RequestError, ScopeError, ScopeNotFound, TraversalRequest, TruncationReason,
                                     UndeclaredRelationType, Vocabulary, compute_snapshot_id)
from runtime_contracts.graph import sqlite_provider as sp
from runtime_contracts.graph.sqlite_provider import GraphStoreError, SqliteGraphProvider, sql_templates
from runtime_contracts.testing import graph_conformance as gc
from runtime_contracts.testing.graph_conformance import (FakeClock, FakeMonotonic, commit, complete, edge, memory,
                                                         node, req, session)

POSIX = os.name == "posix"
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def provider(tmp_path, clock):
    p = SqliteGraphProvider(tmp_path / "graphs", clock=clock.now)
    yield p
    p.close()


def hits_of(result):
    return [(h.node_ref, h.seed, h.depth, h.path) for h in result.hits]


# ----------------------------------------------------------------------------------- parity with the reference
VOCAB = Vocabulary.core().extended(gc.DOMAIN_DOC)


def random_graph(rng: random.Random, scope, n_nodes: int, n_edges: int):
    refs = [f"n{i:03d}" for i in range(n_nodes)]
    types = ["core.depends_on", "core.calls", "core.supersedes", "x-conformance.related", "core.conflicts_with"]
    edges = []
    for k in range(n_edges):
        a, b = rng.choice(refs), rng.choice(refs)
        edges.append(edge(scope, rng.choice(types), a, b, locator=f"L{k}", source=f"doc{rng.randint(1, 3)}",
                          version=rng.choice(["v1", "v2"]),
                          valid_from=rng.choice(["", "2026-02-01T00:00:00Z"]),
                          valid_to=rng.choice(["", "2026-09-01T00:00:00Z"])))
    return refs, edges


@pytest.mark.parametrize("seed", range(12))
def test_traversal_matches_the_reference_provider(tmp_path, clock, seed):
    """Same graph, same request: identical hits (depth, seed, edge chain), edges, nodes, reasons, completeness
    and snapshot id, in every direction. The reference is the oracle for what 'exact' means."""
    rng = random.Random(seed)
    scope = session()
    ref = InMemoryGraphProvider(clock=clock.now, vocabulary=VOCAB)
    db = SqliteGraphProvider(tmp_path / "g", clock=clock.now, vocabulary=VOCAB)
    try:
        refs, edges = random_graph(rng, scope, rng.randint(5, 40), rng.randint(5, 120))
        cov = complete("doc1", "v1", "core.depends_on", "core.calls") + complete("doc2", "v2", "core.calls")
        for p in (ref, db):
            p.open_scope(scope)
            commit(p, scope, [node(scope, r) for r in refs], edges, cov)
        assert db.snapshot_id(scope) == ref.snapshot_id(scope)
        for _ in range(25):
            seeds = rng.sample(refs + ["ghost"], rng.randint(1, 3))
            types = rng.sample(["core.depends_on", "core.calls", "x-conformance.related", "core.conflicts_with"],
                               rng.randint(1, 3))
            r = req(seeds, types, direction=rng.choice(["out", "in", "both"]), depth=rng.randint(1, 5),
                    nodes=rng.choice([3, 8, 100]), as_of=rng.choice(["", "2026-05-01T00:00:00Z", "2026-01-01T00:00:00Z"]))
            a, b = ref.traverse(scope, r), db.traverse(scope, r)
            assert b.snapshot_id == a.snapshot_id
            assert b.completeness == a.completeness or b.truncated
            if not a.truncated:
                assert hits_of(b) == hits_of(a), r
                assert [e.id for e in b.edges] == [e.id for e in a.edges]
                assert b.nodes == a.nodes
                assert b.truncation_reasons == a.truncation_reasons == ()
            else:
                assert b.truncated and b.exact is False and not b.complete
                assert TruncationReason.MAX_NODES in b.truncation_reasons or TruncationReason.MAX_DEPTH in b.truncation_reasons
                # a cut result is a prefix of the full result in (depth, ref) order: the nearest nodes are kept
                full = db.traverse(scope, replace(r, max_nodes=10_000, max_depth=min(r.max_depth, 8)))
                assert [h.node_ref for h in b.hits] == [h.node_ref for h in full.hits][:len(b.hits)] \
                    or TruncationReason.MAX_DEPTH in b.truncation_reasons
    finally:
        db.close()


def test_a_second_provider_instance_reads_what_the_first_committed(tmp_path, clock):
    s = session()
    a = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    gc.chain(a, s, ["a", "b", "c"])
    commit(a, s, coverage=complete("doc1", "v1", "core.depends_on"))
    snap = a.snapshot_id(s)
    a.close()
    b = SqliteGraphProvider(tmp_path / "g", clock=clock.now)           # a new process would do the same
    try:
        r = b.traverse(s, req("a", depth=3))
        assert [h.node_ref for h in r.hits] == ["a", "b", "c"] and r.complete and r.snapshot_id == snap
        assert b.open_scope(s).created is False
    finally:
        b.close()


def test_reopening_with_different_retention_is_refused_across_instances(tmp_path, clock):
    m = memory(days=7)
    a = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    a.open_scope(m)
    a.close()
    b = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    try:
        assert b.open_scope(m).created is False
        with pytest.raises(ScopeError):
            b.open_scope(GraphScope(m.tenant, m.kind, owner=m.owner, retention=memory(days=8).retention))
    finally:
        b.close()


# ------------------------------------------------------------------------------------------ the store itself
def test_wal_and_full_synchronous_are_in_force(provider, tmp_path):
    s = session()
    provider.open_scope(s)
    path = provider._path(s)
    raw = sqlite3.connect(path)
    try:
        assert raw.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        raw.close()
    with provider._writing(s) as (_h, conn):
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2          # FULL
        assert conn.execute("PRAGMA secure_delete").fetchone()[0] == 1
        assert conn.execute("PRAGMA temp_store").fetchone()[0] == 2           # memory: no temp file holds graph data


def test_the_schema_has_provenance_status_coverage_and_covering_indexes(provider):
    s = session()
    provider.open_scope(s)
    raw = sqlite3.connect(provider._path(s))
    try:
        cols = {r[1] for r in raw.execute("PRAGMA table_info(edges)")}
        assert {"source_id", "source_version", "content_hash", "locator", "quote_hash", "extractor_kind",
                "extractor_id", "extractor_version", "confidence", "recorded_at", "valid_from", "valid_to",
                "status", "imported_from"} <= cols
        assert {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")} >= {
            "meta", "nodes", "edges", "coverage", "tombstones"}
        for direction in ("out", "in", "both"):
            sql = sql_templates()[f"reach.{direction}"]
            plan = " ".join(r[3] for r in raw.execute("EXPLAIN QUERY PLAN " + sql, {
                "seeds": "[]", "types": "[]", "sym": "[]", "cutoff": 0, "as_of": None, "max_depth": 3}))
            assert "COVERING INDEX ix_edges" in plan, (direction, plan)
    finally:
        raw.close()


def test_file_and_directory_permissions(tmp_path, clock):
    if not POSIX:
        pytest.skip("POSIX modes")
    old = os.umask(0o022)                       # a permissive umask must not widen what the provider creates
    try:
        root = tmp_path / "private"
        p = SqliteGraphProvider(root, clock=clock.now)
        s = session()
        gc.chain(p, s, ["a", "b"])
        p.traverse(s, req("a"))                  # a reader has now touched -wal/-shm too
        assert stat.S_IMODE(root.stat().st_mode) == 0o700
        files = sorted(root.iterdir())
        assert any(f.name.endswith("-wal") for f in files) and any(f.name.endswith("-shm") for f in files)
        for f in files:
            assert stat.S_IMODE(f.stat().st_mode) == 0o600, f.name
        p.close()
        loose = tmp_path / "loose"
        loose.mkdir(mode=0o755)
        os.chmod(loose, 0o755)
        q = SqliteGraphProvider(loose, clock=clock.now)
        assert stat.S_IMODE(loose.stat().st_mode) == 0o700, "an existing directory must be tightened"
        q.close()
    finally:
        os.umask(old)


def test_a_foreign_file_in_the_store_path_is_refused(provider):
    s = session()
    provider.open_scope(s)
    path = provider._path(s)
    provider.close()
    other = sqlite3.connect(path)
    other.execute("DROP TABLE meta")
    other.execute("CREATE TABLE meta (key TEXT, value TEXT)")
    other.commit()
    other.close()
    fresh = SqliteGraphProvider(provider.directory)
    try:
        with pytest.raises((GraphStoreError, ScopeNotFound, sqlite3.DatabaseError, KeyError)):
            fresh.traverse(s, req("a"))
    finally:
        fresh.close()


# --------------------------------------------------------------------------------------------- crash safety
CHILD = textwrap.dedent('''
    import sys, time
    from runtime_contracts.graph import GraphScope, ScopeKind
    from runtime_contracts.graph.sqlite_provider import SqliteGraphProvider
    from runtime_contracts.testing.graph_conformance import commit, complete, edge, node, session

    root, mode, hold_at = sys.argv[1], sys.argv[2], int(sys.argv[3])
    N = 8
    s = session()
    p = SqliteGraphProvider(root)
    p.open_scope(s)
    print("OPEN", flush=True)

    def batch(i):
        refs = [f"b{i}_{k}" for k in range(N)]
        edges = [edge(s, "core.depends_on", a, b, locator=f"{i}:{a}") for a, b in zip(refs, refs[1:])]
        return [node(s, r) for r in refs], edges, complete(f"src{i}", "v1", "core.depends_on")

    i = 0
    while True:
        nodes, edges, cov = batch(i)
        if mode == "hold" and i == hold_at:
            def stall():
                print("READY", flush=True)
                time.sleep(3600)
            p._commit_hook = stall
        commit(p, s, nodes, edges, cov)
        print(f"COMMITTED {i}", flush=True)
        i += 1
''')


def spawn(root: Path, mode: str, hold_at: int = 0) -> subprocess.Popen:
    """A child process with a minimal environment that imports this checkout of the package."""
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.Popen([sys.executable, "-c", CHILD, str(root), mode, str(hold_at)], stdout=subprocess.PIPE,
                            text=True, env=env, cwd=str(root.parent))


def assert_batches_whole(root: Path, acked: int, *, allow_extra: int = 1):
    """Reopen after a kill: every acknowledged batch is complete, no batch is torn, the file is intact."""
    s = session()
    p = SqliteGraphProvider(root)
    try:
        raw = sqlite3.connect(p._path(s))
        assert raw.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        raw.close()
        present = []
        for i in range(acked + allow_extra):
            r = p.traverse(s, req(f"b{i}_0", depth=7))
            n = len(r.hits)
            assert n in (0, 8), f"torn batch {i}: {n} of 8 nodes reachable"
            if n == 8:
                assert len(r.edges) == 7
                assert any(c.source_id == f"src{i}" and c.status.value == "complete" for c in r.completeness.coverage), \
                    f"batch {i}: nodes without their coverage record"
                present.append(i)
        assert present[:acked] == list(range(acked)), f"an acknowledged batch is missing: {present} vs {acked}"
        st = p.stats(s)
        assert st.nodes == 8 * len(present) and st.edges == 7 * len(present) and st.coverage_records == len(present)
        return len(present)
    finally:
        p.close()


@pytest.mark.skipif(not POSIX, reason="SIGKILL")
def test_sigkill_while_a_transaction_is_open_leaves_committed_batches_and_no_torn_one(tmp_path):
    root = tmp_path / "crash"
    proc = spawn(root, "hold", hold_at=4)
    try:
        acked = 0
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("COMMITTED"):
                acked = int(line.split()[1]) + 1
            if line == "READY":          # batch 4 is fully written inside an open BEGIN IMMEDIATE, not committed
                break
        else:
            pytest.fail("the child never reached the open transaction")
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert acked == 4
    assert assert_batches_whole(root, acked, allow_extra=1) == 4       # batch 4 vanished entirely
    p = SqliteGraphProvider(root)                                       # and the store is writable afterwards
    try:
        commit(p, session(), [node(session(), "after"), node(session(), "crash")],
               [edge(session(), "core.depends_on", "after", "crash")])
        assert p.stats(session()).nodes == 34
    finally:
        p.close()


@pytest.mark.skipif(not POSIX, reason="SIGKILL")
@pytest.mark.parametrize("trial", range(6))
def test_sigkill_at_a_random_moment_never_tears_a_batch(tmp_path, trial):
    rng = random.Random(trial)
    root = tmp_path / f"crash{trial}"
    proc = spawn(root, "loop")
    acked = 0
    try:
        assert proc.stdout.readline().strip() == "OPEN"
        stop_at = time.monotonic() + rng.uniform(0.02, 0.35)
        while time.monotonic() < stop_at:
            line = proc.stdout.readline().strip()
            if line.startswith("COMMITTED"):
                acked = int(line.split()[1]) + 1
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=10)
        for line in proc.stdout:                       # acknowledgements that were already in the pipe
            if line.startswith("COMMITTED"):
                acked = int(line.split()[1]) + 1
    finally:
        if proc.poll() is None:
            proc.kill()
    assert_batches_whole(root, acked, allow_extra=2)


# ---------------------------------------------------------------------------------------- drop and remnants
MARKER = "ZXQ-REMNANT-MARKER-7f3a9c"


def scan(root: Path, needle: str) -> list:
    hits = []
    for f in sorted(root.rglob("*")):
        if f.is_file() and needle.encode() in f.read_bytes():
            hits.append(f.name)
    return hits


def test_drop_removes_every_file_and_no_marker_survives(provider):
    s = session(reg="revoke-me")
    other = session(reg="keep-me")
    provider.open_scope(s)
    provider.open_scope(other)
    commit(provider, s, [node(s, f"{MARKER}-a"), node(s, f"{MARKER}-b")],
           [edge(s, "core.depends_on", f"{MARKER}-a", f"{MARKER}-b", locator=f"loc-{MARKER}", source=f"src-{MARKER}")],
           complete(f"src-{MARKER}", "v1", "core.depends_on"))
    commit(provider, other, [node(other, "x"), node(other, "y")], [edge(other, "core.depends_on", "x", "y")])
    provider.traverse(s, req(f"{MARKER}-a"))                                  # reader connection: -shm exists
    before = scan(provider.directory, MARKER)
    assert before and provider.remnants(s), "the marker must be detectable before the drop (positive control)"
    res = provider.drop(s)
    assert res.status is DropStatus.DROPPED and res.nodes_removed == 2 and res.edges_removed == 1
    assert res.coverage_removed == 1
    assert provider.remnants(s) == () and scan(provider.directory, MARKER) == []
    assert [f.name for f in provider.directory.iterdir() if "-wal" in f.name or "-shm" in f.name or "-journal" in f.name
            ] == [f.name for f in provider.directory.iterdir() if f.name.startswith(provider._prefix(other))
                  and ("-wal" in f.name or "-shm" in f.name)], "only the other scope's sidecar files remain"
    assert provider.stats(other).edges == 1, "dropping one scope touched another"
    assert provider.drop(s).status is DropStatus.NONE
    with pytest.raises(ScopeNotFound):
        provider.traverse(s, req("a"))
    provider.open_scope(s)                                                    # a re-opened scope is empty
    assert provider.stats(s).nodes == 0 and scan(provider.directory, MARKER) == []


def test_drop_after_the_process_restarted_still_finds_the_files(tmp_path, clock):
    s = session()
    a = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    a.open_scope(s)
    commit(a, s, [node(s, f"{MARKER}-1")])
    a.close()
    b = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    try:
        assert b.drop(s).status is DropStatus.DROPPED
        assert scan(b.directory, MARKER) == [] and b.remnants(s) == ()
    finally:
        b.close()


@pytest.mark.skipif(not POSIX or (POSIX and os.geteuid() == 0), reason="needs a non-root POSIX user")
def test_a_drop_that_cannot_delete_reports_drop_failed_not_dropped(provider):
    s = session()
    provider.open_scope(s)
    commit(provider, s, [node(s, f"{MARKER}-x")])
    os.chmod(provider.directory, 0o500)                  # no write permission: unlink fails
    try:
        res = provider.drop(s)
        assert res.status is DropStatus.DROP_FAILED and res.reason
        assert provider.remnants(s), "the failure must be reported because the files really remain"
    finally:
        os.chmod(provider.directory, 0o700)
    assert provider.drop(s).status is DropStatus.DROPPED
    assert provider.remnants(s) == ()


def test_drop_waits_for_and_interrupts_a_running_reader(tmp_path, clock):
    p = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    s = session()
    p.open_scope(s)
    commit(p, s, [node(s, "a"), node(s, "b")], [edge(s, "core.depends_on", "a", "b")])
    errors = []
    started, release = threading.Event(), threading.Event()

    def reader():
        try:
            with p._reading(s) as (_h, conn):
                started.set()
                release.wait(5)
                conn.execute("SELECT COUNT(*) FROM edges").fetchone()
        except ScopeNotFound:
            pass                                        # interrupted by the drop: the expected outcome
        except Exception as exc:                        # pragma: no cover
            errors.append(exc)

    t = threading.Thread(target=reader)
    t.start()
    assert started.wait(5)
    release.set()
    res = p.drop(s)
    t.join(10)
    assert not t.is_alive() and not errors
    assert res.status is DropStatus.DROPPED and p.remnants(s) == ()
    p.close()


def test_expired_content_is_physically_gone_after_expire(tmp_path, clock):
    m = memory(days=1)
    p = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    try:
        p.open_scope(m)
        now = clock.iso()
        commit(p, m, [node(m, f"{MARKER}-a", now), node(m, f"{MARKER}-b", now)],
               [edge(m, "core.preceded", f"{MARKER}-a", f"{MARKER}-b", at=now, locator=f"loc-{MARKER}")])
        assert scan(p.directory, MARKER), "positive control"
        clock.advance(2 * 86_400)
        assert p.expire(m).status is DropStatus.DROPPED
        assert scan(p.directory, MARKER) == [], "expire left expired content in the file or the write-ahead log"
    finally:
        p.close()


# ------------------------------------------------------------------------------------ bounds and the timeout
def test_a_cycle_and_a_dense_graph_are_bounded(provider):
    s = session()
    provider.open_scope(s)
    n = 60
    refs = [f"d{i:02d}" for i in range(n)]
    edges = [edge(s, "core.depends_on", a, b, locator=f"{a}>{b}") for a in refs for b in refs if a != b]
    commit(provider, s, [node(s, r) for r in refs], edges)                  # complete digraph: 3 540 edges
    t0 = time.monotonic()
    r = provider.traverse(s, req("d00", depth=8, nodes=1000, timeout=5000))
    assert time.monotonic() - t0 < 5
    assert len(r.hits) == n and {h.depth for h in r.hits} == {0, 1} and r.exact
    assert len(r.edges) == len(edges) == len({e.id for e in r.edges})
    ring = session(reg="ring")
    gc.chain(provider, ring, [f"r{i}" for i in range(20)] + ["r0"])         # a cycle
    rr = provider.traverse(ring, req("r0", depth=8))
    assert [h.depth for h in rr.hits] == list(range(9)) and TruncationReason.MAX_DEPTH in rr.truncation_reasons
    rr2 = provider.traverse(ring, req("r0", depth=8, direction="both", nodes=5))
    assert len(rr2.hits) == 5 and TruncationReason.MAX_NODES in rr2.truncation_reasons


def test_the_node_bound_is_enforced_inside_the_query_not_after_it(provider):
    """A star of 5 000 leaves with max_nodes=10: the cursor is abandoned after the eleventh node."""
    s = session()
    provider.open_scope(s)
    leaves = [f"l{i:05d}" for i in range(5000)]
    commit(provider, s, [node(s, r) for r in ["root", *leaves]],
           [edge(s, "core.depends_on", "root", x) for x in leaves])
    r = provider.traverse(s, req("root", depth=1, nodes=10))
    assert len(r.hits) == 10 and r.truncation_reasons == (TruncationReason.MAX_NODES,)
    assert [h.node_ref for h in r.hits] == ["root", *leaves[:9]], "the kept nodes are the nearest, in (depth, ref) order"


def test_the_engine_interrupts_a_scan_that_returns_no_rows(tmp_path):
    """The timeout is not only a check between rows: a statement that scans a huge neighbourhood and emits nothing
    is stopped by the progress handler. The monotonic clock is injected so the test is deterministic."""
    clock = FakeClock()
    calls = {"n": 0}

    def mono():
        calls["n"] += 1
        return 0.0 if calls["n"] <= 2 else 1_000.0            # the start and the first row, then 'much later'

    p = SqliteGraphProvider(tmp_path / "g", clock=clock.now, monotonic=mono)
    try:
        s = session()
        p.open_scope(s)
        commit(p, s, [node(s, "hub")])
        raw = sqlite3.connect(p._path(s))
        # 60 000 eligible-looking edges whose far end is not a node: the recursive step scans them and emits nothing
        raw.executemany(sp._INSERT_EDGE, [sp._edge_values(
            edge(s, "core.depends_on", "hub", f"ghost{i}", locator=f"g{i}")) for i in range(60_000)])
        raw.commit()
        raw.close()
        calls["n"] = 0
        t0 = time.monotonic()
        r = p.traverse(s, req("hub", depth=3, timeout=50))
        elapsed = time.monotonic() - t0
        assert TruncationReason.TIMEOUT in r.truncation_reasons and not r.exact and not r.complete
        assert [h.node_ref for h in r.hits] in ([], ["hub"]), "the ghost neighbours can never be hits"
        assert calls["n"] >= 3, "the scan emits no rows, so only the progress handler can have read the clock again"
        assert elapsed < 5
    finally:
        p.close()


def test_a_real_timeout_stops_a_heavy_traversal(provider):
    s = session()
    provider.open_scope(s)
    n = 220
    refs = [f"h{i:03d}" for i in range(n)]
    raw = sqlite3.connect(provider._path(s))
    raw.executemany(sp._INSERT_NODE, [(r, node(s, r).id, "entity", r, gc.T0, sp._us(gc.T0), "active") for r in refs])
    raw.executemany(sp._INSERT_EDGE, [sp._edge_values(edge(s, "core.depends_on", a, b, locator=f"{a}>{b}"))
                                      for a in refs for b in refs if a != b])
    raw.commit()
    raw.close()                                                          # 48 180 edges, written outside the API
    t0 = time.monotonic()
    r = provider.traverse(s, req("h000", depth=8, nodes=10_000, timeout=1))
    assert time.monotonic() - t0 < 5, "a 1 ms budget was not enforced"
    assert r.truncated and not r.complete and (TruncationReason.TIMEOUT in r.truncation_reasons or len(r.hits) == n)


# ------------------------------------------------------------------------------------------- concurrency
def test_concurrent_readers_never_see_a_partial_batch_while_one_writer_commits(tmp_path):
    p = SqliteGraphProvider(tmp_path / "g")
    s = session()
    p.open_scope(s)
    stop = threading.Event()
    failures = []
    batches = 40

    def writer():
        try:
            for i in range(batches):
                refs = [f"b{i}_{k}" for k in range(8)]
                commit(p, s, [node(s, r) for r in refs],
                       [edge(s, "core.depends_on", a, b, locator=f"{i}:{a}") for a, b in zip(refs, refs[1:])],
                       complete(f"src{i}", "v1", "core.depends_on"))
        except Exception as exc:                       # pragma: no cover
            failures.append(("writer", exc))
        finally:
            stop.set()

    def reader(k):
        seen_max = -1
        try:
            while not stop.is_set():
                i = random.Random(k + int(time.monotonic() * 1000)).randrange(batches)
                r = p.traverse(s, req(f"b{i}_0", depth=7))
                if len(r.hits) not in (0, 8) or (len(r.hits) == 8 and len(r.edges) != 7):
                    failures.append(("torn", i, len(r.hits), len(r.edges)))
                snap = p.snapshot_id(s)
                if snap == compute_snapshot_id(s.ref, [], []):
                    continue
                seen_max = max(seen_max, p.stats(s).edges)
        except Exception as exc:
            failures.append((f"reader{k}", exc))

    threads = [threading.Thread(target=writer)] + [threading.Thread(target=reader, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not any(t.is_alive() for t in threads) and failures == []
    assert p.stats(s).edges == 7 * batches
    p.close()


def test_two_providers_on_one_directory_serialise_their_writes(tmp_path):
    a, b = SqliteGraphProvider(tmp_path / "g"), SqliteGraphProvider(tmp_path / "g")
    s = session()
    a.open_scope(s)
    errors = []

    def go(p, tag):
        try:
            for i in range(15):
                refs = [f"{tag}{i}_{k}" for k in range(4)]
                commit(p, s, [node(s, r) for r in refs], [edge(s, "core.depends_on", x, y, locator=f"{tag}{i}{x}")
                                                         for x, y in zip(refs, refs[1:])])
        except Exception as exc:
            errors.append(exc)

    ts = [threading.Thread(target=go, args=(a, "a")), threading.Thread(target=go, args=(b, "b"))]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert errors == [] and a.stats(s).nodes == 120 and b.snapshot_id(s) == a.snapshot_id(s)
    a.close()
    b.close()


# ------------------------------------------------------------------------------------------------ injection
HOSTILE = ["x'; DROP TABLE edges; --", 'a" OR 1=1 --', "'); DELETE FROM nodes; --", "a\\'", "]}", '"],"x":["',
           "%", "_", "*", "\u0000".replace("\u0000", "") + "nul", "ünï-cødé-☃", "a b", "${seed}", ":seeds",
           "json_each", "'||(SELECT value FROM meta)||'", "a" * 500]


def tables(provider, scope):
    raw = sqlite3.connect(provider._path(scope))
    try:
        return sorted(r[0] for r in raw.execute("SELECT name FROM sqlite_master"))
    finally:
        raw.close()


def test_hostile_strings_are_only_ever_data(provider):
    s = session()
    provider.open_scope(s)
    refs = [*HOSTILE, "ok"]
    commit(provider, s, [node(s, r) for r in refs],
           [edge(s, "core.depends_on", "ok", h, locator=h) for h in HOSTILE]
           + [edge(s, "core.depends_on", h, "ok", locator=f"back-{h}", quote=f"q-{h}") for h in HOSTILE])
    layout = tables(provider, s)
    oracle = InMemoryGraphProvider(clock=provider._clock)
    oracle.open_scope(s)
    commit(oracle, s, [node(s, r) for r in refs],
           [edge(s, "core.depends_on", "ok", h, locator=h) for h in HOSTILE]
           + [edge(s, "core.depends_on", h, "ok", locator=f"back-{h}", quote=f"q-{h}") for h in HOSTILE])
    for h in HOSTILE:
        r = provider.traverse(s, req(h, depth=1, direction="out"))
        assert [x.node_ref for x in r.hits] == [h, "ok"], h                 # found by its exact name, nothing else
        assert [x.node_ref for x in provider.traverse(s, req("ok", depth=1)).hits][:1] == ["ok"]
        assert provider.get_node(s, h).ref == h
        assert provider.get_edge(s, edge(s, "core.depends_on", "ok", h, locator=h).id) is not None
        nq = provider.run_named_query(s, "dependencies_of", {"seed": h})
        assert hits_of(nq) == hits_of(oracle.run_named_query(s, "dependencies_of", {"seed": h}))
    near = provider.traverse(s, req(["a", "%", "_"], depth=1))              # LIKE wildcards are not wildcards here
    assert {x.node_ref for x in near.hits} == {"%", "ok", "_"}
    assert tables(provider, s) == layout and provider.stats(s).nodes == len(refs) and provider.stats(s).edges == 2 * len(HOSTILE)
    for hostile_type in ("core.depends_on') OR 1=1 --", "core.depends_on\"; DROP TABLE edges;--", "x-evil.t", "' OR ''='"):
        with pytest.raises(UndeclaredRelationType):
            provider.traverse(s, req("ok", hostile_type))
    assert tables(provider, s) == layout
    with pytest.raises(RequestError):
        provider.run_named_query(s, "dependencies_of", {"seed": "ok", "x": "1"})


def test_every_statement_is_a_constant_with_only_named_parameters():
    allowed = {"seeds", "types", "sym", "cutoff", "as_of", "max_depth", "frontier", "visited", "cap", "refs"}
    for name, text in sql_templates().items():
        assert not re.search(r"['\"][A-Za-z]", text.replace("'active'", "")), f"{name}: an inline literal"
        assert set(re.findall(r":(\w+)", text)) <= allowed, name
        assert all(kw not in text.upper() for kw in ("INSERT", "UPDATE", "DELETE", "DROP", "ATTACH", "PRAGMA")), name
    assert "cypher" not in " ".join(sql_templates()).lower() and "gremlin" not in " ".join(sql_templates()).lower()


def test_a_read_connection_cannot_write(provider):
    s = session()
    provider.open_scope(s)
    with provider._reading(s) as (_h, conn):
        for stmt in ("DELETE FROM edges", "CREATE TABLE evil (x)", "ATTACH DATABASE ':memory:' AS m",
                     "INSERT INTO meta VALUES ('x', 'y')", "PRAGMA journal_mode = DELETE"):
            with pytest.raises(sqlite3.DatabaseError):
                conn.execute(stmt)


def test_unknown_named_query_and_registration_validate_against_the_vocabulary(provider):
    from runtime_contracts.graph import Direction, NamedQuerySpec, ParamSpec, ParamType
    s = session()
    provider.open_scope(s)
    from runtime_contracts.graph import UnknownNamedQuery
    with pytest.raises(UnknownNamedQuery):
        provider.run_named_query(s, "free_form_cypher", {"seed": "a"})
    spec = NamedQuerySpec(name="rfi_answers", description="d", parameters=(ParamSpec("seed", ParamType.STRING),),
                          relation_types=("x-construction.answers_rfi",), direction=Direction.OUT, max_depth=3,
                          seeds_param="seed", declares_exact=True)
    with pytest.raises(UndeclaredRelationType):
        provider.register_named_query(spec)
    names = {q.name for q in provider.named_queries()}
    assert not any("cypher" in n or "gremlin" in n for n in names)


# -------------------------------------------------------------------------------------------- token budget
def test_token_budget_keeps_a_prefix_and_says_so(provider):
    s = session()
    provider.open_scope(s)
    leaves = [f"leaf{i:02d}" for i in range(30)]
    commit(provider, s, [node(s, r) for r in ["root", *leaves]], [edge(s, "core.depends_on", "root", x) for x in leaves])
    full = provider.traverse(s, req("root", depth=1))
    cut = provider.traverse(s, req("root", depth=1, token_budget=100))
    assert TruncationReason.TOKEN_BUDGET in cut.truncation_reasons and 1 < len(cut.hits) < len(full.hits)
    assert [h.node_ref for h in cut.hits] == [h.node_ref for h in full.hits][:len(cut.hits)]
