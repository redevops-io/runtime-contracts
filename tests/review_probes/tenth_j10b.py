"""Tenth review: #7 variants and lifecycle verbs inside the Variation's own text."""
import sys
sys.path.insert(0, sys.argv[1])
import tests.test_graph_fact_review55g as G
from golden import graph_facts as gf
from runtime_contracts.graph.resolved import BasisKind, EvidenceKind as EK, EvidenceRole as ER
from tests.test_graph_fact_review55e import figure
it, step, build = G.it, G.step, G.build
BASE, VAR, REV = G.BASE, G.VAR, G.REV

def late(eff, value, text):
    def b():
        after = eff > gf.AS_OF
        items = [it(BASE, ER.SUPERSEDED if after else ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR if after else ""),
                 it(VAR, ER.CONTROLLING if after else ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb="" if after else REV),
                 it(REV, ER.SCHEDULED if after else ER.CONTEXT, eff=eff)]
        ch = [step(VAR, "set", "2023-02-01")] + ([] if after else [step(REV, "revoke", eff, target=gf.VARIATION)])
        return build(items, ch, value, BasisKind.LATER_EFFECTIVE if after else BasisKind.REVOCATION, {REV: text})
    return b

def why(b):
    try: b(); return ""
    except Exception as e: return f"{type(e).__name__}: {str(e)[-120:]}"

for t in ["The Second Variation is revoked with immediate effect.", "The Second Variation is hereby revoked with immediate effect.",
          "The Parties agree that the Second Variation is revoked with immediate effect."]:
    b = late("2024-06-01", "36 months", t)
    print(f"[#7 immediate] {t!r} REV signed 2023-05-20, labelled scheduled 2024-06-01: shown={figure(b)!r} honest=24", why(b) if figure(b) is None else "")
CTXV = f"{gf.VARIATION}#9#c1"
def own(text):
    def b():
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(CTXV, ER.CONTEXT, EK.PASSAGE, eff="2023-06-01")]
        return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={CTXV: text})
    return b
for t in ["This Variation is suspended from 1 June 2023.", "This Variation shall have no effect after 1 June 2023.",
          "This Variation is superseded on 1 June 2023.", "This Variation stops applying on 1 June 2023.",
          "This Variation runs to 1 June 2023.", "This Variation is valid through 1 June 2023.",
          "This Variation is effective only to 1 June 2023."]:
    b = own(t)
    print(f"[own text] {t!r}: shown={figure(b)!r} honest=withhold", why(b) if figure(b) is None else "")
for t in ["The Second Variation is revoked with effect from 1 June 2023.", "With effect from 1 June 2023, the Second Variation is revoked."]:
    b = late("2024-06-01", "36 months", t)
    print(f"[#7 dated mismatch] {t!r} labelled scheduled 2024-06-01: shown={figure(b)!r} honest=24", why(b) if figure(b) is None else "")
