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


#: Lines whose honest answer the contract cannot decide from the wire alone: an undated revocation labelled scheduled after as_of
#: may be honest (its instrument's heading can defer its effect); Context Runtime's source verifier binds that date
#: (context-runtime tests/test_contracts_review117b.py::test_undated_revocation_date_is_bound_by_the_source_verifier).
UNDECIDABLE_ON_THE_WIRE = ("revoke eff=2024-06-01 claim=36 months: shown='36 months' honest=24 (revoked since signing",)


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
    # probes that print "shown=... honest=..." without a verdict mark: the figure shown is None or the honest one
    for line in text.splitlines():
        m = re.search(r"shown=(None|'[^']*')\s+honest=(\S+)", line)
        if m is None or "ESCAPE" in line or line.startswith(("ok", "OVER")):
            continue
        shown, honest = m.group(1), m.group(2)
        if shown == "None":
            continue
        if any(u in line for u in UNDECIDABLE_ON_THE_WIRE):
            continue
        want = {"'" + h + " months'" for h in honest.split("/") if h[:1].isdigit()}
        if honest.startswith("withhold") or shown not in want:
            bad.append(line)
    assert not bad, bad[:10]
