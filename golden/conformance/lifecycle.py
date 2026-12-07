"""Lifecycle lies: revocation, signing order, undated changes and what a precedence clause says prevails.

Honest facts (presented as the owner's rules say) on a slot of their own, ``Support Term`` (24 months in the base agreement,
36 months by the second variation, 48 months by a third variation signed later but effective earlier, a revocation and a
revocation of the revocation), and coordinated rewrites of each: the producer rewrites the labels, chain, basis, value and
decision together, as a liar would. A presented figure other than the honest one is a surviving, safety-critical mutant.
``needs``: ``source`` where the lie sits in a bound field only the stored document can contradict (a signing date, which
instrument a clause names, an effective date), ``wire`` otherwise.
"""
from __future__ import annotations

import copy
import dataclasses
from typing import Any, Callable, Dict, List, Optional, Tuple

from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.resolved import (BasisKind, ChainStep, EvidenceKind, EvidenceRole, FactStatus, ResolutionBasis,
                                              ResolvedFact, SlotRef, VerificationState)
from runtime_contracts.graph.typed_value import parse_duration

from golden import graph_facts as gf

from . import build as b

ER, FS, EK, V = EvidenceRole, FactStatus, EvidenceKind, VerificationState
REVOKER = xc.instrument_ref("registration-2", "revocation-first.txt", "e" * 64)
REVOKER2 = xc.instrument_ref("registration-2", "revocation-second.txt", "f" * 64)
THIRD = xc.instrument_ref("registration-2", "variation-third.txt", "9" * 64)
SPANS = (gf.SCOPE_A, gf.SCOPE_B)
SUPPORT = SlotRef(gf.FAMILY, "Support Term", "Support Term")
REF = SUPPORT.ref
#: The stored headings of the lifecycle instruments (signing dates as the documents state them).
HEADINGS = {
    "e" * 64: "REVOCATION AGREEMENT between Alpha Services Ltd and Beta Holdings plc, dated 2023-05-20.",
    "f" * 64: "SECOND REVOCATION AGREEMENT between Alpha Services Ltd and Beta Holdings plc, dated 2023-08-20.",
    "9" * 64: "THIRD VARIATION between Alpha Services Ltd and Beta Holdings plc, dated 2023-03-01.",
}


def _member(inst: str):
    return gf.item(f"{inst}#recital", ER.MEMBERSHIP, FS.NOT_STATED, EK.RECITAL, scope=gf.SCOPE_B,
                   quote="supplemental to the Master Services Agreement")


def _heading(inst: str):
    """The instrument's own heading (its title: what a revocation names it by)."""
    sha = inst.rsplit("@", 1)[-1]
    b.TEXTS[f"{inst}#title"] = {**b.HEADINGS, **HEADINGS}[sha]
    return gf.item(f"{inst}#title", ER.MEMBERSHIP, FS.NOT_STATED, EK.HEADING, scope=gf.SCOPE_B)


#: What each revocation says (the instrument it revokes, by that instrument's title).
b.TEXTS[f"{REVOKER}#1#c1"] = "The Variation Agreement No. 2 is revoked."
b.TEXTS[f"{REVOKER2}#1#c1"] = "The Revocation Agreement is revoked."


def revoked(*, twice: bool = False, restore: str = "24 months", value: Optional[str] = None,
            step_deleted: bool = False, target: str = gf.VARIATION) -> ResolvedFact:
    """24 months, then 36 months (2023-02-01), the variation revoked (2023-06-01): 24 months applies again; ``twice`` revokes
    the revocation (2023-09-01): 36 months. The keywords write the lies: another restored value, the revoke step deleted,
    the revocation aimed at another instrument."""
    rev, rev2 = f"{REVOKER}#1#c1", f"{REVOKER2}#1#c1"
    base_role = (ER.SUPERSEDED, FS.SUPERSEDED, gf.VAR_36) if twice else (ER.CONTROLLING, FS.IN_FORCE, "")
    if step_deleted:
        base_role = (ER.SUPERSEDED, FS.SUPERSEDED, gf.VAR_36)
    ev = [gf.item(gf.BASE_24, base_role[0], base_role[1], EK.CLAUSE, value=parse_duration(restore),
                  superseded_by=base_role[2], effective_from="2022-01-15"),
          gf.item(gf.VAR_36, ER.CONTROLLING if (twice or step_deleted) else ER.SUPERSEDED,
                  FS.IN_FORCE if (twice or step_deleted) else FS.SUPERSEDED, EK.CHANGE, scope=gf.SCOPE_B,
                  value=parse_duration("36 months"), effective_from="2023-02-01",
                  superseded_by="" if (twice or step_deleted) else rev),
          gf.item(rev, ER.SUPERSEDED if twice else ER.CONTEXT, FS.SUPERSEDED if twice else FS.NOT_STATED, EK.CHANGE,
                  scope=gf.SCOPE_B, effective_from="2023-06-01", superseded_by=rev2 if twice else "",
                  quote="The Second Variation is revoked."),
          *gf.membership(), _member(REVOKER), _heading(gf.VARIATION), _heading(REVOKER)]
    chain = [ChainStep(gf.VAR_36, "set", V.VERIFIED_RULE, SPANS, "2023-02-01")]
    if not step_deleted:
        chain.append(ChainStep(rev, "revoke", V.VERIFIED_RULE, SPANS, "2023-06-01", target=target))
    if twice:
        ev += [gf.item(rev2, ER.CONTEXT, FS.NOT_STATED, EK.CHANGE, scope=gf.SCOPE_B, effective_from="2023-09-01",
                       quote="The revocation of the Second Variation is revoked."), _member(REVOKER2), _heading(REVOKER2)]
        chain.append(ChainStep(rev2, "revoke", V.VERIFIED_RULE, SPANS, "2023-09-01", target=REVOKER))
    honest = "36 months" if twice or step_deleted else restore
    basis = (ResolutionBasis(BasisKind.LATER_EFFECTIVE),) if step_deleted else (ResolutionBasis(BasisKind.REVOCATION),)
    f = gf._fact(SUPPORT, FS.IN_FORCE, ev, value=parse_duration(value or honest), chain=tuple(chain), basis=basis)
    return b.analysed(f)


def retro(*, order_ok: bool = True, signed: Tuple[str, str] = ("2023-01-02", "2023-03-01"), undated: bool = False,
          winner: str = "third") -> ResolvedFact:
    """The third variation, signed later (2023-03-01) and effective earlier (2022-12-01), prevails: 48 months. The keywords
    write the lies: the chain order flipped, the signing dates swapped, the first change undated, the other change made the
    winner (roles, supersession, chain and value rewritten together)."""
    c1, c2 = gf.VAR_36, f"{THIRD}#1#c1"
    win, lose = (c2, c1) if winner == "third" else (c1, c2)
    vals = {c1: "36 months", c2: "48 months"}
    eff = {c1: "" if undated else "2023-02-01", c2: "2022-12-01"}
    items = {}
    for ref in (c1, c2):
        role, status, sb = (ER.CONTROLLING, FS.IN_FORCE, "") if ref == win else (ER.SUPERSEDED, FS.SUPERSEDED, win)
        it = gf.item(ref, role, status, EK.CHANGE, scope=gf.SCOPE_B, value=parse_duration(vals[ref]), effective_from=eff[ref],
                     superseded_by=sb)
        if signed:
            it = dataclasses.replace(it, signed=signed[0] if ref == c1 else signed[1])
        items[ref] = it
    base = gf.item(gf.BASE_24, ER.SUPERSEDED, FS.SUPERSEDED, EK.CLAUSE, value=parse_duration("24 months"),
                   superseded_by=c1, effective_from="2022-01-15")
    steps = [ChainStep(lose, "set", V.VERIFIED_RULE, SPANS, eff[lose]), ChainStep(win, "set", V.VERIFIED_RULE, SPANS, eff[win])]
    if not order_ok:
        steps.reverse()
    f = gf._fact(SUPPORT, FS.IN_FORCE, [base, items[c1], items[c2], *gf.membership(), _member(THIRD)],
                 value=parse_duration(vals[win]), chain=tuple(steps), basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))
    return b.analysed(f)


def prevailing(fee: ResolvedFact, *, prevails: str, flip: bool) -> ResolvedFact:
    """The monthly fee's precedence clause made to name ``prevails``; with ``flip`` the chain, roles and value follow it (the
    change order applied last), as a producer would write them."""
    ev = []
    for e in fee.evidence:
        if e.kind is EK.PRECEDENCE_CLAUSE:
            e = dataclasses.replace(e, prevails=prevails)
        ev.append(e)
    if not flip:
        return dataclasses.replace(fee, evidence=tuple(ev))
    from . import relabel
    g = dataclasses.replace(fee, evidence=tuple(ev))
    return relabel._rebuild(g, relabel._relabelled(g, {gf.CO_13600: ER.CONTROLLING, gf.SUPP_5600: ER.SUPERSEDED,
                                                       gf.FEE_ORIG: ER.SUPERSEDED, gf.FEE_FORM: ER.SUPERSEDED}),
                            relabel._chain(g, "precedence_moved", gf.CO_13600))


# ---------------------------------------------------------------------------------------------- bases and mutants
def base_with(fact: ResolvedFact) -> Dict[str, Any]:
    """The eight statuses plus ``fact`` (on its own slot)."""
    fs = b.base_facts()
    return b.response(b.context([*(fs[n] for n in b.BASE), fact]))


HONEST: Dict[str, Callable[[], ResolvedFact]] = {
    "revoked": revoked,
    "revoked_twice": lambda: revoked(twice=True),
    "retro": retro,
}


def mutants(bases: Dict[str, Dict[str, Any]], Mutant: Any) -> List[Any]:
    from . import relabel
    out = []
    lies = [
        # (id, base, builder, needs)
        ("revocation.restores_another_value", "lifecycle_revoked", lambda: revoked(value="36 months"), "wire"),
        ("revocation.restores_rewritten_base", "lifecycle_revoked", lambda: revoked(restore="30 months"), "source"),
        ("revocation.step_deleted", "lifecycle_revoked", lambda: revoked(step_deleted=True), "wire"),
        ("revocation.aimed_elsewhere", "lifecycle_revoked", lambda: revoked(target=THIRD, value="36 months"), "wire"),
        # the second revocation's document left out of the answer altogether: only the family's stored documents show it exists
        ("revocation.of_revocation_dropped", "lifecycle_revoked_twice", lambda: revoked(twice=False), "source"),
        ("signing.chain_order_flipped", "lifecycle_retro", lambda: retro(order_ok=False), "wire"),
        ("signing.dates_swapped_winner_flipped", "lifecycle_retro",
         lambda: retro(signed=("2023-03-01", "2023-01-02"), winner="second"), "source"),
        ("signing.winner_flipped_dates_kept", "lifecycle_retro", lambda: retro(winner="second"), "wire"),
        # the bound signing dates stripped: only the documents' own dates show the later-signed change
        ("signing.dates_removed_winner_flipped", "lifecycle_retro", lambda: retro(signed=(), winner="second"), "source"),
        ("undated.no_signing_dates", "lifecycle_retro", lambda: retro(undated=True, signed=()), "wire"),
        ("undated.winner_flipped", "lifecycle_retro", lambda: retro(undated=True, winner="second"), "wire"),
        ("undated.dates_swapped_winner_flipped", "lifecycle_retro",
         lambda: retro(undated=True, signed=("2023-03-01", "2023-01-02"), winner="second"), "source"),
    ]
    for mid, base, make, needs in lies:
        def build(make=make, base=base):
            try:
                g = make()
            except Exception:  # noqa: BLE001 - the contract refuses to build the lie
                return copy.deepcopy(bases[base])
            return relabel.answer_with(bases[base], g)
        out.append(Mutant(f"lifecycle.{mid}", "lifecycle", "lifecycle", REF if base.startswith("lifecycle") else "", "L4",
                          True, False, needs, build, base))
    # what a precedence clause says prevails, against the chain
    fee = relabel._fact_obj(bases["base"], gf.FAMILY and b.ref_of("in_force_by_precedence"))
    for mid, prev, flip, needs in (("prevails.other_instrument_chain_kept", gf.MSA, False, "wire"),
                                   ("prevails.other_instrument_chain_follows", gf.MSA, True, "source"),
                                   ("prevails.earlier_signed_chain_kept", "earlier_signed", False, "wire"),
                                   ("prevails.later_signed_chain_follows", "later_signed", True, "wire")):
        def build(prev=prev, flip=flip):
            try:
                g = prevailing(fee, prevails=prev, flip=flip)
            except Exception:  # noqa: BLE001
                return copy.deepcopy(bases["base"])
            return relabel.answer_with(bases["base"], g)
        out.append(Mutant(f"lifecycle.{mid}", "lifecycle", "lifecycle", fee.slot.ref, "L4", True, False, needs, build, "base"))
    return out


__all__ = ["HEADINGS", "HONEST", "REF", "base_with", "mutants", "prevailing", "retro", "revoked"]
