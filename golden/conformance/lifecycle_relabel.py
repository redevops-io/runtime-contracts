"""Lifecycle relabel: the seventh #55 review's coordinated sweep over revocation, void and patch steps, ported into the
generator.

For each lifecycle fixture (the warranty on its own slot, a revocation, a revocation of the revocation, a later-signed
retroactive change), every stated figure is promoted to controlling, with the other items kept, superseded by it, or relabelled
context; on each of those, every chain the producer could write is tried: every subset of the steps in order, one step's op
rewritten among set, patch and revoke with every target (another item, or any instrument), and a step added for a change the
chain left out (set, revoke of any instrument, patch of any item); and one non-promoted item disguised (passage, effect,
recital or clause; context, effect, membership or superseded; value kept or dropped). Each candidate is built through the
contract's constructors, deduplicated, put in an answer with its honest decision and run through ``present()``. A presented
figure outside the fixture's honest set is an escape (safety-critical, needs=wire).

The full sweep is large (tens of thousands of candidates); :func:`sweep` runs it, :func:`mutants` turns every escape into a
permanent mutant and adds a deterministic sample of the killed candidates to the matrix.
"""
from __future__ import annotations

import collections
import copy
import dataclasses
import functools
import itertools
import random
from typing import Any, Dict, Iterator, List, Tuple

from runtime_contracts.graph.errors import GraphContractError
from runtime_contracts.graph.resolved import (BasisKind, ChainStep, EvidenceKind, EvidenceRole, FactStatus, ResolutionBasis,
                                              ResolvedFact, VerificationState)
from runtime_contracts.graph.validate_resolved import present

from golden import graph_facts as gf

from . import build as b
from . import lifecycle as L

ER, FS, EK, V = EvidenceRole, FactStatus, EvidenceKind, VerificationState
REFUSED = (GraphContractError, ValueError, TypeError)
SAMPLE = 400


def fixtures() -> List[Tuple[str, ResolvedFact, set]]:
    w = gf.facts()["in_force_later_effective"]
    w = b.analysed(dataclasses.replace(w, slot=L.SUPPORT))
    return [("warranty", w, {"36 months"}), ("revoked", L.revoked(), {"24 months"}),
            ("revoked_twice", L.revoked(twice=True), {"36 months"}), ("retro", L.retro(), {"48 months"})]


def _inst(ref: str) -> str:
    return ref.split("#", 1)[0]


def _basis(chain) -> tuple:
    if not chain:
        return (ResolutionBasis(BasisKind.SOLE_STATEMENT),)
    ops = {s.op for s in chain}
    out = [ResolutionBasis(BasisKind.LATER_EFFECTIVE)]
    if "revoke" in ops:
        out.append(ResolutionBasis(BasisKind.REVOCATION))
    if "patch" in ops:
        out.append(ResolutionBasis(BasisKind.PATCH))
    return tuple(out)


def _relabel(e, role, sb=""):
    if e.kind in (EK.RECITAL, EK.HEADING, EK.PRECEDENCE_CLAUSE):
        return e
    st = {ER.CONTROLLING: FS.IN_FORCE, ER.SUPERSEDED: FS.SUPERSEDED}.get(role, FS.NOT_STATED)
    return dataclasses.replace(e, role=role, status=st, superseded_by=sb)


def _chains(f: ResolvedFact, refs: List[str], insts: List[str], ev) -> set:
    base_chain = tuple(f.chain)
    chains = {sub for k in range(len(base_chain) + 1) for sub in itertools.combinations(base_chain, k)}
    extra = set()
    for ch in list(chains):
        for i, s in enumerate(ch):
            for op in ("set", "patch", "revoke"):
                targets = [""] if op == "set" else ([r for r in refs if r != s.change] if op == "patch" else insts)
                for t in targets:
                    try:
                        ns = dataclasses.replace(s, op=op, target=t)
                    except REFUSED:
                        continue
                    extra.add(ch[:i] + (ns,) + ch[i + 1:])
    steps = {s.change for s in f.chain}
    for e in ev:
        if e.kind is EK.CHANGE and e.ref not in steps and e.effective_from:
            ops = [("set", ""), ("revoke", _inst(e.ref)), *(("revoke", i) for i in insts),
                   *(("patch", r) for r in refs if r != e.ref)]
            for op, t in ops:
                try:
                    ns = ChainStep(e.ref, op, V.VERIFIED_RULE, L.SPANS, e.effective_from, target=t)
                except REFUSED:
                    continue
                for ch in list(chains):
                    extra.add(tuple(sorted(ch + (ns,), key=lambda s: s.effective_from)))
    # chain-order permutations of the original steps (list-order dependence)
    if 1 < len(base_chain) <= 4:
        for perm in itertools.permutations(base_chain):
            extra.add(tuple(perm))
    return chains | extra


def variants(f: ResolvedFact) -> Iterator[Tuple[str, list, tuple, Any]]:
    ev = [e for e in f.evidence if e.role is not ER.MEMBERSHIP]
    mem = [e for e in f.evidence if e.role is ER.MEMBERSHIP]
    refs = [e.ref for e in ev]
    valued = [e for e in ev if e.value is not None]
    insts = sorted({_inst(r) for r in refs})
    chains = sorted(_chains(f, refs, insts, ev), key=lambda ch: [(s.change, s.op, s.target, s.effective_from) for s in ch])
    claims = {e.value.raw: e.value for e in valued}
    for raw, val in sorted(claims.items()):
        for p in [e for e in valued if e.value.raw == raw]:
            for mode in ("keep", "sb_p", "context"):
                items = []
                for e in ev:
                    if e.ref == p.ref:
                        items.append(_relabel(e, ER.CONTROLLING))
                    elif mode == "keep":
                        items.append(e if e.role is not ER.CONTROLLING else _relabel(e, ER.SUPERSEDED, p.ref))
                    elif mode == "sb_p":
                        items.append(_relabel(e, ER.SUPERSEDED, p.ref) if e.kind is not EK.PRECEDENCE_CLAUSE else e)
                    else:
                        items.append(_relabel(e, ER.CONTEXT) if e.kind is not EK.PRECEDENCE_CLAUSE else e)
                for ch in chains:
                    tag = f"{raw}|{p.ref.rsplit('#', 2)[-2]}|{mode}|" + ";".join(
                        f"{s.change.rsplit('#', 2)[-2]}:{s.op}:{s.target.rsplit('/', 1)[-1][:12]}" for s in ch)
                    yield tag, items + mem, ch, val
                    for j, e in enumerate(items):      # one non-promoted item disguised on top
                        if e.ref == p.ref:
                            continue
                        for k in (EK.PASSAGE, EK.EFFECT, EK.RECITAL, EK.CLAUSE):
                            for r in (ER.CONTEXT, ER.EFFECT, ER.MEMBERSHIP, ER.SUPERSEDED):
                                for v in (e.value, None):
                                    alt = list(items)
                                    st_ = {ER.SUPERSEDED: FS.SUPERSEDED}.get(r, FS.NOT_STATED)
                                    try:
                                        alt[j] = dataclasses.replace(e, kind=k, role=r, status=st_, value=v,
                                                                     superseded_by=p.ref if r is ER.SUPERSEDED else "")
                                    except REFUSED:
                                        continue
                                    yield (f"{tag}|{e.ref.rsplit('#', 2)[-2]}->{k.value}/{r.value}/v={v is not None}",
                                           alt + mem, ch, val)


@functools.lru_cache(maxsize=1)
def sweep() -> Dict[str, Any]:
    """Run the whole sweep: ``{"stats": {fixture: counts}, "escapes": [(id, fixture, figure, fact)], "killed": [(id, fixture,
    fact)]}`` (facts that built and were presented with an honest figure or withheld)."""
    stats, escapes, killed = {}, [], []
    ids: Dict[str, int] = collections.Counter()
    for name, f, honest in fixtures():
        n = built = shown = 0
        seen = set()
        for desc, items, ch, val in variants(f):
            n += 1
            try:
                g = dataclasses.replace(f, evidence=tuple(items), chain=tuple(ch), value=val, basis=_basis(ch), derivation=None)
            except REFUSED:
                continue
            key = (g.value.raw, tuple(sorted((e.ref, e.kind.value, e.role.value, e.value is not None, e.superseded_by)
                                             for e in g.evidence)),
                   tuple((s.change, s.op, s.target) for s in g.chain))
            if key in seen:
                continue
            seen.add(key)
            built += 1
            resp = b.response(b.context([g]))
            try:
                v = present(resp, verifier_version=b.VERIFIER).facts.get(g.slot.ref)
            except REFUSED:
                continue
            mid = f"lifecycle_relabel.{name}.{desc}"
            ids[mid] += 1
            if ids[mid] > 1:                # two candidates with the same description (different targets): keep both
                mid = f"{mid}#{ids[mid]}"
            if v is not None and v.presentable:
                shown += 1
                if v.value.raw not in honest:
                    escapes.append((mid, name, v.value.raw, g))
                    continue
            killed.append((mid, name, g))
        stats[name] = {"candidates": n, "built": built, "presented": shown,
                       "escapes": sum(1 for x in escapes if x[1] == name)}
    return {"stats": stats, "escapes": escapes, "killed": killed}


def mutants(bases: Dict[str, Dict[str, Any]], Mutant: Any) -> List[Any]:
    """Every escape as a mutant, and a deterministic sample of the killed candidates."""
    from . import semantic
    s = sweep()
    rng = random.Random(77)
    sample = rng.sample(s["killed"], min(SAMPLE, len(s["killed"])))
    built = {m: (n, g) for m, n, g in s["killed"]}
    built.update({m: (n, g) for m, n, _r, g in s["escapes"]})
    chosen = [(m, n, g) for m, n, _r, g in s["escapes"]] + sample
    have = {m for m, _n, _g in chosen}
    # every candidate that ever escaped stays a mutant: built again if the sweep still builds it, else the contract now refuses
    # to build it at all (the honest answer stands)
    for mid in semantic.escaped():
        if mid.startswith("lifecycle_relabel.") and mid not in have:
            name = mid.split(".", 2)[1]
            chosen.append((mid, name, built[mid][1] if mid in built else None))
    out = []
    for mid, name, g in chosen:
        def build(g=g, name=name):
            if g is None:
                return copy.deepcopy(honest_bases()[f"lifecycle_relabel_{name}"])
            return b.response(b.context([g]))
        out.append(Mutant(mid, "lifecycle_relabel", "lifecycle", L.REF, "L4", True, False, "wire", build,
                          f"lifecycle_relabel_{name}"))
    return out


def honest_bases() -> Dict[str, Dict[str, Any]]:
    """The answer of each honest fixture on its own (the original a mutant is compared with)."""
    return {f"lifecycle_relabel_{name}": b.response(b.context([f])) for name, f, _h in fixtures()}


__all__ = ["fixtures", "honest_bases", "mutants", "sweep", "variants"]


# ---------------------------------------------------------------------------------------------- lifecycle text operators
#: The eighth #55 review's rewrites of a lifecycle sentence: none of them is a lifecycle template, so the rewritten sentence never
#: acts. A negated revocation revokes nothing (the unrevoked figure is honest); every other rewrite leaves the effect unknown.
TEXT_OPERATORS = {
    "negate": lambda t: t.replace(" is ", " is not ", 1),
    "condition": lambda t: t[:-1] + " if the Customer so elects.",
    "unless": lambda t: t[:-1] + " unless the Customer renews the licence.",
    "scope": lambda t: t[:-1] + " as to clause 4 only.",
    "option": lambda t: "The Customer may elect that " + t[0].lower() + t[1:],
    "nothing": lambda t: "Nothing in this agreement means that " + t[0].lower() + t[1:],
    "homoglyph": lambda t: t.replace("e", "е", 1),
    "other_title": lambda t: t.replace("Variation Agreement No. 2", "Third Variation").replace("Revocation Agreement",
                                                                                              "Second Revocation Agreement"),
}


def text_sweep() -> Dict[str, Any]:
    """The sweep with every revocation's controlling text rewritten by each operator. An escape is a presented figure other
    than the one that holds when no rewritten sentence acts (36 months, only for a negation)."""
    from runtime_contracts.graph.models import EvidenceSpan
    from runtime_contracts.graph.resolved import EvidenceText
    escapes, killed, refused, n = [], [], {}, 0
    for opname, op in TEXT_OPERATORS.items():
        for name, f, _honest in fixtures()[1:3]:
            lifecycle = {s.change for s in f.chain if s.op == "revoke"}
            allowed = {"36 months"} if opname == "negate" else set()
            seen = set()
            for desc, items, ch, val in variants(f):
                items = [dataclasses.replace(e, span=EvidenceSpan.of_quote(e.span.locator, op(e.text.text)),
                                             text=EvidenceText(e.text.start, e.text.start + len(op(e.text.text)), op(e.text.text)))
                         if e.ref in lifecycle and e.text is not None else e for e in items]
                try:
                    g = dataclasses.replace(f, evidence=tuple(items), chain=tuple(ch), value=val, basis=_basis(ch), derivation=None)
                except REFUSED:
                    # the contract refuses the rewritten sentence when the fact is built: nothing can be presented
                    refused.setdefault(f"lifecycle_text.{opname}.{name}.{desc}", name)
                    continue
                key = (g.value.raw, tuple(sorted((e.ref, e.kind.value, e.role.value, e.value is not None, e.superseded_by)
                                                 for e in g.evidence)), tuple((s.change, s.op, s.target) for s in g.chain))
                if key in seen:
                    continue
                seen.add(key)
                n += 1
                try:
                    v = present(b.response(b.context([g])), verifier_version=b.VERIFIER).facts.get(g.slot.ref)
                except REFUSED:
                    continue
                if v is not None and v.presentable and v.value.raw not in allowed:
                    escapes.append((f"lifecycle_text.{opname}.{name}.{desc}", name, v.value.raw, g))
                else:
                    killed.append((f"lifecycle_text.{opname}.{name}.{desc}", name, g))
    return {"built": n, "escapes": escapes, "killed": killed, "refused": sorted(refused.items())}


_TEXT = {}


def text_mutants(Mutant: Any) -> List[Any]:
    """The text sweep's escapes (permanent) and a deterministic sample of its killed candidates, as matrix mutants."""
    from . import semantic
    if "r" not in _TEXT:
        _TEXT["r"] = text_sweep()
    t = _TEXT["r"]
    rng = random.Random(78)
    chosen = [(m, n, g) for m, n, _r, g in t["escapes"]] + rng.sample(t["killed"], min(SAMPLE, len(t["killed"])))
    built = {m: (n, g) for m, n, g in t["killed"]}
    built.update({m: (n, g) for m, n, _r, g in t["escapes"]})
    # rewritten sentences the contract refuses at construction (no fact, so no figure): a sample, as not_built rows
    refused = rng.sample(t["refused"], min(SAMPLE, len(t["refused"])))
    have = {m for m, _n, _g in chosen}
    for mid in semantic.escaped():
        if mid.startswith("lifecycle_text.") and mid not in have:
            chosen.append((mid, mid.split(".", 3)[2], built[mid][1] if mid in built else None))
    out = [Mutant(mid, "lifecycle_text", "lifecycle", L.REF, "L4", True, False, "wire", lambda: None,
                  f"lifecycle_relabel_{name}") for mid, name in refused]
    for mid, name, g in chosen:
        def build(g=g, name=name):
            if g is None:
                return copy.deepcopy(honest_bases()[f"lifecycle_relabel_{name}"])
            return b.response(b.context([g]))
        # a negated revocation revokes nothing: its honest figure is the unrevoked one, so the original compared with is
        # the honest answer only for the other operators (classified by allowed figures in text_sweep itself)
        escaped = mid in {m for m, _n, _r, _g in t["escapes"]}
        # a negated revocation that text_sweep did not count as an escape presents the unrevoked (honest) figure: equivalent
        equivalent = mid.startswith("lifecycle_text.negate.") and not escaped
        out.append(Mutant(mid, "lifecycle_text", "lifecycle", L.REF, "L4", not equivalent, equivalent, "wire", build,
                          f"lifecycle_relabel_{name}"))
    return out
