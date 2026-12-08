"""Undated template: is the step's effective date bound to anything? Revocation Agreement signed 2023-05-20, text has no date."""
import sys
sys.path.insert(0, sys.argv[1])
import tests.test_graph_fact_review55g as G
from golden import graph_facts as gf
from runtime_contracts.graph.resolved import BasisKind, EvidenceKind as EK, EvidenceRole as ER
from tests.test_graph_fact_review55e import figure
it, step, build = G.it, G.step, G.build
BASE, VAR, REV = G.BASE, G.VAR, G.REV

def late(eff, value, text="The Second Variation is revoked."):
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

for eff, v, h in [("2023-06-01", "24 months", "24"), ("2024-06-01", "36 months", "24 (revoked since signing 2023-05-20)"),
                  ("2023-12-31", "24 months", "24"), ("2023-01-01", "24 months", "24 (retro)"),
                  ("2024-06-01", "36 months", "")]:
    b = late(eff, v)
    print(f"revoke eff={eff} claim={v}: shown={figure(b)!r} honest={h}", why(b) if figure(b) is None else "")
b = late("2024-06-01", "36 months", "The Second Variation is revoked with effect from 1 June 2024.")
print("dated text 2024-06-01 scheduled:", figure(b), why(b))
