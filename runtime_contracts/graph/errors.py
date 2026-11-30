"""Refusals raised by the graph contracts. Every one is a :class:`ValueError`, so a caller that only knows the
stdlib still fails closed; the subclasses let a provider and its tests say *which* rule refused."""
from __future__ import annotations


class GraphContractError(ValueError):
    """A value breaks a graph contract rule."""


class UndeclaredRelationType(GraphContractError):
    """A relation type is not in the vocabulary the provider was opened with. Undeclared types are refused,
    never stored: an unvalidated type string is how a traversal silently misses (or invents) a dependency."""


class ProvenanceError(GraphContractError):
    """An edge or span lacks the provenance the contract requires, or carries a malformed one."""


class ScopeError(GraphContractError):
    """A scope is malformed, or conflicts with the scope already open under the same identity."""


class ScopeNotFound(GraphContractError):
    """The scope is not open on this provider (never opened, or dropped)."""


class RequestError(GraphContractError):
    """A traversal request or named-query invocation is malformed."""


class TransactionError(GraphContractError):
    """A transaction was used after it ended, or its commit would leave the graph inconsistent."""


class UnknownNamedQuery(GraphContractError):
    """No named query is registered under that name."""


class PackError(GraphContractError):
    """A graph pack is structurally invalid, tampered with, or cannot be imported into the target scope."""


class ExplainError(GraphContractError):
    """A hit cannot be explained: its edge chain is broken or no longer present."""
