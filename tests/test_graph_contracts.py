"""Graph data models: scope rules, required provenance, identity, bounded requests, honest results."""
from __future__ import annotations

import dataclasses
import json
from dataclasses import replace

import pytest

from runtime_contracts import canonical
from runtime_contracts.graph import (MAX_DEPTH_HARD_CAP, MAX_NODES_HARD_CAP, MAX_TIMEOUT_MS_HARD_CAP, NOT_CLAIMED,
                                     Completeness, CoverageRecord, CoverageStatus, DeletionSemantics, Direction, Edge,
                                     EffectiveBounds, EvidenceSpan, Extractor, ExtractorKind, GraphContractError,
                                     GraphHit, GraphScope, Node, Provenance, RequestError, Retention, ScopeError,
                                     ScopeKind, ScopeRef, TraversalRequest, TraversalResult, TruncationReason,
                                     compute_snapshot_id, estimate_node_tokens, quote_hash)

T0 = "2026-01-01T00:00:00Z"
SCOPE = ScopeRef("t1", ScopeKind.SESSION_DOCUMENT, "r1")


def prov(**kw):
    base = dict(source_id="doc", source_version="v1", content_hash="rcv1:" + "a" * 64,
                evidence_span=EvidenceSpan.of_quote("p1", "text"), extractor=Extractor("rule", "x", "1"),
                confidence="0.9", recorded_at=T0, scope=SCOPE)
    base.update(kw)
    return Provenance(**base)


def edge(**kw):
    return Edge("core.depends_on", "a", "b", prov(**kw))


class TestScope:
    def test_session_document_needs_a_registration_and_has_no_retention(self):
        GraphScope("t", ScopeKind.SESSION_DOCUMENT, registration_id="r")
        with pytest.raises(ScopeError):
            GraphScope("t", ScopeKind.SESSION_DOCUMENT)
        with pytest.raises(ScopeError):
            GraphScope("t", ScopeKind.SESSION_DOCUMENT, registration_id="r", owner="o")
        with pytest.raises(ScopeError):
            GraphScope("t", ScopeKind.SESSION_DOCUMENT, registration_id="r", retention=Retention.days(1))

    def test_user_memory_needs_an_owner_and_explicit_retention(self):
        s = GraphScope("t", ScopeKind.USER_MEMORY, owner="o", retention=Retention.days(30, DeletionSemantics.TOMBSTONE))
        assert s.retention.period_seconds == 30 * 86_400 and s.retention.deletion is DeletionSemantics.TOMBSTONE
        with pytest.raises(ScopeError):
            GraphScope("t", ScopeKind.USER_MEMORY, owner="o")
        with pytest.raises(ScopeError):
            GraphScope("t", ScopeKind.USER_MEMORY, retention=Retention.days(1))
        with pytest.raises(ScopeError):
            GraphScope("t", ScopeKind.USER_MEMORY, owner="o", registration_id="r", retention=Retention.days(1))

    def test_a_tenant_is_required(self):
        with pytest.raises(GraphContractError):
            GraphScope(" ", ScopeKind.SESSION_DOCUMENT, registration_id="r")

    def test_retention_is_not_part_of_scope_identity_but_kind_tenant_and_subject_are(self):
        a = GraphScope("t", ScopeKind.USER_MEMORY, owner="o", retention=Retention.days(1))
        b = GraphScope("t", ScopeKind.USER_MEMORY, owner="o", retention=Retention.days(9))
        assert a.key() == b.key()
        assert GraphScope("t", ScopeKind.SESSION_DOCUMENT, registration_id="o").key() != a.key()
        assert GraphScope("t2", ScopeKind.USER_MEMORY, owner="o", retention=Retention.days(1)).key() != a.key()

    def test_retention_must_be_a_positive_whole_number_of_seconds(self):
        for bad in (0, -5, 1.5, True):
            with pytest.raises(GraphContractError):
                Retention(bad)


class TestProvenance:
    def test_every_required_field_is_enforced(self):
        for name in ("source_id", "source_version", "content_hash", "evidence_span", "extractor", "confidence",
                     "recorded_at", "scope"):
            kw = {name: None if name in ("evidence_span", "extractor", "scope") else ""}
            with pytest.raises(GraphContractError):
                prov(**kw)

    def test_an_edge_cannot_be_built_without_provenance(self):
        with pytest.raises(GraphContractError):
            Edge("core.depends_on", "a", "b", None)
        with pytest.raises(TypeError):
            Edge("core.depends_on", "a", "b")  # type: ignore[call-arg]

    @pytest.mark.parametrize("bad", [0.5, True, "1.5", "-0.1", "high", "NaN"])
    def test_confidence_is_a_decimal_string_in_unit_range(self, bad):
        with pytest.raises(GraphContractError):
            prov(confidence=bad)

    def test_confidence_is_normalised(self):
        assert prov(confidence="0.90").confidence == "0.9" and prov(confidence="1.0").confidence == "1"

    @pytest.mark.parametrize("bad", ["2026-01-01", "2026-01-01T00:00:00", "2026-01-01T00:00:00+02:00",
                                     "2026-13-01T00:00:00Z", "yesterday"])
    def test_timestamps_are_utc_instants(self, bad):
        with pytest.raises(GraphContractError):
            prov(recorded_at=bad)
        with pytest.raises(GraphContractError):
            prov(valid_from=bad)

    def test_validity_window_must_not_be_empty(self):
        with pytest.raises(GraphContractError):
            prov(valid_from="2026-02-01T00:00:00Z", valid_to="2026-02-01T00:00:00Z")
        assert prov(valid_from="2026-02-01T00:00:00.500000Z").valid_from == "2026-02-01T00:00:00.5Z"

    def test_extractor_kinds_are_closed(self):
        assert {k.value for k in ExtractorKind} == {"rule", "model", "human", "import"}
        with pytest.raises(GraphContractError):
            Extractor("oracle", "x", "1")

    def test_a_quote_is_grounded_by_its_hash(self):
        span = EvidenceSpan.of_quote("§4", "within ten days")
        assert span.matches("within ten days") and not span.matches("within nine days")
        assert quote_hash("é") == quote_hash("é")        # NFC, like every rcv1 string
        with pytest.raises(GraphContractError):
            quote_hash("")


class TestEdgeIdentity:
    def test_id_is_a_content_hash_of_the_claim(self):
        e = edge()
        assert e.id == canonical.content_hash(e.canonical_form()) and e.id.startswith("rcv1:")

    @pytest.mark.parametrize("change", [
        {"confidence": "0.1"}, {"recorded_at": "2030-01-01T00:00:00Z"},
    ])
    def test_custody_is_excluded(self, change):
        assert edge(**change).id == edge().id

    def test_status_and_import_marker_are_custody(self):
        e = edge()
        assert replace(e, status="disabled").id == e.id
        assert replace(e, imported_from="rcv1:" + "b" * 64).id == e.id

    @pytest.mark.parametrize("change", [
        {"source_id": "other"}, {"source_version": "v2"}, {"content_hash": "rcv1:" + "c" * 64},
        {"evidence_span": EvidenceSpan.of_quote("p1", "other text")},
        {"evidence_span": EvidenceSpan.of_quote("p2", "text")},
        {"extractor": Extractor("rule", "x", "2")}, {"extractor": Extractor("model", "x", "1")},
        {"scope": ScopeRef("t2", ScopeKind.SESSION_DOCUMENT, "r1")},
        {"valid_from": "2026-02-01T00:00:00Z"}, {"valid_to": "2027-02-01T00:00:00Z"},
    ])
    def test_the_claim_and_where_it_comes_from_are_identity(self, change):
        assert edge(**change).id != edge().id

    def test_type_and_endpoints_are_identity(self):
        e = edge()
        assert replace(e, relation_type="core.calls").id != e.id
        assert replace(e, src="b", dst="a").id != e.id

    def test_a_forged_id_is_refused_on_parse(self):
        d = edge().to_dict()
        d["id"] = "rcv1:" + "0" * 64
        with pytest.raises(GraphContractError):
            Edge.from_dict(d)
        d = edge().to_dict()
        d["provenance"]["confidence"] = "0.1"          # custody may change without changing the id
        assert Edge.from_dict(d).provenance.confidence == "0.1"

    def test_the_wire_form_round_trips_and_rejects_unknown_fields(self):
        e = edge(valid_from="2026-02-01T00:00:00Z")
        assert Edge.from_dict(json.loads(json.dumps(e.to_dict()))) == e
        d = e.to_dict()
        d["extra"] = 1
        with pytest.raises(GraphContractError):
            Edge.from_dict(d)
        d = e.to_dict()
        del d["provenance"]
        with pytest.raises(GraphContractError):
            Edge.from_dict(d)

    def test_nodes_carry_no_free_properties_and_the_label_is_not_identity(self):
        n = Node("a", "section", SCOPE, T0, label="One")
        assert replace(n, label="Two").id == n.id and Node("a", "document", SCOPE, T0).id != n.id
        assert "properties" not in n.to_dict() and Node.from_dict(n.to_dict()) == n
        with pytest.raises(GraphContractError):
            Node("a", "Bad Type", SCOPE, T0)


class TestSnapshotId:
    def test_it_is_a_function_of_edges_and_coverage_only(self):
        e1, e2 = edge(), replace(edge(), dst="c")
        cov = [CoverageRecord("doc", "v1", "core.depends_on", CoverageStatus.COMPLETE)]
        base = compute_snapshot_id(SCOPE, [e1, e2], cov)
        assert base == compute_snapshot_id(SCOPE, [e2, e1], cov)                           # order-free
        assert base == compute_snapshot_id(SCOPE, [edge(confidence="0.2"), e2], cov)       # custody-free
        assert base != compute_snapshot_id(SCOPE, [e1], cov)
        assert base != compute_snapshot_id(SCOPE, [e1, e2], [])
        assert base != compute_snapshot_id(SCOPE, [e1, e2], [replace(cov[0], status="partial")])
        assert base != compute_snapshot_id(SCOPE, [e1.with_status("disabled"), e2], cov)   # review state counts
        assert compute_snapshot_id(SCOPE, [], []) != compute_snapshot_id(ScopeRef("t2", "session_document", "r1"), [], [])


class TestRequest:
    def kw(self, **over):
        base = dict(seeds=("a",), relation_types=("core.depends_on",), direction="out", max_depth=2, max_nodes=10,
                    timeout_ms=100)
        base.update(over)
        return base

    def test_the_three_bounds_are_required(self):
        for missing in ("max_depth", "max_nodes", "timeout_ms", "direction", "seeds", "relation_types"):
            kw = self.kw()
            del kw[missing]
            with pytest.raises(TypeError):
                TraversalRequest(**kw)
        with pytest.raises(TypeError):
            TraversalRequest(("a",), ("core.depends_on",), "out", 2, 10, 100)  # keyword-only

    @pytest.mark.parametrize("over", [{"max_depth": 0}, {"max_nodes": 0}, {"timeout_ms": 0}, {"max_depth": 1.5},
                                      {"token_budget": 0}, {"seeds": ()}, {"relation_types": ()}, {"direction": "up"},
                                      {"as_of": "tomorrow"}, {"seeds": ("",)}, {"max_depth": True}])
    def test_malformed_requests_are_refused(self, over):
        with pytest.raises((RequestError, GraphContractError)):
            TraversalRequest(**self.kw(**over))

    def test_seeds_are_deduplicated_and_ordered(self):
        r = TraversalRequest(**self.kw(seeds=("b", "a", "b")))
        assert r.seeds == ("a", "b") and r.direction is Direction.OUT

    def test_hard_caps_are_contract_constants(self):
        assert (MAX_DEPTH_HARD_CAP, MAX_NODES_HARD_CAP, MAX_TIMEOUT_MS_HARD_CAP) == (8, 10_000, 10_000)


def result(**over):
    base = dict(scope=SCOPE, snapshot_id="rcv1:" + "d" * 64, hits=(GraphHit("a", "a", 0),), nodes=(Node("a", "e", SCOPE, T0),),
                edges=(), truncation_reasons=(),
                completeness=Completeness((CoverageRecord("doc", "v1", "core.depends_on", CoverageStatus.COMPLETE),), True),
                effective=EffectiveBounds(2, 10, 100))
    base.update(over)
    return TraversalResult(**base)


class TestResultHonesty:
    def test_exact_and_complete_are_distinct_and_semantic_is_never_claimed(self):
        r = result()
        assert r.exact and r.complete and r.semantic_verification == NOT_CLAIMED == "not_claimed"
        small_exact_but_unknown = result(completeness=Completeness(
            (CoverageRecord("doc", "v1", "core.depends_on", CoverageStatus.UNKNOWN),), True))
        assert small_exact_but_unknown.exact and not small_exact_but_unknown.complete

    def test_semantic_verification_cannot_be_set(self):
        with pytest.raises(GraphContractError):
            result(semantic_verification="verified")
        with pytest.raises(GraphContractError):
            result(semantic_verification="")
        d = result().to_dict()
        d["semantic_verification"] = "verified"
        with pytest.raises(GraphContractError):
            TraversalResult.from_dict(d)

    @pytest.mark.parametrize("statuses,expected", [
        ([CoverageStatus.COMPLETE], True), ([CoverageStatus.COMPLETE, CoverageStatus.PARTIAL], False),
        ([CoverageStatus.COMPLETE, CoverageStatus.UNKNOWN], False), ([CoverageStatus.UNKNOWN], False), ([], False)])
    def test_complete_is_derived_from_coverage(self, statuses, expected):
        records = tuple(CoverageRecord(f"d{i}", "v1", "core.depends_on", s) for i, s in enumerate(statuses))
        c = Completeness(records, True)
        assert c.complete is expected
        assert (c.gaps == ()) is expected

    def test_a_truncated_or_unresolved_traversal_is_never_complete(self):
        ok = (CoverageRecord("d", "v1", "core.depends_on", CoverageStatus.COMPLETE),)
        assert not Completeness(ok, False).complete
        assert not Completeness(ok, True, ("ghost",)).complete
        r = result(truncation_reasons=("max_nodes",), completeness=Completeness(ok, False))
        assert r.truncated and not r.exact and not r.complete

    def test_exhaustive_must_agree_with_truncation(self):
        ok = (CoverageRecord("d", "v1", "core.depends_on", CoverageStatus.COMPLETE),)
        with pytest.raises(GraphContractError):
            result(truncation_reasons=("max_nodes",), completeness=Completeness(ok, True))
        with pytest.raises(GraphContractError):
            result(truncation_reasons=(), completeness=Completeness(ok, False))

    def test_complete_cannot_be_forged_on_the_wire(self):
        d = result().to_dict()
        d["completeness"]["complete"] = False
        with pytest.raises(GraphContractError):
            TraversalResult.from_dict(d)
        d = result().to_dict()
        d["exact"] = False
        with pytest.raises(GraphContractError):
            TraversalResult.from_dict(d)

    def test_a_result_round_trips(self):
        r = result(truncation_reasons=(TruncationReason.TIMEOUT,),
                   completeness=Completeness((), False, ("x",)), clamped=("max_depth",), query_name="q",
                   parameters_digest="rcv1:" + "e" * 64)
        assert TraversalResult.from_dict(json.loads(json.dumps(r.to_dict()))).to_dict() == r.to_dict()

    def test_token_estimates_are_positive_and_reproducible(self):
        n = Node("a", "e", SCOPE, T0, label="x" * 100)
        assert estimate_node_tokens(n) == estimate_node_tokens(dataclasses.replace(n)) > 25


def test_floats_are_refused_in_every_canonical_form():
    with pytest.raises(canonical.CanonicalizationError):
        canonical.canonical_json({"confidence": 0.9})
