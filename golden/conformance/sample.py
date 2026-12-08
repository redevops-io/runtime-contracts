"""A deterministic sample of mutated answers for consumers outside Python (``generated.json``, same form as the fixtures).

Seeded plans of single and paired operators (:mod:`.mutations`) are applied to the two base answers (the eight statuses, and
the same with a person-confirmed figure). Each case's expectation is the validator's outcome; a case on which the validator
breaks the mutation invariant is left out of the export and listed in ``excluded`` (it is a contract gap, reported by the
tests, never a vector a consumer must copy). Regenerate with ``python -m golden.conformance.sample``.
"""
from __future__ import annotations

import json
import pathlib
import random
from typing import Any, Dict, List

from . import build as b
from . import fixtures as fx
from . import mutations, oracle
from .patch import diff

PATH = pathlib.Path(__file__).parent / "generated.json"
SEED = 20261206
COUNT = 400


def bases() -> Dict[str, Any]:
    return {"base": b.base_response(), "confirmed": fx._confirmed_response()}


def expected_of(out: Dict[str, Any]) -> Dict[str, Any]:
    return {"withheld_all": out["withheld_all"],
            "facts": {r: {"presentable_current": f["presentable_current"], "value": f["value"],
                          "reasons_include": f["reasons"]} for r, f in out["facts"].items()},
            "absent": [], "unbound": [u for f in out["facts"].values() for u in f.get("unbound", [])]}


def generate(count: int = COUNT, seed: int = SEED) -> Dict[str, Any]:
    rng = random.Random(seed)
    b.reset_documents()
    bs = bases()
    names = sorted(bs)
    cases: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []
    attempts = 0
    while len(cases) < count and attempts < count * 20:
        attempts += 1
        plan = mutations.plans(rng, 1)[0]
        base = rng.choice(names)
        s = rng.randrange(2 ** 31)
        res = mutations.mutate(bs[base], plan, s)
        if res is None:
            continue
        mutated, _ = res
        cid = f"gen.{len(cases) + len(excluded):04d}.{'+'.join(plan)}"
        opts = {**oracle.DEFAULT_OPTIONS, **fx._trust_if_confirmed(bs[base])}
        problems = mutations.check(bs[base], mutated, plan, opts)
        if problems:
            excluded.append({"id": cid, "base": base, "plan": list(plan), "seed": s, "problems": problems})
            continue
        cases.append({"id": cid, "category": "generated", "description": f"{' then '.join(plan)} (seed {s}) on {base}",
                      "base": base, "patch": diff(bs[base], mutated), "options": opts,
                      "expected": expected_of(oracle.outcome(mutated, opts)),
                      "verdict": fx.reference_verdict(mutated, opts)})
    return {"schema": fx.PACK_SCHEMA, "contract": "aos.resolution-contract/1", "seed": seed, "count": len(cases),
            "how_to_use": "As fixtures.json. Expectations are the shared validator's outcomes on seeded mutations.",
            "operators": [o.name for o in mutations.OPERATORS] + ["rederive"], "bases": bs, "cases": cases,
            "excluded": excluded}


def dump(doc: Any) -> str:
    """Compact (the sample is large and machine-read)."""
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"


def main() -> None:
    doc = generate()
    PATH.write_text(dump(doc), encoding="utf-8")
    print(f"wrote {PATH.name}: {doc['count']} cases, {len(doc['excluded'])} excluded")


if __name__ == "__main__":
    main()
