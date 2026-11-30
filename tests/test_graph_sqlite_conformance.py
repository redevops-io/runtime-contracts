"""``SqliteGraphProvider`` against the unchanged, shared conformance suite."""
from __future__ import annotations

import pytest

from runtime_contracts.graph import GraphProvider, available_providers, open_provider
from runtime_contracts.graph.sqlite_provider import SqliteGraphProvider
from runtime_contracts.testing.graph_conformance import CHECKS, GraphProviderConformance, run_conformance


class TestSqliteProviderConforms(GraphProviderConformance):
    @pytest.fixture(autouse=True)
    def _directory(self, tmp_path):
        self._root, self._n, self._made = tmp_path, 0, []
        yield
        for p in self._made:
            p.close()

    def make_provider(self, *, clock, monotonic, vocabulary):
        self._n += 1       # every provider is independent: the suite opens several and expects separate stores
        p = SqliteGraphProvider(self._root / f"store-{self._n}", clock=clock, monotonic=monotonic,
                                vocabulary=vocabulary)
        self._made.append(p)
        return p


def test_run_conformance_without_pytest_machinery(tmp_path):
    made = []

    def factory(**kw):
        made.append(SqliteGraphProvider(tmp_path / f"s{len(made)}", **kw))
        return made[-1]
    try:
        report = run_conformance(factory)
    finally:
        for p in made:
            p.close()
    assert report.passed, report.failures
    assert set(report.passed_checks) == set(CHECKS)


def test_registered_as_sqlite_and_satisfies_the_protocol(tmp_path):
    assert "sqlite" in available_providers()
    p = open_provider("sqlite", directory=tmp_path / "reg")
    try:
        assert isinstance(p, SqliteGraphProvider) and isinstance(p, GraphProvider)
        assert p.provider_id == "sqlite"
    finally:
        p.close()
