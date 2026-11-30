"""Named queries: the only query surface of the port.

There is no query language. A named query is *data*: a fixed relation-type set, direction and depth, plus a
typed parameter list. Binding parameters can only fill the seed list (and an optional ``as_of`` instant) of a
:class:`~runtime_contracts.graph.models.TraversalRequest`; there is no statement text for a value to be
interpolated into, so an injection string is just a seed name that matches nothing. Free-form Cypher,
Gremlin or SQL never crosses this port.
"""
from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Tuple

from ..canonical import content_hash
from ._util import normalize_ts, req_str
from .errors import GraphContractError, RequestError
from .models import (_enum, MAX_DEPTH_HARD_CAP, MAX_NODES_HARD_CAP, MAX_SEEDS, MAX_TIMEOUT_MS_HARD_CAP, Direction,
                     TraversalRequest)

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class ParamType(str, enum.Enum):
    STRING = "string"
    STRING_LIST = "string_list"
    TIMESTAMP = "timestamp"   # a UTC instant, validated and bound to ``as_of``


@dataclass(frozen=True)
class ParamSpec:
    name: str
    type: ParamType
    required: bool = True
    max_length: int = 512
    max_items: int = MAX_SEEDS

    def __post_init__(self) -> None:
        if not _NAME.match(self.name):
            raise GraphContractError(f"parameter name must match {_NAME.pattern}")
        object.__setattr__(self, "type", _enum(ParamType, self.type, "parameter type"))

    def to_schema(self) -> Dict[str, Any]:
        if self.type is ParamType.STRING_LIST:
            return {"type": "array", "items": {"type": "string", "maxLength": self.max_length},
                    "minItems": 1, "maxItems": self.max_items}
        if self.type is ParamType.TIMESTAMP:
            return {"type": "string", "format": "date-time"}
        return {"type": "string", "minLength": 1, "maxLength": self.max_length}


@dataclass(frozen=True, kw_only=True)
class NamedQuerySpec:
    """A registered, parameterised, read-only closure query.

    ``declares_exact`` says whether the provider promises an exhaustive traversal within the bounds (so a
    planner that requires exactness may select it, and must still check ``result.exact`` and
    ``result.complete``). ``read_only`` is part of the type and can only be True.
    """

    name: str
    description: str
    parameters: Tuple[ParamSpec, ...]
    relation_types: Tuple[str, ...]
    direction: Direction
    max_depth: int
    seeds_param: str
    declares_exact: bool
    max_nodes: int = 1_000
    timeout_ms: int = 2_000
    as_of_param: str = ""
    read_only: bool = True

    def __post_init__(self) -> None:
        if not _NAME.match(self.name):
            raise GraphContractError(f"query name must match {_NAME.pattern}")
        req_str(self.description, "description", max_len=500)
        if self.read_only is not True:
            raise GraphContractError("a named query is read-only; write paths never run from a query-time call")
        if not isinstance(self.declares_exact, bool):
            raise GraphContractError("declares_exact must be a boolean")
        object.__setattr__(self, "parameters", tuple(self.parameters))
        object.__setattr__(self, "relation_types", tuple(self.relation_types))
        object.__setattr__(self, "direction", _enum(Direction, self.direction, "direction"))
        if not self.relation_types:
            raise GraphContractError("a named query declares its relation types")
        for lo, v, hi, n in ((1, self.max_depth, MAX_DEPTH_HARD_CAP, "max_depth"),
                             (1, self.max_nodes, MAX_NODES_HARD_CAP, "max_nodes"),
                             (1, self.timeout_ms, MAX_TIMEOUT_MS_HARD_CAP, "timeout_ms")):
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise GraphContractError(f"{n} must be an integer in [{lo}, {hi}] (the contract's hard cap)")
        names = [p.name for p in self.parameters]
        if len(set(names)) != len(names):
            raise GraphContractError("duplicate parameter names")
        by = {p.name: p for p in self.parameters}
        seeds = by.get(self.seeds_param)
        if seeds is None or seeds.type not in (ParamType.STRING, ParamType.STRING_LIST) or not seeds.required:
            raise GraphContractError("seeds_param must name a required string or string_list parameter")
        if self.as_of_param and (self.as_of_param not in by or by[self.as_of_param].type is not ParamType.TIMESTAMP):
            raise GraphContractError("as_of_param must name a timestamp parameter")
        for p in self.parameters:
            if p.type is ParamType.TIMESTAMP and p.name != self.as_of_param:
                raise GraphContractError(f"timestamp parameter {p.name!r} is not bound to anything")

    def parameters_schema(self) -> Dict[str, Any]:
        return {"type": "object", "additionalProperties": False,
                "properties": {p.name: p.to_schema() for p in self.parameters},
                "required": [p.name for p in self.parameters if p.required]}

    def validate_params(self, params: Any) -> Dict[str, Any]:
        """Exactly the declared parameters, each of its declared type. Values are never evaluated."""
        if not isinstance(params, Mapping):
            raise RequestError("parameters must be an object")
        declared = {p.name: p for p in self.parameters}
        extra = sorted(set(params) - set(declared))
        if extra:
            raise RequestError(f"undeclared parameter(s) for {self.name}: {', '.join(map(str, extra))}")
        out: Dict[str, Any] = {}
        for p in self.parameters:
            if p.name not in params:
                if p.required:
                    raise RequestError(f"missing required parameter {p.name!r} for {self.name}")
                continue
            v = params[p.name]
            try:
                if p.type is ParamType.STRING:
                    out[p.name] = req_str(v, p.name, max_len=p.max_length)
                elif p.type is ParamType.TIMESTAMP:
                    out[p.name] = normalize_ts(v, p.name)
                else:
                    if isinstance(v, str) or not isinstance(v, (list, tuple)) or not 1 <= len(v) <= p.max_items:
                        raise GraphContractError(f"{p.name} must be a list of 1..{p.max_items} strings")
                    out[p.name] = [req_str(x, p.name, max_len=p.max_length) for x in v]
            except GraphContractError as exc:
                raise RequestError(str(exc)) from None
        return out

    def bind(self, params: Any) -> TraversalRequest:
        """Params -> a traversal request. The only thing a parameter value can become is a seed or an instant."""
        clean = self.validate_params(params)
        seeds = clean[self.seeds_param]
        return TraversalRequest(
            seeds=tuple(seeds) if isinstance(seeds, list) else (seeds,), relation_types=self.relation_types,
            direction=self.direction, max_depth=self.max_depth, max_nodes=self.max_nodes,
            timeout_ms=self.timeout_ms, as_of=clean.get(self.as_of_param, "") if self.as_of_param else "")

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters_schema": self.parameters_schema(),
                "relation_types": list(self.relation_types), "direction": self.direction.value,
                "max_depth": self.max_depth, "max_nodes": self.max_nodes, "timeout_ms": self.timeout_ms,
                "read_only": True, "declares_exact": self.declares_exact}


def parameters_digest(params: Mapping[str, Any]) -> str:
    """Digest of a bound parameter set, for receipts that must show *that* a query ran without carrying its
    parameter values."""
    return content_hash({"parameters": dict(params)})
