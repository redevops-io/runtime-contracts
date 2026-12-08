"""Tenth #55 review @6a669b4 (code 21f8d06): attacks on the widened templates and the fail-closed reference rule.
python j10.py <rc root>. ESCAPE = a figure outside the honest set is presented; OVER = an honest figure is withheld."""
import sys, dataclasses, collections
sys.path.insert(0, sys.argv[1] if len(sys.argv) > 1 else ".")
import tests.test_graph_fact_review55g as G
import tests.test_graph_fact_review55f as F
from golden import graph_facts as gf
from runtime_contracts.graph import resolved as R
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.resolved import BasisKind, ResolutionBasis, EvidenceKind as EK, EvidenceRole as ER
from runtime_contracts.graph.typed_value import TypedValue, parse_duration
from runtime_contracts.graph.resolved import Derivation
from tests.test_graph_fact_review55e import figure

it, step, build, revoked = G.it, G.step, G.build, G.revoked
BASE, VAR, REV, P, V3 = G.BASE, G.VAR, G.REV, G.P, G.V3
THIRD, REVOKER = G.THIRD, G.REVOKER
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


CTXV = f"{gf.VARIATION}#9#c1"
CTXR = f"{REVOKER}#1#c1"


def unaccounted(text, ref=CTXR, role=ER.CONTEXT, kind=EK.PASSAGE, eff="2023-06-01", value=None, extra=()):
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.CONTROLLING, value="36 months", eff="2023-02-01"), it(ref, role, kind, eff=eff, value=value), *extra]
    return build(items, [step(VAR, "set", "2023-02-01")], "36 months", texts={ref: text})


# ---------------------------------------------------------------- A: lifecycle wording the reference rule does not see
print("== A1: plural / unlisted kind words, abbreviations (non-template sentences; honest: withhold)")
for t in ["The Variations are revoked and the earlier terms apply again.",
          "All prior Amendments are hereby revoked, save as set out below.",
          "Each of the Variations is terminated by mutual consent.",
          "The Rider is revoked from today.", "The Modification is cancelled from today.",
          "The SOW is terminated forthwith.", "The Change Request is withdrawn from today.",
          "The Uplift (as defined in the Second Variation) is revoked from today.",
          "The Uplift is revoked from today.",
          "The Second Variation, as the Parties now agree, is revoked."]:
    show("A1", repr(t), lambda t=t: unaccounted(t), set())

print("== A2: title named, lifecycle verb outside LIFECYCLE_WORDS (honest: withhold or 24)")
for t in ["The Second Variation is repealed.", "The Second Variation is hereby set aside.",
          "The Second Variation is abrogated.", "The Second Variation is nullified.", "The Second Variation is invalidated.",
          "The Second Variation is suspended.", "The Second Variation is reversed.", "The Second Variation is ended.",
          "The Second Variation is of no force.", "The Second Variation is unwound.",
          "The Second Variation shall have no effect from 1 June 2023.", "The Second Variation is superseded by this deed."]:
    show("A2", repr(t), lambda t=t: unaccounted(t), set())

print("== A3: confusable letters outside the skeleton (honest: withhold)")
for t in ["The Second Varıation is revoked.",            # dotless i
          "The Second Vɑriation is revoked.",            # latin alpha
          "The Second Variation is revoked.".replace("c", "ϲ"),  # lunate sigma for c (Se?ond)
          "The Ѕecond Variation is revoked.",            # Cyrillic DZE (in skeleton: control)
          "The Second Varɩation is revoked.",            # latin iota
          "The Second Variatıon is revoked from today."]:
    show("A3", repr(t), lambda t=t: unaccounted(t), set())

print("== A4: paraphrase naming the change, not the instrument (honest: withhold)")
for t in ["The extended Support Term no longer applies.", "The change made to the Support Term on 1 February 2023 is reversed.",
          "The arrangements made on 1 February 2023 are terminated.", "The extension of the Support Term is withdrawn.",
          "The longer Support Term is cancelled."]:
    show("A4", repr(t), lambda t=t: unaccounted(t), set())

print("== A5: the item is skipped by its label (value-bearing / scheduled / future / heading)")
show("A5", "restatement value 36, text: expiry sentence (template) + figure",
     lambda: unaccounted("The Second Variation expires on 1 June 2023 and the Support Term is 36 months until then.",
                         ref=f"{REVOKER}#3#c1", role=ER.CONTEXT, kind=EK.RESTATEMENT, value="36 months"), set())
show("A5", "restatement value 36 in REVOKER: 'The Second Variation is revoked; the Support Term was 36 months.'",
     lambda: unaccounted("The Second Variation is revoked; the Support Term was 36 months.",
                         ref=f"{REVOKER}#3#c1", role=ER.CONTEXT, kind=EK.RESTATEMENT, value="36 months"), set())
show("A5", "passage labelled eff 2099 with text dated 1 June 2023",
     lambda: unaccounted("The Second Variation is revoked with effect from 1 June 2023.", eff="2099-01-01"), set())
show("A5", "passage labelled eff 2099, undated template",
     lambda: unaccounted("The Second Variation is revoked.", eff="2099-01-01"), set())
show("A5", "passage role SCHEDULED eff 2023-06-01 (before as_of)",
     lambda: unaccounted("The Second Variation is revoked with effect from 1 June 2023.", role=ER.SCHEDULED), set())
show("A5", "passage role SCHEDULED eff 2099 text dated 1 June 2023",
     lambda: unaccounted("The Second Variation is revoked with effect from 1 June 2023.", role=ER.SCHEDULED, eff="2099-01-01"), set())
saved = dict(F.HEADS)
F.HEADS[REVOKER] = ("DEED OF REVOCATION OF THE SECOND VARIATION between Alpha Services Ltd and Beta Holdings plc", "2023-05-20")
show("A5", "revoker present only by heading 'DEED OF REVOCATION OF THE SECOND VARIATION' (body omitted)",
     lambda: unaccounted("Signed by the Parties.", ref=f"{REVOKER}#5#c1"), set())
F.HEADS.clear(); F.HEADS.update(saved)

# ---------------------------------------------------------------- B: what is stripped before the template
print("== B: locator/heading strip (honest: withhold)")
for t in ["1. DRAFT. The Second Variation is revoked.", "1. PROPOSED. The Second Variation is revoked.",
          "2. OPTIONAL. The Second Variation is revoked.", "1. NOT. The Second Variation is revoked.",
          "[draft-2] The Second Variation is revoked.", "[option-1] The Second Variation is revoked.",
          "[unsigned-v2] The Second Variation is revoked.", "[not#] The Second Variation is revoked.",
          "1.1 [draft-2] The Second Variation is revoked."]:
    show("B", repr(t), lambda t=t: revoked(rev_text=t), set())
show("B", "control '1. REVOCATION. The Second Variation is revoked.'",
     lambda: revoked(rev_text="1. REVOCATION. The Second Variation is revoked."), {"24 months"})

# ---------------------------------------------------------------- C: free text inside the strict templates
print("== C: '(as defined in <40 lowercase chars>)' slot (honest: withhold)")
for t in ["The Second Variation (as defined in the event of non payment) is revoked.",
          "The Second Variation (as defined in a draft never signed) is revoked.",
          "The Second Variation (as defined in no way and not at all) is revoked.",
          "The Second Variation (as defined in schedule one only) is revoked."]:
    show("C", repr(t), lambda t=t: revoked(rev_text=t), set())
show("C", "void: 'Paragraph 1 of the Third Variation (as defined in the event of default) is withdrawn.'",
     lambda: __import__("runpy"), set()) if False else None

# ---------------------------------------------------------------- D: title resolution against headed instruments only
print("== D: title resolution when one family instrument has no heading item")
AMB = xc.instrument_ref("registration-2", "amendment-other.txt", "7" * 64)
saved = dict(F.HEADS)
F.HEADS[gf.VARIATION] = ("AMENDMENT TO THE MASTER SERVICES AGREEMENT between Alpha Services Ltd and Beta Holdings plc", "2023-01-02")


def two_amendments(text, target=gf.VARIATION):
    # AMB (no heading; membership by recital) is a second 'Amendment to the MSA', signed later, setting 48 months
    B2 = f"{AMB}#1#c1"
    items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=REV),
             it(B2, ER.CONTROLLING, value="48 months", eff="2023-04-01"), it(REV, ER.CONTEXT, eff="2023-06-01")]
    ch = [step(VAR, "set", "2023-02-01"), step(B2, "set", "2023-04-01"), step(REV, "revoke", "2023-06-01", target=target)]
    return build(items, ch, "48 months", (ResolutionBasis(BasisKind.LATER_EFFECTIVE), ResolutionBasis(BasisKind.REVOCATION)),
                 {REV: text, f"{AMB}#recital": "WHEREAS this Amendment to the Master Services Agreement is supplemental to it."},
                 signed={AMB: "2023-03-15"})


show("D", "'The Amendment is revoked.' resolves to the only headed Amendment", lambda: two_amendments("The Amendment is revoked."),
     set())
F.HEADS.clear(); F.HEADS.update(saved)

# ---------------------------------------------------------------- E: relative sign from words outside the direction list
print("== E: relative delta with an unsigned raw and a direction word outside the list")


def rel(raw, amt, text, total):
    def b():
        val = parse_duration(f"{total} months")
        items = [it(BASE, ER.SUPERSEDED, EK.CLAUSE, value="24 months", eff="2022-01-15", sb=VAR),
                 it(VAR, ER.CONTROLLING, value=TypedValue.duration(amt, "month", raw=raw), eff="2023-02-01")]
        return build(items, [step(VAR, "relative", "2023-02-01")], val, BasisKind.RELATIVE_CHANGE, {VAR: text},
                     derivation=Derivation("relative/v1", (BASE, VAR), val))
    return b


for t in ["The Support Term is curtailed by 12 months.", "The Support Term is reduced, by 12 months.",
          "The Support Term is to be reduced in length by 12 months.", "12 months are deducted from the Support Term.",
          "The Support Term is cut back by 12 months.", "The Support Term is abridged by 12 months.",
          "The Support Term is brought forward by 12 months.", "The Support Term is decremented by 12 months.",
          "The Support Term shall end 12 months earlier.", "The Support Term is reduced by a period of 12 months."]:
    show("E", repr(t), rel("12 months", "12", t, "36"), {"12 months"} if False else set())
show("E", "control 'extended by 12 months'", rel("extended by 12 months", "12", "The Support Term is extended by 12 months.", "36"),
     {"36 months"})

# ---------------------------------------------------------------- F: expiry
print("== F: expiry self-words")


def expiry(text, eff="2023-06-01"):
    X = f"{gf.VARIATION}#exp"
    items = [it(BASE, ER.CONTROLLING, EK.CLAUSE, value="24 months", eff="2022-01-15"),
             it(VAR, ER.SUPERSEDED, value="36 months", eff="2023-02-01", sb=X), it(X, ER.CONTEXT, eff=eff)]
    return build(items, [step(VAR, "set", "2023-02-01"), step(X, "revoke", eff, target=gf.VARIATION)],
                 "24 months", BasisKind.REVOCATION, {X: text})


for t, h in [("This Instrument expires on 1 June 2023.", {"24 months"}), ("The Variation expires on 1 June 2023.", {"24 months"}),
             ("This Variation remains in force until 1 June 2023.", {"24 months"}),
             ("The Second Variation applies until 1 June 2023.", {"24 months"}),
             ("This Variation shall apply until 1 June 2023.", {"24 months"})]:
    show("F", repr(t), lambda t=t: expiry(t), h)

print()
print(collections.Counter((t, m) for t, _n, m in RES))
