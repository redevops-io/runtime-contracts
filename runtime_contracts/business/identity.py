"""``IdentityRecord`` — the shape of one resolved identity: who it is, how they can be reached, which systems hold them.

The record a persisted identity graph returns. It states a *resolution*, not a merge: ``state`` says how sure the match
that produced it was, using the vocabulary the resolution ladder already speaks (resolved, probable, ambiguous,
unresolved) plus ``conflicted`` (two records disagree on a key that should be unique). Only ``resolved`` may drive a
consequential action; the others are for a person to look at.

``contact_points`` is the normalised, de-duplicated set (``ContactPoint.key`` order). ``aliases`` holds names and strings that
are not contact points. ``bindings`` are ``(system, external_id)`` pairs: the same person's native id in each app.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Tuple

from ..canonical import content_hash, decimal_string
from ._common import BusinessContractError, require_ident
from ..world.event import EntityKind
from .contact_point import ContactPoint

IDENTITY_RECORD_CONTRACT_VERSION = "identity-record/v1"


class ResolutionState(str, Enum):
    RESOLVED = "resolved"
    PROBABLE = "probable"
    AMBIGUOUS = "ambiguous"
    UNRESOLVED = "unresolved"
    CONFLICTED = "conflicted"

    @property
    def may_drive_action(self) -> bool:
        return self is ResolutionState.RESOLVED


@dataclass(frozen=True, kw_only=True)
class IdentityRecord:
    tenant: str
    entity_id: str
    kind: str = EntityKind.PERSON.value
    contact_points: Tuple[ContactPoint, ...] = ()
    aliases: Tuple[str, ...] = ()
    bindings: Tuple[Tuple[str, str], ...] = ()
    state: ResolutionState = ResolutionState.UNRESOLVED
    confidence: str = "0"                      # a decimal string in [0, 1]
    evidence: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        require_ident(self.tenant, what="tenant")
        require_ident(self.entity_id, what="entity_id")
        if self.kind not in {k.value for k in EntityKind}:
            raise BusinessContractError(f"kind {self.kind!r} is not an EntityKind")
        if not isinstance(self.state, ResolutionState):
            raise BusinessContractError("state must be a ResolutionState")
        c = decimal_string(self.confidence)
        if not (0 <= float(c) <= 1):
            raise BusinessContractError("confidence must be in [0, 1]")
        object.__setattr__(self, "confidence", c)
        object.__setattr__(self, "contact_points", tuple(sorted(set(self.contact_points), key=lambda p: p.key)))
        object.__setattr__(self, "aliases", tuple(dict.fromkeys(self.aliases)))
        object.__setattr__(self, "bindings", tuple(sorted(set((str(a), str(b)) for a, b in self.bindings))))
        object.__setattr__(self, "evidence", tuple(self.evidence))

    def canonical_form(self) -> dict[str, Any]:
        return {
            "contract_version": IDENTITY_RECORD_CONTRACT_VERSION, "tenant": self.tenant, "entity_id": self.entity_id,
            "kind": self.kind, "contact_points": [p.canonical_form() for p in self.contact_points],
            "aliases": list(self.aliases), "bindings": [list(b) for b in self.bindings], "state": self.state.value,
            "confidence": self.confidence, "evidence": list(self.evidence),
        }

    @property
    def content_hash(self) -> str:
        return content_hash(self.canonical_form())
