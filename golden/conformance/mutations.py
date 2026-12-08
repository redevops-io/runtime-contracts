"""Systematic mutation of valid answers, and the invariant every mutated answer must keep.

An operator takes a valid response and a seeded ``random.Random`` and returns the mutated response (or None when it does not
apply). Operators are applied singly or in pairs; ``rederive`` is a second step that recomputes a decision honestly from a
mutated fact, so a corrupted fact is not caught merely because its decision went stale.

The invariant (:func:`check`): a mutated answer the validator accepts never presents a figure the original did not present,
nor another figure for the same fact, unless the operator is marked semantically valid (it builds another correct answer);
whatever it presents passes the independent rules of :mod:`.spec`; and the validator never raises.
"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from runtime_contracts.graph.analysis import AnalysisReason
from runtime_contracts.graph.decision import decide
from runtime_contracts.graph.resolved import FactStatus, ResolvedFact

from golden import graph_facts as gf

from . import build as b
from . import oracle, spec

Resp = Dict[str, Any]
STATUSES = tuple(s.value for s in FactStatus)
JUNK = (None, True, 0, -1, 1.5, "", "x", "IN_FORCE", [], {}, ["in_force"], {"kind": "none"})


@dataclass(frozen=True)
class Operator:
    name: str
    fn: Callable[[Resp, random.Random], Optional[Resp]]
    semantic: bool = False     # builds another correct answer: may change what is presented


def _fact_or_decision(r: Resp, rng: random.Random) -> Tuple[str, int, Dict[str, Any]]:
    if rng.random() < 0.5 and r["context"]["facts"]:
        i = rng.randrange(len(r["context"]["facts"]))
        return "fact", i, r["context"]["facts"][i]
    i = rng.randrange(len(r["decisions"]))
    return "decision", i, r["decisions"][i]


def _walk(obj: Any, rng: random.Random, want_container: bool) -> Optional[Tuple[Any, Any]]:
    """A random (parent, key) inside ``obj``: a member of a dict or an item of a list."""
    spots: List[Tuple[Any, Any]] = []

    def visit(o: Any, depth: int) -> None:
        if depth > 7:
            return
        if isinstance(o, dict):
            for k, v in o.items():
                spots.append((o, k))
                visit(v, depth + 1)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                spots.append((o, i))
                visit(v, depth + 1)
    visit(obj, 0)
    if want_container:
        spots = [s for s in spots if isinstance(s[0], dict)]
    return rng.choice(spots) if spots else None


def drop_field(r: Resp, rng: random.Random) -> Optional[Resp]:
    _, _, target = _fact_or_decision(r, rng)
    spot = _walk(target, rng, True)
    if spot is None:
        return None
    del spot[0][spot[1]]
    return r


def change_type(r: Resp, rng: random.Random) -> Optional[Resp]:
    _, _, target = _fact_or_decision(r, rng)
    spot = _walk(target, rng, False)
    if spot is None:
        return None
    parent, k = spot
    old = parent[k]
    choices = [j for j in JUNK if type(j) is not type(old)]
    parent[k] = copy.deepcopy(rng.choice(choices))
    return r


def flip_flag(r: Resp, rng: random.Random) -> Optional[Resp]:
    flags: List[Tuple[Any, Any]] = []

    def visit(o: Any) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, bool):
                    flags.append((o, k))
                visit(v)
        elif isinstance(o, list):
            for v in o:
                visit(v)
    visit(r)
    if not flags:
        return None
    o, k = rng.choice(flags)
    o[k] = not o[k]
    return r


def swap_fact_refs(r: Resp, rng: random.Random) -> Optional[Resp]:
    if len(r["decisions"]) < 2:
        return None
    i, j = rng.sample(range(len(r["decisions"])), 2)
    a, c = r["decisions"][i], r["decisions"][j]
    a["fact_ref"], c["fact_ref"] = c["fact_ref"], a["fact_ref"]
    if rng.random() < 0.5:   # carry the entries along, as a careless producer would
        for d in (a, c):
            for n in ("citations", "candidates", "history", "confirmations"):
                for e in d[n]:
                    e["fact_ref"] = d["fact_ref"]
    return r


def swap_entry_fact_ref(r: Resp, rng: random.Random) -> Optional[Resp]:
    spots = [(d, n, k) for d in r["decisions"] for n in ("citations", "candidates", "history", "confirmations")
             for k in range(len(d[n]))]
    if not spots or len(r["decisions"]) < 2:
        return None
    d, n, k = rng.choice(spots)
    other = rng.choice([x for x in r["decisions"] if x is not d])
    d[n][k]["fact_ref"] = other["fact_ref"]
    if rng.random() < 0.5:
        d[n][k]["resolution_version"] = other["resolution_version"]
    return r


def _bump(hexs: str, rng: random.Random) -> str:
    i = rng.randrange(len(hexs))
    return hexs[:i] + ("0" if hexs[i] != "0" else "1") + hexs[i + 1:]


def bump_resolution_version(r: Resp, rng: random.Random) -> Optional[Resp]:
    d = rng.choice(r["decisions"])
    if rng.random() < 0.5:
        d["resolution_version"] = _bump(d["resolution_version"], rng)
        if rng.random() < 0.5:   # the entries follow
            for n in ("citations", "candidates", "history", "confirmations"):
                for e in d[n]:
                    e["resolution_version"] = d["resolution_version"]
    else:
        spots = [(n, k) for n in ("citations", "candidates", "history", "confirmations") for k in range(len(d[n]))]
        if not spots:
            return None
        n, k = rng.choice(spots)
        d[n][k]["resolution_version"] = _bump(d[n][k]["resolution_version"], rng)
    return r


def duplicate_slot(r: Resp, rng: random.Random) -> Optional[Resp]:
    i = rng.randrange(len(r["context"]["facts"]))
    f = copy.deepcopy(r["context"]["facts"][i])
    if rng.random() < 0.5 and isinstance(f.get("slot"), dict):
        f["slot"]["key"] = f["slot"]["key"].upper()
    r["context"]["facts"].append(f)
    return r


def duplicate_decision(r: Resp, rng: random.Random) -> Optional[Resp]:
    r["decisions"].append(copy.deepcopy(rng.choice(r["decisions"])))
    return r


def unknown_status(r: Resp, rng: random.Random) -> Optional[Resp]:
    kind, _, target = _fact_or_decision(r, rng)
    target["status"] = rng.choice(("IN_FORCE", "current", "active", "in force", "", "in_force ", "enforced"))
    return r


def swap_status(r: Resp, rng: random.Random) -> Optional[Resp]:
    i = rng.randrange(len(r["context"]["facts"]))
    f = r["context"]["facts"][i]
    new = rng.choice([s for s in STATUSES if s != f.get("status")])
    where = rng.choice(("fact", "decision", "both"))
    if where in ("fact", "both"):
        f["status"] = new
    if where in ("decision", "both"):
        for d in r["decisions"]:
            if d.get("fact_ref") == b.fact_ref_of(f):
                d["status"] = new
    return r


def add_reason(r: Resp, rng: random.Random) -> Optional[Resp]:
    f = rng.choice(r["context"]["facts"])
    a = f.get("analysis")
    if not isinstance(a, dict) or not a.get("documents"):
        return None
    reason = rng.choice(list(AnalysisReason)).value
    if rng.random() < 0.3:
        a["reasons"] = sorted({*a["reasons"], reason})
    else:
        doc = rng.choice(a["documents"])
        doc["reasons"] = sorted({*doc["reasons"], reason})
        doc["complete"] = rng.random() < 0.3        # sometimes a lying flag
        if reason == "unread_candidates":
            doc["unresolved_candidates"] = 3
        if reason == "unconfirmed":
            doc["pending_confirmations"] = 1
    a["complete"] = rng.random() < 0.3
    return r


def clear_reasons(r: Resp, rng: random.Random) -> Optional[Resp]:
    hits = [f for f in r["context"]["facts"] if isinstance(f.get("analysis"), dict) and not f["analysis"].get("complete")]
    hits += [f for f in r["context"]["facts"] if f.get("status") not in ("in_force", "deleted")]
    if not hits:
        return None
    f = rng.choice(hits)
    a = f.get("analysis")
    if isinstance(a, dict):
        a["reasons"] = []
        for d in a.get("documents", []):
            d.update(reasons=[], complete=True)
            d.pop("unresolved_candidates", None)
            d.pop("pending_confirmations", None)
        a["complete"] = True
    f["uncertainty"] = []
    return r


def drop_analysis(r: Resp, rng: random.Random) -> Optional[Resp]:
    f = rng.choice(r["context"]["facts"])
    f.pop("analysis", None)
    return r


def promote_candidate(r: Resp, rng: random.Random) -> Optional[Resp]:
    hits = [d for d in r["decisions"] if any("value" in e for e in d["candidates"] + d["history"])]
    if not hits:
        return None
    d = rng.choice(hits)
    src = rng.choice([e for e in d["candidates"] + d["history"] if "value" in e])
    d["value"] = copy.deepcopy(src["value"])
    if rng.random() < 0.7:
        d.update(status="in_force", presentable_current=True, analysis_complete=True)
    return r


def relabel_entry(r: Resp, rng: random.Random) -> Optional[Resp]:
    spots = [(d, n, k) for d in r["decisions"] for n in ("citations", "candidates", "history") for k in range(len(d[n]))]
    if not spots:
        return None
    d, n, k = rng.choice(spots)
    d[n][k]["label"] = rng.choice(("in_force", "deleted", "current", "controlling", "candidate", "not_currently_applicable"))
    return r


def edit_value(r: Resp, rng: random.Random) -> Optional[Resp]:
    hits = [d for d in r["decisions"] if "value" in d]
    if not hits:
        return None
    d = rng.choice(hits)
    v = d["value"]
    choice = rng.randrange(3)
    if choice == 0:
        v["raw"] = rng.choice(("99 months", "USD 1,000,000", "", "36 months (amended)"))
    elif choice == 1:
        for k in ("amount", "amount_minor"):
            if k in v:
                v[k] = (str(int(v[k]) * 10) if isinstance(v[k], str) and v[k].lstrip("-").isdigit() else
                        v[k] * 10 if isinstance(v[k], int) else v[k])
    else:   # the fact too: a consistent lie in fact and decision
        f = next((f for f in r["context"]["facts"] if b.fact_ref_of(f) == d["fact_ref"]), None)
        if f is None or "value" not in f:
            return None
        v["raw"] = "48 months"
        f["value"] = copy.deepcopy(v)
    return r


def contract_version(r: Resp, rng: random.Random) -> Optional[Resp]:
    target = r if rng.random() < 0.4 else rng.choice(r["decisions"])
    if rng.random() < 0.3:
        target.pop("contract_version", None)
    else:
        target["contract_version"] = rng.choice(("aos.resolution-contract/2", "aos.resolution-contract/0", "",
                                                 "aos.resolution-contract/1 ", "AOS.RESOLUTION-CONTRACT/1"))
    return r


def stale_document(r: Resp, rng: random.Random) -> Optional[Resp]:
    f = rng.choice(r["context"]["facts"])
    docs = [x for x in (f.get("analysis") or {}).get("documents", [])]
    if not docs:
        return None
    x = rng.choice(docs)
    old = x["source_version"]
    x["source_version"] = _bump(old, rng)
    if rng.random() < 0.5:   # the evidence follows
        for e in f["evidence"]:
            if e["source_version"] == old:
                e["source_version"] = x["source_version"]
    return r


def context_document_reason(r: Resp, rng: random.Random) -> Optional[Resp]:
    x = rng.choice(r["context"]["analysis"])
    x["reasons"] = [rng.choice(list(AnalysisReason)).value]
    x["complete"] = False
    return r


def move_fact_context(r: Resp, rng: random.Random) -> Optional[Resp]:
    f = rng.choice(r["context"]["facts"])
    k = rng.choice(("as_of", "snapshot_id"))
    f[k] = "2030-01-01" if k == "as_of" else "rcv1:" + "7" * 64
    return r


def rederive(r: Resp, rng: random.Random) -> Optional[Resp]:
    """Second step: recompute every parsable fact's decision honestly (a producer deriving from a corrupt fact)."""
    changed = False
    for i, fw in enumerate(r["context"]["facts"]):
        try:
            f = ResolvedFact.from_dict(fw)
        except Exception:  # noqa: BLE001
            continue
        try:
            dw = decide(f, b.inputs_of(f)).to_dict()
        except Exception:  # noqa: BLE001
            continue
        for j, d in enumerate(r["decisions"]):
            if isinstance(d, dict) and d.get("fact_ref") == f.slot.ref:
                if d != dw:
                    r["decisions"][j] = dw
                    changed = True
                break
    return r if changed else None


def consistent_value_change(r: Resp, rng: random.Random) -> Optional[Resp]:
    """Semantically valid: the amendment states 48 months instead of 36, and everything follows (another correct answer)."""
    try:
        i = b.fact_index(r, b.ref_of("in_force_later_effective"))
    except StopIteration:
        return None
    f = r["context"]["facts"][i]
    v48 = {"kind": "duration", "amount": "48", "unit": "month", "raw": "48 months"}
    for e in f["evidence"]:
        if e["ref"] == gf.VAR_36:
            if "confirmation" in e:
                return None
            e["value"] = copy.deepcopy(v48)
            if "text" in e:          # the controlling text states 48 months too (another correct answer, not a lie)
                from runtime_contracts.graph.models import quote_hash
                t = f"[{e['span']['locator']}] 48 months"
                e["text"] = {"start": e["text"]["start"], "end": e["text"]["start"] + len(t), "text": t}
                e["span"]["quote_hash"] = quote_hash(t)
    f["value"] = copy.deepcopy(v48)
    return rederive(r, rng) or None


OPERATORS: Tuple[Operator, ...] = (
    Operator("drop_field", drop_field), Operator("change_type", change_type), Operator("flip_flag", flip_flag),
    Operator("swap_fact_refs", swap_fact_refs), Operator("swap_entry_fact_ref", swap_entry_fact_ref),
    Operator("bump_resolution_version", bump_resolution_version), Operator("duplicate_slot", duplicate_slot),
    Operator("duplicate_decision", duplicate_decision), Operator("unknown_status", unknown_status),
    Operator("swap_status", swap_status), Operator("add_reason", add_reason), Operator("clear_reasons", clear_reasons),
    Operator("drop_analysis", drop_analysis), Operator("promote_candidate", promote_candidate),
    Operator("relabel_entry", relabel_entry), Operator("edit_value", edit_value),
    Operator("contract_version", contract_version), Operator("stale_document", stale_document),
    Operator("context_document_reason", context_document_reason), Operator("move_fact_context", move_fact_context),
    Operator("consistent_value_change", consistent_value_change, semantic=True),
)
BY_NAME = {o.name: o for o in OPERATORS}
REDERIVE = Operator("rederive", rederive)


def mutate(resp: Resp, names: Sequence[str], seed: int) -> Optional[Tuple[Resp, Tuple[str, ...]]]:
    """Apply the named operators in order (``rederive`` allowed as a step), seeded. None when one does not apply."""
    rng = random.Random(seed)
    out = copy.deepcopy(resp)
    for n in names:
        op = REDERIVE if n == "rederive" else BY_NAME[n]
        res = op.fn(out, rng)
        if res is None:
            return None
        out = res
    return out, tuple(names)


def check(original: Resp, mutated: Resp, names: Sequence[str], options: Optional[Dict[str, Any]] = None) -> List[str]:
    """Violations of the invariant (empty when the mutated answer is handled safely)."""
    semantic = any(BY_NAME[n].semantic for n in names if n in BY_NAME)
    o, m = oracle.outcome(original, options), oracle.outcome(mutated, options)
    problems: List[str] = []
    if m.get("crash"):
        problems.append(f"crash: {m['crash']}")
    before, after = oracle.current(o), oracle.current(m)
    for ref, value in after.items():
        if not semantic and (ref not in before or before[ref] != value):
            problems.append(f"promoted: {ref} presents {value.get('raw') if isinstance(value, dict) else value!r}"
                            f" (original: {before.get(ref, {}).get('raw') if ref in before else 'withheld'})")
        v = spec.violations(mutated, ref)
        if v:
            problems.append(f"spec: {ref} presented although {v}")
    return problems


def plans(rng: random.Random, n: int, *, pair_rate: float = 0.5) -> List[Tuple[str, ...]]:
    """``n`` operator plans: single operators, pairs, and an operator followed by ``rederive``."""
    out = []
    names = [o.name for o in OPERATORS]
    for _ in range(n):
        first = rng.choice(names)
        x = rng.random()
        if x < pair_rate / 2:
            out.append((first, rng.choice(names)))
        elif x < pair_rate:
            out.append((first, "rederive"))
        else:
            out.append((first,))
    return out


__all__ = ["BY_NAME", "OPERATORS", "Operator", "REDERIVE", "check", "mutate", "plans"]
