"""JSON Schema (draft 2020-12) for the graph wire forms, for non-Python consumers.

Hand-written (the graph models are small and their wire shapes are fixed by ``to_dict``), and checked against
the Python models by ``tests/test_graph_schema_export.py``: every example the models emit must validate, and
the structural refusals (unknown fields, missing provenance, a ``semantic_verification`` other than
``not_claimed``) must fail. It states structure; the digests and cross-field rules are carried by
``golden/graph.json``.

Regenerate with ``python -m runtime_contracts.graph.schema_export``; a test fails if the committed file differs.
"""
from __future__ import annotations

import json
import pathlib
import sys
from typing import Any, Dict

from .models import (MAX_DEPTH_HARD_CAP, MAX_NODES_HARD_CAP, MAX_SEEDS, MAX_TIMEOUT_MS_HARD_CAP, NOT_CLAIMED,
                     CoverageStatus, Direction, ExtractorKind, ScopeKind, TruncationReason)
from .pack import PACK_SCHEMA
from .vocabulary import VOCABULARY_SCHEMA, Directionality

DIALECT = "https://json-schema.org/draft/2020-12/schema"
DEFAULT_PATH = pathlib.Path(__file__).resolve().parents[2] / "golden" / "graph.schema.json"
HASH = {"type": "string", "pattern": r"^rcv1:[0-9a-f]{64}$"}
TS = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$"}
STR = {"type": "string", "minLength": 1, "maxLength": 512}
RELTYPE = {"type": "string", "pattern": r"^(core\.[a-z][a-z0-9_]{0,63}|x-[a-z][a-z0-9]*(-[a-z0-9]+)*\.[a-z][a-z0-9_]{0,63})$"}


def _obj(props: Dict[str, Any], required: list, **extra: Any) -> Dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False, **extra}


def _ref(name: str) -> Dict[str, Any]:
    return {"$ref": f"#/$defs/{name}"}


def schema() -> Dict[str, Any]:
    defs: Dict[str, Any] = {
        "ScopeRef": _obj({"tenant": STR, "kind": {"enum": [k.value for k in ScopeKind]}, "subject": STR},
                         ["tenant", "kind", "subject"]),
        "Extractor": _obj({"kind": {"enum": [k.value for k in ExtractorKind]},
                           "id": {"type": "string", "minLength": 1, "maxLength": 200},
                           "version": {"type": "string", "minLength": 1, "maxLength": 200}}, ["kind", "id", "version"]),
        "EvidenceSpan": _obj({"locator": {"type": "string", "minLength": 1, "maxLength": 1000}, "quote_hash": HASH},
                             ["locator", "quote_hash"]),
        "Provenance": _obj({
            "source_id": STR, "source_version": {"type": "string", "minLength": 1, "maxLength": 200},
            "content_hash": HASH, "evidence_span": _ref("EvidenceSpan"), "extractor": _ref("Extractor"),
            "confidence": {"type": "string", "pattern": r"^(0|1|0\.[0-9]*[1-9])$"}, "recorded_at": TS,
            "scope": _ref("ScopeRef"), "valid_from": TS, "valid_to": TS},
            ["source_id", "source_version", "content_hash", "evidence_span", "extractor", "confidence", "recorded_at",
             "scope"]),
        "Node": _obj({"id": HASH, "ref": STR, "node_type": {"type": "string", "pattern": r"^[a-z][a-z0-9_.-]{0,63}$"},
                      "scope": _ref("ScopeRef"), "recorded_at": TS, "label": {"type": "string", "maxLength": 500}},
                     ["id", "ref", "node_type", "scope", "recorded_at"]),
        "Edge": _obj({"id": HASH, "relation_type": RELTYPE, "src": STR, "dst": STR, "provenance": _ref("Provenance")},
                     ["id", "relation_type", "src", "dst", "provenance"]),
        "CoverageRecord": _obj({"source_id": STR, "source_version": STR, "relation_type": RELTYPE,
                                "status": {"enum": [s.value for s in CoverageStatus]}},
                               ["source_id", "source_version", "relation_type", "status"]),
        "GraphHit": _obj({"node_ref": STR, "seed": STR, "depth": {"type": "integer", "minimum": 0},
                          "path": {"type": "array", "items": HASH}}, ["node_ref", "seed", "depth", "path"]),
        "Completeness": _obj({"coverage": {"type": "array", "items": _ref("CoverageRecord")},
                              "exhaustive": {"type": "boolean"},
                              "unresolved_seeds": {"type": "array", "items": STR}, "complete": {"type": "boolean"}},
                             ["coverage", "exhaustive", "unresolved_seeds", "complete"]),
        "TraversalResult": _obj({
            "scope": _ref("ScopeRef"), "snapshot_id": HASH, "hits": {"type": "array", "items": _ref("GraphHit")},
            "nodes": {"type": "array", "items": _ref("Node")}, "edges": {"type": "array", "items": _ref("Edge")},
            "truncated": {"type": "boolean"}, "exact": {"type": "boolean"},
            "truncation_reasons": {"type": "array", "items": {"enum": [r.value for r in TruncationReason]}},
            "completeness": _ref("Completeness"),
            "effective": _obj({"max_depth": {"type": "integer", "minimum": 1, "maximum": MAX_DEPTH_HARD_CAP},
                               "max_nodes": {"type": "integer", "minimum": 1, "maximum": MAX_NODES_HARD_CAP},
                               "timeout_ms": {"type": "integer", "minimum": 1, "maximum": MAX_TIMEOUT_MS_HARD_CAP}},
                              ["max_depth", "max_nodes", "timeout_ms"]),
            "clamped": {"type": "array", "items": {"enum": ["max_depth", "max_nodes", "timeout_ms"]}},
            "semantic_verification": {"const": NOT_CLAIMED},
            "query_name": {"type": "string"}, "parameters_digest": HASH},
            ["scope", "snapshot_id", "hits", "nodes", "edges", "truncated", "exact", "truncation_reasons",
             "completeness", "effective", "clamped", "semantic_verification"]),
        "TraversalRequest": _obj({
            "seeds": {"type": "array", "items": STR, "minItems": 1, "maxItems": MAX_SEEDS},
            "relation_types": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "direction": {"enum": [d.value for d in Direction]},
            "max_depth": {"type": "integer", "minimum": 1}, "max_nodes": {"type": "integer", "minimum": 1},
            "timeout_ms": {"type": "integer", "minimum": 1}, "token_budget": {"type": "integer", "minimum": 1},
            "as_of": TS}, ["seeds", "relation_types", "direction", "max_depth", "max_nodes", "timeout_ms"]),
        "PackManifest": _obj({
            "schema": {"const": PACK_SCHEMA}, "scope": _ref("ScopeRef"),
            "counts": _obj({"nodes": {"type": "integer", "minimum": 0}, "edges": {"type": "integer", "minimum": 0}},
                           ["nodes", "edges"]),
            "digest": HASH, "relation_types": {"type": "array", "items": RELTYPE}, "snapshot_id": HASH,
            "coverage": {"const": "not_transferred"}, "trust": {"const": "untrusted_claims"}},
            ["schema", "scope", "counts", "digest", "relation_types", "snapshot_id", "coverage", "trust"]),
        "VocabularyDocument": _obj({
            "schema": {"const": VOCABULARY_SCHEMA}, "domain": {"type": "string", "pattern": r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"},
            "description": {"type": "string"},
            "types": {"type": "array", "minItems": 1, "items": _obj({
                "name": {"type": "string", "pattern": r"^x-[a-z][a-z0-9]*(-[a-z0-9]+)*\.[a-z][a-z0-9_]{0,63}$"},
                "directionality": {"enum": [d.value for d in Directionality]},
                "transitive": {"type": "boolean"}, "closure": {"type": "boolean"},
                "description": {"type": "string", "maxLength": 500}},
                ["name", "directionality", "transitive", "closure"])}},
            ["schema", "domain", "types"]),
    }
    return {"$schema": DIALECT, "$id": "https://schemas.redevops.io/aos.graph/v1.json", "title": "aos.graph/v1",
            "description": "Wire forms of the graph contracts. Structure only; digests are in golden/graph.json.",
            "$defs": defs}


def render() -> str:
    return json.dumps(schema(), indent=2, sort_keys=True) + "\n"


def main(argv: "list[str] | None" = None) -> int:
    path = pathlib.Path((argv or sys.argv[1:] or [str(DEFAULT_PATH)])[0])
    path.write_text(render(), encoding="utf-8")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
