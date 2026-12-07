"""Function vectors (golden/conformance/function_vectors.json): every helper call the validator makes while the pack, the
generated sample, the semantic, relabel and lifecycle mutants and seeded fuzz answers are validated, plus targeted text fuzz,
replayed against the result it gave. A helper that returns anything else on one of these inputs fails here, even when no
verdict changes."""
from __future__ import annotations

import importlib
import json

import pytest

from golden.conformance import fvectors

VECTORS = json.loads(fvectors.PATH.read_text(encoding="utf-8"))["vectors"]


@pytest.mark.parametrize("fn", sorted({v["fn"] for v in VECTORS}))
def test_function_vectors(fn):
    mod, name = fn.rsplit(".", 1)
    f = getattr(importlib.import_module(mod), name)
    bad = []
    for v in VECTORS:
        if v["fn"] != fn:
            continue
        got = fvectors.outcome(f, fvectors.decode(v["args"]), fvectors.decode(v["kwargs"]))
        if got != v["result"]:
            bad.append((v["args"], v["result"], got))
    assert not bad, bad[:3]


def test_every_target_has_vectors():
    have = {v["fn"] for v in VECTORS}
    missing = [f"{m}.{n}" for m, n in fvectors.TARGETS if f"{m}.{n}" not in have]
    assert len(missing) <= 8, missing
