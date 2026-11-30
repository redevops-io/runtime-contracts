"""The in-memory reference provider, the shared conformance suite, and proof that the suite has teeth.

``GraphProviderConformance`` is the suite other repositories import; here it runs against the reference
provider. The mutation tests below break the provider one rule at a time and require that the named check
fails -- a conformance suite that cannot fail proves nothing.
"""
from __future__ import annotations

import threading
from dataclasses import replace

import pytest

from runtime_contracts.graph import (Completeness, CoverageStatus, GraphPack, GraphProvider,
                                     InMemoryGraphProvider, PackError, ScopeRef,
                                     available_providers, open_provider, register_provider)
from runtime_contracts.graph import memory as memory_module
from runtime_contracts.graph import models as models_module
from runtime_contracts.graph.vocabulary import Vocabulary
from runtime_contracts.testing import graph_conformance as gc
from runtime_contracts.testing.graph_conformance import (CHECKS, GraphProviderConformance, run_conformance)


class TestReferenceProviderConforms(GraphProviderConformance):
    def make_provider(self, *, clock, monotonic, vocabulary):
        return InMemoryGraphProvider(clock=clock, monotonic=monotonic, vocabulary=vocabulary)


def test_every_check_is_exposed_as_a_test():
    names = {n for n in dir(GraphProviderConformance) if n.startswith("test_")}
    assert names == {f"test_{n}" for n in CHECKS} and len(CHECKS) >= 16


def test_run_conformance_reports_without_pytest():
    report = run_conformance(lambda **kw: InMemoryGraphProvider(**kw))
    assert report.passed and set(report.passed_checks) == set(CHECKS)


def test_the_provider_satisfies_the_protocol_and_is_registered():
    p = InMemoryGraphProvider()
    assert isinstance(p, GraphProvider)
    assert "memory" in available_providers() and isinstance(open_provider("memory"), InMemoryGraphProvider)
    with pytest.raises(LookupError):
        open_provider("no-such-provider")
    register_provider("memory-2", lambda **cfg: InMemoryGraphProvider(**cfg))
    assert "memory-2" in available_providers()


def test_named_query_registration_validates_relation_types():
    from runtime_contracts.graph import NamedQuerySpec, ParamSpec, ParamType, UndeclaredRelationType, Direction
    p = InMemoryGraphProvider()
    spec = NamedQuerySpec(name="rfi_answers", description="d", parameters=(ParamSpec("seed", ParamType.STRING),),
                          relation_types=("x-construction.answers_rfi",), direction=Direction.OUT, max_depth=3,
                          seeds_param="seed", declares_exact=True)
    with pytest.raises(UndeclaredRelationType):
        p.register_named_query(spec)
    with pytest.raises(ValueError):
        replace(spec, read_only=False)           # read-only is part of the type
    with pytest.raises(ValueError):
        replace(spec, max_depth=gc.MAX_DEPTH_HARD_CAP + 1)


def test_a_pack_survives_a_trip_through_files(tmp_path):
    env = gc.Env(lambda **kw: InMemoryGraphProvider(**kw))
    p, s, _ = gc.covered_chain(env)
    pack = p.export_pack(s)
    pack.write(tmp_path / "pack")
    assert sorted(f.name for f in (tmp_path / "pack").iterdir()) == ["edges.jsonl", "manifest.json", "nodes.jsonl"]
    back = GraphPack.read(tmp_path / "pack")
    assert back.digest == pack.digest and back.verify() == pack.verify()
    (tmp_path / "pack" / "edges.jsonl").write_text("{}\n")
    with pytest.raises(PackError):
        GraphPack.read(tmp_path / "pack").verify()
    with pytest.raises(PackError):
        GraphPack.read(tmp_path / "missing")


def test_a_pack_has_no_dependency_on_export_order_or_provider():
    env = gc.Env(lambda **kw: InMemoryGraphProvider(**kw))
    s = gc.session()
    a, b = env.provider(), env.provider()
    gc.chain(a, s, ["x", "y", "z"])
    b.open_scope(s)
    es = [gc.edge(s, "core.depends_on", p, q) for p, q in (("y", "z"), ("x", "y"))]
    gc.commit(b, s, [gc.node(s, r) for r in "zyx"], es)
    assert a.export_pack(s).digest == b.export_pack(s).digest


def test_the_provider_is_safe_under_concurrent_commits():
    env = gc.Env(lambda **kw: InMemoryGraphProvider(**kw))
    p, s = env.provider(), gc.session()
    p.open_scope(s)

    def work(i: int) -> None:
        gc.commit(p, s, [gc.node(s, f"n{i}-{j}") for j in range(5)],
                  [gc.edge(s, "core.depends_on", f"n{i}-{j}", f"n{i}-{j + 1}") for j in range(4)])

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert p.stats(s).nodes == 40 and p.stats(s).edges == 32
    assert p.snapshot_id(s) == p.snapshot_id(s)


def test_the_hit_path_is_a_shortest_path_and_deterministic():
    env = gc.Env(lambda **kw: InMemoryGraphProvider(**kw))
    p, s = env.provider(), gc.session()
    p.open_scope(s)
    gc.commit(p, s, [gc.node(s, r) for r in "abcd"],
              [gc.edge(s, "core.depends_on", a, b) for a, b in (("a", "b"), ("b", "d"), ("a", "c"), ("c", "d"), ("a", "d"))])
    r = p.traverse(s, gc.req("a", depth=3))
    d = {h.node_ref: h for h in r.hits}["d"]
    assert d.depth == 1 and len(d.path) == 1


# ------------------------------------------------------------------------------------- mutation tests
class Mutant(InMemoryGraphProvider):
    pass


def breaks(factory, check: str) -> str:
    report = run_conformance(factory, only=[check])
    assert check in report.failures, f"the {check} check did not notice the defect"
    return report.failures[check]


def test_the_suite_catches_a_provider_that_ignores_missing_coverage():
    class M(Mutant):
        def _traverse(self, st, req):
            r = super()._traverse(st, req)
            fake = tuple(replace(c, status=CoverageStatus.COMPLETE) for c in r.completeness.coverage)
            return replace(r, completeness=Completeness(fake, r.completeness.exhaustive, ()))
    breaks(lambda **kw: M(**kw), "completeness_semantics")


def test_the_suite_catches_a_provider_that_never_reports_truncation():
    class M(Mutant):
        def _traverse(self, st, req):
            r = super()._traverse(st, req)
            return replace(r, truncation_reasons=(), completeness=Completeness(r.completeness.coverage, True, ()))
    breaks(lambda **kw: M(**kw), "hard_caps_and_truncation")


def test_the_suite_catches_a_provider_that_does_not_enforce_hard_caps(monkeypatch):
    monkeypatch.setattr(memory_module, "MAX_DEPTH_HARD_CAP", 100)
    breaks(lambda **kw: InMemoryGraphProvider(**kw), "hard_caps_and_truncation")


def test_the_suite_catches_a_provider_that_ignores_its_timeout():
    breaks(lambda **kw: InMemoryGraphProvider(**{**kw, "monotonic": lambda: 0.0}), "hard_caps_and_truncation")


def test_the_suite_catches_a_snapshot_that_moves_without_the_edge_set_changing():
    class M(Mutant):
        def _snapshot(self, st):
            return models_module.compute_snapshot_id(
                ScopeRef(st.scope.tenant, st.scope.kind, st.scope.subject + str(len(st.nodes))),
                self._live_edges(st, self._clock()), st.coverage.values())
    breaks(lambda **kw: M(**kw), "snapshot_identity")


def test_the_suite_catches_a_drop_that_reports_success_but_keeps_the_data():
    from runtime_contracts.graph import DeletionResult, DropStatus

    class M(Mutant):
        def drop(self, scope):
            st = self._state(scope)
            return DeletionResult(scope.ref, DropStatus.DROPPED, len(st.nodes), len(st.edges), len(st.coverage))
    breaks(lambda **kw: M(**kw), "drop_removes_everything")


def test_the_suite_catches_an_import_that_activates_what_it_imports():
    class M(Mutant):
        def import_pack(self, scope, pack):
            res = super().import_pack(scope, pack)
            self.activate(scope, [*res.edge_ids, *res.node_ids], reason="auto")
            return res
    breaks(lambda **kw: M(**kw), "pack_round_trip")


def test_the_suite_catches_retention_that_is_not_enforced_on_read(monkeypatch):
    class M(Mutant):
        @staticmethod
        def _expired(st, recorded_at, now):
            return False
    breaks(lambda **kw: M(**kw), "retention")


def test_the_suite_catches_a_provider_that_accepts_undeclared_types():
    class Lax(Vocabulary):
        def resolve(self, value):
            try:
                return super().resolve(value)
            except Exception:
                return super().resolve("core.unknown")
    breaks(lambda **kw: InMemoryGraphProvider(**{**kw, "vocabulary": Lax(kw["vocabulary"].types()) if kw.get("vocabulary") else Lax()}),
           "vocabulary_enforced")


def test_the_suite_catches_a_commit_that_leaves_a_partial_batch():
    class M(Mutant):
        def _commit(self, scope, nodes, edges, coverage):
            try:
                return super()._commit(scope, nodes, edges, coverage)
            except Exception:
                st = self._state(scope)
                for n in nodes:
                    st.nodes[n.ref] = n
                raise
    breaks(lambda **kw: M(**kw), "transactions")


def test_the_suite_catches_scopes_that_ignore_the_tenant(monkeypatch):
    def key(self):
        return models_module.content_hash({"kind": self.kind.value, "subject": self.subject})
    monkeypatch.setattr(ScopeRef, "key", key)
    breaks(lambda **kw: InMemoryGraphProvider(**kw), "scope_isolation")


def test_the_suite_catches_an_explain_that_does_not_check_the_chain():
    class M(Mutant):
        def explain(self, scope, hit):
            from runtime_contracts.graph import Explanation
            return Explanation(hit, ())
    breaks(lambda **kw: M(**kw), "explain")


def test_the_suite_catches_a_port_with_a_principal_parameter():
    class M(Mutant):
        def traverse(self, scope, request, principal=None):
            return super().traverse(scope, request)
    breaks(lambda **kw: M(**kw), "port_is_scope_only")


def test_the_suite_catches_named_query_values_that_are_interpreted():
    class M(Mutant):
        def run_named_query(self, scope, name, params):
            spec = self._queries[name]
            seed = params[spec.seeds_param]
            seed = seed[0] if isinstance(seed, list) else seed
            if seed.startswith("MATCH"):                       # a toy 'interpreter'
                self.drop(scope)
            return super().run_named_query(scope, name, params)
    breaks(lambda **kw: M(**kw), "named_queries")
