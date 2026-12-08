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
from .analysis import AnalysisReason
from .decision import DECISION_SCHEMA, ENTRY_KINDS, ENTRY_LABELS, SUPPORTED_CONTRACT_VERSIONS
from .resolved import (CONTEXT_SCHEMA, CONTEXT_SCHEMA_V2, FACT_SCHEMA, FACT_SCHEMA_V2,  # noqa: I001
                       BasisKind, ConditionState, EvidenceKind, EvidenceRole, FactStatus,
                       ROUNDING_EXACT, TRANSFORMATIONS, Uncertainty, VerificationState)
from .typed_value import CANONICAL_DURATION_UNITS, RATE_PERIODS, ValueKind
from .vocabulary import VOCABULARY_SCHEMA, Directionality
from .x_contracts import CHANGE_OPS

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
                      "scope": _ref("ScopeRef"), "recorded_at": TS, "label": {"type": "string", "maxLength": 500},
                      "value": _ref("TypedValue")},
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
    defs.update(_fact_defs())
    return {"$schema": DIALECT, "$id": "https://schemas.redevops.io/aos.graph/v1.json", "title": "aos.graph/v1",
            "description": "Wire forms of the graph contracts. Structure only; digests are in golden/graph.json.",
            "$defs": defs}


DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}
DECIMAL = {"type": "string", "pattern": r"^-?(0|[1-9][0-9]*)(\.[0-9]*[1-9])?$"}
RAW = {"type": "string", "minLength": 1, "maxLength": 1000}
CURRENCY = {"type": "string", "pattern": r"^[A-Z]{3}$"}


def _typed_value_defs() -> Dict[str, Any]:
    """``TypedValue``: one object shape per kind (``oneOf``), each closed."""
    money = {"kind": {"const": ValueKind.MONEY.value}, "amount_minor": {"type": "integer"}, "currency": CURRENCY,
             "minor_exponent": {"type": "integer", "minimum": 0, "maximum": 4}}
    shapes = {
        "money": (money, ["amount_minor", "currency", "minor_exponent"]),
        "duration": ({"kind": {"const": "duration"}, "amount": DECIMAL,
                      "unit": {"enum": [u.value for u in CANONICAL_DURATION_UNITS]}}, ["amount", "unit"]),
        "date": ({"kind": {"const": "date"}, "date": DATE}, ["date"]),
        "count": ({"kind": {"const": "count"}, "n": {"type": "integer"}}, ["n"]),
        "percent": ({"kind": {"const": "percent"}, "amount": DECIMAL}, ["amount"]),
        "rate": ({"kind": {"const": "rate"}, "per": {"enum": [u.value for u in RATE_PERIODS]},
                  "quantity": _ref("RateQuantity")}, ["per", "quantity"]),
        "none": ({"kind": {"const": "none"}}, []),
        "text": ({"kind": {"const": "text"}, "text": {"type": "string", "minLength": 1, "maxLength": 2000}}, ["text"]),
    }
    assert set(shapes) == {k.value for k in ValueKind}
    one = [_obj({**props, "raw": RAW}, ["kind", *req, "raw"]) for props, req in shapes.values()]
    quantity = [_obj(shapes[k][0], ["kind", *shapes[k][1]]) for k in ("money", "percent", "count")]
    return {"TypedValue": {"oneOf": one}, "RateQuantity": {"oneOf": quantity}}


def _fact_defs() -> Dict[str, Any]:
    """``ReaderScope``, ``CrossScopeRelation``, ``ResolvedFact`` and ``ResolvedContext`` (structure only; the status
    rules are enforced by the Python models and pinned by ``golden/graph_facts.json``)."""
    enum = lambda cls: {"enum": [m.value for m in cls]}  # noqa: E731
    arr = lambda item: {"type": "array", "items": item}  # noqa: E731
    span = _ref("EvidenceSpan")
    defs: Dict[str, Any] = _typed_value_defs()
    defs.update({
        "ReaderScope": _obj({"digest": HASH, "scopes": {"type": "array", "minItems": 1, "items": _ref("ScopeRef")}},
                            ["digest", "scopes"]),
        "CrossScopeRelation": _obj({"id": HASH, "edge": _ref("Edge"),
                                    "spans": {"type": "array", "minItems": 2, "items": _ref("ScopeRef")}},
                                   ["id", "edge", "spans"]),
        "SlotRef": _obj({"family": STR, "key": STR, "label": {"type": "string", "minLength": 1, "maxLength": 500},
                         "term": STR}, ["family", "key", "label"]),
        "EvidenceItem": _obj({
            "ref": STR, "role": enum(EvidenceRole), "status": enum(FactStatus), "kind": enum(EvidenceKind),
            "scope": _ref("ScopeRef"), "source_id": STR, "source_version": {"type": "string", "minLength": 1,
                                                                              "maxLength": 200},
            "content_hash": HASH, "span": span, "extractor": _ref("Extractor"),
            "verification": {"enum": [v.value for v in VerificationState if v is not VerificationState.REFUTED]},
            "value": _ref("TypedValue"), "effective_from": DATE, "superseded_by": STR,
            "confirmation": _ref("HumanConfirmation"), "text": _ref("EvidenceText"), "signed": DATE,
            "prevails": STR},
            ["ref", "role", "status", "kind", "scope", "source_id", "source_version", "content_hash", "span",
             "extractor", "verification"]),
        "EvidenceText": _obj({"start": {"type": "integer", "minimum": 0, "maximum": 2147483648},
                              "end": {"type": "integer", "minimum": 1, "maximum": 2147483648},
                              "text": {"type": "string", "minLength": 1, "maxLength": 4000}}, ["start", "end", "text"]),
        "Derivation": _obj({"transformation": {"enum": sorted(TRANSFORMATIONS)},
                            "inputs": {"type": "array", "minItems": 1, "items": STR}, "result": _ref("TypedValue"),
                            "rounding": {"const": ROUNDING_EXACT}}, ["transformation", "inputs", "result", "rounding"]),
        "ChainStep": _obj({
            "change": STR, "op": {"enum": list(CHANGE_OPS)},
            "verification": {"enum": [v.value for v in VerificationState if v is not VerificationState.REFUTED]},
            "spans": {"type": "array", "minItems": 1, "items": _ref("ScopeRef")},
            "condition_state": enum(ConditionState), "effective_from": DATE, "precedence": STR,
            "confirmation": _ref("HumanConfirmation"), "target": STR},
            ["change", "op", "verification", "spans", "condition_state"]),
        "ResolutionBasis": _obj({"kind": enum(BasisKind), "ref": STR,
                                 "detail": {"type": "string", "minLength": 1, "maxLength": 500}}, ["kind"]),
        "Alternative": _obj({"refs": {"type": "array", "minItems": 1, "items": STR}, "basis": enum(BasisKind),
                             "value": _ref("TypedValue"), "applies_from": DATE}, ["refs", "basis"]),
        "ResolvedFact": _obj({
            "schema": {"enum": [FACT_SCHEMA, FACT_SCHEMA_V2]}, "slot": _ref("SlotRef"), "as_of": DATE, "status": enum(FactStatus),
            "value": _ref("TypedValue"), "evidence": arr(_ref("EvidenceItem")),
            "completeness": _ref("Completeness"), "snapshot_id": HASH, "reader_scope": _ref("ReaderScope"),
            "chain": arr(_ref("ChainStep")), "basis": arr(_ref("ResolutionBasis")),
            "alternatives": arr(_ref("Alternative")), "uncertainty": arr(enum(Uncertainty)),
            "gaps": arr({"type": "string", "minLength": 1, "maxLength": 500}), "analysis": _ref("FactAnalysis"),
            "derivation": _ref("Derivation")},
            ["schema", "slot", "as_of", "status", "evidence", "completeness", "snapshot_id", "reader_scope", "chain",
             "basis", "alternatives", "uncertainty", "gaps"]),
        "Passage": _obj({"id": STR, "scope": _ref("ScopeRef"), "source_id": STR,
                         "source_version": {"type": "string", "minLength": 1, "maxLength": 200}, "span": span},
                        ["id", "scope", "source_id", "source_version", "span"]),
        "LineAnnotation": _obj({"line_id": STR, "passage_id": STR, "slot": STR, "ref": STR,
                                "status": enum(FactStatus)}, ["line_id", "passage_id", "slot", "ref", "status"]),
        "ResolvedContext": _obj({
            "schema": {"enum": [CONTEXT_SCHEMA, CONTEXT_SCHEMA_V2]}, "snapshot_id": HASH, "as_of": DATE,
            "reader_scope": _ref("ReaderScope"), "passages": arr(_ref("Passage")),
            "line_annotations": arr(_ref("LineAnnotation")), "facts": arr(_ref("ResolvedFact")),
            "gaps": arr({"type": "string", "minLength": 1, "maxLength": 500}), "analysis": arr(_ref("DocumentAnalysis"))},
            ["schema", "snapshot_id", "as_of", "reader_scope", "passages", "line_annotations", "facts", "gaps"]),
        "DocumentAnalysis": _obj({
            "source_id": STR, "source_version": {"type": "string", "minLength": 1, "maxLength": 200}, "path": STR,
            "reasons": arr(enum(AnalysisReason)), "complete": {"type": "boolean"},
            "unresolved_candidates": {"type": "integer", "minimum": 0}, "pending_confirmations": {"type": "integer", "minimum": 0},
            "detail": {"type": "string", "maxLength": 500}},
            ["source_id", "source_version", "reasons", "complete"]),
        "FactAnalysis": _obj({"documents": arr(_ref("DocumentAnalysis")), "reasons": arr(enum(AnalysisReason)),
                              "verifier_version": {"type": "string", "minLength": 1, "maxLength": 100},
                              "analysed_at": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"},
                              "complete": {"type": "boolean"}},
                             ["documents", "reasons", "verifier_version", "analysed_at", "complete"]),
        "ResolutionInputs": _obj({"documents": arr(STR), "extractor_version": STR, "linker_version": STR,
                                  "verifier_version": STR, "confirmations": arr(STR)},
                                 ["documents", "extractor_version", "linker_version", "verifier_version", "confirmations"]),
        "DecisionEntry": _obj({"fact_ref": STR, "resolution_version": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                               "kind": {"enum": list(ENTRY_KINDS)}, "ref": STR, "label": {"enum": sorted(ENTRY_LABELS)},
                               "value": _ref("TypedValue")},
                              ["fact_ref", "resolution_version", "kind", "ref", "label"]),
        "FactDecision": _obj({
            "schema": {"const": DECISION_SCHEMA}, "contract_version": {"enum": list(SUPPORTED_CONTRACT_VERSIONS)},
            "fact_ref": STR, "as_of": DATE, "snapshot_id": HASH,
            "resolution_version": {"type": "string", "pattern": "^[0-9a-f]{64}$"}, "inputs": _ref("ResolutionInputs"),
            "status": enum(FactStatus), "analysis_complete": {"type": "boolean"}, "presentable_current": {"type": "boolean"},
            "value": _ref("TypedValue"), "reasons": arr(STR), "citations": arr(_ref("DecisionEntry")),
            "candidates": arr(_ref("DecisionEntry")), "history": arr(_ref("DecisionEntry")),
            "confirmations": arr(_ref("DecisionEntry"))},
            ["schema", "contract_version", "fact_ref", "as_of", "snapshot_id", "resolution_version", "inputs", "status",
             "analysis_complete", "presentable_current", "reasons", "citations", "candidates", "history", "confirmations"]),
        "ResolutionResponse": _obj({"schema": {"const": "aos.resolution-response/v1"},
                                    "contract_version": {"enum": list(SUPPORTED_CONTRACT_VERSIONS)},
                                    "context": _ref("ResolvedContextV2"), "decisions": arr(_ref("FactDecision"))},
                                   ["schema", "contract_version", "context", "decisions"]),
        "HumanConfirmation": _obj({
            "person": {"type": "string", "minLength": 1, "maxLength": 200},
            "at": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"},
            "binding": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "verifier_version": {"type": "string", "minLength": 1, "maxLength": 100},
            "documents": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1, "maxLength": 200}},
            "approval_ref": {"type": "string", "minLength": 1, "maxLength": 500},
            "signature_ref": {"type": "string", "minLength": 1, "maxLength": 500}, "relation": {"type": "object"}},
            ["person", "at", "binding", "verifier_version", "documents", "approval_ref", "signature_ref"]),
    })
    # what JSON Schema can express of the analysis and decision rules (the rest is enforced by the Python validator only)
    t = lambda name: {"const": True} if name else {"const": False}  # noqa: E731
    defs["DocumentAnalysis"]["allOf"] = [
        {"if": {"properties": {"complete": t(1)}}, "then": {"properties": {"reasons": {"maxItems": 0}}}},
        {"if": {"properties": {"complete": t(0)}}, "then": {"properties": {"reasons": {"minItems": 1}}}},
        {"if": {"required": ["unresolved_candidates"], "properties": {"unresolved_candidates": {"minimum": 1}}},
         "then": {"properties": {"reasons": {"contains": {"const": "unread_candidates"}}}}},
        {"if": {"required": ["pending_confirmations"], "properties": {"pending_confirmations": {"minimum": 1}}},
         "then": {"properties": {"reasons": {"contains": {"const": "unconfirmed"}}}}}]
    defs["FactAnalysis"]["allOf"] = [
        {"if": {"properties": {"complete": t(1)}},
         "then": {"properties": {"reasons": {"maxItems": 0}, "documents": {"minItems": 1}}}}]
    defs["FactDecision"]["allOf"] = [
        {"if": {"properties": {"presentable_current": t(0)}}, "then": {"not": {"required": ["value"]}}},
        {"if": {"properties": {"presentable_current": t(1)}},
         "then": {"required": ["value"], "properties": {"analysis_complete": t(1), "status": {"enum": ["in_force", "deleted"]}}}}]
    defs["FactDecision"]["properties"]["reasons"] = {"type": "array", "uniqueItems": True, "items": {
        "enum": sorted({r.value for r in AnalysisReason} | {u.value for u in Uncertainty} | {"unsupported_version"})}}
    defs["ResolvedFactV2"] = {**defs["ResolvedFact"], "properties": {**defs["ResolvedFact"]["properties"],
                                                                   "schema": {"const": FACT_SCHEMA_V2}},
                              "required": [*defs["ResolvedFact"]["required"], "analysis"]}
    defs["ResolvedContextV2"] = {**defs["ResolvedContext"], "properties": {
        **defs["ResolvedContext"]["properties"], "schema": {"const": CONTEXT_SCHEMA_V2},
        "facts": {"type": "array", "items": _ref("ResolvedFactV2")}},
        "required": [*defs["ResolvedContext"]["required"], "analysis"]}
    defs["ResolutionInputs"]["properties"]["documents"] = {"type": "array", "minItems": 1, "uniqueItems": True, "items": STR}
    return defs


def render() -> str:
    return json.dumps(schema(), indent=2, sort_keys=True) + "\n"


def main(argv: "list[str] | None" = None) -> int:
    path = pathlib.Path((argv or sys.argv[1:] or [str(DEFAULT_PATH)])[0])
    path.write_text(render(), encoding="utf-8")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
