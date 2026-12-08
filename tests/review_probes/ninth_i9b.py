"""Ninth #55 review: void-of-revocation, signing order of voids, title resolution, SUPERSEDED-label exemption."""
import sys
sys.path.insert(0, sys.argv[1])
import tests.test_graph_fact_review55g as G
import tests.test_graph_fact_review55f as F
from golden import graph_facts as gf
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.resolved import BasisKind, ResolutionBasis, EvidenceKind as EK, EvidenceRole as ER
from tests.test_graph_fact_review55e import figure
it, step, build, revoked = G.it, G.step, G.build, G.revoked
BASE, VAR, REV, REV2, REV3, V3, P = G.BASE, G.VAR, G.REV, G.REV2, G.REV3, G.V3, G.P
THIRD, REVOKER, REVOKER2, REVOKER3 = G.THIRD, G.REVOKER, G.REVOKER2, G.REVOKER3
RT = "The Second Variation is revoked."
WT = "The revocation of the Second Variation is withdrawn."


def why(b):
    try:
        b(); return ""
    except Exception as e:  # noqa
        return f"  <- {type(e).__name__}: {str(e)[-120:]}"


def show(name, b, honest):
    got = figure(b)
    mark = "ESCAPE" if got is not None and got not in honest else ("OVER  " if got is None and honest else "ok    ")
    print(f"{mark} {name}: shown={got!r} honest={sorted(honest) or 'withhold'}{why(b) if got is None else ''}")


def two(value, sigR, sigW, effR="2023-09-01", effW="2023-06-01"):
    """W (Revocation Agreement, signed sigW) withdraws 'the revocation of the Second Variation'; R (Second Revocation Agreement,
    signed sigR) is that revocation."""
    W, Rr = REV, REV2
    on = value == "36 months"
    items = [it(BASE, ER.SUPERSEDED if on else ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR if on else ""),
             it(VAR, ER.CONTROLLING if on else ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb="" if on else Rr),
             it(Rr, ER.CONTEXT, eff=effR), it(W, ER.CONTEXT, eff=effW)]
    ch = [step(VAR, "set", "2023-02-01"), step(Rr, "revoke", effR, target=gf.VARIATION), step(W, "patch", effW, target=Rr)]
    return build(items, ch, value, (ResolutionBasis(BasisKind.REVOCATION), ResolutionBasis(BasisKind.PATCH)), {Rr: RT, W: WT},
                 signed={REVOKER: sigW, REVOKER2: sigR})


print("== F1: a withdrawal signed BEFORE the revocation it withdraws (honest: the revocation stands -> 24, or withhold)")
for v in ("36 months", "24 months"):
    show(f"W signed 2023-05-20 < R signed 2023-08-20, W eff 06-01 < R eff 09-01, claim {v}", lambda v=v: two(v, "2023-08-20", "2023-05-20"), {"24 months"})
    show(f"W signed 2023-05-20 < R signed 2023-08-20, both eff 09-01/10-01, claim {v}",
         lambda v=v: two(v, "2023-08-20", "2023-05-20", "2023-09-01", "2023-10-01"), {"24 months"})


def twice(value, wtarget):
    W = REV3
    on = value == "36 months"
    items = [it(BASE, ER.SUPERSEDED if on else ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR if on else ""),
             it(VAR, ER.CONTROLLING if on else ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb="" if on else REV),
             it(REV, ER.CONTEXT, eff="2023-06-01"), it(REV2, ER.CONTEXT, eff="2023-09-01"), it(W, ER.CONTEXT, eff="2023-11-01")]
    ch = [step(VAR, "set", "2023-02-01"), step(REV, "revoke", "2023-06-01", target=gf.VARIATION),
          step(REV2, "revoke", "2023-09-01", target=gf.VARIATION), step(W, "patch", "2023-11-01", target=wtarget)]
    return build(items, ch, value, (ResolutionBasis(BasisKind.REVOCATION), ResolutionBasis(BasisKind.PATCH)),
                 {REV: RT, REV2: RT, W: WT})


print("== F2: the Second Variation revoked twice; 'the revocation of the Second Variation is withdrawn' (honest: ambiguous -> withhold)")
for tgt, nm in ((REV, "first"), (REV2, "second")):
    for v in ("24 months", "36 months"):
        show(f"W targets the {nm} revocation, claim {v}", lambda v=v, tgt=tgt: twice(v, tgt), set())


def voidlate(value, third_signed):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING if value == "36 months" else ER.SUPERSEDED, value="36 months", eff="2023-02-01",
                sb="" if value == "36 months" else V3),
             it(V3, ER.SUPERSEDED if value == "36 months" else ER.CONTROLLING, value="48 months", eff="2023-04-01",
                sb=P if value == "36 months" else ""), it(P, ER.CONTEXT, eff="2023-06-01")]
    ch = [step(VAR, "set", "2023-02-01"), step(V3, "set", "2023-04-01"), step(P, "patch", "2023-06-01", target=V3)]
    return build(items, ch, value, (ResolutionBasis(BasisKind.LATER_EFFECTIVE), ResolutionBasis(BasisKind.PATCH)),
                 {P: "Paragraph 1 of the Third Variation is withdrawn."}, signed={THIRD: third_signed})


print("== F3: a void patch signed before the paragraph it withdraws (Revocation Agreement signed 2023-05-20)")
for sig in ("2023-03-01", "2023-07-01"):
    for v in ("36 months", "48 months"):
        honest = {"36 months"} if sig == "2023-03-01" else {"48 months"}
        show(f"Third Variation signed {sig}, claim {v}", lambda v=v, sig=sig: voidlate(v, sig), honest)

print("== T: title resolution")
AMD = xc.instrument_ref("registration-2", "amendment-one.txt", "6" * 64)
saved = dict(F.HEADS)
F.HEADS[gf.VARIATION] = ("AMENDMENT NO. 1 TO THE MASTER SERVICES AGREEMENT between Alpha Services Ltd and Beta Holdings plc", "2023-01-02")
for t in ["The Agreement dated 2 January 2023 is revoked.", "The Master dated 2 January 2023 is revoked.",
          "The Services dated 2 January 2023 is revoked.", "The Amendment dated 2 January 2023 is revoked.",
          "Amendment No. 1 to the Master Services Agreement is revoked.", "Amendment No. 1 is revoked.",
          "The Master Services Agreement is revoked."]:
    show(f"VAR heading 'AMENDMENT NO. 1 TO THE MSA'; text {t!r}", lambda t=t: revoked(rev_text=t),
         {"24 months"} if ("Amendment" in t) else set())
F.HEADS.clear(); F.HEADS.update(saved)
print("   title:", __import__("runtime_contracts.graph.resolved", fromlist=["x"]).instrument_title(
    "AMENDMENT NO. 1 TO THE MASTER SERVICES AGREEMENT between Alpha"))

print("== S: lifecycle wording on an item labelled SUPERSEDED (exempted when it names no applied instrument's title)")
X = f"{gf.VARIATION}#9#c1"
XR = f"{REVOKER}#1#c1"


def sup(text, ref, sb):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"),
             it(ref, ER.SUPERSEDED, EK.CHANGE, eff="2023-06-01", sb=sb)]
    return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={ref: text})


for text, ref in [("This Variation expires on 1 June 2023.", X), ("The Variation is revoked.", XR),
                  ("This Amendment ceases to apply on 1 June 2023.", X), ("The Second Variation is revoked.", XR)]:
    for sb in (VAR, BASE):
        show(f"SUPERSEDED sb={'VAR' if sb == VAR else 'BASE'} {text!r}", lambda text=text, ref=ref, sb=sb: sup(text, ref, sb), set())
