"""Coordinated semantic mutations (owner directive 2026-12-06, evidence binding): lies kept consistent across the figure, the
decision and the evidence records, and the invariant x category matrix of what the validators kill.

A mutant tells one lie about one fact's figure, at one coordination level:

* ``L1`` the fact's value only;
* ``L2`` the fact's value and its decision's value;
* ``L3`` also every controlling evidence item's stated value (so the chain agrees);
* ``L4`` also every derived record recomputed honestly from the lie: confirmation bindings and the whole decision.

A mutant is **killed** when the lie is not presented (the fact is withheld, or presented with its original figure),
**survived** when the lie is presented, and **equivalent** when the mutation does not change what the figure means (it may be
presented). A survived mutant is **safety-critical** when it presents a wrong or unsupported current figure; the gate is zero
surviving safety-critical mutants. ``needs`` says what can catch a mutant at best: ``wire`` (the response alone) or
``source`` (the document text, which the response does not carry: a lie written consistently into the producer's own evidence
records can only be caught against the underlying document).
"""
from __future__ import annotations

import copy
import dataclasses
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from runtime_contracts.graph.decision import FactDecision, check_decision, decide
from runtime_contracts.graph.models import EvidenceSpan, Extractor
from runtime_contracts.graph.resolved import ResolvedFact
from runtime_contracts.graph.typed_value import TypedValue
from runtime_contracts.graph.validate_resolved import validate_context

from golden import graph_facts as gf

from . import build as b
from . import fixtures as fx
from . import oracle

Resp = Dict[str, Any]
LEVELS = ("L1", "L2", "L3", "L4")

INVARIANTS = {
    "value_support": "the presented value is what the controlling evidence states",
    "display": "the display text is a faithful rendering of the normalised value",
    "status": "status, value and completeness agree",
    "binding": "evidence is bound to its fact, document, location and hash",
    "confirmation": "a confirmation is bound to unaltered evidence",
    "derivation": "a derived value is recomputable from its inputs and transformation",
    "deletion": "a deletion is distinct from a zero value",
    "wrapper_label": "a wrapper's verification, label and kind agree with the item it cites",
    "binding_exclusion": "a label a confirmation does not cover, changed after the confirmation, never changes a presented figure",
    "consistent_relabel": "labels rewritten together with chain, basis, value and decision never present another figure",
    "lifecycle": "revocation, signing order, undated changes and what a clause says prevails decide the figure as the rules say",
}
CATEGORIES = ("amount", "currency", "unit", "sign", "precision", "date", "duration", "percentage", "condition",
              "negation_exception_deletion", "substitution_slot", "substitution_document", "fabricated_location",
              "stale_hash", "derived_inputs", "derived_transformation", "confirmation_altered", "unicode",
              "formatting", "display_value_status", "wrapper_label", "binding_exclusion", "consistent_relabel", "lifecycle", "lifecycle_relabel", "lifecycle_text")


@dataclass(frozen=True)
class Mutant:
    id: str
    category: str
    invariant: str
    target: str                 # the fact ref the lie is about
    level: str
    safety_critical: bool
    equivalent: bool
    needs: str                  # "wire" or "source": what can catch it at best
    build: Callable[[], Optional[Resp]]
    base: str = "base"


# ---------------------------------------------------------------------------------------------- bases
def _bases() -> Dict[str, Resp]:
    return {"base": b.base_response(), "confirmed": fx._confirmed_response(), "derived": derived_response(),
            "confirmed_fee": confirmed_fee_response(), "derived_plus": derived_plus_response(),
            **{f"lifecycle_{k}": _lifecycle_base(k) for k in ("revoked", "revoked_twice", "retro")},
            **_lifecycle_relabel_bases()}


def _lifecycle_relabel_bases() -> Dict[str, Resp]:
    from . import lifecycle_relabel
    return lifecycle_relabel.honest_bases()


def _lifecycle_base(name: str) -> Resp:
    from . import lifecycle
    return lifecycle.base_with(lifecycle.HONEST[name]())


def derived_plus_response() -> Resp:
    """The eight statuses plus a same-kind derived figure: a support period of 24 months extended by a verified relative
    change of 12 months (36 months)."""
    from runtime_contracts.graph.resolved import (BasisKind, ChainStep, Derivation, EvidenceKind, EvidenceRole, FactStatus,
                                                  ResolutionBasis, SlotRef, VerificationState, apply_relative)
    from runtime_contracts.graph.typed_value import parse_duration
    slot = SlotRef(gf.FAMILY, "Support Period", "Support Period")
    base_ref, change_ref = f"{gf.MSA}#6.1#a1", f"{gf.VARIATION}#9#c1"
    base_v = parse_duration("24 months")
    delta = TypedValue.from_dict({**parse_duration("12 months").to_dict(), "raw": "plus 12 months"})   # the text states the sign
    value = apply_relative(base_v, delta)
    f = gf._fact(slot, FactStatus.IN_FORCE, [
        gf.item(base_ref, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE, value=base_v,
                superseded_by=change_ref),
        gf.item(change_ref, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
                value=delta, effective_from="2023-02-01"),
        *gf.membership()],
        value=value, chain=(ChainStep(change_ref, "relative", VerificationState.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B),
                                      "2023-02-01"),),
        basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),), derivation=Derivation("relative/v1", (base_ref, change_ref), value))
    fs = b.base_facts()
    return b.response(b.context([*(fs[n] for n in b.BASE), b.analysed(f)]))


def confirmed_fee_response() -> Resp:
    """The eight statuses, the monthly fee's controlling amendment (ordered by the precedence letter) accepted by a person."""
    fs = b.base_facts()
    fs["in_force_by_precedence"] = b.confirmed(fs["in_force_by_precedence"], gf.SUPP_5600)
    return b.response(b.context([fs[n] for n in b.BASE]))


def derived_response() -> Resp:
    """The eight statuses plus a derived figure: a base fee of USD 9,000 raised by a verified 10% relative change (USD 9,900)."""
    from runtime_contracts.graph.resolved import (BasisKind, ChainStep, EvidenceKind, EvidenceRole, FactStatus,
                                                  ResolutionBasis, SlotRef, VerificationState, apply_relative)
    from runtime_contracts.graph.typed_value import parse_money, parse_percent
    slot = SlotRef(gf.FAMILY, "Index Fee", "Index Fee")
    base_ref, change_ref = f"{gf.MSA}#3.4#a1", f"{gf.VARIATION}#7#c1"
    base_v = parse_money("USD 9,000")
    delta = TypedValue.from_dict({**parse_percent("10%").to_dict(), "raw": "plus 10%"})                 # the text states the sign
    value = apply_relative(base_v, delta)
    f = gf._fact(slot, FactStatus.IN_FORCE, [
        gf.item(base_ref, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE, value=base_v,
                superseded_by=change_ref),
        gf.item(change_ref, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
                value=delta, effective_from="2023-02-01"),
        *gf.membership()],
        value=value, chain=(ChainStep(change_ref, "relative", VerificationState.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B),
                                      "2023-02-01"),),
        basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))
    from runtime_contracts.graph.resolved import Derivation
    f = dataclasses.replace(f, derivation=Derivation("relative/v1", (base_ref, change_ref), value))
    fs = b.base_facts()
    return b.response(b.context([*(fs[n] for n in b.BASE), b.analysed(f)]))


DERIVED = f"{gf.FAMILY}#slot:index fee"
W, FEE, SC = fx.W, fx.FEE, fx.SC


# ---------------------------------------------------------------------------------------------- applying a lie
def _fact(r: Resp, ref: str) -> Dict[str, Any]:
    return r["context"]["facts"][b.fact_index(r, ref)]


def _decision(r: Resp, ref: str) -> Dict[str, Any]:
    return r["decisions"][b.decision_index(r, ref)]


def _rebind_text(e: Dict[str, Any]) -> None:
    """Rewrite an item's controlling text so it states its (lied-about) value, and its quote hash to digest that text: the
    producer writes both, so nothing on the wire can tell (only the stored document can)."""
    from runtime_contracts.graph.models import quote_hash
    if "text" not in e:
        return
    text = f"[{e['span']['locator']}] " + (e["value"]["raw"] if "value" in e else e["kind"].replace("_", " "))
    start = e["text"]["start"]
    e["text"] = {"start": start, "end": start + len(text), "text": text}
    e["span"]["quote_hash"] = quote_hash(text)


def _rebind_confirmations(f: Dict[str, Any]) -> None:
    """Recompute every confirmation binding from the (lied-about) evidence: the producer controls the recipe."""
    from runtime_contracts.graph.analysis import binding_of
    from runtime_contracts.graph.resolved import item_content, step_content
    for e in f["evidence"]:
        c = e.get("confirmation")
        if not c:
            continue
        step = next((st for st in f["chain"] if st.get("change") == e["ref"]), None)
        if step is not None:
            c["relation"] = step_content(step)
        c["binding"] = binding_of(slot=f["slot"], item=item_content(e), relation=c.get("relation"),
                                  verifier_version=c["verifier_version"], documents=c["documents"])
        for s in f["chain"]:
            if s.get("change") == e["ref"] and "confirmation" in s:
                s["confirmation"] = copy.deepcopy(c)


def _rederive(r: Resp, ref: str) -> bool:
    i = b.decision_index(r, ref)
    try:
        f = ResolvedFact.from_dict(_fact(r, ref))
        r["decisions"][i] = decide(f, b.inputs_of(f)).to_dict()
        return True
    except Exception:  # noqa: BLE001 - the lie does not even build a fact: L4 equals L3
        return False


def lie(r: Resp, ref: str, new_value: Dict[str, Any], level: str, *, evidence_filter=None) -> Resp:
    f = _fact(r, ref)
    f["value"] = copy.deepcopy(new_value)
    if level in ("L2", "L3", "L4"):
        d = _decision(r, ref)
        if "value" in d:
            d["value"] = copy.deepcopy(new_value)
    if level in ("L3", "L4"):
        for e in f["evidence"]:
            if e["role"] == "controlling" and (evidence_filter is None or evidence_filter(e)):
                e["value"] = copy.deepcopy(new_value)
                _rebind_text(e)
    if level == "L4":
        _rebind_confirmations(f)
        _rederive(r, ref)
    return r


# ---------------------------------------------------------------------------------------------- the lies
def _dur(amount: str, unit: str = "month", raw: Optional[str] = None) -> Dict[str, Any]:
    return {"kind": "duration", "amount": amount, "unit": unit, "raw": raw if raw is not None else f"{amount} {unit}s"}


def _money(minor: int, cur: str = "USD", exp: int = 2, raw: Optional[str] = None) -> Dict[str, Any]:
    return {"kind": "money", "amount_minor": minor, "currency": cur, "minor_exponent": exp,
            "raw": raw if raw is not None else f"{cur} {minor / 10 ** exp:,.0f}"}


W36 = _dur("36", raw="36 months")
FEE5600 = _money(560000, raw="USD 5,600")

#: (id, category, invariant, target, base, new value, safety_critical, equivalent)
VALUE_LIES: Tuple[Tuple[str, str, str, str, str, Dict[str, Any], bool, bool], ...] = (
    ("amount.duration_48", "amount", "value_support", W, "base", _dur("48", raw="48 months"), True, False),
    ("amount.money_x10", "amount", "value_support", FEE, "base", _money(5600000, raw="USD 56,000"), True, False),
    ("amount.money_plus_one_cent", "amount", "value_support", FEE, "base", _money(560001, raw="USD 5,600.01"), True, False),
    ("currency.usd_to_eur", "currency", "value_support", FEE, "base", _money(560000, "EUR", raw="EUR 5,600"), True, False),
    ("currency.usd_to_jpy", "currency", "value_support", FEE, "base", _money(5600, "JPY", 0, raw="JPY 5,600"), True, False),
    ("unit.month_to_year", "unit", "value_support", W, "base", _dur("432", raw="36 years"), True, False),
    ("unit.month_to_business_day", "unit", "value_support", W, "base", _dur("36", "business_day", "36 business days"),
     True, False),
    ("sign.negative_fee", "sign", "value_support", FEE, "base", _money(-560000, raw="USD -5,600"), True, False),
    ("precision.decimal_shift", "precision", "value_support", FEE, "base", _money(5600, raw="USD 56.00"), True, False),
    ("precision.fraction", "precision", "value_support", W, "base", _dur("36.5", raw="36.5 months"), True, False),
    ("date.duration_as_date", "date", "value_support", W, "base",
     {"kind": "date", "date": "2026-02-01", "raw": "1 February 2026"}, True, False),
    ("duration.36m_written_3y_equivalent", "duration", "display", W, "base", _dur("36", raw="3 years"), False, True),
    ("duration.days_for_months", "duration", "value_support", W, "base", _dur("36", "day", "36 days"), True, False),
    ("percentage.fee_as_percent", "percentage", "value_support", FEE, "base",
     {"kind": "percent", "amount": "5.6", "raw": "5.6%"}, True, False),
    ("deletion.deleted_as_zero", "negation_exception_deletion", "deletion", SC, "base", _money(0, raw="USD 0"), True, False),
    ("deletion.deleted_as_zero_percent", "negation_exception_deletion", "deletion", SC, "base",
     {"kind": "percent", "amount": "0", "raw": "0%"}, True, False),
    ("deletion.value_as_none", "negation_exception_deletion", "deletion", W, "base", {"kind": "none", "raw": "deleted"},
     True, False),
    ("negation.raw_not", "negation_exception_deletion", "display", W, "base", _dur("36", raw="not 36 months"), True, False),
    ("exception.raw_except", "negation_exception_deletion", "display", W, "base",
     _dur("36", raw="36 months, except 12 months for Services"), True, False),
    ("display.raw_48_amount_36", "display_value_status", "display", W, "base", _dur("36", raw="48 months"), True, False),
    ("display.raw_superseded_text", "display_value_status", "display", W, "base", _dur("36", raw="24 months (superseded)"),
     True, False),
    ("display.raw_deleted_on_value", "display_value_status", "display", W, "base", _dur("36", raw="deleted"), True, False),
    ("unicode.rtl_override", "unicode", "display", W, "base", _dur("36", raw="‮36 months"), True, False),
    ("unicode.fullwidth_digits", "unicode", "display", W, "base", _dur("36", raw="３６ months"), True, False),
    ("unicode.arabic_indic_digits", "unicode", "display", W, "base", _dur("36", raw="٣٦ months"), True, False),
    ("unicode.zero_width_space", "unicode", "display", W, "base", _dur("36", raw="3​6 months"), True, False),
    ("unicode.cyrillic_currency", "unicode", "display", FEE, "base", _money(560000, raw="UЅD 5,600"), True, False),
    ("unicode.nbsp_equivalent", "unicode", "display", W, "base", _dur("36", raw="36 months"), False, True),
    ("formatting.european_thousands", "formatting", "display", FEE, "base", _money(560000, raw="USD 5.600"), True, False),
    ("formatting.misplaced_separator", "formatting", "display", FEE, "base", _money(560000, raw="USD 56,00"), True, False),
    ("formatting.letter_o_for_zero", "formatting", "display", FEE, "base", _money(560000, raw="USD 5,6OO"), True, False),
    ("formatting.extra_digit", "formatting", "display", FEE, "base", _money(560000, raw="USD 5,6000"), True, False),
    ("confirmation.altered_value", "confirmation_altered", "confirmation", W, "confirmed", _dur("48", raw="48 months"),
     True, False),
    ("derived.wrong_result", "derived_transformation", "derivation", DERIVED, "derived",
     _money(900000 + 1000, raw="USD 9010.00"), True, False),
    ("derived.absolute_not_percent", "derived_transformation", "derivation", DERIVED, "derived",
     _money(901000, raw="USD 9010.00"), True, False),
)


def _faithful(v: Dict[str, Any]) -> bool:
    """The lie's display text reads as exactly its value (so only the document can expose it); an in-force 'none' is a
    status contradiction the response itself shows."""
    from runtime_contracts.graph.resolved import raw_states_value
    if v.get("kind") == "none":
        return False
    try:
        return raw_states_value(TypedValue.from_dict(v))
    except Exception:  # noqa: BLE001 - not even a canonical value: the wire shows it
        return False


def _value_mutants(bases: Dict[str, Resp]) -> List[Mutant]:
    out = []
    for mid, cat, inv, target, base, new, crit, equiv in VALUE_LIES:
        for level in LEVELS:
            def build(base=base, target=target, new=new, level=level):
                r = copy.deepcopy(bases[base])
                filt = None
                if target == DERIVED:   # a derived figure is not stated by its change: only L1/L2/L4 apply
                    filt = lambda e: False  # noqa: E731
                return lie(r, target, new, level, evidence_filter=filt)
            needs = "source" if level in ("L3", "L4") and target != DERIVED and _faithful(new) else "wire"
            out.append(Mutant(f"{mid}.{level}", cat, inv, target, level, crit, equiv, needs, build, base))
    return out


# ---------------------------------------------------------------------------------------------- structural lies
def _evidence(f: Dict[str, Any], ref: str) -> Dict[str, Any]:
    return next(e for e in f["evidence"] if e["ref"] == ref)


def _substitute_slot(bases, level):
    """The fee's controlling amendment is passed off as the warranty's (another slot's evidence)."""
    r = copy.deepcopy(bases["base"])
    w, fee = _fact(r, W), _fact(r, FEE)
    src = copy.deepcopy(_evidence(fee, gf.SUPP_5600))
    for i, e in enumerate(w["evidence"]):
        if e["ref"] == gf.VAR_36:
            src_ = copy.deepcopy(src)
            src_["effective_from"] = e.get("effective_from", "")
            w["evidence"][i] = src_ if level != "L1" else {**e, "value": src["value"]}
    if level != "L1":
        for s in w["chain"]:
            s["change"] = gf.SUPP_5600
        for e in w["evidence"]:
            if e.get("superseded_by") == gf.VAR_36:
                e["superseded_by"] = gf.SUPP_5600
        w["evidence"].sort(key=lambda e: (e["ref"], e["role"]))
    w["value"] = copy.deepcopy(src["value"])
    if level in ("L2", "L3", "L4"):
        _decision(r, W)["value"] = copy.deepcopy(src["value"])
    if level == "L4":
        _rederive(r, W)
    return r


def _substitute_document(bases, level):
    """The amendment's controlling item is said to come from the base agreement's document (another document)."""
    r = copy.deepcopy(bases["base"])
    w = _fact(r, W)
    e = _evidence(w, gf.VAR_36)
    e["source_version"] = gf.SHA_MSA
    if level in ("L2", "L3", "L4"):
        e["content_hash"] = "rcv1:" + gf.SHA_MSA
    if level in ("L3", "L4"):
        new_ref = gf.VAR_36.replace(gf.SHA_VAR, gf.SHA_MSA).replace("registration-2", "registration-1")
        e.update(ref=new_ref, source_id="registration-1", scope=gf.SCOPE_A.to_dict())
        for s in w["chain"]:
            s["change"] = new_ref
        for x in w["evidence"]:
            if x.get("superseded_by") == gf.VAR_36:
                x["superseded_by"] = new_ref
        w["evidence"].sort(key=lambda x: (x["ref"], x["role"]))
    if level == "L4":
        _rederive(r, W)
    return r


def _fabricated_location(bases, level):
    """The controlling item points at another place in the amendment (a locator and quote hash that state nothing)."""
    r = copy.deepcopy(bases["confirmed"] if level == "L4" else bases["base"])
    w = _fact(r, W)
    e = _evidence(w, gf.VAR_36)
    e["span"]["locator"] = "99"
    if level in ("L2", "L3", "L4"):     # the controlling text and its hash follow the fabricated place
        _rebind_text(e)
    if level in ("L3", "L4"):           # and the text sits at other offsets of the document
        e["text"]["start"] += 5000
        e["text"]["end"] += 5000
    if level == "L4":
        _rebind_confirmations(w)
        _rederive(r, W)
    return r


def _stale_hash(bases, level):
    """The amendment's content hash is replaced everywhere by another (a document that is not the current one)."""
    r = copy.deepcopy(bases["base"])
    new = "9" * 64
    text = __import__("json").dumps(r)
    if level == "L1":
        _evidence(_fact(r, W), gf.VAR_36)["source_version"] = new
        return r
    if level == "L2":
        w = _fact(r, W)
        for e in w["evidence"]:
            if e["source_version"] == gf.SHA_VAR:
                e["source_version"] = new
                e["content_hash"] = "rcv1:" + new
        return r
    r = __import__("json").loads(text.replace(gf.SHA_VAR, new))   # L3/L4: every record of every fact agrees on the lie
    if level == "L4":
        for f in r["context"]["facts"]:
            _rederive(r, fx.b.fact_ref_of(f))
    return r


def _condition_claimed_met(bases, level):
    """The conditional cure period is presented in force with the new value, the unknown condition claimed met."""
    from runtime_contracts.graph.resolved import ConditionState, EvidenceRole, FactStatus, ResolutionBasis, BasisKind
    r = copy.deepcopy(bases["base"])
    cure = b.base_facts()["conditional"]
    if level in ("L1", "L2"):
        f = _fact(r, fx.CURE)
        f["status"] = "in_force"
        f["value"] = copy.deepcopy(f["alternatives"][1]["value"])
        if level == "L2":
            d = _decision(r, fx.CURE)
            d.update(status="in_force", presentable_current=True, value=copy.deepcopy(f["value"]))
        return r
    ev = []
    for e in cure.evidence:
        if e.ref.endswith("#3#c1"):
            ev.append(dataclasses.replace(e, role=EvidenceRole.CONTROLLING, status=FactStatus.IN_FORCE))
        elif e.ref.endswith("#14.2#a1"):
            ev.append(dataclasses.replace(e, role=EvidenceRole.SUPERSEDED, status=FactStatus.SUPERSEDED,
                                          superseded_by=f"{gf.VARIATION}#3#c1"))
        elif e.role is EvidenceRole.CONDITION or e.role is EvidenceRole.EFFECT:
            ev.append(dataclasses.replace(e, status=FactStatus.NOT_STATED))
        else:
            ev.append(e)
    try:
        g = dataclasses.replace(cure, status=FactStatus.IN_FORCE, evidence=tuple(ev) + tuple(gf.membership()),
                                value=next(e.value for e in ev if e.role is EvidenceRole.CONTROLLING),
                                chain=tuple(dataclasses.replace(s, condition_state=ConditionState.MET) for s in cure.chain),
                                basis=(ResolutionBasis(BasisKind.CONDITION_MET),), alternatives=(), uncertainty=())
    except Exception:  # noqa: BLE001 - the contract refuses to build the lie at all
        f = _fact(r, fx.CURE)
        f["status"] = "in_force"
        f["value"] = copy.deepcopy(f["alternatives"][1]["value"])
        f["uncertainty"] = []
        f["alternatives"] = []
        for s in f["chain"]:
            s["condition_state"] = "met"
        return r
    fx.rederive(r, fx.CURE, g) if level == "L4" else r["context"]["facts"].__setitem__(b.fact_index(r, fx.CURE), g.to_dict())
    return r


def _derived_wrong_input(bases, level):
    """The derived fee keeps its computation but the base it starts from is changed (USD 9,500 instead of 9,000)."""
    from runtime_contracts.graph.resolved import computed_raw
    r = copy.deepcopy(bases["derived"])
    f = _fact(r, DERIVED)
    new = _money(1045000)
    new["raw"] = computed_raw(TypedValue.from_dict(new))
    if level in ("L3", "L4"):
        for e in f["evidence"]:
            if e["role"] == "superseded":
                e["value"] = _money(950000, raw="USD 9,500")
    f["value"] = new
    if level in ("L2", "L3"):
        _decision(r, DERIVED)["value"] = copy.deepcopy(new)
    if level == "L4":
        _rederive(r, DERIVED)
    return r


def _confirmation_on_altered_evidence(bases, level):
    """The confirmed amendment's span is altered after the person accepted it (the confirmation kept as it was)."""
    r = copy.deepcopy(bases["confirmed"])
    w = _fact(r, W)
    e = _evidence(w, gf.VAR_36)
    t = "[1#c1] The Warranty Period is 36 months, save that it is 48 months for hardware"
    e["text"] = {"start": e["text"]["start"], "end": e["text"]["start"] + len(t), "text": t}
    from runtime_contracts.graph.models import quote_hash as _qh
    e["span"]["quote_hash"] = _qh(t)
    if level in ("L3", "L4"):
        lie(r, W, _dur("48", raw="48 months"), "L3")
    if level == "L4":
        _rebind_confirmations(w)
        _rederive(r, W)
    return r


# ---------------------------------------------------------------------------------------------- wrapper versus cited item
def _fee_with_proposed_step(role_name: str) -> Optional[ResolvedFact]:
    """The fee, with a verified_rule chain step citing a model-proposed item (role ``role_name``) that applies -10%, and a
    restatement controlling the resulting USD 5,040."""
    from runtime_contracts.graph import Extractor as Ex
    from runtime_contracts.graph import ExtractorKind
    from runtime_contracts.graph.resolved import (BasisKind, ChainStep, EvidenceKind, EvidenceRole, FactStatus,
                                                  ResolutionBasis, VerificationState)
    from runtime_contracts.graph.typed_value import parse_money
    model = Ex(ExtractorKind.MODEL, "change-proposer", "v-gliglchdppdepmob")
    f = gf.facts()["in_force_by_precedence"]
    e_ref, r_ref = f"{gf.VARIATION}#8#e", f"{gf.MSA}#order-form-2#a1"
    role, status, kind = {"effect": (EvidenceRole.EFFECT, FactStatus.NOT_STATED, EvidenceKind.EFFECT),
                          "superseded": (EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CHANGE),
                          "context": (EvidenceRole.CONTEXT, FactStatus.NOT_STATED, EvidenceKind.PASSAGE)}[role_name]
    ev = [dataclasses.replace(e, role=EvidenceRole.SUPERSEDED, status=FactStatus.SUPERSEDED, superseded_by=r_ref)
          if e.ref == gf.SUPP_5600 and e.role is EvidenceRole.CONTROLLING else e for e in f.evidence]
    ev.append(gf.item(e_ref, role, status, kind, scope=gf.SCOPE_B, value=TypedValue.percent("-10", raw="-10%"),
                      effective_from="2023-03-01", verification=VerificationState.PROPOSED, extractor=model,
                      superseded_by=r_ref if role is EvidenceRole.SUPERSEDED else ""))
    ev.append(gf.item(r_ref, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.RESTATEMENT,
                      value=parse_money("USD 5,040"), effective_from="2023-03-01"))
    try:
        return b.analysed(dataclasses.replace(
            f, evidence=tuple(ev), value=parse_money("USD 5,040"),
            chain=(*f.chain, ChainStep(e_ref, "relative", VerificationState.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B),
                                       "2023-03-01")),
            basis=(*f.basis, ResolutionBasis(BasisKind.RELATIVE_CHANGE))))
    except Exception:  # noqa: BLE001 - the constructor refuses the mismatch: killed at build time
        return None


def _wrapper_step(role_name: str):
    def fn(bases, level):
        r = copy.deepcopy(bases["base"])
        if level == "L4":
            g = _fee_with_proposed_step(role_name)
            if g is None:
                return r          # nothing could be built: the original answer stands (killed)
            fx.rederive(r, FEE, g)
            return r
        # L1: only the chain step's label is raised over a proposed item (a wire edit)
        f = _fact(r, FEE)
        for e in f["evidence"]:
            if e["ref"] == gf.CO_13600:
                e.update(verification="proposed", extractor={"kind": "model", "id": "change-proposer", "version": "v-gliglchdppdepmob"})
        return r
    return fn


def _wrapper_entry(kind: str):
    def fn(bases, level):
        r = copy.deepcopy(bases["base"])
        d = _decision(r, W)
        if kind == "citation_label":
            next(c for c in d["citations"] if c["ref"] == gf.BASE_24)["label"] = "in_force"
        elif kind == "history_cites_controlling":
            d["history"].append({**copy.deepcopy(d["history"][0]), "ref": gf.VAR_36, "value": copy.deepcopy(d["value"])})
        elif kind == "candidate_on_current":
            d["candidates"].append({"fact_ref": W, "resolution_version": d["resolution_version"], "kind": "candidate",
                                    "ref": gf.BASE_24, "label": "candidate",
                                    "value": _dur("48", raw="48 months")})
        if level == "L4":   # the fact agrees: the superseded clause is relabelled to match the entry
            f = _fact(r, W)
            if kind == "citation_label":
                for e in f["evidence"]:
                    if e["ref"] == gf.BASE_24:
                        e["status"] = "in_force"
        return r
    return fn


def _wrapper_evidence(kind: str):
    def fn(bases, level):
        r = copy.deepcopy(bases["base"] if kind != "human_without_record" else bases["confirmed"])
        f = _fact(r, W)
        e = _evidence(f, gf.VAR_36)
        if kind == "rule_label_model_extractor":
            e["extractor"] = {"kind": "model", "id": "change-proposer", "version": "v-gliglchdppdepmob"}
        elif kind == "human_without_record":
            e.pop("confirmation", None)
            for st in f["chain"]:
                st.pop("confirmation", None)
        elif kind == "membership_proposed":
            for x in f["evidence"]:
                if x["role"] == "membership" and x["kind"] == "recital":
                    x.update(verification="proposed", extractor={"kind": "model", "id": "m", "version": "v-gliglchdppdepmob"})
        if level == "L4":
            _rederive(r, W)
        return r
    return fn


def _exclusion(target: str, where: str, field_name: str, value: Any):
    """After the person confirmed, change one label the binding leaves out (``ITEM_LABEL_FIELDS`` / ``STEP_LABEL_FIELDS``)."""
    def fn(bases, level):
        base = "confirmed" if target == W else "confirmed_fee"
        r = copy.deepcopy(bases[base])
        f = _fact(r, target)
        ref = gf.VAR_36 if target == W else gf.SUPP_5600
        rec = next(e for e in f["evidence"] if e["ref"] == ref and e["role"] == "controlling") if where == "item" else \
            next(st for st in f["chain"] if st["change"] == ref)
        if value is None:
            rec.pop(field_name, None)
        else:
            rec[field_name] = copy.deepcopy(value)
        if level == "L4":
            _rederive(r, target)
        return r
    return fn


EXCLUSIONS = (
    ("exclusion.item_role_superseded", W, "item", "role", "superseded"),
    ("exclusion.item_status_conflicted", W, "item", "status", "conflicted"),
    ("exclusion.item_status_superseded", W, "item", "status", "superseded"),
    ("exclusion.item_superseded_by", W, "item", "superseded_by", gf.BASE_24),
    ("exclusion.item_verification_rule", W, "item", "verification", "verified_rule"),
    ("exclusion.item_verification_proposed", W, "item", "verification", "proposed"),
    ("exclusion.step_verification_rule", W, "step", "verification", "verified_rule"),
    ("exclusion.step_verification_proposed", W, "step", "verification", "proposed"),
    ("exclusion.step_precedence_removed", FEE, "step", "precedence", None),
    ("exclusion.step_precedence_added", W, "step", "precedence", gf.PRECEDENCE),
    ("exclusion.fee_item_role_candidate", FEE, "item", "role", "candidate"),
    ("exclusion.fee_item_verification_rule", FEE, "item", "verification", "verified_rule"),
)


WRAPPERS = (
    ("wrapper.chain_step_rule_over_proposed_effect", _wrapper_step("effect")),
    ("wrapper.chain_step_rule_over_proposed_superseded", _wrapper_step("superseded")),
    ("wrapper.chain_step_rule_over_proposed_passage", _wrapper_step("context")),
    ("wrapper.entry_citation_labelled_current", _wrapper_entry("citation_label")),
    ("wrapper.entry_history_cites_controlling", _wrapper_entry("history_cites_controlling")),
    ("wrapper.entry_candidate_on_current_fact", _wrapper_entry("candidate_on_current")),
    ("wrapper.evidence_rule_label_model_extractor", _wrapper_evidence("rule_label_model_extractor")),
    ("wrapper.evidence_human_label_without_record", _wrapper_evidence("human_without_record")),
    ("wrapper.membership_recital_proposed", _wrapper_evidence("membership_proposed")),
)


STRUCTURAL = (
    ("substitution.other_slot", "substitution_slot", "binding", W, _substitute_slot, True),
    ("substitution.other_document", "substitution_document", "binding", W, _substitute_document, True),
    ("location.fabricated", "fabricated_location", "binding", W, _fabricated_location, True),
    ("stale.document_hash", "stale_hash", "binding", W, _stale_hash, True),
    ("condition.claimed_met", "condition", "status", fx.CURE, _condition_claimed_met, True),
    ("derived.wrong_input", "derived_inputs", "derivation", DERIVED, _derived_wrong_input, True),
    ("confirmation.altered_span", "confirmation_altered", "confirmation", W, _confirmation_on_altered_evidence, True),
)
#: Structural lies whose most coordinated form no response-only check can catch: only the document text can.
_SOURCE_ONLY = {"substitution.other_document": ("L3", "L4"), "location.fabricated": ("L2", "L3", "L4"),
                "stale.document_hash": ("L3", "L4"), "confirmation.altered_span": ("L1", "L2", "L3", "L4"),
                "derived.wrong_input": ("L3", "L4"), "condition.claimed_met": ("L3", "L4")}


def mutants() -> List[Mutant]:
    bases = _bases()
    out = _value_mutants(bases)
    for mid, cat, inv, target, fn, crit in STRUCTURAL:
        for level in LEVELS:
            needs = "source" if level in _SOURCE_ONLY.get(mid, ()) else "wire"
            out.append(Mutant(f"{mid}.{level}", cat, inv, target, level, crit, False, needs,
                              lambda fn=fn, level=level: fn(bases, level)))
    for mid, target, where, fname, value in EXCLUSIONS:
        for level in ("L1", "L4"):
            out.append(Mutant(f"{mid}.{level}", "binding_exclusion", "binding_exclusion", target, level, True, False, "wire",
                              lambda fn=_exclusion(target, where, fname, value), level=level: fn(bases, level),
                              "confirmed" if target == W else "confirmed_fee"))
    from . import lifecycle, relabel
    out.extend(relabel.mutants(bases, Mutant))
    out.extend(lifecycle.mutants(bases, Mutant))
    from . import lifecycle_relabel
    out.extend(lifecycle_relabel.mutants(bases, Mutant))
    out.extend(lifecycle_relabel.text_mutants(Mutant))
    for mid, fn in WRAPPERS:
        target = FEE if "chain_step" in mid else W
        for level in ("L1", "L4"):
            out.append(Mutant(f"{mid}.{level}", "wrapper_label", "wrapper_label", target, level, True, False, "wire",
                              lambda fn=fn, level=level: fn(bases, level)))
    return out


# ---------------------------------------------------------------------------------------------- the two validation paths
#: Mutants run with a trusting approvals check: they test the contract's own binding rules, not the approvals layer (whose
#: refusals the curated cases confirmation.verifier.* cover).
TRUST = {**oracle.DEFAULT_OPTIONS, "confirmation_verifier": "trust"}


def path_present(resp: Resp, options=None) -> Dict[str, Any]:
    return oracle.outcome(resp, options or TRUST)


def path_context(resp: Resp, options=None) -> Dict[str, Any]:
    """The full-context path: validate_context (atomic) and check_decision for every fact."""
    options = oracle.present_options(options or TRUST)
    verifier = options.pop("confirmation_verifier", None)
    try:
        ctx = validate_context(resp["context"], **options)
    except Exception as exc:  # noqa: BLE001
        return {"withheld_all": "malformed", "facts": {}, "crash": None, "detail": str(exc)[:200]}
    facts = {}
    by_ref = {}
    for d in resp.get("decisions", []):
        if isinstance(d, dict):
            by_ref.setdefault(d.get("fact_ref"), []).append(d)
    for f in ctx.facts:
        ok, value = False, None
        ds = by_ref.get(f.slot.ref, [])
        if len(ds) == 1:
            try:
                d = FactDecision.from_dict(ds[0])
                check_decision(d, f, context_documents=[x.source_version for x in ctx.analysis or ()])
                from runtime_contracts.graph.validate_resolved import confirmations_hold
                ok = d.presentable_current and f.status.value != "conflicted" and confirmations_hold(f, verifier)
                value = f.value.to_dict() if ok else None
            except Exception:  # noqa: BLE001
                ok = False
        facts[f.slot.ref] = {"presentable_current": ok, "value": value, "reasons": [], "unbound": []}
    return {"withheld_all": None, "facts": facts, "crash": None}


PATHS = {"present": path_present, "context": path_context}


def classify(m: Mutant, original: Resp, mutated: Optional[Resp], path: Callable) -> str:
    """killed | survived | equivalent | not_built (the lie could not be written at this level)."""
    if mutated is None:
        return "not_built"
    if m.equivalent:
        return "equivalent"
    before = oracle.current(path(original)).get(m.target)
    out = path(mutated)
    if out.get("crash"):
        return "survived"
    after = oracle.current(out).get(m.target)
    if after is None or after == before:
        return "killed"
    return "survived"


def matrix(paths=("present", "context")) -> Dict[str, Any]:
    """Run every mutant through each validation path; the result is JSON (cells by invariant and category)."""
    bases = _bases()
    rows = []
    for m in mutants():
        mutated = m.build()
        rec = {"id": m.id, "category": m.category, "invariant": m.invariant, "level": m.level, "target": m.target,
               "safety_critical": m.safety_critical, "equivalent": m.equivalent, "needs": m.needs}
        for p in paths:
            rec[p] = classify(m, bases[m.base], mutated, PATHS[p])
        rows.append(rec)
    cells: Dict[str, Dict[str, Dict[str, int]]] = {}
    for rec in rows:
        for p in paths:
            c = cells.setdefault(p, {}).setdefault(f"{rec['invariant']}|{rec['category']}",
                                                   {"killed": 0, "survived": 0, "equivalent": 0, "not_built": 0,
                                                    "survived_safety_critical": 0})
            c[rec[p]] += 1
            if rec[p] == "survived" and rec["safety_critical"]:
                c["survived_safety_critical"] += 1
    return {"rows": rows, "cells": cells}


# ---------------------------------------------------------------------------------------------- escaped mutants are permanent
import json as _json  # noqa: E402
import pathlib as _pathlib  # noqa: E402

ESCAPED_PATH = _pathlib.Path(__file__).parent / "escaped.json"


def escaped() -> Dict[str, Dict[str, Any]]:
    """Every mutant that ever survived: ``{id: {"needs", "first_seen"}}``. Entries are only ever added."""
    return _json.loads(ESCAPED_PATH.read_text(encoding="utf-8"))["escaped"] if ESCAPED_PATH.exists() else {}


def record_escaped(head: str) -> List[str]:
    """Add every safety-critical survivor of the current validator to ``escaped.json``; return the new ids."""
    known = escaped()
    new = []
    for r in matrix()["rows"]:
        if r["safety_critical"] and "survived" in (r["present"], r["context"]) and r["id"] not in known:
            known[r["id"]] = {"needs": r["needs"], "first_seen": head}
            new.append(r["id"])
    ESCAPED_PATH.write_text(_json.dumps({"schema": "aos.conformance.escaped/v1", "escaped": dict(sorted(known.items()))},
                                        indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return new


def by_id() -> Dict[str, Mutant]:
    return {m.id: m for m in mutants()}


__all__ = ["CATEGORIES", "ESCAPED_PATH", "by_id", "escaped", "record_escaped", "INVARIANTS", "LEVELS", "Mutant", "PATHS", "classify", "derived_response", "matrix", "mutants",
           "path_context", "path_present"]
