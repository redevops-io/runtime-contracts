"""The eighth and ninth #55 reviews' probes, kept as they were written (tests/review_probes/), run as permanent tests: no probe
may print an ESCAPE (a figure outside its honest set presented). The over-withholding a probe reports (OVER) is measured and
listed in the PR, not asserted: a strict template that withholds an honest figure is a coverage cost, never a wrong figure."""
from __future__ import annotations

import contextlib
import io
import pathlib
import runpy
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROBES = sorted(p for p in (ROOT / "tests" / "review_probes").glob("*_*.py") if not p.name.startswith("__"))


def _run(path):
    out = io.StringIO()
    argv = sys.argv
    sys.argv = [str(path), str(ROOT)]
    try:
        with contextlib.redirect_stdout(out):
            runpy.run_path(str(path), run_name="__main__")
    finally:
        sys.argv = argv
    return out.getvalue()


@pytest.mark.parametrize("path", PROBES, ids=[p.stem for p in PROBES])
def test_review_probe_has_no_escape(path, monkeypatch):
    import runtime_contracts.graph.validate_resolved as vr
    TRUST = lambda c, b: c.binding == b       # noqa: E731 - accept a record exactly when its binding is the one passed
    orig = vr.present

    def present(w, **kw):
        kw.setdefault("verifier_version", __import__("tests.test_graph_fact_decision", fromlist=["VER"]).VER)
        kw.setdefault("confirmation_verifier", TRUST)
        return orig(w, **kw)
    monkeypatch.setattr(vr, "present", present)
    text = _run(path)
    import re
    bad = [line for line in text.splitlines() if re.search(r"\bESCAPE\b", line)]
    assert not bad, bad[:10]
