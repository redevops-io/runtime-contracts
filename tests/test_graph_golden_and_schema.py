"""Golden vectors and the JSON Schema for the graph wire forms.

The committed files are the reference: any change to canonicalization, to what is identity, or to a wire shape
is a deliberate fixture update. A port in another language reproduces ``golden/graph.json`` or it does not
conform.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re

from golden.graph import PATH, cases, dump, edge
from runtime_contracts import canonical
from runtime_contracts.graph import GraphPack, Node, ScopeRef, TraversalResult, Vocabulary, schema_export
from runtime_contracts.graph.schema_export import DEFAULT_PATH

GOLDEN = json.loads(PATH.read_text())
SCHEMA = json.loads(DEFAULT_PATH.read_text())
DEFS = SCHEMA["$defs"]


def test_the_committed_golden_file_still_reproduces():
    assert PATH.read_text() == dump(cases())


def test_every_vector_is_reproducible_from_its_input_alone():
    for v in GOLDEN["vectors"]:
        assert canonical.canonical_json(v["input"]) == v["canonical_json"], v["id"]
        assert hashlib.sha256(v["canonical_json"].encode()).hexdigest() == v["sha256_hex"], v["id"]
        assert v["rcv1"] == f"rcv1:{v['sha256_hex']}", v["id"]


def test_the_stated_equalities_and_differences_hold():
    ids = GOLDEN["ids"]
    for a, b in GOLDEN["relations"]["equal"]:
        assert ids[a] == ids[b], (a, b)
    for a, b in GOLDEN["relations"]["different"]:
        assert ids[a] != ids[b], (a, b)


def test_the_pack_vector_verifies_and_its_lines_are_canonical():
    p = GOLDEN["pack"]
    pack = GraphPack(p["manifest"], tuple(p["node_lines"]), tuple(p["edge_lines"]))
    nodes, edges = pack.verify()
    assert pack.digest == p["digest"] and len(nodes) == 2 and len(edges) == 1
    for line in (*p["node_lines"], *p["edge_lines"]):
        assert canonical.canonical_json(json.loads(line)) == line


def test_the_vocabulary_vector_matches_the_registry():
    v = GOLDEN["vocabulary"]
    assert v["digest"] == Vocabulary.core().digest()
    assert {t["name"] for t in v["core_types"]} == {t.name for t in Vocabulary.core().types()}
    assert v["aliases"]["DEPENDS_ON"] == "core.depends_on" and v["aliases"]["CALLS"] == "core.calls"


def test_the_caps_are_pinned():
    assert GOLDEN["hard_caps"] == {"max_depth": 8, "max_nodes": 10000, "timeout_ms": 10000, "max_seeds": 100,
                                   "max_edges": 50000}


# ------------------------------------------------------------------------------------------ schema
def validate(instance, schema, path="$"):
    """Errors for the keywords the exporter emits (a small validator; no JSON Schema library is a dependency)."""
    if "$ref" in schema:
        return validate(instance, DEFS[schema["$ref"].rsplit("/", 1)[1]], path)
    errors = []
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in enum")
    kind = schema.get("type")
    if kind == "string":
        if not isinstance(instance, str):
            return errors + [f"{path}: not a string"]
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: {instance!r} does not match {schema['pattern']}")
        if len(instance) < schema.get("minLength", 0) or len(instance) > schema.get("maxLength", 10 ** 9):
            errors.append(f"{path}: length")
    elif kind == "integer":
        if isinstance(instance, bool) or not isinstance(instance, int):
            return errors + [f"{path}: not an integer"]
        if instance < schema.get("minimum", -10 ** 18) or instance > schema.get("maximum", 10 ** 18):
            errors.append(f"{path}: out of range")
    elif kind == "boolean":
        if not isinstance(instance, bool):
            errors.append(f"{path}: not a boolean")
    elif kind == "array":
        if not isinstance(instance, list):
            return errors + [f"{path}: not an array"]
        if not schema.get("minItems", 0) <= len(instance) <= schema.get("maxItems", 10 ** 9):
            errors.append(f"{path}: item count")
        for i, item in enumerate(instance):
            errors += validate(item, schema.get("items", {}), f"{path}[{i}]")
    elif kind == "object":
        if not isinstance(instance, dict):
            return errors + [f"{path}: not an object"]
        errors += [f"{path}: missing {r}" for r in schema.get("required", []) if r not in instance]
        props = schema.get("properties", {})
        for k, v in instance.items():
            if k in props:
                errors += validate(v, props[k], f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected {k}")
    return errors


def ref(name):
    return {"$ref": f"#/$defs/{name}"}


def test_the_committed_schema_is_what_the_exporter_renders():
    assert DEFAULT_PATH.read_text() == schema_export.render()


def test_models_emit_what_the_schema_accepts():
    e = edge()
    e = dataclasses.replace(e, provenance=dataclasses.replace(e.provenance, valid_from="2026-02-01T00:00:00Z"))
    assert validate(e.to_dict(), ref("Edge")) == []
    n = Node("a", "section", ScopeRef("t", "session_document", "r"), "2026-01-01T00:00:00Z", "label")
    assert validate(n.to_dict(), ref("Node")) == []
    assert validate(GOLDEN["pack"]["manifest"], ref("PackManifest")) == []


def test_a_traversal_result_and_request_validate():
    from runtime_contracts.graph import InMemoryGraphProvider
    from runtime_contracts.testing import graph_conformance as gc
    env = gc.Env(lambda **kw: InMemoryGraphProvider(**kw))
    p, s, _ = gc.covered_chain(env)
    r = p.traverse(s, gc.req("a", depth=3))
    assert validate(r.to_dict(), ref("TraversalResult")) == []
    assert TraversalResult.from_dict(r.to_dict()).to_dict() == r.to_dict()
    q = gc.req("a", depth=3, token_budget=10, as_of="2026-03-01T00:00:00Z")
    wire = {"seeds": list(q.seeds), "relation_types": list(q.relation_types), "direction": q.direction.value,
            "max_depth": q.max_depth, "max_nodes": q.max_nodes, "timeout_ms": q.timeout_ms,
            "token_budget": q.token_budget, "as_of": q.as_of}
    assert validate(wire, ref("TraversalRequest")) == []
    del wire["max_depth"]
    assert validate(wire, ref("TraversalRequest")), "a request without max_depth must not validate"


def test_the_schema_rejects_what_the_contract_refuses():
    d = edge().to_dict()
    assert validate({k: v for k, v in d.items() if k != "provenance"}, ref("Edge")), "an edge without provenance"
    assert validate({**d, "extra": 1}, ref("Edge")), "unknown field"
    bad_conf = json.loads(json.dumps(d))
    bad_conf["provenance"]["confidence"] = 0.9
    assert validate(bad_conf, ref("Edge")), "a float confidence"
    assert validate({**d, "relation_type": "DEPENDS_ON"}, ref("Edge")), "an alias is not a canonical stored type"
    assert any("semantic_verification" in e
               for e in validate({"scope": {}, "semantic_verification": "verified"}, ref("TraversalResult")))
    assert validate({"schema": "aos.graph-vocabulary/v1", "domain": "d", "types": [
        {"name": "core.calls", "directionality": "directed", "transitive": False, "closure": True}]},
        ref("VocabularyDocument")), "a domain document may not declare core types"
