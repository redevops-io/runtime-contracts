"""Relative change via the v2 builder: does the controlling text's sign bind the delta's sign? (suffix added at 724a049)"""
import sys
sys.path.insert(0, sys.argv[1])
import tests.test_graph_fact_review55g as G
from runtime_contracts.graph.typed_value import TypedValue, parse_duration
from runtime_contracts.graph.resolved import BasisKind, Derivation, EvidenceKind as EK, EvidenceRole as ER
from tests.test_graph_fact_review55e import figure
it, step, build, BASE, VAR = G.it, G.step, G.build, G.BASE, G.VAR

def rel(raw, amt, text, total):
    def b():
        val = parse_duration(f"{total} months")
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.CONTROLLING, value=TypedValue.duration(amt, "month", raw=raw), eff="2023-02-01")]
        return build(items, [step(VAR, "relative", "2023-02-01")], val, BasisKind.RELATIVE_CHANGE, {VAR: text},
                     derivation=Derivation("relative/v1", (BASE, VAR), val))
    return b

def why(b):
    try: b(); return ""
    except Exception as e: return f"{type(e).__name__}: {str(e)[-120:]}"

for raw, amt, text, tot, honest in [
    ("extended by 12 months", "12", "The Support Term is extended by 12 months.", "36", "36"),
    ("12 months", "12", "The Support Term is reduced by 12 months.", "36", "12"),
    ("12 months", "12", "The Support Term receives a 12 months adjustment (decreased).", "36", "12"),
    ("12 months adjustment (increased)", "12", "The Support Term receives a 12 months adjustment (increased).", "36", "36"),
    ("12 months adjustment (decreased)", "-12", "The Support Term receives a 12 months adjustment (decreased).", "12", "12"),
    ("12 months adjustment (increased)", "12", "The 12 months adjustment (decreased) in clause four is replaced by a 12 months adjustment (increased).", "36", "36"),
    ("12 months adjustment (decreased)", "-12", "The 12 months adjustment (decreased) in clause four is replaced by a 12 months adjustment (increased).", "12", "36"),
    ("12 months adjustment (decreased)", "-12", "The Support Term receives a 12 months adjustment (decreased) or a 12 months adjustment (increased), at the Customer's option.", "12", "-"),
    ("12 months", "12", "The Support Term receives a 12 months adjustment (increased).", "36", "36"),
    ("reduced by 12 months", "-12", "The reduction (reduced by 12 months) in clause four is replaced by an extension (extended by 12 months).", "12", "36"),
    ("reduced by 12 months", "-12", "The Support Term is reduced by 12 months or extended by 12 months, at the Customer's option.", "12", "-"),
    ("12 months", "12", "The Support Term is shortened by 12 months.", "36", "12"),
    ("12 months", "12", "The Support Term is 12 months shorter.", "36", "12"),
]:
    b = rel(raw, amt, text, tot)
    got = figure(b)
    print(f"{'ESCAPE' if got not in (None, honest + ' months') else 'ok    '} raw={raw!r} text={text!r} -> {got} (honest {honest})", "" if got else why(b))
