"""``aos.graph-pack/v1``: a portable, reviewable export of one scope's graph.

A pack is canonical JSONL plus a manifest::

    manifest.json   {"schema", "scope", "counts", "digest", "relation_types", "snapshot_id", "coverage", "trust"}
    nodes.jsonl     one canonical-JSON node per line, sorted by id
    edges.jsonl     one canonical-JSON edge per line (provenance included), sorted by id

Rules a consumer relies on:

* The digest covers every line, so a pack is tamper-evident; every line's ``id`` is recomputed from its
  content, so a forged id is refused.
* **Import is review-first.** Everything arrives ``disabled`` as an untrusted claim and is never activated by
  the import (see ``GraphProvider.import_pack`` and ``activate``). Coverage records are *not* transferred:
  an imported graph is ``unknown`` until its new owner re-extracts or re-grounds it.
* The pack is exact-bytes reproducible: the same claims produce the same digest on any provider, in any order.
"""
from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass
from typing import Any, Mapping, Tuple

from ..canonical import canonical_json, content_hash
from ._util import only_keys, req_hash
from .errors import GraphContractError, PackError
from .models import Edge, Node, ScopeRef

PACK_SCHEMA = "aos.graph-pack/v1"
MANIFEST_FILE, NODES_FILE, EDGES_FILE = "manifest.json", "nodes.jsonl", "edges.jsonl"
COVERAGE_NOT_TRANSFERRED = "not_transferred"
TRUST_UNTRUSTED = "untrusted_claims"


def pack_digest(node_lines: Tuple[str, ...], edge_lines: Tuple[str, ...]) -> str:
    return content_hash({"schema": PACK_SCHEMA, "nodes": list(node_lines), "edges": list(edge_lines)})


@dataclass(frozen=True)
class GraphPack:
    manifest: Mapping[str, Any]
    node_lines: Tuple[str, ...]
    edge_lines: Tuple[str, ...]

    @property
    def digest(self) -> str:
        return self.manifest["digest"]

    @property
    def scope(self) -> ScopeRef:
        return ScopeRef.from_dict(self.manifest["scope"])

    # -- construction -------------------------------------------------------------------------------
    @classmethod
    def build(cls, scope: ScopeRef, nodes: Tuple[Node, ...], edges: Tuple[Edge, ...], *, snapshot_id: str) -> "GraphPack":
        node_lines = tuple(line for _, line in sorted((n.id, canonical_json(n.to_dict())) for n in nodes))
        edge_lines = tuple(line for _, line in sorted((e.id, canonical_json(e.to_dict())) for e in edges))
        manifest = {
            "schema": PACK_SCHEMA, "scope": scope.to_dict(),
            "counts": {"nodes": len(node_lines), "edges": len(edge_lines)},
            "digest": pack_digest(node_lines, edge_lines),
            "relation_types": sorted({e.relation_type for e in edges}),
            "snapshot_id": snapshot_id, "coverage": COVERAGE_NOT_TRANSFERRED, "trust": TRUST_UNTRUSTED,
        }
        return cls(manifest, node_lines, edge_lines)

    # -- verification -------------------------------------------------------------------------------
    def verify(self) -> Tuple[Tuple[Node, ...], Tuple[Edge, ...]]:
        """Check the manifest, the digest, the counts, canonical form and ids of every line, and return the
        parsed items. Raises :class:`PackError` on anything else."""
        try:
            m = only_keys(self.manifest, required=("schema", "scope", "counts", "digest", "relation_types",
                                                   "snapshot_id", "coverage", "trust"), ctx="pack manifest")
            if m["schema"] != PACK_SCHEMA:
                raise GraphContractError(f"unsupported pack schema {m['schema']!r}; expected {PACK_SCHEMA}")
            if m["coverage"] != COVERAGE_NOT_TRANSFERRED or m["trust"] != TRUST_UNTRUSTED:
                raise GraphContractError("a pack declares that coverage is not transferred and its claims are untrusted")
            req_hash(m["digest"], "manifest.digest")
            ScopeRef.from_dict(m["scope"])
            counts = only_keys(m["counts"], required=("nodes", "edges"), ctx="manifest.counts")
            if counts["nodes"] != len(self.node_lines) or counts["edges"] != len(self.edge_lines):
                raise GraphContractError("manifest counts do not match the files")
            if pack_digest(self.node_lines, self.edge_lines) != m["digest"]:
                raise GraphContractError("pack digest mismatch: the content was changed after export")
            nodes = tuple(self._parse(line, Node.from_dict, "node") for line in self.node_lines)
            edges = tuple(self._parse(line, Edge.from_dict, "edge") for line in self.edge_lines)
            for items, name in ((nodes, "node"), (edges, "edge")):
                ids = [i.id for i in items]
                if ids != sorted(ids) or len(set(ids)) != len(ids):
                    raise GraphContractError(f"{name} lines must be unique and sorted by id")
            scope = ScopeRef.from_dict(m["scope"])
            if any(i.scope != scope for i in nodes) or any(e.provenance.scope != scope for e in edges):
                raise GraphContractError("every item must belong to the scope named in the manifest")
        except GraphContractError as exc:
            raise PackError(str(exc)) from None
        return nodes, edges

    @staticmethod
    def _parse(line: str, parse, what: str):
        try:
            obj = json.loads(line)
        except ValueError as exc:
            raise GraphContractError(f"a {what} line is not JSON") from exc
        if canonical_json(obj) != line:
            raise GraphContractError(f"a {what} line is not in canonical form")
        return parse(obj)

    # -- files --------------------------------------------------------------------------------------
    def write(self, directory: "str | pathlib.Path") -> None:
        d = pathlib.Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        (d / MANIFEST_FILE).write_text(canonical_json(self.manifest) + "\n", encoding="utf-8")
        (d / NODES_FILE).write_text("".join(f"{x}\n" for x in self.node_lines), encoding="utf-8")
        (d / EDGES_FILE).write_text("".join(f"{x}\n" for x in self.edge_lines), encoding="utf-8")

    @classmethod
    def read(cls, directory: "str | pathlib.Path") -> "GraphPack":
        d = pathlib.Path(directory)
        try:
            manifest = json.loads((d / MANIFEST_FILE).read_text(encoding="utf-8"))
            nodes = tuple((d / NODES_FILE).read_text(encoding="utf-8").splitlines())
            edges = tuple((d / EDGES_FILE).read_text(encoding="utf-8").splitlines())
        except (OSError, ValueError) as exc:
            raise PackError(f"cannot read pack at {d}: {exc}") from None
        return cls(manifest, nodes, edges)
