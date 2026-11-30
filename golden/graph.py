"""Language-neutral golden vectors for the graph contracts (``aos.graph-*/v1``).

A port in another language reproduces these digests from the same inputs, or it does not conform. Nothing
here reads a clock or a random source. Each vector gives the identity form as ``input``, its canonical bytes
under ``rcv1`` and the expected ``rcv1`` digest; ``relations`` states what must be equal or different, and
``vocabulary`` pins the alias table and the declared core types.

Regenerate with ``python -m golden.graph``. Released vectors are never rewritten.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
from typing import Any, Dict, List

from runtime_contracts import canonical
from runtime_contracts.graph import (CORE_TYPES, LEGACY_ALIASES, MAX_DEPTH_HARD_CAP, MAX_EDGES_HARD_CAP,
                                     MAX_NODES_HARD_CAP, MAX_SEEDS, MAX_TIMEOUT_MS_HARD_CAP, CoverageRecord,
                                     CoverageStatus, Edge, EvidenceSpan, Extractor, ExtractorKind, GraphPack, Node,
                                     Provenance, ScopeRef, Vocabulary, compute_snapshot_id, quote_hash)

HERE = pathlib.Path(__file__).parent
PATH = HERE / "graph.json"

SCOPE = ScopeRef("tenant-1", "session_document", "registration-1")
OTHER_SCOPE = ScopeRef("tenant-2", "session_document", "registration-1")
CONTENT_HASH = "rcv1:" + "1" * 64
QUOTE = "The Contractor shall notify the Owner within ten days."


def provenance(scope: ScopeRef = SCOPE, *, confidence: str = "0.9", at: str = "2026-01-01T00:00:00Z",
               quote: str = QUOTE, extractor_version: str = "1", source_version: str = "v1") -> Provenance:
    return Provenance("contract-7", source_version, CONTENT_HASH, EvidenceSpan.of_quote("section-4.2", quote),
                      Extractor(ExtractorKind.RULE, "notice-rules", extractor_version), confidence, at, scope)


def edge(rel: str = "core.depends_on", src: str = "clause-4.2", dst: str = "definition-owner", **kw: Any) -> Edge:
    return Edge(rel, src, dst, provenance(**kw))


def _vector(vid: str, why: str, form: Any) -> Dict[str, Any]:
    text = canonical.canonical_json(form)
    return {"id": vid, "why": why, "input": form, "canonical_json": text,
            "sha256_hex": hashlib.sha256(text.encode("utf-8")).hexdigest(), "rcv1": canonical.content_hash(form)}


def cases() -> Dict[str, Any]:
    base = edge()
    nodes = [Node("clause-4.2", "section", SCOPE, "2026-01-01T00:00:00Z"),
             Node("definition-owner", "definition", SCOPE, "2026-01-01T00:00:00Z")]
    cover = [CoverageRecord("contract-7", "v1", "core.depends_on", CoverageStatus.COMPLETE)]
    pack = GraphPack.build(SCOPE, tuple(nodes), (base,), snapshot_id=compute_snapshot_id(SCOPE, [base], cover))
    vectors: List[Dict[str, Any]] = [
        _vector("scope", "a scope is its tenant, kind and subject; retention is not identity", SCOPE.canonical_form()),
        _vector("node", "a node is its scope, type and ref; the label is display text", nodes[0].canonical_form()),
        _vector("edge", "an edge is its claim and where the claim comes from", base.canonical_form()),
        _vector("quote", "a quote is hashed verbatim (NFC)", {"quote": QUOTE}),
    ]
    ids = {
        "edge": base.id, "node": nodes[0].id, "scope_key": SCOPE.key(),
        "quote_hash": quote_hash(QUOTE),
        "edge_other_confidence": edge(confidence="0.2").id,
        "edge_other_recorded_at": edge(at="2027-05-05T05:05:05Z").id,
        "edge_other_scope": edge(scope=OTHER_SCOPE).id,
        "edge_other_quote": edge(quote="The Contractor shall notify the Owner within five days.").id,
        "edge_other_extractor_version": edge(extractor_version="2").id,
        "edge_other_source_version": edge(source_version="v2").id,
        "edge_other_type": edge("core.calls").id,
        "edge_reversed": edge(src="definition-owner", dst="clause-4.2").id,
        # a symmetric type orders its endpoints, so both orientations (and the alias spelling) are one claim
        "symmetric_ab": Vocabulary.core().normalize_edge(edge("core.conflicts_with", "b", "a")).id,
        "symmetric_ba": Vocabulary.core().normalize_edge(edge("CONFLICTS_WITH", "a", "b")).id,
    }
    empty_snapshot = compute_snapshot_id(SCOPE, [], [])
    snapshot = compute_snapshot_id(SCOPE, [base], cover)
    return {
        "contract": "aos.graph/v1",
        "canonicalization": canonical.CANONICALIZATION_VERSION,
        "how_to_use": (
            "For each vector, canonicalize `input` under rcv1: the bytes must equal `canonical_json` and the digest "
            "must equal `rcv1`. `ids` are the digests of the same identity forms. `relations` lists which ids must "
            "be equal and which different. `snapshot` and `pack` show the composite digests. A float is refused; "
            "confidence is a decimal string."),
        "vectors": vectors,
        "ids": ids,
        "relations": {
            "equal": [["edge", "edge_other_confidence"], ["edge", "edge_other_recorded_at"], ["symmetric_ab", "symmetric_ba"]],
            "different": [["edge", "edge_other_scope"], ["edge", "edge_other_quote"],
                          ["edge", "edge_other_extractor_version"], ["edge", "edge_other_source_version"],
                          ["edge", "edge_other_type"], ["edge", "edge_reversed"]],
        },
        "snapshot": {"empty": empty_snapshot, "one_edge_one_coverage": snapshot,
                     "edges_input": [[base.id, "active"]],
                     "coverage_input": [["contract-7", "v1", "core.depends_on", "complete"]]},
        "pack": {"digest": pack.digest, "manifest": dict(pack.manifest), "node_lines": list(pack.node_lines),
                 "edge_lines": list(pack.edge_lines)},
        "vocabulary": {"digest": Vocabulary.core().digest(),
                       "core_types": [t.to_dict() for t in sorted(CORE_TYPES, key=lambda t: t.name)],
                       "aliases": dict(sorted(LEGACY_ALIASES.items()))},
        "hard_caps": {"max_depth": MAX_DEPTH_HARD_CAP, "max_nodes": MAX_NODES_HARD_CAP,
                      "timeout_ms": MAX_TIMEOUT_MS_HARD_CAP, "max_seeds": MAX_SEEDS, "max_edges": MAX_EDGES_HARD_CAP},
    }


def dump(doc: Any) -> str:
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def main() -> None:
    PATH.write_text(dump(cases()), encoding="utf-8")
    print(f"wrote {PATH.name}")


if __name__ == "__main__":
    main()
