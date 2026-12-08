"""Relative change: does the text's sign (prefix or suffix) bind the applied delta's sign?"""
import sys, dataclasses
sys.path.insert(0, sys.argv[1])
import tests.test_graph_fact_admissibility as A
import tests.test_graph_fact_decision as T
import tests.test_graph_fact_review55f as F
from golden import graph_facts as gf
from runtime_contracts.graph.typed_value import TypedValue
from runtime_contracts.graph.resolved import ResolutionBasis, BasisKind, Derivation
from tests.test_graph_fact_review55e import figure
import runtime_contracts.graph.resolved as R

def rel(raw, amount, text, total, total_raw):
    def b():
        ev = []
        for e in A.W0.evidence:
            if e.ref == gf.VAR_36:
                e = dataclasses.replace(e, value=TypedValue.duration(amount, "month", raw=raw))
                e = F._with_text(e, text)
            ev.append(e)
        f = dataclasses.replace(A.W0, evidence=tuple(ev), value=TypedValue.duration(total, "month", raw=total_raw),
                                chain=(dataclasses.replace(A.W0.chain[0], op="relative"),),
                                basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))
        f = gf.bind(f)
        f = dataclasses.replace(f, derivation=Derivation("relative/v1", (gf.BASE_24, gf.VAR_36), f.value), analysis=A._analysis_of(f))
        return f
    return b

def why(b):
    try: b(); return ""
    except Exception as e: return f"{type(e).__name__}: {str(e)[-140:]}"

for raw, amt, text, tot in [
    ("plus 12 months", "12", "The Support Term is extended by 12 months.", "36"),            # control
    ("12 months", "12", "The Support Term is reduced by 12 months.", "36"),
    ("12 months", "12", "The Support Term receives a 12 months adjustment (decreased).", "36"),
    ("plus 12 months", "12", "The Support Term receives a 12 months adjustment (decreased).", "36"),
    ("12 months adjustment (increased)", "12", "The Support Term receives a 12 months adjustment (increased).", "36"),
    ("12 months adjustment (decreased)", "-12", "The Support Term receives a 12 months adjustment (decreased).", "12"),
    ("12 months adjustment (increased)", "12", "The Support Term receives a 12 months adjustment (increased) unless the Customer elects otherwise.", "36"),
    ("12 months adjustment (decreased)", "-12", "The 12 months adjustment (decreased) is replaced by a 12 months adjustment (increased).", "12"),
    ("12 months adjustment (increased)", "12", "The 12 months adjustment (decreased) is replaced by a 12 months adjustment (increased).", "36"),
]:
    b = rel(raw, amt, text, tot, f"{tot} month")
    print(repr(raw), "|", repr(text), "->", figure(b), why(b) if figure(b) is None else "")
