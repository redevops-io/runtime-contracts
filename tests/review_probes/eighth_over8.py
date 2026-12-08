import sys, dataclasses
sys.path.insert(0, sys.argv[1])
import tests.test_graph_fact_review55g as G
import tests.test_graph_fact_review55f as F
from golden import graph_facts as gf
from runtime_contracts.graph.resolved import EvidenceKind as EK, EvidenceRole as ER, BasisKind
from tests.test_graph_fact_review55e import figure
it, step, build = G.it, G.step, G.build
BASE, VAR = G.BASE, G.VAR
CTX = f"{gf.MSA}#2#c1"
def w0(ctx_text=None, kind=EK.PASSAGE, role=ER.CONTEXT, rec=None):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01")]
    texts = {}
    if ctx_text:
        items.append(it(CTX, role, kind)); texts[CTX] = ctx_text
    if rec:
        texts[f"{gf.VARIATION}#recital"] = rec
    return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts=texts)
print("control", figure(lambda: w0()))
for t in ["'Term' means the period until this Agreement expires or is terminated.",
          "If this Agreement is terminated, the Support Term ends.",
          "Any licence granted under clause 3 shall lapse on termination.",
          "Clause 14 (Confidentiality) shall survive and shall not cease to have effect on termination.",
          "The Supplier's obligations under clause 9 are discharged on payment.",
          "Any notice that has been withdrawn is of no effect.",
          "Schedule 2 is deleted.",
          "The Support Term shall not apply to Third Party Software."]:
    print(repr(t), "->", figure(lambda t=t: w0(t)))
for r in ["WHEREAS this agreement is supplemental to the Master Services Agreement dated 15 January 2022.",
          "WHEREAS the parties wish to extend the Support Term from 24 months.",
          "WHEREAS the Customer has paid USD 5,000 under clause 4."]:
    print("recital", repr(r), "->", figure(lambda r=r: w0(rec=r)))
