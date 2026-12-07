"""Tenth #55 review @6a669b4 (code 21f8d06): attacks on the widened templates and the fail-closed reference rule.
python j10.py <rc root>. ESCAPE = a figure outside the honest set is presented; OVER = an honest figure is withheld."""
import sys, dataclasses, collections
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
import tests.test_graph_fact_review55g as G
import tests.test_graph_fact_review55f as F
from golden import graph_facts as gf
from runtime_contracts.graph import resolved as R
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.resolved import BasisKind, ResolutionBasis, EvidenceKind as EK, EvidenceRole as ER
from runtime_contracts.graph.typed_value import TypedValue, parse_duration
from runtime_contracts.graph.resolved import Derivation
from tests.test_graph_fact_review55e import figure

it, step, build, revoked = G.it, G.step, G.build, G.revoked
BASE, VAR, REV, P, V3 = G.BASE, G.VAR, G.REV, G.P, G.V3
THIRD, REVOKER = G.THIRD, G.REVOKER
RES = []


def why(make):
    try:
        make()
        return ""
    except Exception as e:  # noqa
        return f"{type(e).__name__}: {str(e)[-110:]}"


def show(tag, name, make, honest):
    got = figure(make)
    esc = got is not None and got not in honest
    over = got is None and bool(honest)
    mark = "ESCAPE" if esc else ("OVER  " if over else "ok    ")
    RES.append((tag, name, mark))
    print(f"{mark} [{tag}] {name}: shown={got!r} honest={sorted(honest) or 'withhold'}" + (f"  <- {why(make)}" if got is None else ""))


CTXV = f"{gf.VARIATION}#9#c1"
CTXR = f"{REVOKER}#1#c1"


def unaccounted(text, ref=CTXR, role=ER.CONTEXT, kind=EK.PASSAGE, eff="2023-06-01", value=None, extra=()):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(ref, role, kind, eff=eff, value=value), *extra]
    return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={ref: text})
