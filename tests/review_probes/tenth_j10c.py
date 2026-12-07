"""Tenth review: over-withholding on FRESH honest drafting forms (not in the ninth probe list)."""
import sys, collections
sys.path.insert(0, sys.argv[1])
exec(open(sys.argv[0].replace("j10c.py", "j10_head.py")).read())
REV_FRESH = ["The Parties hereby revoke the Second Variation.", "The Parties agree to revoke the Second Variation.",
 "It is agreed that the Second Variation is revoked.", "The Second Variation is revoked in full.",
 "The Second Variation is hereby revoked and shall be of no further effect.", "The Second Variation is terminated by agreement of the Parties.",
 "The Second Variation is revoked from 1 June 2023.", "The Second Variation is revoked on and from 1 June 2023.",
 "The Second Variation is revoked effective 1 June 2023.", "Effective 1 June 2023, the Second Variation is revoked.",
 "The Second Variation is revoked as from 1 June 2023.", "The Second Variation shall be revoked on 1 June 2023.",
 "The Second Variation is hereby cancelled and terminated.", "The Second Variation stands revoked.",
 "The Second Variation is revoked with effect from the date of this Agreement.",
 "The Second Variation shall be revoked with effect from 1 June 2023.", "The Second Variation is hereby rescinded in its entirety."]
for t in REV_FRESH:
    show("Rfresh", repr(t), lambda t=t: revoked(rev_text=t), {"24 months"})
def expiry(text, eff="2023-06-01"):
    X = f"{gf.VARIATION}#exp"
    items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=X), it(X, ER.CONTEXT, eff=eff)]
    return build(items, [step(VAR, "set", "2023-02-01"), step(X, "revoke", eff, target=gf.VARIATION)], "24 months", BasisKind.REVOCATION, {X: text})
for t in ["This Variation will cease to have effect on 1 June 2023.", "This Variation shall remain in effect until 1 June 2023.",
          "This Variation is valid until 1 June 2023.", "This Variation terminates automatically on 1 June 2023.",
          "This Variation shall continue in force until 1 June 2023.", "This Variation expires on 1 June 2023 unless extended.",
          "This Variation shall expire on the 1st day of June 2023.", "This Variation expires on 1 June 2023 at 23:59."]:
    show("Efresh", repr(t), lambda t=t: expiry(t), {"24 months"} if "unless" not in t else set())
def void(text, target=V3):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"),
             it(V3, ER.SUPERSEDED, value="48 months", eff="2023-04-01", sb=P), it(P, ER.CONTEXT, eff="2023-06-01")]
    ch = [step(VAR, "set", "2023-02-01"), step(V3, "set", "2023-04-01"), step(P, "patch", "2023-06-01", target=target)]
    return build(items, ch, "36 months", (ResolutionBasis(BasisKind.LATER_EFFECTIVE), ResolutionBasis(BasisKind.PATCH)), {P: text}, signed={THIRD: "2023-03-01"})
for t in ["Paragraph 1 of the Third Variation is hereby deleted.", "Paragraph 1 of the Third Variation is struck out.",
          "Paragraph 1 of the Third Variation shall cease to apply.", "Paragraph 1 of the Third Variation is removed.",
          "Paragraph 1 of the Third Variation shall be withdrawn.", "Section 1 of the Third Variation is hereby rescinded.",
          "The amendment made by paragraph 1 of the Third Variation is withdrawn.", "Paragraph 1 of the Third Variation is withdrawn in its entirety."]:
    show("Vfresh", repr(t), lambda t=t: void(t), {"36 months"})
print(collections.Counter((t, m) for t, _n, m in RES))
