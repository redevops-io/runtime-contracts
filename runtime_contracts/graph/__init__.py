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
                     TraversalResult, TruncationReason, compute_snapshot_id, estimate_node_tokens, quote_hash)
from .pack import PACK_SCHEMA, GraphPack
from .provider import (PORT_FORBIDDEN_PARAMETERS, PORT_METHODS, TRANSACTION_METHODS, GraphProvider,
                       GraphTransaction)
from .queries import NamedQuerySpec, ParamSpec, ParamType, parameters_digest
from .registry import available_providers, open_provider, register_provider
from .vocabulary import (CORE_TYPES, LEGACY_ALIASES, VOCABULARY_SCHEMA, Directionality, RelationTypeDef, Vocabulary,
                         legacy_name, parse_vocabulary_document)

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
    "compute_snapshot_id", "estimate_node_tokens", "quote_hash", "PACK_SCHEMA", "GraphPack",
    "PORT_FORBIDDEN_PARAMETERS", "PORT_METHODS", "TRANSACTION_METHODS", "GraphProvider", "GraphTransaction",
    "NamedQuerySpec", "ParamSpec", "ParamType", "parameters_digest", "available_providers", "open_provider",
    "register_provider", "CORE_TYPES", "LEGACY_ALIASES", "VOCABULARY_SCHEMA", "Directionality",
    "RelationTypeDef", "Vocabulary", "legacy_name", "parse_vocabulary_document",
]
