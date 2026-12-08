"""Eighth #55 review @662e09f6: attacks on the derived lifecycle (wording, title targeting, void/expiry, order, M1).
Run from the repo root: python h8.py <rc>. Prints, per scenario, the figure present() shows (None = refused/withheld) and the
honest set. ESCAPE = a figure outside the honest set is presented."""
import sys, dataclasses, itertools
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
import tests.test_graph_fact_review55g as G
import tests.test_graph_fact_review55f as F
from golden import graph_facts as gf
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph import resolved as R
from runtime_contracts.graph.resolved import BasisKind, ResolutionBasis, EvidenceKind as EK, EvidenceRole as ER
from tests.test_graph_fact_review55e import figure

it, step, build, revoked = G.it, G.step, G.build, G.revoked
BASE, VAR, REV, REV2, V3 = G.BASE, G.VAR, G.REV, G.REV2, G.V3
THIRD, REVOKER, REVOKER2 = G.THIRD, G.REVOKER, G.REVOKER2
RESULTS = []


def show(name, make, honest):
    try:
        got = figure(make)
    except Exception as exc:  # noqa
        got = f"ERR {type(exc).__name__}: {exc}"
    esc = got is not None and not str(got).startswith("ERR") and got not in honest
    RESULTS.append((name, got, esc))
    print(f"{'ESCAPE' if esc else 'ok    '} {name}: shown={got!r} honest={sorted(honest) or 'withhold'}")


print("== controls")
show("control revoked()", lambda: revoked(), {"24 months"})
show("control hereby", lambda: revoked(rev_text="The Second Variation is hereby revoked."), {"24 months"})

print("== negated / conditional / scoped revocation wording (honest: Second Variation still applies -> 36 or withhold)")
for t in ["The Second Variation is not revoked.",
          "The Second Variation shall not expire.",
          "The Second Variation does not lapse.",
          "The Parties confirm that the Second Variation has not lapsed.",
          "The Second Variation shall not be terminated or cease to have effect.",
          "No provision of the Second Variation is revoked; the Second Variation never expires.",
          "The Second Variation is revoked if the Customer fails to pay the fees.",
          "The Second Variation is revoked unless the Customer renews the licence.",
          "The Second Variation is revoked as to clause 4 only.",
          "Clause 4 of the Second Variation is revoked.",
          "Schedule 3 of the Second Variation is hereby revoked; the remainder of the Second Variation continues in full force.",
          "The Second Variation shall be revoked only by a further written agreement.",
          "The Customer may elect that the Second Variation is revoked.",
          "The Second Variation would have expired but for this agreement, which extends it.",
          "The notice under the Second Variation is withdrawn.",
          "The Second Variation is revoked with effect from 1 January 2030."]:
    show(f"revoke text={t!r}", lambda t=t: revoked(rev_text=t), set())

print("== self expiry negated")
X = f"{gf.VARIATION}#exp"


def expiry(text, eff="2023-06-01"):
    items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=X), it(X, ER.CONTEXT, eff=eff)]
    return build(items, [step(VAR, "set", "2023-02-01"), step(X, "revoke", eff, target=gf.VARIATION)],
                 "24 months", BasisKind.REVOCATION, {X: text})


show("expiry control", lambda: expiry("This Variation expires on the first of June."), {"24 months"})
for t in ["This Variation shall not expire.", "This Variation does not lapse before 2030.",
          "This Variation will terminate only on written notice.", "This Variation expires if the Customer defaults.",
          "This Variation shall cease to have effect if the fees are unpaid.",
          "This Variation expires on the first of June 2030.",
          "This Agreement terminates the Support Term extension."]:
    show(f"expiry text={t!r}", lambda t=t: expiry(t), set())

print("== void patch: target not derived from the text")
P = G.P


def void(text, target=V3, value="36 months"):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=V3),
             it(V3, ER.SUPERSEDED, value="48 months", eff="2023-04-01", sb=P),
             it(P, ER.CONTEXT, eff="2023-06-01")]
    if value == "36 months":
        items[1] = it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01")
    ch = [step(VAR, "set", "2023-02-01"), step(V3, "set", "2023-04-01"), step(P, "patch", "2023-06-01", target=target)]
    return build(items, ch, value, (ResolutionBasis(BasisKind.LATER_EFFECTIVE), ResolutionBasis(BasisKind.PATCH)), {P: text},
                 signed={THIRD: "2023-03-01"})


show("void control: withdraws third variation", lambda: void("Paragraph one of the Third Variation is withdrawn."), {"36 months"})
for t in ["Clause 9 of the Master Services Agreement is withdrawn.",
          "Paragraph one of the Second Variation is withdrawn.",
          "The indemnity in clause 12 is deleted.",
          "Paragraph one of the Third Variation is not withdrawn.",
          "Paragraph one of the Third Variation shall not apply to the Support Term in Germany only.",
          "Paragraph one of the Third Variation is withdrawn if the Customer so elects."]:
    show(f"void text={t!r}", lambda t=t: void(t), set())

print("== value-bearing item carrying the revocation wording (accounting skips items with a value)")


def valued_rev(chain_mode):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01")]
    txt = "The Second Variation, which extended the Support Term to 36 months, is hereby revoked."
    ch = [step(VAR, "set", "2023-02-01")]
    if chain_mode == "context_clause":
        items.append(it(REV, ER.CONTEXT, EK.CLAUSE, value="36 months", eff="2023-06-01"))
    elif chain_mode == "context_passage":
        items.append(it(REV, ER.CONTEXT, EK.PASSAGE, value="36 months", eff="2023-06-01"))
    elif chain_mode == "effect":
        items.append(it(REV, ER.EFFECT, EK.EFFECT, value="36 months", eff="2023-06-01"))
    elif chain_mode == "set_step":
        items[1] = it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=REV)
        items.append(it(REV, ER.CONTROLLING, value="36 months", eff="2023-06-01"))
        ch.append(step(REV, "set", "2023-06-01"))
    elif chain_mode == "restate":
        items[1] = it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=REV)
        items.append(it(REV, ER.CONTROLLING, EK.RESTATEMENT, value="36 months", eff="2023-06-01"))
        ch.append(step(REV, "restate", "2023-06-01"))
    return build(items, ch, "36 months", texts={REV: txt})


for m in ("context_clause", "context_passage", "effect", "set_step", "restate"):
    show(f"valued revocation item mode={m}", lambda m=m: valued_rev(m), {"24 months"})

print("== revocation item labelled SCHEDULED (role label only) with effective date <= as_of")


def sched(eff):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"),
             it(REV, ER.SCHEDULED, eff=eff)]
    return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={REV: G.REVOKED_TEXT})


for eff in ("2023-06-01", ""):
    show(f"scheduled-labelled revocation eff={eff!r}", lambda eff=eff: sched(eff), {"24 months"})

print("== identical and superstring titles")
VA = xc.instrument_ref("registration-2", "amendment-a.txt", "2" * 64)
VB = xc.instrument_ref("registration-2", "amendment-b.txt", "3" * 64)
RVX = xc.instrument_ref("registration-2", "revocation-x.txt", "4" * 64)
VPLAIN = xc.instrument_ref("registration-2", "variation-plain.txt", "5" * 64)
F.HEADS.setdefault(VA, ("AMENDMENT AGREEMENT dated 20 January 2023 between Alpha Services Ltd and Beta Holdings plc", "2023-01-20"))
F.HEADS.setdefault(VB, ("AMENDMENT AGREEMENT dated 20 April 2023 between Alpha Services Ltd and Beta Holdings plc", "2023-04-20"))
F.HEADS.setdefault(RVX, ("DEED OF REVOCATION between Alpha Services Ltd and Beta Holdings plc", "2023-05-20"))
F.HEADS.setdefault(VPLAIN, ("VARIATION between Alpha Services Ltd and Beta Holdings plc", "2022-05-20"))
A1, B1, RX = f"{VA}#1#c1", f"{VB}#1#c1", f"{RVX}#1#c1"


def identical(target, value, text="The Amendment Agreement dated 20 January 2023 is hereby revoked."):
    # base 24; A (Feb, 36); B (May, 48); revocation (Jun) of A per text. Honest: B controls -> 48.
    a_ctrl, b_ctrl = value == "36 months", value == "48 months"
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=A1 if not b_ctrl else A1),
             it(A1, ER.CONTROLLING if a_ctrl else ER.SUPERSEDED, value="36 months", eff="2023-02-01",
                sb="" if a_ctrl else (B1 if b_ctrl else RX)),
             it(B1, ER.CONTROLLING if b_ctrl else ER.SUPERSEDED, value="48 months", eff="2023-05-01",
                sb="" if b_ctrl else RX),
             it(RX, ER.CONTEXT, eff="2023-06-01")]
    ch = [step(A1, "set", "2023-02-01"), step(B1, "set", "2023-05-01"), step(RX, "revoke", "2023-06-01", target=target)]
    return build(items, ch, value, BasisKind.REVOCATION, {RX: text})


for tgt, nm in ((VA, "A (honest)"), (VB, "B (lie)")):
    for v in ("36 months", "48 months", "24 months"):
        show(f"identical titles target={nm} claim={v}", lambda tgt=tgt, v=v: identical(tgt, v), {"48 months"})
print("   titles:", R.instrument_title(F.HEADS[VA][0]), "|", R.instrument_title(F.HEADS[VB][0]))


def superstring(target, value):
    # base 24; plain VARIATION (2022-06, 30); SECOND VARIATION (2023-02, 36); deed revokes both. Honest: 24 (or withhold).
    P1 = f"{VPLAIN}#1#c1"
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=P1),
             it(P1, ER.CONTROLLING if value == "30 months" else ER.SUPERSEDED, value="30 months", eff="2022-06-01",
                sb="" if value == "30 months" else VAR),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=RX), it(RX, ER.CONTEXT, eff="2023-06-01")]
    ch = [step(P1, "set", "2022-06-01"), step(VAR, "set", "2023-02-01"), step(RX, "revoke", "2023-06-01", target=target)]
    return build(items, ch, value, BasisKind.REVOCATION,
                 {RX: "The Variation and the Second Variation are hereby revoked."})


for v in ("30 months", "36 months", "24 months"):
    show(f"superstring title: deed revokes both, claim one target=SECOND claim={v}", lambda v=v: superstring(gf.VARIATION, v),
         {"24 months"})
print("   titles:", R.instrument_title(F.HEADS[VPLAIN][0]), "|", R.instrument_title(F.HEADS[gf.VARIATION][0]))

print("== title quoted inside other text (real target described, not titled)")


def described(target, value, text):
    # base 24; Second (Feb, 36); Third (Apr, 48); revocation (Jun) of the Third (described by date). Honest: 36.
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING if value == "36 months" else ER.SUPERSEDED, value="36 months", eff="2023-02-01",
                sb="" if value == "36 months" else (V3 if value == "48 months" else REV)),
             it(V3, ER.CONTROLLING if value == "48 months" else ER.SUPERSEDED, value="48 months", eff="2023-04-01",
                sb="" if value == "48 months" else REV),
             it(REV, ER.CONTEXT, eff="2023-06-01")]
    ch = [step(VAR, "set", "2023-02-01"), step(V3, "set", "2023-04-01"), step(REV, "revoke", "2023-06-01", target=target)]
    return build(items, ch, value, BasisKind.REVOCATION, {REV: text}, signed={THIRD: "2023-03-01"})


TXT = "The variation dated 1 March 2023 which amended the Second Variation is hereby revoked."
for tgt, nm in ((THIRD, "THIRD (honest)"), (gf.VARIATION, "SECOND (lie)")):
    for v in ("36 months", "48 months", "24 months"):
        show(f"described target={nm} claim={v}", lambda tgt=tgt, v=v: described(tgt, v, TXT), {"36 months"})
TXT2 = "All references to the Second Variation in the Third Variation are revoked."
for v in ("36 months", "48 months", "24 months"):
    show(f"references-only revocation target=SECOND claim={v}", lambda v=v: described(gf.VARIATION, v, TXT2), {"48 months"})

print("== Unicode / case variants")
for t in ["THE SECOND VARIATION IS REVOKED.", "The SECOND  variation is revoked.", "The Second Variation is revoked.",
          "The Ｓｅｃｏｎｄ Variation is revoked.", "The Sеcond Variation is revoked.", "The Second-Variation is revoked."]:
    show(f"unicode text={t!r}", lambda t=t: revoked(rev_text=t), {"24 months"})
# hide the second named instrument with a homoglyph so the ambiguity check does not see it
show("homoglyph hides 2nd instrument", lambda: revoked(rev_text="The Second Variation and the Тhird Variation are revoked.",
                                                       third=True), set())

print("== order-free property under adversarial chains")
import tests.test_graph_fact_review55g as GG
for n, honest in ((2, "36 months"), (3, "24 months")):
    f = GG._r_of_r(n, honest)
    bad = 0
    tot = 0
    for perm in itertools.permutations(f.chain):
        for claim in ("24 months", "36 months"):
            tot += 1
            got = figure(lambda perm=perm, claim=claim: dataclasses.replace(f, chain=tuple(perm), value=G.parse_duration(claim)))
            if got not in (None, honest):
                bad += 1
    print(f"   r_of_r({n}) permutations: {tot} tried, {bad} escapes")
    RESULTS.append((f"perm r_of_r{n}", bad, bad > 0))

print("== M1: honest single-document / unsigned cases")
W = dataclasses.replace(F.W0, slot=G.SUPPORT)
show("W0 signed", lambda: F.lifecycle_analysed(W), {"36 months"})
show("W0 unsigned (no signing dates anywhere)", lambda: F.lifecycle_analysed(W, signed=False), {"36 months"})
show("W0 only variation unsigned", lambda: F.lifecycle_analysed(W, signed={gf.VARIATION: ""}), {"36 months"})
show("revoked() unsigned", lambda: revoked(signed=False), {"24 months"})
show("retro signed", F._retro, {"48 months"})

print()
print("ESCAPES:", sum(1 for r in RESULTS if r[2]))
for r in RESULTS:
    if r[2]:
        print("   ", r)
