"""Pluggable registries for secret stores and credential brokers — the seam an enterprise plugin extends.

The open runtime registers the local ``env`` / ``file`` stores and the ``local`` broker. An enterprise
plugin, at import, registers ``vault`` / ``openbao`` / cloud backends behind the *same* protocols — the
runtime opens a store or broker by name and never learns the backend's identity.

A name is bound once. Registering a different factory under a name that is already taken raises
:class:`BackendAlreadyRegistered`, so a later import cannot silently replace a backend (for example swap
the ``local`` broker or the ``env`` store for its own). Registering the same factory again is a no-op.
A caller that does mean to replace a backend passes ``replace=True``.
"""
from __future__ import annotations

from typing import Callable, Dict, List

from ..protocol.secrets import CredentialBroker, SecretStore
from .broker import LocalCredentialBroker
from .store import EnvironmentSecretStore, FileSecretStore

_SECRET_BACKENDS: Dict[str, Callable[..., SecretStore]] = {}
_BROKER_BACKENDS: Dict[str, Callable[..., CredentialBroker]] = {}


class BackendAlreadyRegistered(ValueError):
    """A different factory is already registered under this name; pass ``replace=True`` to replace it."""

    def __init__(self, kind: str, name: str) -> None:
        super().__init__(f"{kind} {name!r} is already registered; pass replace=True to replace it")
        self.kind = kind
        self.name = name


def _register(table: Dict[str, Callable[..., object]], kind: str, name: str,
              factory: Callable[..., object], replace: bool) -> None:
    if not name:
        raise ValueError(f"{kind} name must be a non-empty string")
    if not callable(factory):
        raise TypeError(f"{kind} factory for {name!r} must be callable")
    current = table.get(name)
    if current is not None and current is not factory and not replace:
        raise BackendAlreadyRegistered(kind, name)
    table[name] = factory


def register_secret_store(name: str, factory: Callable[..., SecretStore], *, replace: bool = False) -> None:
    """Bind ``name`` to a secret-store factory. Refuses to rebind a taken name unless ``replace=True``."""
    _register(_SECRET_BACKENDS, "secret store", name, factory, replace)


def register_broker(name: str, factory: Callable[..., CredentialBroker], *, replace: bool = False) -> None:
    """Bind ``name`` to a broker factory. Refuses to rebind a taken name unless ``replace=True``."""
    _register(_BROKER_BACKENDS, "broker", name, factory, replace)


def available_secret_stores() -> List[str]:
    return sorted(_SECRET_BACKENDS)


def available_brokers() -> List[str]:
    return sorted(_BROKER_BACKENDS)


def open_secret_store(name: str, **config: object) -> SecretStore:
    try:
        return _SECRET_BACKENDS[name](**config)
    except KeyError:
        raise LookupError(f"unknown secret store {name!r}; registered: {available_secret_stores()}") from None


def open_broker(name: str, **config: object) -> CredentialBroker:
    try:
        return _BROKER_BACKENDS[name](**config)
    except KeyError:
        raise LookupError(f"unknown broker {name!r}; registered: {available_brokers()}") from None


# -- the open, development-grade floor --
register_secret_store("env", lambda **cfg: EnvironmentSecretStore(**cfg))
register_secret_store("file", lambda **cfg: FileSecretStore(**cfg))
register_broker("local", lambda **cfg: LocalCredentialBroker(**cfg))
