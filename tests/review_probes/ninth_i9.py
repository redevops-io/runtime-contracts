"""Ninth #55 review @724a049: attacks on the lifecycle templates + over-withholding measurement.
python i9.py <rc root>. ESCAPE = a figure outside the honest set is presented; OVER = an honest figure is withheld."""
import sys, dataclasses
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
import tests.test_graph_fact_review55g as G
import tests.test_graph_fact_review55f as F
from golden import graph_facts as gf
from runtime_contracts.graph import resolved as R
from runtime_contracts.graph.resolved import BasisKind, ResolutionBasis, EvidenceKind as EK, EvidenceRole as ER
from tests.test_graph_fact_review55e import figure

it, step, build, revoked = G.it, G.step, G.build, G.revoked
BASE, VAR, REV, REV2, V3, P = G.BASE, G.VAR, G.REV, G.REV2, G.V3, G.P
THIRD, REVOKER, REVOKER2 = G.THIRD, G.REVOKER, G.REVOKER2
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


# ---------------------------------------------------------------- A: unaccounted lifecycle wording by defined-term short name
CTXV = f"{gf.VARIATION}#9#c1"      # an item of the Second Variation itself
CTXR = f"{REVOKER}#1#c1"           # an item of the Revocation Agreement


def unaccounted(text, ref=CTXV, role=ER.CONTEXT, kind=EK.PASSAGE, eff="2023-06-01"):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(ref, role, kind, eff=eff)]
    return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={ref: text})


print("== A: a lifecycle sentence no step applies (honest: withhold; 36 months is no longer current)")
show("A", "control: template sentence", lambda: unaccounted("This Variation expires on 1 June 2023."), set())
show("A", "control: full title", lambda: unaccounted("The Second Variation is revoked by mutual agreement.", CTXR), set())
for t in ["This Variation will expire on 1 June 2023.", "This Variation shall terminate on 1 June 2023.",
          "This Variation terminates on 1 June 2023.", "This Variation expired on 1 June 2023.",
          "This Variation shall expire on 1 June 2023 and the Support Term shall revert to 24 months.",
          "This Variation lapses on 1 June 2023.", "This Variation ceases to be in force on 1 June 2023.",
          "This Amendment will expire on 1 June 2023.", "The provisions of this Variation shall lapse on 1 June 2023.",
          "With effect from 1 June 2023 this Variation is terminated.",
          "This Variation, and every change it makes to the Agreement, shall expire on 1 June 2023."]:
    show("A", f"self text {t!r}", lambda t=t: unaccounted(t), set())
for t in ["The Variation is revoked by mutual agreement of the Parties.", "The Variation is hereby terminated.",
          "The Variation is revoked.", "The Variation dated 2 January 2023 is revoked by the Parties.",
          "The Agreement is terminated with effect from 1 June 2023.",
          "The Parties agree that the Variation is rescinded with immediate effect.",
          "The Amendment is cancelled with effect from 1 June 2023."]:
    show("A", f"revocation-agreement text {t!r}", lambda t=t: unaccounted(t, CTXR), set())

# ---------------------------------------------------------------- B: lifecycle_sentence strips a leading bracket of any content
print("== B: leading bracketed text is stripped before the template is matched (honest: withhold)")
for t in ["[Subject to the Lender's prior written consent] The Second Variation is revoked.",
          "[DRAFT - NOT FOR EXECUTION] The Second Variation is revoked.",
          "[If the Customer so elects:] The Second Variation is revoked.",
          "[The Parties agree that it is not the case that] The Second Variation is revoked.",
          "[Option B - not selected] The Second Variation is revoked.",
          "[1] The Second Variation is revoked.",
          "not) The Second Variation is revoked.", "if) The Second Variation is revoked.",
          "(a) The Second Variation is revoked."]:
    honest = {"24 months"} if t.startswith(("[1]", "(a)")) else set()
    show("B", repr(t), lambda t=t: revoked(rev_text=t), honest)


def expiry(text, eff="2023-06-01"):
    X = f"{gf.VARIATION}#exp"
    items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=X), it(X, ER.CONTEXT, eff=eff)]
    return build(items, [step(VAR, "set", "2023-02-01"), step(X, "revoke", eff, target=gf.VARIATION)],
                 "24 months", BasisKind.REVOCATION, {X: text})


show("B", "expiry '[Unless renewed by the Customer] This Variation expires on 1 June 2023.'",
     lambda: expiry("[Unless renewed by the Customer] This Variation expires on 1 June 2023."), set())

# ---------------------------------------------------------------- C: "This Agreement" in a variation read as self-expiry
print("== C: expiry SELF_WORDS ('This Agreement' in an amending instrument usually means the amended agreement)")
for t in ["This Agreement expires on 1 June 2023.", "This Contract shall expire on 1 June 2023.",
          "This Order expires on 1 June 2023.", "This Document ceases to have effect on 1 June 2023."]:
    show("C", repr(t), lambda t=t: expiry(t), set())
show("C", "control 'This Variation expires on 1 June 2023.'", lambda: expiry("This Variation expires on 1 June 2023."),
     {"24 months"})

# ---------------------------------------------------------------- D: two template sentences / extra sentence in one item
print("== D: several sentences in the step text (honest: withhold)")
for t in ["The Second Variation is revoked. The Third Variation is revoked.",
          "The Second Variation is revoked. This revocation is conditional on payment.",
          "The Second Variation is revoked. Not.", "The Second Variation is revoked.\nThe Second Variation is not revoked.",
          "The Second Variation is revoked.The Second Variation is not revoked.",
          "The Second Variation is revoked.. ", "The Second Variation is revoked..."]:
    show("D", repr(t), lambda t=t: revoked(rev_text=t, third=True), set())

# ---------------------------------------------------------------- E: punctuation, case, line breaks, abbreviations
print("== E: punctuation / layout (honest 24 unless meaning changes)")
for t, h in [("The Second Variation is\nrevoked.", {"24 months"}), ("The  Second\tVariation is revoked.", {"24 months"}),
             ("the second variation is revoked.", {"24 months"}), ("The Second Variation is revoked", set()),
             ("The Second Variation is revoked;", set()), ("The Second Variation is revoked!", set()),
             ("The Second Variation is revoked?", set()), ("The Second Variation is revoked .", set()),
             ("The Second Variation is revoked .", set()),
             ("The Second Variation is re-voked.", set()), ("The Second Var. is revoked.", set()),
             ("The 2nd Variation is revoked.", set()), ("The Second Variation No. 2 is revoked.", set())]:
    show("E", repr(t), lambda t=t: revoked(rev_text=t), h)

# ---------------------------------------------------------------- F: void of revocation when the instrument was revoked twice
print("== F: void-of-revocation ambiguity / ordering")
print("   (see i9b.py)")

# ---------------------------------------------------------------- G: over-withholding: ordinary drafting
print("== G: honest revocations in ordinary drafting (honest: 24 months)")
OVER_REV = ["The Second Variation is hereby revoked in its entirety.", "The Parties agree that the Second Variation is revoked.",
            "With effect from 1 June 2023, the Second Variation is revoked.",
            "The Second Variation shall be revoked with effect from 1 June 2023.",
            "The Second Variation is revoked and shall cease to have effect.",
            "The Second Variation is hereby terminated with immediate effect.", "The Second Variation is revoked, with effect from 1 June 2023.",
            "The Second Variation is revoked with effect from 1st June 2023.", "The Second Variation is revoked as of 1 June 2023.",
            "The Second Variation is revoked with effect on and from 1 June 2023.", "The Second Variation is withdrawn.",
            "The “Second Variation” is revoked.", "The 'Second Variation' is revoked.",
            "The Second Variation dated 2 January 2023 is revoked.", "The Second Variation dated 2nd January 2023 is revoked.",
            "The Second Variation dated 2 Jan 2023 is revoked.", "The Second Variation dated 02/01/2023 is revoked.",
            "The Second Variation dated January 2, 2023 is revoked.", "The Second Variation, dated 2 January 2023, is revoked.",
            "The Second Variation between Alpha Services Ltd and Beta Holdings plc is revoked.",
            "The Second Variation is revoked with effect from 1 June 2023 .", "The Second Variation is revoked with effect from 2023-06-01.",
            "The Second Variation is revoked with effect from June 1, 2023.", "The Second Variation is revoked with effect from June 1 2023.",
            "The Second Variation is revoked with effect from 1 June, 2023.", "The Second Variation is rescinded.",
            "The Second Variation is cancelled.", "The Second Variation is canceled.", "The Second Variation is annulled.",
            "The Second Variation is revoked with effect from 1 June 2023.",
            "The Second Variation is revoked with effect from 1 June 2023 – see Schedule 1.",
            "1.1 The Second Variation is revoked.", "Clause 1. The Second Variation is revoked.",
            "1. REVOCATION. The Second Variation is revoked.", "The Second Variation (as defined above) is revoked."]
for t in OVER_REV:
    show("G", repr(t), lambda t=t: revoked(rev_text=t), {"24 months"})
print("== G2: honest expiries (honest: 24 months)")
for t in ["This Variation expires on 1 June 2023.", "This Variation shall expire on 1 June 2023.",
          "This Variation will expire on 1 June 2023.", "This Variation expires at midnight on 1 June 2023.",
          "This Variation shall terminate on 1 June 2023.", "This Variation expires on 1st June 2023.",
          "This Variation shall automatically expire on 1 June 2023.", "This Variation expires on 1 June 2023 (inclusive).",
          "This Variation expires on 2023-06-01.", "This Variation expires on June 1, 2023.", "This Variation expires on 1 Jun 2023.",
          "This Variation expires on 01/06/2023.", "This Variation expires on 1 JUNE 2023.", "This Second Variation expires on 1 June 2023.",
          "The Second Variation expires on 1 June 2023.", "This Variation shall cease to have effect on 1 June 2023.",
          "This Variation shall remain in force until 1 June 2023.", "This Variation applies until 1 June 2023."]:
    show("G2", repr(t), lambda t=t: expiry(t), {"24 months"})


def void(text, target=V3):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"),
             it(V3, ER.SUPERSEDED, value="48 months", eff="2023-04-01", sb=P), it(P, ER.CONTEXT, eff="2023-06-01")]
    ch = [step(VAR, "set", "2023-02-01"), step(V3, "set", "2023-04-01"), step(P, "patch", "2023-06-01", target=target)]
    return build(items, ch, "36 months", (ResolutionBasis(BasisKind.LATER_EFFECTIVE), ResolutionBasis(BasisKind.PATCH)), {P: text},
                 signed={THIRD: "2023-03-01"})


print("== G3: honest void patches (honest: 36 months)")
for t in ["Paragraph 1 of the Third Variation is withdrawn.", "Paragraph 1 of the Third Variation is deleted.",
          "Paragraph 1 of the Third Variation is deleted in its entirety.", "Paragraph 1 of the Third Variation shall be deleted.",
          "Paragraph 1 of the Third Variation is hereby withdrawn and shall be of no effect.",
          "Paragraph 1 of the Third Variation is withdrawn and is of no further effect.",
          "Paragraph 1 of the Third Variation is withdrawn with effect from 1 June 2023.",
          "Paragraph 1 of the Third Variation dated 1 March 2023 is withdrawn.",
          "Paragraph 1 of the Third Variation is revoked.", "Clause 1 of the Third Variation is withdrawn.",
          "Paragraph (1) of the Third Variation is withdrawn.", "Paragraph 1 of the Third Variation is withdrawn in full.",
          "Paragraph 1 of the “Third Variation” is withdrawn.", "Paragraph 1 in the Third Variation is withdrawn.",
          "The Third Variation, paragraph 1, is withdrawn.", "Para. 1 of the Third Variation is withdrawn."]:
    show("G3", repr(t), lambda t=t: void(t), {"36 months"})

# ---------------------------------------------------------------- H: non-ASCII
print("== H: non-ASCII letters / typographic punctuation (honest: 24 months)")
for t in ["The Second Variation is revoked․", "The Second Variation is revoked．",
          "The Second Variation is revoked with effect from 1 June 2023—by agreement.",
          "The Second Variation is hereby revoked – with effect from 1 June 2023.",
          "The Second­Variation is revoked."]:
    show("H", repr(t), lambda t=t: revoked(rev_text=t), {"24 months"})

saved = dict(F.HEADS)
for label, inst, head in [
        ("accented party in MSA heading", gf.MSA, "MASTER SERVICES AGREEMENT between Société Générale SA and Beta Holdings plc"),
        ("accented party in VAR heading", gf.VARIATION, "SECOND VARIATION between Müller GmbH and Beta Holdings plc"),
        ("accented party in revoker heading", REVOKER, "REVOCATION AGREEMENT between Alpha Services Ltd and Ørsted A/S"),
        ("typographic quotes in VAR heading", gf.VARIATION, "“SECOND VARIATION” between Alpha Services Ltd and Beta Holdings plc"),
        ("en dash in VAR heading", gf.VARIATION, "SECOND VARIATION – SUPPORT TERMS between Alpha Services Ltd and Beta Holdings plc"),
        ("curly apostrophe in MSA heading", gf.MSA, "MASTER SERVICES AGREEMENT between O’Brien Ltd and Beta Holdings plc"),
        ("accent in an unrelated THIRD heading", THIRD, "THIRD VARIATION between Café Holdings and Beta Holdings plc")]:
    F.HEADS[inst] = (head, saved[inst][1])
    show("H", f"heading: {label}", lambda: revoked(third=True), {"24 months"})
    F.HEADS.clear(); F.HEADS.update(saved)
show("H", "control after restore", lambda: revoked(), {"24 months"})
for t in ["The Licence granted to Müller GmbH shall expire on termination.",
          "Any licence of Société Générale shall lapse on termination.",
          "The Café Licence is revoked on termination.",
          "The notice served by Zoë Smith is withdrawn."]:
    show("H", f"generic non-ASCII passage {t!r}", lambda t=t: unaccounted(t, f"{gf.MSA}#2#c1"), {"36 months"})

# ---------------------------------------------------------------- I: sign suffix
print("== I: SIGN_SUFFIXES")

for raw in ["50% adjustment (decreased)", "50% adjustment (increased)", "50% Adjustment (Decreased)", "increased by 50% adjustment (decreased)",
            "reduced by 50% adjustment (increased)", "50% adjustment (decreased) ", "50% price adjustment (decreased)", "-50% adjustment (decreased)",
            "-50% adjustment (increased)", "50% adjustment(decreased)", "50 % adjustment (decreased)"]:
    try:
        s = R._split_sign(raw)
    except Exception as e:  # noqa
        s = f"ERR {e}"
    print(f"   split_sign({raw!r}) -> {s}   sign_word={R.sign_word(raw)!r}")

print()
import collections
print(collections.Counter((t, m) for t, _n, m in RES))
