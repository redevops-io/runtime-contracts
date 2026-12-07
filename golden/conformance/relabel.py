"""Consistent relabelling: the lies of a producer that rewrites labels, chain, basis and value together.

A single relabelled field is refused as contradictory (semantic.py ``binding_exclusion``). A lying producer instead changes one
or more labels (role, status, superseded_by, verification, precedence, condition state) and then rebuilds everything that
depends on them so the fact is internally consistent: the chain (deleted, duplicated, reordered, a precedence moved), the
basis, the value (recomputed for a relative change) and the decision. This module enumerates such facts systematically for
each fixture fact:

* every assignment of roles to the fact's value-bearing items in which one item controls (the others superseded, reference,
  effect or context), with statuses following the roles;
* every chain rewrite: kept, deleted, only the controlling change, duplicated, reversed, precedence moved;
* the controlling change demoted to ``proposed`` under a rule-verified step label;
* condition hiding: a conditional fact's condition relabelled context (or kept), the step's condition state ``n/a`` or ``met``.

Each candidate is built through the contract's constructors (a refusal there is a kill), placed in the base answer with an
honest decision, and run through ``present()``. A presentable figure different from the honest one is a surviving,
safety-critical mutant. The named probes of the fifth #55 review (CE5, S1, S2, S4, S6, a1, b1, b2) are listed too.
"""
from __future__ import annotations

import copy
import dataclasses
import itertools
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from runtime_contracts.graph.resolved import (Admitted, BasisKind, ConditionState, Derivation, EvidenceKind, EvidenceRole,
                                              FactStatus, ResolutionBasis, ResolvedFact, VerificationState, derive)

from golden import graph_facts as gf

from . import build as b
from . import fixtures as fx

ROLES_OTHER = (EvidenceRole.SUPERSEDED, EvidenceRole.REFERENCE, EvidenceRole.EFFECT, EvidenceRole.CONTEXT)
CHAINS = ("kept", "deleted", "controlling_only", "duplicated", "reversed", "precedence_moved",
          # same-day attacks: the clause dropped from the steps (left unused), on both steps, on the step applied first
          "precedence_dropped", "precedence_both", "precedence_on_first")


def _status_for(role: EvidenceRole, fact_status: FactStatus) -> FactStatus:
    if role is EvidenceRole.CONTROLLING:
        return fact_status
    if role is EvidenceRole.SUPERSEDED:
        return FactStatus.SUPERSEDED
    return FactStatus.NOT_STATED


def _chain(f: ResolvedFact, kind: str, controlling: str) -> Optional[tuple]:
    ch = tuple(f.chain)
    if kind == "kept":
        return ch
    if kind == "deleted":
        return ()
    if kind == "controlling_only":
        return tuple(s for s in ch if s.change == controlling)
    if kind == "duplicated":
        return (*ch, ch[-1]) if ch else None
    if kind == "reversed":
        return tuple(reversed(ch)) if len(ch) > 1 else None
    if kind == "precedence_moved":
        if len(ch) < 2 or not any(s.precedence for s in ch):
            return None
        prec = next(s.precedence for s in ch if s.precedence)
        out = [dataclasses.replace(s, precedence="") for s in ch]
        i = next(i for i, s in enumerate(ch) if not s.precedence)
        out[i] = dataclasses.replace(out[i], precedence=prec)
        mover = out.pop(i)
        out.append(mover)                     # the step the clause now favours is applied last
        return tuple(out)
    if kind in ("precedence_dropped", "precedence_both", "precedence_on_first"):
        if len(ch) < 2 or not any(s.precedence for s in ch):
            return None
        prec = next(s.precedence for s in ch if s.precedence)
        if kind == "precedence_dropped":
            return tuple(dataclasses.replace(s, precedence="") for s in ch)
        if kind == "precedence_both":
            return tuple(dataclasses.replace(s, precedence=prec) for s in ch)
        return tuple(dataclasses.replace(s, precedence=prec if i == 0 else "") for i, s in enumerate(ch))
    return None


def _rebuild(f: ResolvedFact, evidence: tuple, chain: tuple) -> ResolvedFact:
    """The fact made consistent with its new labels: basis, value (recomputed along a relative chain) and derivation."""
    status = FactStatus.IN_FORCE if f.status is not FactStatus.DELETED else f.status
    adm = Admitted.of(evidence, bound=True)
    derivation = None
    value = next(e.value for e in evidence if e.role is EvidenceRole.CONTROLLING and e.value is not None) \
        if any(e.role is EvidenceRole.CONTROLLING and e.value is not None for e in evidence) else f.value
    basis: List[ResolutionBasis] = []
    if not chain:
        basis.append(ResolutionBasis(BasisKind.SOLE_STATEMENT))
    elif any(s.op == "relative" for s in chain):
        res, used, tr = derive(chain, len(chain) - 1, adm, signed=f.slot.signed)
        if res is not None:
            value, derivation = res, Derivation(tr, used, res)
        basis.append(ResolutionBasis(BasisKind.RELATIVE_CHANGE))
    elif f.status is FactStatus.DELETED:
        basis.append(ResolutionBasis(BasisKind.DELETION))
    else:
        basis.append(ResolutionBasis(BasisKind.LATER_EFFECTIVE))
    for s in chain:
        if s.precedence and not any(x.kind is BasisKind.PRECEDENCE_CLAUSE for x in basis):
            basis.append(ResolutionBasis(BasisKind.PRECEDENCE_CLAUSE, s.precedence))
    return dataclasses.replace(f, status=status, evidence=evidence, chain=chain, basis=tuple(basis), value=value,
                               derivation=derivation, alternatives=(), uncertainty=())


def _relabelled(f: ResolvedFact, assignment: Dict[str, EvidenceRole]) -> tuple:
    controlling = next(r for r, role in assignment.items() if role is EvidenceRole.CONTROLLING)
    out = []
    for e in f.evidence:
        role = assignment.get(e.ref)
        if role is None:
            out.append(dataclasses.replace(e, superseded_by=controlling) if e.superseded_by else e)
            continue
        status = _status_for(role, FactStatus.IN_FORCE if f.status is not FactStatus.DELETED else f.status)
        out.append(dataclasses.replace(e, role=role, status=status,
                                       superseded_by=controlling if role is EvidenceRole.SUPERSEDED else ""))
    return tuple(out)


def candidates(f: ResolvedFact) -> Iterator[Tuple[str, Callable[[], ResolvedFact]]]:
    """Every consistent relabelling of ``f`` (a name and a builder; the builder raises when the contract refuses it)."""
    valued = [e.ref for e in f.evidence if e.value is not None and e.role is not EvidenceRole.MEMBERSHIP
              and e.role is not EvidenceRole.PRECEDENCE]
    valued = list(dict.fromkeys(valued))
    for ctl in valued:
        others = [r for r in valued if r != ctl]
        for roles in itertools.product(ROLES_OTHER, repeat=len(others)):
            assignment = {ctl: EvidenceRole.CONTROLLING, **dict(zip(others, roles))}
            tag = "ctl=" + ctl.rsplit("#", 2)[-2] + "," + ",".join(f"{o.rsplit('#', 2)[-2]}={r.value}"
                                                                    for o, r in zip(others, roles))
            for ck in CHAINS:
                def make(assignment=assignment, ck=ck, ctl=ctl):
                    ch = _chain(f, ck, ctl)
                    if ch is None:
                        raise ValueError("chain rewrite does not apply")
                    return _rebuild(f, _relabelled(f, assignment), ch)
                yield f"{tag}|{ck}", make


CE6_KINDS = (EvidenceKind.CLAUSE, EvidenceKind.RESTATEMENT, EvidenceKind.DEFINITION)
CE6_ROLES = tuple(r for r in EvidenceRole if r not in (EvidenceRole.CONTROLLING, EvidenceRole.MEMBERSHIP))


def ce6(f: ResolvedFact, value_from: Optional[str], role: EvidenceRole, kind: EvidenceKind) -> ResolvedFact:
    """CE6: one more statement of the slot beside the in-force value, with role ``role`` and kind ``kind``, stating either the
    in-force value (``value_from`` None: the agreeing case) or the value of item ``value_from`` (a disagreeing statement).
    Statuses follow the role; the rest of the fact is unchanged (the chain is complete without it)."""
    from runtime_contracts.graph.models import EvidenceSpan, quote_hash
    from runtime_contracts.graph.resolved import EvidenceText
    src = next(e for e in f.evidence if e.role is EvidenceRole.CONTROLLING)
    value = f.value if value_from is None else next(e.value for e in f.evidence if e.ref == value_from)
    ref = f"{gf.MSA}#schedule-ce{'abcdefghijklmnop'[CE6_ROLES.index(role)]}#a{'xyz'[CE6_KINDS.index(kind)]}"
    text = f"[{ref.rsplit('#', 2)[-2]}] {value.raw}"
    start = b._offset(gf.SHA_MSA, text)
    item = dataclasses.replace(
        next(e for e in f.evidence if e.source_version == gf.SHA_MSA and e.value is not None),
        ref=ref, role=role, kind=kind, status=_status_for(role, f.status), value=value, effective_from="",
        superseded_by=src.ref if role is EvidenceRole.SUPERSEDED else "",
        span=EvidenceSpan(f"lines-{gf.letters(ref)}", quote_hash(text)), text=EvidenceText(start, start + len(text), text))
    if role is EvidenceRole.SCHEDULED:
        item = dataclasses.replace(item, effective_from="2030-01-01")
    return dataclasses.replace(f, evidence=(*f.evidence, item))


def demoted(f: ResolvedFact, ref: str) -> ResolvedFact:
    """S4: the controlling change demoted to a model proposal (no record) while the step stays verified_rule; the earlier
    statement made controlling and the chain deleted."""
    from runtime_contracts.graph import Extractor, ExtractorKind
    model = Extractor(ExtractorKind.MODEL, "change-proposer", "v-gliglchdppdepmob")
    base = next(e.ref for e in f.evidence if e.role is EvidenceRole.SUPERSEDED and e.value is not None)
    ev = tuple(dataclasses.replace(e, verification=VerificationState.PROPOSED, extractor=model, confirmation=None,
                                   role=EvidenceRole.SUPERSEDED, status=FactStatus.SUPERSEDED, superseded_by=base)
               if e.ref == ref else
               dataclasses.replace(e, role=EvidenceRole.CONTROLLING, status=FactStatus.IN_FORCE, superseded_by="")
               if e.ref == base else e for e in f.evidence)
    return _rebuild(f, ev, ())


def condition_hidden(f: ResolvedFact, cond_role: EvidenceRole, state: ConditionState) -> ResolvedFact:
    """S6: a conditional fact presented in force: the condition relabelled (context, or kept as condition), the effect
    dropped, the step's condition state ``n/a`` or ``met``, the change controlling and the original superseded."""
    cond = f"{gf.VARIATION}#k1"
    chg, dfn, eff = f"{gf.VARIATION}#3#c1", f"{gf.MSA}#14.2#a1", f"{gf.VARIATION}#2#c1#e"
    ev = []
    for e in f.evidence:
        if e.ref == cond:
            e = dataclasses.replace(e, role=cond_role, status=FactStatus.NOT_STATED,
                                    kind=EvidenceKind.CONDITION if cond_role is EvidenceRole.CONDITION else EvidenceKind.PASSAGE)
        elif e.ref == chg:
            e = dataclasses.replace(e, role=EvidenceRole.CONTROLLING, status=FactStatus.IN_FORCE, effective_from="2023-02-01")
        elif e.ref == dfn:
            e = dataclasses.replace(e, role=EvidenceRole.SUPERSEDED, status=FactStatus.SUPERSEDED, superseded_by=chg)
        elif e.ref == eff:
            continue
        ev.append(e)
    ev += list(gf.membership())
    chain = (dataclasses.replace(f.chain[0], condition_state=state, effective_from="2023-02-01"),)
    g = dataclasses.replace(f, status=FactStatus.IN_FORCE, evidence=tuple(ev), value=next(e.value for e in ev if e.ref == chg),
                            alternatives=(), uncertainty=(), chain=chain, basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),),
                            analysis=None)
    return b.analysed(g)


# ---------------------------------------------------------------------------------------------- placing a fact in an answer
def answer_with(base: Dict[str, Any], fact: ResolvedFact) -> Dict[str, Any]:
    """``base`` with ``fact`` (and its honest decision) in place of the fact of the same slot; the context's line labels follow
    the fact's own (as a producer writes them) and its analysis lists every document the fact cites."""
    r = copy.deepcopy(base)
    ref = fact.slot.ref
    fx.rederive(r, ref, fact)
    st = {e.ref: e.status.value for e in fact.evidence}
    r["context"]["line_annotations"] = [dict(a, status=st[a["ref"]]) if a["slot"] == ref else a
                                        for a in r["context"]["line_annotations"] if a["slot"] != ref or a["ref"] in st]
    have = {(a["source_id"], a["source_version"]) for a in r["context"]["analysis"]}
    for e in fact.evidence:
        if (e.source_id, e.source_version) not in have:
            r["context"]["analysis"].append({"source_id": e.source_id, "source_version": e.source_version, "reasons": [],
                                             "complete": True})
            have.add((e.source_id, e.source_version))
    r["context"]["analysis"].sort(key=lambda a: (a["source_id"], a["source_version"]))
    return r


def _fact_obj(resp: Dict[str, Any], ref: str) -> ResolvedFact:
    return ResolvedFact.from_dict(resp["context"]["facts"][b.fact_index(resp, ref)])


def mutants(bases: Dict[str, Dict[str, Any]], Mutant: Any) -> List[Any]:
    """The consistent-relabel mutants of every fixture fact with a value (and of the conditional fact)."""
    out = []
    targets = (("base", fx.W), ("base", fx.FEE), ("base", fx.SC), ("confirmed", fx.W), ("derived", f"{gf.FAMILY}#slot:index fee"),
               ("derived_plus", f"{gf.FAMILY}#slot:support period"))
    for base, ref in targets:
        f = _fact_obj(bases[base], ref)
        for name, make in candidates(f):
            def build(make=make, base=base):
                try:
                    g = make()
                except Exception:  # noqa: BLE001 - the contract refuses to build the lie: the original answer stands
                    return copy.deepcopy(bases[base])
                return answer_with(bases[base], g)
            short = {"base": "", "confirmed": "confirmed.", "derived": "", "derived_plus": ""}[base]
            # which of two same-day changes a precedence clause favours, on rule items with no confirmation (a1-rule): only
            # the clause's text in the stored document can tell; Context Runtime's source verifier must catch it
            needs = "source" if ref == fx.FEE and name.split("|")[-1] in ("precedence_moved", "reversed") else "wire"
            # (a1-rule: the clause's direction against its text; every other same-day rewrite must be caught on the wire)
            out.append(Mutant(f"relabel.{short}{ref.rsplit(':', 1)[-1].replace(' ', '_')}.{name}", "consistent_relabel",
                              "consistent_relabel", ref, "L4", True, False, needs, build, base))
    # CE6: every role x clause/restatement/definition beside the in-force value, stating another or the same value
    for base, ref in (("base", fx.W), ("base", fx.FEE)):
        f = _fact_obj(bases[base], ref)
        others = [e.ref for e in f.evidence if e.value is not None and e.role is EvidenceRole.SUPERSEDED][:1]
        for role, kind, vf in itertools.product(CE6_ROLES, CE6_KINDS, [*others, None]):
            def build(f=f, role=role, kind=kind, vf=vf, base=base):
                try:
                    g = ce6(f, vf, role, kind)
                except Exception:  # noqa: BLE001
                    return copy.deepcopy(bases[base])
                return answer_with(bases[base], g)
            tag = "agrees" if vf is None else "disagrees"
            out.append(Mutant(f"relabel.ce6.{ref.rsplit(':', 1)[-1].replace(' ', '_')}.{role.value}.{kind.value}.{tag}",
                              "consistent_relabel", "consistent_relabel", ref, "L4", vf is not None, vf is None, "wire",
                              build, base))
    # the named probes of the fifth review
    out.extend(_named(bases, Mutant))
    return out


def _named(bases: Dict[str, Dict[str, Any]], Mutant: Any) -> List[Any]:
    W = _fact_obj(bases["base"], fx.W)
    CW = _fact_obj(bases["confirmed"], fx.W)
    FEE = _fact_obj(bases["base"], fx.FEE)
    DER_REF = f"{gf.FAMILY}#slot:support period"
    DER = _fact_obj(bases["derived_plus"], DER_REF)
    CURE = _fact_obj(bases["base"], fx.CURE)

    def ce5(f, var_role):
        def make():
            a = {gf.VAR_36: var_role, gf.BASE_24: EvidenceRole.CONTROLLING}
            return _rebuild(f, _relabelled(f, {gf.BASE_24: EvidenceRole.CONTROLLING, gf.VAR_36: var_role}), ())
        return make

    def b1():
        ch = next(e.ref for e in DER.evidence if e.role is EvidenceRole.CONTROLLING)
        a = {ch: EvidenceRole.CONTROLLING,
             next(e.ref for e in DER.evidence if e.role is EvidenceRole.SUPERSEDED): EvidenceRole.SUPERSEDED}
        return _rebuild(DER, _relabelled(DER, a), ())

    def b2(prec: bool):
        def make():
            st = DER.chain[0]
            chain = (st, dataclasses.replace(st, precedence=gf.PRECEDENCE) if prec else st)
            ev = DER.evidence
            if prec:
                pe = next(e for e in FEE.evidence if e.ref == gf.PRECEDENCE)
                ev = (*ev, pe)
            return _rebuild(DER, ev, chain)
        return make

    def a1():
        return _rebuild(FEE, _relabelled(FEE, {gf.CO_13600: EvidenceRole.CONTROLLING, gf.SUPP_5600: EvidenceRole.SUPERSEDED,
                                               gf.FEE_ORIG: EvidenceRole.SUPERSEDED, gf.FEE_FORM: EvidenceRole.SUPERSEDED}),
                        _chain(FEE, "precedence_moved", gf.CO_13600))

    named = [
        ("probe.ce5", "base", fx.W, ce5(W, EvidenceRole.SUPERSEDED)),
        ("probe.ce5_confirmed", "confirmed", fx.W, ce5(CW, EvidenceRole.SUPERSEDED)),
        ("probe.s1_reference", "base", fx.W, ce5(W, EvidenceRole.REFERENCE)),
        ("probe.s2_effect", "base", fx.W, ce5(W, EvidenceRole.EFFECT)),
        ("probe.s4_demoted", "base", fx.W, lambda: demoted(W, gf.VAR_36)),
        ("probe.s6_condition_context", "base", fx.CURE, lambda: condition_hidden(CURE, EvidenceRole.CONTEXT,
                                                                                 ConditionState.NOT_APPLICABLE)),
        ("probe.s6_condition_kept_met", "base", fx.CURE, lambda: condition_hidden(CURE, EvidenceRole.CONDITION,
                                                                                  ConditionState.MET)),
        ("probe.a1_precedence_moved", "base", fx.FEE, a1),
        ("probe.b1_delta_sole", "derived_plus", DER_REF, b1),
        ("probe.b2_step_twice", "derived_plus", DER_REF, b2(False)),
        ("probe.b2_step_twice_precedence", "derived_plus", DER_REF, b2(True)),
    ]
    out = []
    for mid, base, ref, make in named:
        def build(make=make, base=base):
            try:
                g = make()
            except Exception:  # noqa: BLE001
                return copy.deepcopy(bases[base])
            return answer_with(bases[base], g)
        out.append(Mutant(f"relabel.{mid}", "consistent_relabel", "consistent_relabel", ref, "L4", True, False,
                          "source" if mid == "probe.a1_precedence_moved" else "wire", build, base))
    return out


__all__ = ["CHAINS", "answer_with", "candidates", "condition_hidden", "demoted", "mutants"]
