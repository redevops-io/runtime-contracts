"""One relation vocabulary: core types plus declared, namespaced domain extensions.

Three vocabularies existed before this module and none was enforced anywhere:

* ``protocol.lineage.RelationKind`` (SUPERSEDES, REFINES, DEPENDS_ON, CONFLICTS_WITH, DERIVED_FROM, DUPLICATES),
* the closure benchmarks' ``RelationType`` (CALLS, DEFINES, USES_DEFINED_TERM, CROSS_REFERENCES, ...),
* none at all for relationship memory (decisions, workflow order, failures, outcomes, preferences).

They are one registry here. Names are namespaced:

* ``core.<name>`` — the types every runtime agrees on. The legacy upper-case spellings (``"DEPENDS_ON"``,
  ``"CALLS"``) stay valid as **aliases** and resolve to ``core.depends_on`` / ``core.calls``; no existing
  value changes meaning.
* ``x-<domain>.<name>`` — a domain's own types, declared in a vocabulary document
  (``aos.graph-vocabulary/v1``) with directionality, transitivity and whether the type participates in
  closure resolution. A type nobody declared is **refused**, never stored.

Declaring a type is a claim about *vocabulary*, not about any edge's truth.
"""
from __future__ import annotations

import enum
import re
from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from ..canonical import content_hash
from ..protocol.lineage import RelationKind
from ._util import only_keys, req_str
from .models import Edge, _enum
from .errors import GraphContractError, UndeclaredRelationType

VOCABULARY_SCHEMA = "aos.graph-vocabulary/v1"

CORE_NAME = re.compile(r"^core\.[a-z][a-z0-9_]{0,63}$")
EXT_NAME = re.compile(r"^x-([a-z][a-z0-9]*(?:-[a-z0-9]+)*)\.([a-z][a-z0-9_]{0,63})$")


class Directionality(str, enum.Enum):
    DIRECTED = "directed"    # a -> b is not b -> a
    SYMMETRIC = "symmetric"  # a -- b: stored once with ordered endpoints, traversed both ways


@dataclass(frozen=True)
class RelationTypeDef:
    name: str
    directionality: Directionality = Directionality.DIRECTED
    transitive: bool = False   # a->b and b->c imply a->c (informational for planners; traversal never infers)
    closure: bool = False      # participates in closure (dependency-completeness) resolution
    description: str = ""
    aliases: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not (CORE_NAME.match(self.name) or EXT_NAME.match(self.name)):
            raise GraphContractError(
                f"relation type {self.name!r} must be 'core.<name>' or 'x-<domain>.<name>' (lower case)")
        object.__setattr__(self, "directionality", _enum(Directionality, self.directionality, "directionality"))
        object.__setattr__(self, "aliases", tuple(self.aliases))
        for flag in ("transitive", "closure"):
            if not isinstance(getattr(self, flag), bool):
                raise GraphContractError(f"{flag} must be a boolean")
        if self.aliases and not self.name.startswith("core."):
            raise GraphContractError("only core types carry legacy aliases")
        req_str(self.description, "description", max_len=500, allow_empty=True)

    @property
    def domain(self) -> str:
        m = EXT_NAME.match(self.name)
        return m.group(1) if m else "core"

    @property
    def symmetric(self) -> bool:
        return self.directionality is Directionality.SYMMETRIC

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"name": self.name, "directionality": self.directionality.value,
                               "transitive": self.transitive, "closure": self.closure}
        if self.description:
            out["description"] = self.description
        if self.aliases:
            out["aliases"] = list(self.aliases)
        return out

    def canonical_form(self) -> Dict[str, Any]:
        return {"name": self.name, "directionality": self.directionality.value,
                "transitive": self.transitive, "closure": self.closure,
                "aliases": list(self.aliases) or None}


def _core(name: str, desc: str, *, symmetric: bool = False, transitive: bool = False, closure: bool = False,
          alias: Optional[str] = None) -> RelationTypeDef:
    return RelationTypeDef(
        f"core.{name}", Directionality.SYMMETRIC if symmetric else Directionality.DIRECTED,
        transitive, closure, desc, (alias,) if alias else ())


#: ``RelationKind`` members, kept stable (alias = the enum value).
_LINEAGE = (
    _core("supersedes", "subject replaces the object; the object is retired", transitive=True, alias="SUPERSEDES"),
    _core("refines", "subject narrows or clarifies the object without replacing it", transitive=True, alias="REFINES"),
    _core("depends_on", "subject cannot proceed until the object is satisfied", transitive=True, closure=True,
          alias="DEPENDS_ON"),
    _core("conflicts_with", "the two cannot both hold, or two evidences disagree", symmetric=True,
          alias="CONFLICTS_WITH"),
    _core("derived_from", "subject was produced from the object (provenance)", transitive=True, closure=True,
          alias="DERIVED_FROM"),
    _core("duplicates", "the same artifact seen again", symmetric=True, transitive=True, alias="DUPLICATES"),
)

#: The closure benchmarks' ``RelationType`` members (alias = the enum value).
_CLOSURE = (
    _core("calls", "code: subject calls the object", closure=True, alias="CALLS"),
    _core("instantiates", "code: subject instantiates the object", closure=True, alias="INSTANTIATES"),
    _core("implements", "code: subject implements the object", closure=True, alias="IMPLEMENTS"),
    _core("type_of", "code: subject has the object as its type", closure=True, alias="TYPE_OF"),
    _core("covered_by_test", "code: subject is covered by the object (a test)", closure=True, alias="COVERED_BY_TEST"),
    _core("defines", "documents: subject defines the object (a term)", closure=True, alias="DEFINES"),
    _core("uses_defined_term", "documents: subject uses a term the object defines", closure=True,
          alias="USES_DEFINED_TERM"),
    _core("cross_references", "documents: subject refers to the object", closure=True, alias="CROSS_REFERENCES"),
    _core("exception_to", "documents: subject is an exception to the object", closure=True, alias="EXCEPTION_TO"),
    _core("condition_of", "documents: subject is a condition of the object", closure=True, alias="CONDITION_OF"),
    _core("survives", "documents: subject survives termination of the object", closure=True, alias="SURVIVES"),
    _core("semantic_effect", "inferred: a change to the object alters the meaning or effect of the subject",
          closure=True, alias="SEMANTIC_EFFECT"),
    _core("unknown", "a relation whose type is not established; never part of a closure", alias="UNKNOWN"),
)

#: Relationship memory: decisions, workflow history, outcomes and preferences. No legacy spelling exists.
_MEMORY = (
    _core("decided", "subject (an actor) decided the object (a decision)"),
    _core("preceded", "subject happened before the object in a workflow or history", transitive=True),
    _core("caused_failure", "subject (an action or condition) caused the object (a failure)"),
    _core("observed_outcome", "subject (an action or decision) was observed to produce the object (an outcome)"),
    _core("prefers", "subject (an owner) prefers the object"),
)

CORE_TYPES: Tuple[RelationTypeDef, ...] = _LINEAGE + _CLOSURE + _MEMORY

#: Legacy spelling -> canonical core name, for every alias (RelationKind and closure RelationType values).
LEGACY_ALIASES: Mapping[str, str] = {a: t.name for t in CORE_TYPES for a in t.aliases}


def _name_of(value: Any) -> str:
    if isinstance(value, enum.Enum):   # RelationKind, or any enum a domain kept (closure_resolution.RelationType)
        value = value.value
    if not isinstance(value, str):
        raise UndeclaredRelationType(f"relation type must be a string or enum member, got {type(value).__name__}")
    return value


def parse_vocabulary_document(doc: Any) -> Tuple[RelationTypeDef, ...]:
    """Validate an ``aos.graph-vocabulary/v1`` document and return the types it declares.

    ``{"schema": "aos.graph-vocabulary/v1", "domain": "construction", "types": [{"name":
    "x-construction.answers_rfi", "directionality": "directed", "transitive": false, "closure": true}]}``
    """
    only_keys(doc, required=("schema", "domain", "types"), optional=("description",), ctx="vocabulary document")
    if doc["schema"] != VOCABULARY_SCHEMA:
        raise GraphContractError(f"unsupported vocabulary schema {doc['schema']!r}; expected {VOCABULARY_SCHEMA}")
    domain = doc["domain"]
    if not isinstance(domain, str) or not re.match(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$", domain) or domain == "core":
        raise GraphContractError("vocabulary domain must be lower-case [a-z0-9-], start with a letter, and not be 'core'")
    if not isinstance(doc["types"], (list, tuple)) or not doc["types"]:
        raise GraphContractError("a vocabulary document must declare at least one type")
    out: List[RelationTypeDef] = []
    for raw in doc["types"]:
        only_keys(raw, required=("name", "directionality", "transitive", "closure"),
                  optional=("description",), ctx="vocabulary type")
        m = EXT_NAME.match(raw["name"]) if isinstance(raw["name"], str) else None
        if not m or m.group(1) != domain:
            raise GraphContractError(f"type {raw['name']!r} must be named 'x-{domain}.<name>'; "
                                     "a domain may not declare core types or another domain's types")
        out.append(RelationTypeDef(raw["name"], raw["directionality"], raw["transitive"],
                                   raw["closure"], raw.get("description", "")))
    names = [t.name for t in out]
    if len(set(names)) != len(names):
        raise GraphContractError("a vocabulary document declares the same type twice")
    return tuple(out)


class Vocabulary:
    """An immutable registry of declared relation types. ``Vocabulary.core()`` is the floor; a domain's types
    are added with :meth:`extended`, which returns a new registry and refuses redefinition."""

    def __init__(self, types: Iterable[RelationTypeDef] = CORE_TYPES) -> None:
        self._types: Dict[str, RelationTypeDef] = {}
        self._aliases: Dict[str, str] = {}
        for t in types:
            if t.name in self._types:
                if self._types[t.name] != t:
                    raise GraphContractError(f"{t.name} is already declared with a different definition")
                continue
            self._types[t.name] = t
            for a in t.aliases:
                if a in self._aliases and self._aliases[a] != t.name:
                    raise GraphContractError(f"alias {a!r} would resolve to two types")
                self._aliases[a] = t.name

    @classmethod
    def core(cls) -> "Vocabulary":
        return cls(CORE_TYPES)

    def extended(self, document: Any) -> "Vocabulary":
        """A new vocabulary with a domain document's types added. Re-declaring an identical type is idempotent;
        declaring a different definition under a taken name is refused."""
        return Vocabulary((*self._types.values(), *parse_vocabulary_document(document)))

    def resolve(self, value: Any) -> RelationTypeDef:
        """The declared definition for a canonical name, a legacy alias or a ``RelationKind`` member. Raises
        :class:`UndeclaredRelationType` for anything else."""
        name = _name_of(value)
        name = self._aliases.get(name, name)
        try:
            return self._types[name]
        except KeyError:
            raise UndeclaredRelationType(
                f"relation type {name!r} is not declared; declare it in a vocabulary document "
                f"(x-<domain>.<name>) or use a core type") from None

    def is_declared(self, value: Any) -> bool:
        try:
            self.resolve(value)
            return True
        except UndeclaredRelationType:
            return False

    def normalize_edge(self, edge: Edge) -> Edge:
        """The edge in canonical form: alias resolved to the canonical name, and the endpoints of a symmetric
        type put in sorted order, so ``a conflicts_with b`` and ``b conflicts_with a`` are one claim."""
        t = self.resolve(edge.relation_type)
        src, dst = edge.src, edge.dst
        if t.symmetric and dst < src:
            src, dst = dst, src
        if (t.name, src, dst) == (edge.relation_type, edge.src, edge.dst):
            return edge
        return replace(edge, relation_type=t.name, src=src, dst=dst)

    def types(self) -> Tuple[RelationTypeDef, ...]:
        return tuple(self._types[k] for k in sorted(self._types))

    def closure_types(self) -> Tuple[str, ...]:
        return tuple(t.name for t in self.types() if t.closure)

    def digest(self) -> str:
        """Identity of the declared set; a plan cache or a pack manifest can pin it."""
        return content_hash({"schema": VOCABULARY_SCHEMA, "types": [t.canonical_form() for t in self.types()]})


def legacy_name(kind: RelationKind) -> str:
    """The canonical core name of a ``RelationKind`` member (``RelationKind.DEPENDS_ON`` -> ``core.depends_on``)."""
    return LEGACY_ALIASES[kind.value]
