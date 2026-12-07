"""The shared validator every consumer of resolved facts calls (P3a, P3b's UI path, connected agents).

The JSON schema (``golden/graph.schema.json``) states structure only. The status, analysis, coverage, binding and consistency
rules live in the Python models; a wire object is valid only if it parses through them, survives a round trip unchanged (so a
tampered ``complete`` flag, a reordered or edited field is refused), and meets the profile the consumer requires:

* ``require_analysis=True`` (the default): the required-analysis profile. Only ``aos.resolved-fact/v2`` /
  ``aos.resolved-context/v2`` are accepted, so a missing analysis can never read as complete. A ``v1`` object stays readable
  with ``require_analysis=False`` (it carries no analysis and must be rendered as such).
* ``verifier_version``: when given, every analysis and every confirmation must name it (a confirmation given under another
  verifier is void).

The validator checks shape, binding and consistency only. Whether the person who confirmed an item was authorised, and the
approval record's signature, are checked by the agentic-os identity and approvals layer when the fact is used.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from ..canonical import canonical_json
from .analysis import HumanConfirmation
from .resolved import (CONTEXT_SCHEMA, CONTEXT_SCHEMA_V2, FACT_SCHEMA, FACT_SCHEMA_V2, ResolvedContext, ResolvedFact,
                       ResolvedFactError)


class ResolvedValidationError(ResolvedFactError):
    """A resolved fact or context does not meet the profile or rules a consumer requires."""


def _confirmations(f: ResolvedFact) -> Iterable[HumanConfirmation]:
    for e in f.evidence:
        if e.confirmation is not None:
            yield e.confirmation
    for s in f.chain:
        if s.confirmation is not None:
            yield s.confirmation


def _check_fact(f: ResolvedFact, require_analysis: bool, verifier_version: Optional[str]) -> None:
    if require_analysis and f.analysis is None:
        raise ResolvedValidationError(f"the required-analysis profile needs {FACT_SCHEMA_V2}; {f.slot.ref!r} has no analysis")
    if verifier_version is not None:
        if f.analysis is not None and f.analysis.verifier_version != verifier_version:
            raise ResolvedValidationError(f"{f.slot.ref!r} was analysed by verifier {f.analysis.verifier_version!r}, not "
                                          f"{verifier_version!r}")
        for c in _confirmations(f):
            if c.verifier_version != verifier_version:
                raise ResolvedValidationError(f"a confirmation of {f.slot.ref!r} was given under verifier "
                                              f"{c.verifier_version!r}, not {verifier_version!r}: it is void")


def _round_trip(obj: Any, wire: Any, ctx: str) -> None:
    if canonical_json(obj.to_dict()) != canonical_json(wire):
        raise ResolvedValidationError(f"the {ctx} does not round-trip: a field was altered or is not in its canonical form")


def validate_fact(wire: Any, *, require_analysis: bool = True, verifier_version: Optional[str] = None) -> ResolvedFact:
    if not isinstance(wire, dict):
        raise ResolvedValidationError("a resolved fact is a JSON object")
    if require_analysis and wire.get("schema") != FACT_SCHEMA_V2:
        raise ResolvedValidationError(f"the required-analysis profile accepts {FACT_SCHEMA_V2} only, not {wire.get('schema')!r}")
    if wire.get("schema") not in (FACT_SCHEMA, FACT_SCHEMA_V2):
        raise ResolvedValidationError(f"unknown resolved fact schema {wire.get('schema')!r}")
    f = ResolvedFact.from_dict(wire)
    _round_trip(f, wire, "fact")
    _check_fact(f, require_analysis, verifier_version)
    return f


def validate_context(wire: Any, *, require_analysis: bool = True, verifier_version: Optional[str] = None) -> ResolvedContext:
    if not isinstance(wire, dict):
        raise ResolvedValidationError("a resolved context is a JSON object")
    if require_analysis and wire.get("schema") != CONTEXT_SCHEMA_V2:
        raise ResolvedValidationError(f"the required-analysis profile accepts {CONTEXT_SCHEMA_V2} only, not "
                                      f"{wire.get('schema')!r}")
    if wire.get("schema") not in (CONTEXT_SCHEMA, CONTEXT_SCHEMA_V2):
        raise ResolvedValidationError(f"unknown resolved context schema {wire.get('schema')!r}")
    ctx = ResolvedContext.from_dict(wire)
    _round_trip(ctx, wire, "context")
    if require_analysis and ctx.analysis is None:
        raise ResolvedValidationError("the required-analysis profile needs the context's document analysis")
    for f in ctx.facts:
        _check_fact(f, require_analysis, verifier_version)
    return ctx


def require_analysis(obj: Any) -> None:
    """For an object already built in process: refuse a fact or context without its analysis."""
    if isinstance(obj, ResolvedFact):
        _check_fact(obj, True, None)
    elif isinstance(obj, ResolvedContext):
        if obj.analysis is None:
            raise ResolvedValidationError("the context carries no document analysis")
        for f in obj.facts:
            _check_fact(f, True, None)
    else:
        raise ResolvedValidationError("require_analysis takes a ResolvedFact or a ResolvedContext")


__all__ = ["ResolvedValidationError", "require_analysis", "validate_context", "validate_fact"]
