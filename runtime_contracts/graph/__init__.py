"""Graph contracts: scoped, provenance-carrying edges, bounded traversal, and honest completeness.

``GraphProvider`` is the one port a graph backend implements (an edge table, an embedded graph engine, an
Enterprise authorised graph); everything crossing it is a typed value. This package ships the port, the data
models, the unified relation vocabulary, named-query and pack schemas, and a pure-Python reference provider.
The shared conformance suite is ``runtime_contracts.testing.graph_conformance``.

What is claimed, and what is not, is in ``docs/graph-contracts.md``. In one line: a traversal may be
``exact`` (exhaustive within its bounds over the stored edges) and ``complete`` (every contributing source
reports complete extraction) -- and it never claims semantic correctness (``semantic_verification`` is
fixed to ``"not_claimed"``).

Additive: nothing here changes an existing contract, and the top-level export list of ``runtime_contracts``
is unchanged. Import from here.

Contract facts (``docs/graph-contract-facts.md``): :mod:`.typed_value` (the closed ``TypedValue`` a node may carry
as ``Node.value``), :mod:`.x_contracts` (the ``x-contracts`` vocabulary, node types, edge rules, refs, reader
scopes) and :mod:`.resolved` (``ResolvedFact`` / ``ResolvedContext`` with their status and rendering rules); :mod:`.analysis`
(analysis completeness per document and per fact, and a person's confirmation of a model-proposed item).
"""
from .errors import (ExplainError, GraphContractError, PackError, ProvenanceError, RequestError, ScopeError,
                     ScopeNotFound, TransactionError, UndeclaredRelationType, UnknownNamedQuery)
from .memory import InMemoryGraphProvider, default_named_queries
from .models import (EDGE_SCHEMA, MAX_DEPTH_HARD_CAP, MAX_EDGES_HARD_CAP, MAX_NODES_HARD_CAP, MAX_SEEDS,
                     MAX_TIMEOUT_MS_HARD_CAP, NODE_SCHEMA, NOT_CLAIMED, SCOPE_SCHEMA, SNAPSHOT_SCHEMA,
                     ActivationResult, CommitResult, Completeness, CoverageRecord, CoverageStatus, DeletionResult,
                     DeletionSemantics, Direction, DropStatus, Edge, EffectiveBounds, EvidenceSpan, Explanation,
                     ExplainStep, Extractor, ExtractorKind, GraphHit, GraphScope, ImportResult, ItemStatus, Node,
                     Provenance, Retention, ScopeInfo, ScopeKind, ScopeRef, ScopeStats, TraversalRequest,
                     TraversalResult, TruncationReason, compute_snapshot_id, estimate_node_tokens, quote_hash,
                     traversable)
from .pack import PACK_SCHEMA, GraphPack
from .provider import (PORT_FORBIDDEN_PARAMETERS, PORT_METHODS, TRANSACTION_METHODS, GraphProvider,
                       GraphTransaction)
from .queries import NamedQuerySpec, ParamSpec, ParamType, parameters_digest
from .registry import available_providers, open_provider, register_provider
from .vocabulary import (CORE_TYPES, LEGACY_ALIASES, VOCABULARY_SCHEMA, Directionality, RelationTypeDef, Vocabulary,
                         legacy_name, parse_vocabulary_document)
# Contract facts (additive, v0.3.19): typed node values, the x-contracts domain, resolved facts and contexts.
# Exported here as modules, so the names above stay exactly what they were.
from . import analysis, decision, resolved, typed_value, validate_resolved, x_contracts
from .typed_value import TypedValue

__all__ = [
    "ExplainError", "GraphContractError", "PackError", "ProvenanceError", "RequestError", "ScopeError",
    "ScopeNotFound", "TransactionError", "UndeclaredRelationType", "UnknownNamedQuery",
    "InMemoryGraphProvider", "default_named_queries", "EDGE_SCHEMA", "MAX_DEPTH_HARD_CAP",
    "MAX_EDGES_HARD_CAP", "MAX_NODES_HARD_CAP", "MAX_SEEDS", "MAX_TIMEOUT_MS_HARD_CAP", "NODE_SCHEMA",
    "NOT_CLAIMED", "SCOPE_SCHEMA", "SNAPSHOT_SCHEMA", "ActivationResult", "CommitResult", "Completeness",
    "CoverageRecord", "CoverageStatus", "DeletionResult", "DeletionSemantics", "Direction", "DropStatus",
    "Edge", "EffectiveBounds", "EvidenceSpan", "Explanation", "ExplainStep", "Extractor", "ExtractorKind",
    "GraphHit", "GraphScope", "ImportResult", "ItemStatus", "Node", "Provenance", "Retention", "ScopeInfo",
    "ScopeKind", "ScopeRef", "ScopeStats", "TraversalRequest", "TraversalResult", "TruncationReason",
    "compute_snapshot_id", "estimate_node_tokens", "quote_hash", "traversable", "PACK_SCHEMA", "GraphPack",
    "PORT_FORBIDDEN_PARAMETERS", "PORT_METHODS", "TRANSACTION_METHODS", "GraphProvider", "GraphTransaction",
    "NamedQuerySpec", "ParamSpec", "ParamType", "parameters_digest", "available_providers", "open_provider",
    "register_provider", "CORE_TYPES", "LEGACY_ALIASES", "VOCABULARY_SCHEMA", "Directionality",
    "RelationTypeDef", "Vocabulary", "legacy_name", "parse_vocabulary_document",
    "analysis", "decision", "resolved", "typed_value", "validate_resolved", "x_contracts", "TypedValue",
]
