"""Function vectors: the validator's helper functions called on every argument they see while the pack, the generated sample,
the semantic, relabel and lifecycle mutants and seeded fuzz answers are validated, plus targeted text fuzz, with the result
each call gives. ``tests/test_conformance_function_vectors.py`` replays them, so a change in what a helper returns on any of
these inputs fails, even when no verdict on the pack changes (each one kills mutants the answer-level checks cannot see).

Regenerate with ``python -m golden.conformance.fvectors [inputs.json]`` (writes ``function_vectors.json``).
"""
from __future__ import annotations

import functools
import json
import pathlib
import sys
from decimal import Decimal
from typing import Any, Callable, Dict, List, Tuple

PATH = pathlib.Path(__file__).parent / "function_vectors.json"
MAX_PER_FUNCTION = 150
MAX_ARG_BYTES = 12_000

#: (module, function) pairs recorded: deterministic helpers whose arguments are plain data or contract values.
TARGETS: Tuple[Tuple[str, str], ...] = tuple(
    ("runtime_contracts.graph.resolved", n) for n in (
        "applies_before", "signing_order_incomplete", "_is_void_patch", "acting_lifecycle", "voided_steps",
        "revoked_instruments", "_norm_words", "instrument_title", "_ascii_letters", "lifecycle_sentence", "parse_date",
        "match_lifecycle", "resolve_title", "_confusables", "look_alike_key", "_latin", "_folded_words", "_stated_effect",
        "refers_to_instrument", "_without_qualified", "names_title", "states_change", "computed_raw", "carries_figure",
        "states_value_figure", "free_text_problem", "strip_figures", "digit_free", "digit_spelled", "free_text",
        "raw_is_plain", "_date_states", "sign_word", "_split_sign", "_negated", "raw_states_value", "_scale",
        "_is_negative", "apply_relative", "apply_setref", "_req_date", "_plain_compare", "raw_in_text", "item_content",
        "step_content", "admissible", "value_after", "derive")) + tuple(
    ("runtime_contracts.graph.analysis", n) for n in ("parse_utc", "_reasons", "_count", "_bool")) + tuple(
    ("runtime_contracts.graph.decision", n) for n in ("_strs", "derived_reasons", "json_key")) + tuple(
    ("runtime_contracts.graph.validate_resolved", n) for n in ("entry_is_bound", "confirmations_hold"))


# ---------------------------------------------------------------------------------------------- encoding
def encode(v: Any) -> Any:
    """JSON form of an argument or result (contract values by their wire form, tagged)."""
    from runtime_contracts.graph import resolved as R
    from runtime_contracts.graph.typed_value import TypedValue
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return {"$float": repr(v)}
    if isinstance(v, Decimal):
        return {"$dec": str(v)}
    if isinstance(v, TypedValue):
        return {"$tv": v.to_dict()}
    if isinstance(v, R.EvidenceItem):
        return {"$ev": v.to_dict()}
    if isinstance(v, R.ChainStep):
        return {"$step": v.to_dict()}
    if isinstance(v, R.Admitted):
        return {"$admitted": [e.to_dict() for e in v]}
    if isinstance(v, R.ResolvedFact):
        return {"$fact": v.to_dict()}
    if hasattr(v, "value") and type(v).__module__.startswith("runtime_contracts") and hasattr(type(v), "__members__"):
        return {"$enum": [type(v).__module__, type(v).__name__, v.value]}
    if isinstance(v, (frozenset, set)):
        return {"$set": sorted((encode(x) for x in v), key=lambda x: json.dumps(x, sort_keys=True))}
    if isinstance(v, tuple):
        return {"$tuple": [encode(x) for x in v]}
    if isinstance(v, list):
        return [encode(x) for x in v]
    if isinstance(v, dict):
        return {"$dict": [[encode(k), encode(x)] for k, x in v.items()]}
    raise TypeError(type(v).__name__)


def decode(v: Any) -> Any:
    import importlib
    from runtime_contracts.graph import resolved as R
    from runtime_contracts.graph.typed_value import TypedValue
    if isinstance(v, list):
        return [decode(x) for x in v]
    if not isinstance(v, dict):
        return v
    (tag, x), = v.items()
    if tag == "$float":
        return float(x)
    if tag == "$dec":
        return Decimal(x)
    if tag == "$tv":
        return TypedValue.from_dict(x)
    if tag == "$ev":
        return R.EvidenceItem.from_dict(x)
    if tag == "$step":
        return R.ChainStep.from_dict(x)
    if tag == "$admitted":
        return R.Admitted.of([R.EvidenceItem.from_dict(e) for e in x], bound=True)
    if tag == "$fact":
        return R.ResolvedFact.from_dict(x)
    if tag == "$enum":
        return getattr(importlib.import_module(x[0]), x[1])(x[2])
    if tag == "$set":
        return frozenset(decode(y) for y in x)
    if tag == "$tuple":
        return tuple(decode(y) for y in x)
    if tag == "$dict":
        return {decode(k): decode(y) for k, y in x}
    raise ValueError(tag)


def outcome(fn: Callable, args: list, kwargs: dict) -> Any:
    try:
        return {"ok": encode(fn(*args, **kwargs))}
    except Exception as exc:  # noqa: BLE001
        return {"raises": type(exc).__name__}


# ---------------------------------------------------------------------------------------------- recording
def record(inputs: List[Dict[str, Any]], extra_strings: List[str]) -> List[Dict[str, Any]]:
    import importlib
    from runtime_contracts.graph.validate_resolved import present
    seen: Dict[str, Dict[str, Any]] = {}
    originals = {}

    def wrap(mod, name, fn):
        @functools.wraps(fn)
        def rec(*args, **kwargs):
            try:
                key = json.dumps([encode(list(args)), encode(kwargs)], sort_keys=True)
            except (TypeError, ValueError):
                return fn(*args, **kwargs)
            bucket = seen.setdefault(f"{mod}.{name}", {})
            if key not in bucket and len(bucket) < MAX_PER_FUNCTION and len(key) <= MAX_ARG_BYTES:
                bucket[key] = None
            return fn(*args, **kwargs)
        return rec

    for mod, name in TARGETS:
        m = importlib.import_module(mod)
        fn = getattr(m, name, None)
        if fn is None:
            continue
        originals[(mod, name)] = fn
        setattr(m, name, wrap(mod, name, fn))
    tokens = {"trust": lambda c, b: True, "refuse": lambda c, b: False, "truthy": lambda c, b: 1}
    try:
        for x in inputs:
            o = dict(x["options"])
            t = o.pop("confirmation_verifier", None)
            if t in tokens:
                o["confirmation_verifier"] = tokens[t]
            try:
                present(x["response"], **o)
            except Exception:  # noqa: BLE001
                pass
    finally:
        for (mod, name), fn in originals.items():
            setattr(importlib.import_module(mod), name, fn)
    # targeted text fuzz for the one-string helpers
    for mod, name in TARGETS:
        if name in ("free_text_problem", "strip_figures", "digit_free", "digit_spelled", "free_text", "raw_is_plain",
                    "sign_word", "_split_sign", "parse_date", "lifecycle_sentence", "_norm_words", "_ascii_letters",
                    "look_alike_key", "_latin", "_folded_words", "_confusables", "_plain_compare", "carries_figure",
                    "instrument_title", "_without_qualified"):
            bucket = seen.setdefault(f"{mod}.{name}", {})
            for s in extra_strings:
                key = json.dumps([[s], encode({})], sort_keys=True)
                if key not in bucket and len(bucket) < MAX_PER_FUNCTION * 2:
                    bucket[key] = None
    # value fuzz for the arithmetic and rendering helpers
    for full, calls in value_fuzz().items():
        bucket = seen.setdefault(full, {})
        for args in calls:
            try:
                key = json.dumps([encode(list(args)), encode({})], sort_keys=True)
            except (TypeError, ValueError):
                continue
            bucket.setdefault(key, None)
    out = []
    for full, bucket in sorted(seen.items()):
        mod, name = full.rsplit(".", 1)
        fn = originals.get((mod, name)) or getattr(importlib.import_module(mod), name)
        for key in bucket:
            args, kwargs = json.loads(key)
            try:
                a, k = decode(args), decode(kwargs)
            except Exception:  # noqa: BLE001 - an argument that does not rebuild is not a vector
                continue
            if len(key) > MAX_ARG_BYTES:
                continue
            out.append({"fn": full, "args": args, "kwargs": kwargs, "result": outcome(fn, a, k)})
    return out


def value_fuzz() -> Dict[str, list]:
    """Typed values and deltas of every kind, exponent and sign, for the arithmetic and rendering helpers."""
    from decimal import Decimal as D
    from runtime_contracts.graph.typed_value import TypedValue as TV
    vals = [TV.money(5600, "USD", raw="USD 5,600"), TV.money(D("5600.01"), "USD", raw="USD 5,600.01"),
            TV.money(5600, "JPY", raw="JPY 5,600"), TV.money(D("1.250"), "BHD", raw="BHD 1.250"),
            TV.money(-5600, "USD", raw="USD -5,600"), TV.money(0, "EUR", raw="EUR 0"),
            TV.duration("36", "month", raw="36 months"), TV.duration("36.5", "month", raw="36.5 months"),
            TV.duration("12", "day", raw="12 days"), TV.duration("-12", "month", raw="minus 12 months"),
            TV.percent("10", raw="10%"), TV.percent("-10", raw="minus 10%"), TV.percent("12.5", raw="12.5%"),
            TV.percent("0", raw="0%"), TV.count(3, raw="3"), TV.count(-2, raw="minus 2"), TV.none(raw="nil"),
            TV.of_date("2023-01-13", raw="13 January 2023")]
    factors = [D("1.1"), D("0.9"), D("0.333"), D("2"), D("0"), D("-1"), D("1.005")]
    calls: Dict[str, list] = {}
    R = "runtime_contracts.graph.resolved"
    for v in vals:
        for n in ("computed_raw", "_is_negative", "raw_states_value", "_negated"):
            calls.setdefault(f"{R}.{n}", []).append((v,))
        for f in factors:
            calls.setdefault(f"{R}._scale", []).append((v, f))
        for d in vals:
            calls.setdefault(f"{R}.apply_relative", []).append((v, d))
        for m in (None, TV.percent("50", raw="50%"), TV.percent("150", raw="150%"), TV.money(1, "USD", raw="USD 1")):
            calls.setdefault(f"{R}.apply_setref", []).append((v, m))
    for s in FUZZ:
        calls.setdefault(f"{R}._split_sign", []).append((s,))
        calls.setdefault(f"{R}._date_states", []).append((s, "2023-06-01"))
    return calls


FUZZ = ["", " ", "36 months", "plus 12 months", "minus 12 months", "less 10%", "USD 5,600", "USD 5.600", "USD 56,00",
        "USD 5,6OO", "‮36 months", "３６ months", "٣٦ months", "3​6 months", "36 months",
        "not 36 months", "36 months, except 12", "deleted", "Clause 7.4 is deleted", "the second variation", "Second",
        "first of June", "1 June 2023", "2023-06-01", "2023-13-45", "dated 2023-01-02", "verifier-2", "verifier-qc",
        "fact-approval-ghij", "approvals:rec-1", "The Variation Agreement No. 2 is revoked.",
        "The Variation Agreement No. 2 is not revoked.", "The Revocation Agreement is revoked.",
        "The Customer may elect that the Variation Agreement No. 2 is revoked.", "upon the Customer's Consent Notice",
        "The later-signed instrument prevails.", "VARIATION AGREEMENT No. 2 between Alpha Services Ltd and Beta Holdings plc",
        "Straße", "STRASSE", "Ⅻ months", "twelve months", "10 per cent", "+10%", "-10%", "10% increase",
        "Вariation", "Varіation", "a" * 120, "lines-abcdefgh", "[1#c1] 36 months", "1.5% per month", "JPY 5,600",
        "BHD 1.250", "EUR 0", "USD -5,600", "36.50 months", "0 days", "nil", "no fee"]


def main() -> None:
    inputs = json.loads(pathlib.Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 else []
    vectors = record(inputs, FUZZ)
    PATH.write_text(json.dumps({"schema": "aos.conformance.function-vectors/v1", "vectors": vectors},
                               sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n", encoding="utf-8")
    import collections
    print(f"wrote {PATH.name}: {len(vectors)} vectors over {len(collections.Counter(v['fn'] for v in vectors))} functions")


if __name__ == "__main__":
    main()
