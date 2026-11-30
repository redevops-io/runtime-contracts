"""Provider registry, in the style of ``runtime_contracts.store.registry``: a provider is opened by *name*,
the open runtime registers the dependency-free floor (``memory``), and a deployment registers more (a
SQLite or DuckDB edge table, an embedded graph engine, an Enterprise authorised graph) at import time."""
from __future__ import annotations

from typing import Callable, Dict, List

from .memory import InMemoryGraphProvider
from .provider import GraphProvider

_PROVIDERS: Dict[str, Callable[..., GraphProvider]] = {}


def register_provider(name: str, factory: Callable[..., GraphProvider]) -> None:
    _PROVIDERS[name] = factory


def available_providers() -> List[str]:
    return sorted(_PROVIDERS)


def open_provider(name: str, **config: object) -> GraphProvider:
    try:
        factory = _PROVIDERS[name]
    except KeyError:
        raise LookupError(f"unknown graph provider {name!r}; registered: {available_providers()}") from None
    return factory(**config)


register_provider("memory", lambda **cfg: InMemoryGraphProvider(**cfg))


def _sqlite_factory(**config: object) -> GraphProvider:
    """The durable SQLite provider (stdlib only). Imported on first use; needs ``directory=``."""
    from .sqlite_provider import SqliteGraphProvider
    return SqliteGraphProvider(**config)  # type: ignore[arg-type]


register_provider("sqlite", _sqlite_factory)
