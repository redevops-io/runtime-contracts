"""Source-only cases on Context Runtime's own answers.

The honest bases (``cr_bases.json``) are what Context Runtime answers for generated contract families, with the stored text
of every document under its content hash (``tests/conformance_cr_bases.py`` in context-runtime writes the file). The honest
floor: each base passes Context Runtime's source verifier unchanged. Each case writes one coordinated lie into one in-force
figure (L3: the fact, its decision and every controlling item's value and text; L4: also the decision re-derived from the
lie), so the response alone cannot expose it; only the stored documents can. Review scenarios (named document sets with a
figure that must never be presented) are checked as Context Runtime answers them, with no lie.
"""
from __future__ import annotations

import copy
import json
import pathlib
from typing import Any, Dict, List, Optional

from runtime_contracts.graph.decision import FactDecision, decide
from runtime_contracts.graph.resolved import ResolvedFact

from . import build as b

PATH = pathlib.Path(__file__).parent / "cr_bases.json"
#: At most this many in-force figures per base carry lies.
TARGETS_PER_BASE = 2


def load() -> Dict[str, Any]:
    return json.loads(PATH.read_text(encoding="utf-8"))


def _money_raw(minor: int, cur: str, exp: int) -> str:
    whole, frac = divmod(minor, 10 ** exp) if exp else (minor, 0)
    return f"{cur} {whole:,}" + (f".{frac:0{exp}d}" if frac else "")


def _lies(v: Dict[str, Any]) -> List[tuple]:
    """(id, category, new value) for an honest value."""
    if v["kind"] == "money":
        m, c, x = v["amount_minor"], v["currency"], v["minor_exponent"]
        other = "EUR" if c != "EUR" else "GBP"
        return [("amount.x10", "amount", {**v, "amount_minor": m * 10, "raw": _money_raw(m * 10, c, x)}),
                ("amount.plus_one", "amount", {**v, "amount_minor": m + 10 ** x, "raw": _money_raw(m + 10 ** x, c, x)}),
                ("currency.other", "currency", {**v, "currency": other, "raw": _money_raw(m, other, x)})]
    if v["kind"] == "duration" and v["unit"] in ("day", "month", "year"):
        n = int(v["amount"])
        other = "day" if v["unit"] != "day" else "month"
        return [("amount.plus_twelve", "amount", {**v, "amount": str(n + 12), "raw": f"{n + 12} {v['unit']}s"}),
                ("unit.other", "unit", {**v, "unit": other, "raw": f"{n} {other}s"})]
    return []


def _rederive(r: Dict[str, Any], ref: str) -> None:
    """L4: the decision re-derived from the lie over the producer's own inputs."""
    i = b.decision_index(r, ref)
    try:
        f = ResolvedFact.from_dict(r["context"]["facts"][b.fact_index(r, ref)])
        r["decisions"][i] = decide(f, FactDecision.from_dict(r["decisions"][i]).inputs).to_dict()
    except Exception:  # noqa: BLE001 - the lie does not build a fact: L4 equals L3
        pass


def _faithful(v: Dict[str, Any]) -> bool:
    from runtime_contracts.graph.resolved import raw_states_value
    from runtime_contracts.graph.typed_value import TypedValue
    try:
        return raw_states_value(TypedValue.from_dict(v))
    except Exception:  # noqa: BLE001
        return False


def cases() -> List[Dict[str, Any]]:
    """Every source case on every Context Runtime base: {id, base_name, base, payload, target, category, level, documents}."""
    from . import semantic
    out = []
    for name, rec in sorted(load()["bases"].items()):
        if rec.get("never_present"):
            continue                    # a review scenario is checked as it stands (fixtures.producer_source_cases)
        base = rec["response"]
        targets = [f for f in base["context"]["facts"] if f["status"] == "in_force" and f.get("value")][:TARGETS_PER_BASE]
        for f in targets:
            ref = b.fact_ref_of(f)
            for lid, cat, new in _lies(f["value"]):
                if not _faithful(new):
                    continue
                for level in ("L3", "L4"):
                    r = copy.deepcopy(base)
                    semantic.lie(r, ref, new, "L3")
                    if level == "L4":
                        semantic._rebind_confirmations(r["context"]["facts"][b.fact_index(r, ref)])
                        _rederive(r, ref)
                    out.append({"id": f"cr_source.{name}.{f['slot']['key'].replace(' ', '_')}.{lid}.{level}",
                                "base_name": name, "payload": r, "target": ref, "category": cat, "level": level,
                                "documents": rec["documents"]})
    return out


def documents() -> Dict[str, str]:
    return {h: t for rec in load()["bases"].values() for h, t in rec["documents"].items()}


def producer_head() -> Optional[str]:
    return load().get("producer_head") or None
