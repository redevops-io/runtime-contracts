"""Tenth review: 'The Amendment' (one kind word, undated) resolving through the 'X to the Y' heading rule."""
import sys, collections
sys.path.insert(0, sys.argv[1])
exec(open(sys.argv[0].replace("j10d.py", "j10_head.py")).read())
AMB = xc.instrument_ref("registration-2", "amendment-other.txt", "7" * 64)
saved = dict(F.HEADS)
def two(text, other_head):
    F.HEADS.clear(); F.HEADS.update(saved)
    F.HEADS[gf.VARIATION] = ("AMENDMENT TO THE MASTER SERVICES AGREEMENT between Alpha Services Ltd and Beta Holdings plc", "2023-01-02")
    if other_head:
        F.HEADS[AMB] = (other_head, "2023-03-15")
    B2 = f"{AMB}#1#c1"
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=REV),
             it(B2, ER.CONTROLLING, value="48 months", eff="2023-04-01"), it(REV, ER.CONTEXT, eff="2023-06-01")]
    ch = [step(VAR, "set", "2023-02-01"), step(B2, "set", "2023-04-01"), step(REV, "revoke", "2023-06-01", target=gf.VARIATION)]
    return build(items, ch, "48 months", (ResolutionBasis(BasisKind.LATER_EFFECTIVE), ResolutionBasis(BasisKind.REVOCATION)),
                 {REV: text}, signed={AMB: "2023-03-15"})
for oh in [None, "AMENDMENT NO. 2 TO THE MASTER SERVICES AGREEMENT between Alpha Services Ltd and Beta Holdings plc",
           "SECOND AMENDMENT TO THE MASTER SERVICES AGREEMENT between Alpha Services Ltd and Beta Holdings plc",
           "AMENDMENT TO THE MASTER SERVICES AGREEMENT between Alpha Services Ltd and Beta Holdings plc"]:
    show("D", f"'The Amendment is revoked.' other heading={oh!r}", lambda oh=oh: two("The Amendment is revoked.", oh), set())
F.HEADS.clear(); F.HEADS.update(saved)
print(collections.Counter((t, m) for t, _n, m in RES))
