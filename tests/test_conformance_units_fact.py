"""Single-rule tests for the fact-level helpers and ResolvedFact checks (ordering, lifecycle voiding, admissibility,
derivation, supersession and the status checks). Each pins one rule that the answer-level pack cannot isolate, so a mutant
that weakens only that rule fails here."""
from __future__ import annotations

import copy
import dataclasses
from types import SimpleNamespace as NS

import pytest

from golden.conformance import build as b
from runtime_contracts.graph.resolved import (EvidenceRole, FactStatus, ResolvedFact, acting_lifecycle, admissible,
                                              applies_before, voided_steps)


@pytest.fixture(autouse=True)
def _documents_untouched():
    """The texts these tests bind are placed in build's synthetic documents; put the documents back as they were, so no other
    test's offsets depend on these tests having run."""
    placed = copy.deepcopy(b._PLACED)
    frozen = dict(b._FROZEN)
    yield
    b._PLACED.clear()
    b._PLACED.update(placed)
    b._FROZEN.clear()
    b._FROZEN.update(frozen)


def _item(source="d1", start=0, eff="", signed=""):
    return NS(source_version=source, text=NS(start=start), effective_from=eff, signed=signed)


# ---------------------------------------------------------------------------------------------- applies_before
def test_applies_before_within_one_document_effective_dates_decide_before_text_order():
    a, z = _item(start=500, eff="2023-01-01"), _item(start=400, eff="2023-02-01")
    assert applies_before(a, z) is True and applies_before(z, a) is False


def test_applies_before_within_one_document_an_undated_change_falls_back_to_text_order():
    a, z = _item(start=400, eff="2023-01-01"), _item(start=500)
    assert applies_before(a, z) is True and applies_before(z, a) is False


def test_applies_before_within_one_document_text_order_decides_and_one_position_decides_nothing():
    a, z = _item(start=400), _item(start=500)
    assert applies_before(a, z) is True and applies_before(z, a) is False
    assert applies_before(a, _item(start=400)) is None


def test_applies_before_one_document_is_never_read_as_two():
    """Within one document the dates decide even when the signing dates are equal (across documents they would not)."""
    a, z = _item(start=500, eff="2023-01-01", signed="2022-12-01"), _item(start=400, eff="2023-02-01", signed="2022-12-01")
    assert applies_before(a, z) is True


# ---------------------------------------------------------------------------------------------- acting_lifecycle / voided_steps
def _chain(*steps):
    chain = tuple(NS(op="patch" if op == "vpatch" else op, change=ch, target=t) for op, ch, t in steps)
    items = {ch: NS(value=None if op in ("vpatch", "revoke") else 1) for op, ch, t in steps}
    return chain, items


def test_an_unrelated_void_patch_never_stops_a_revocation():
    chain, items = _chain(("revoke", "A#r", "B"), ("vpatch", "A#v", "B#s"))
    assert acting_lifecycle(chain, items) == frozenset({0, 1})


def test_a_voiding_cycle_voids_every_step():
    chain, items = _chain(("revoke", "A#r", "B"), ("revoke", "B#r", "A"))
    assert acting_lifecycle(chain, items) is None
    assert voided_steps(chain, items) == frozenset({0, 1})


def test_a_patch_of_a_voided_change_is_voided_with_it():
    chain, items = _chain(("set", "A#s", ""), ("revoke", "B#r", "A"), ("patch", "C#p", "A#s"))
    assert voided_steps(chain, items) == frozenset({0, 1, 2})


def test_a_patch_of_a_voided_patch_is_voided_too():
    chain, items = _chain(("set", "A#s", ""), ("revoke", "B#r", "A"), ("patch", "C#p", "A#s"), ("patch", "D#p", "C#p"))
    assert voided_steps(chain, items) == frozenset({0, 1, 2, 3})


# ---------------------------------------------------------------------------------------------- admissible
def _controlling():
    f = b.base_facts()["in_force_later_effective"]
    return next(e for e in f.evidence if e.role is EvidenceRole.CONTROLLING)


def test_a_scheduled_item_is_never_admissible():
    c = _controlling()
    assert admissible(c, bound=True) is True
    assert admissible(dataclasses.replace(c, role=EvidenceRole.SCHEDULED), bound=True) is False


def test_an_item_labelled_superseded_without_the_superseded_status_is_not_admissible():
    c = _controlling()
    assert c.status is not FactStatus.SUPERSEDED
    assert admissible(dataclasses.replace(c, role=EvidenceRole.SUPERSEDED), bound=False) is False


# ---------------------------------------------------------------------------------------------- derive
from golden import graph_facts as gf  # noqa: E402
from runtime_contracts.graph.resolved import (Admitted, ChainStep, EvidenceKind, VerificationState,  # noqa: E402
                                              derive)
from runtime_contracts.graph.typed_value import TypedValue, parse_duration  # noqa: E402

ER, FS, EK, VS = EvidenceRole, FactStatus, EvidenceKind, VerificationState


#: short names for four family instruments ("A#s" is item "s" of instrument A); other letters are items outside the family
_INST = {"A": gf.MSA, "B": gf.VARIATION, "C": gf.LETTER, "Z": gf.REGISTER}


def _r(ref):
    head, _, tail = ref.partition("#")
    inst = _INST.get(head, head)
    return f"{inst}#{tail}" if tail else inst


def _scope(ref):
    return gf.SCOPE_B if ref.startswith(gf.VARIATION) else gf.SCOPE_A


def _months(n, raw=None):
    return TypedValue.duration(str(n), "month", raw=raw or f"{n} months")


def _change(ref, value=None, kind=EK.CHANGE):
    ref = _r(ref)
    return gf.item(ref, ER.CONTROLLING, FS.IN_FORCE, kind, value=value, scope=_scope(ref))


def _original(ref, months, by):
    ref = _r(ref)
    return gf.item(ref, ER.SUPERSEDED, FS.SUPERSEDED, EK.CLAUSE, value=_months(months), superseded_by=_r(by),
                   scope=_scope(ref))


def _step(ref, op, target="", verification=VS.VERIFIED_RULE):
    return ChainStep(_r(ref), op, verification, (gf.SCOPE_A,), target=_r(target) if target else "")


def _adm(*items):
    return Admitted.of(items, bound=False)


def test_derive_a_proposed_step_sets_nothing():
    items = _adm(_change("A#s", _months(24)))
    assert derive((_step("A#s", "set"),), 0, items, signed=False)[0] == _months(24)
    assert derive((_step("A#s", "set", verification=VS.PROPOSED),), 0, items, signed=False) == (None, (), "")


def test_derive_a_setref_step_whose_item_is_not_admitted_gives_nothing():
    """A verified setref step whose own item is not among the admitted ones computes nothing, even with one reference."""
    ref = gf.item("R#x", ER.REFERENCE, FS.NOT_STATED, EK.CLAUSE, value=_months(48))
    assert derive((_step("S#m", "setref"),), 0, _adm(ref), signed=False) == (None, (), "")


def test_derive_after_a_step_ignores_the_steps_after_it():
    items = _adm(_change("A#s", _months(24)), _change("B#r"))
    assert derive((_step("A#s", "set"), _step("B#r", "revoke", target="A")), 0, items, signed=False)[0] == _months(24)
    items = _adm(_change("A#s", _months(24)), _change("B#r"), _change("C#s", _months(36)))
    chain = (_step("A#s", "set"), _step("B#r", "revoke", target="Z"), _step("C#s", "set"))
    assert derive(chain, 1, items, signed=False)[0] == _months(24)


def test_derive_when_everything_is_voided_the_originals_apply_again_without_the_voided_statements():
    items = _adm(_original("A#a", 24, "B#x"), _change("B#x", _months(36), kind=EK.RESTATEMENT), _change("C#r"))
    chain = (_step("B#x", "restate"), _step("C#r", "revoke", target="B"))
    got = derive(chain, 1, items, signed=False)
    assert got[0] == _months(24) and got[1] == (_r("A#a"),)


def test_derive_when_everything_is_voided_disagreeing_or_missing_originals_give_nothing():
    chain = (_step("C#r", "revoke", target="Z"),)
    assert derive(chain, 0, _adm(_change("C#r"), _original("O#a", 24, "Q#q"), _original("O#b", 30, "Q#q")),
                  signed=False) == (None, (), "")
    assert derive(chain, 0, _adm(_change("C#r")), signed=False) == (None, (), "")


def test_derive_a_signed_slot_keeps_a_negative_result_after_a_voided_step():
    items = _adm(_change("A#s", _months(24)), _change("B#r"), _change("C#d", _months(-30, "minus 30 months")))
    chain = (_step("A#s", "set"), _step("B#r", "revoke", target="Z"), _step("C#d", "relative"))
    assert derive(chain, 2, items, signed=True)[0].amount == "-6"
    assert derive(chain, 2, items, signed=False)[0] is None


def test_derive_a_signed_slot_keeps_a_negative_intermediate_result():
    items = _adm(_change("A#s", _months(24)), _change("B#d", _months(-30, "minus 30 months")),
                 _change("C#d", _months(10, "plus 10 months")))
    chain = (_step("A#s", "set"), _step("B#d", "relative"), _step("C#d", "relative"))
    assert derive(chain, 2, items, signed=True)[0].amount == "4"


def test_derive_setref_reads_exactly_one_reference():
    ref = gf.item("R#x", ER.REFERENCE, FS.NOT_STATED, EK.CLAUSE, value=_months(48))
    mult = _change("S#m", TypedValue.percent("50", raw="50%"))
    chain = (_step("S#m", "setref"),)
    value, used, transformation = derive(chain, 0, _adm(ref, mult), signed=False)
    assert value.amount == "24" and used == ("R#x", "S#m") and transformation == "setref/v1"
    other = gf.item("R#y", ER.REFERENCE, FS.NOT_STATED, EK.CLAUSE, value=_months(60))
    assert derive(chain, 0, _adm(ref, other, mult), signed=False) == (None, (), "")
    assert derive(chain, 0, _adm(mult), signed=False) == (None, (), "")


def test_derive_gives_exactly_nothing_when_there_is_no_value():
    """No value means no refs read and no transformation: before the first step with no original, a set step whose item
    states no value, and a relative change with no base."""
    assert derive((_step("A#s", "set"),), -1, _adm(_change("A#s", _months(24))), signed=False) == (None, (), "")
    assert derive((_step("A#s", "set"),), 0, _adm(_change("A#s")), signed=False) == (None, (), "")
    d = _change("B#d", _months(12, "plus 12 months"))
    assert derive((_step("B#d", "relative"),), 0, _adm(d), signed=False) == (None, (), "")
    assert derive((_step("A#s", "delete"),), 0, _adm(_change("A#s")), signed=False) == (None, (), "")


# ---------------------------------------------------------------------------------------------- ResolvedFact._revokes
def _voids(chain, x_ref, e_ref):
    steps = tuple(NS(change=_r(c), op=op, target=_r(t)) for c, op, t in chain)
    return ResolvedFact._revokes(NS(chain=steps), _r(x_ref), NS(ref=_r(e_ref)))


def test_revokes_a_revocation_voids_every_item_of_its_instrument_and_only_those():
    chain = [("C#r", "revoke", "A")]
    assert _voids(chain, "C#r", "A#5#c1") is True
    assert _voids(chain, "C#r", "B#5#c1") is False
    assert _voids(chain, "Z#q", "A#5#c1") is False                # another step


def test_revokes_a_revocation_voids_a_change_that_patches_its_instrument():
    chain = [("B#p", "patch", "A#5#c1"), ("C#r", "revoke", "A")]
    assert _voids(chain, "C#r", "B#p") is True
    assert _voids([("B#p", "patch", "Z#5#c1"), ("C#r", "revoke", "A")], "C#r", "B#p") is False
    assert _voids([("Z#p", "patch", "A#5#c1"), ("C#r", "revoke", "A")], "C#r", "B#q") is False     # another item's patch


def test_revokes_a_patch_voids_only_the_change_it_targets():
    assert _voids([("Z#p", "patch", "A#5#c1")], "Z#p", "A#5#c1") is True
    assert _voids([("Z#p", "patch", "A#6#c1")], "Z#p", "A#5#c1") is False
    assert _voids([("Z#p", "set", "")], "Z#p", "A#5#c1") is False


# ---------------------------------------------------------------------------------------------- one edit of a pack fact
import re  # noqa: E402

from golden.conformance import runner  # noqa: E402


def _edit(w, name, args):
    """One named edit of a fact's wire form (a copy)."""
    w = copy.deepcopy(w)
    if name == "as_of":
        w["as_of"] = args[0]
    elif name == "drop_item":
        del w["evidence"][args[0]]
    elif name == "item":
        w["evidence"][args[0]][args[1]] = args[2]
    elif name == "pop_item":
        w["evidence"][args[0]].pop(args[1])
    elif name == "drop_step":
        del w["chain"][args[0]]
    elif name == "swap":
        i = args[0]
        w["chain"][i], w["chain"][i + 1] = w["chain"][i + 1], w["chain"][i]
    elif name == "step":
        w["chain"][args[0]][args[1]] = args[2]
    elif name == "pop_step":
        w["chain"][args[0]].pop(args[1])
    elif name == "drop_basis":
        del w["basis"][args[0]]
    elif name == "clear":
        w[args[0]] = []
    elif name == "status":
        w["status"] = args[0]
    else:
        raise KeyError(name)
    return w


_PACK = {}


def _pack_fact(case_id, key):
    if not _PACK:
        _PACK.update({c.id: c for c in runner.cases()})
    return next(f for f in _PACK[case_id].response["context"]["facts"]
                if isinstance(f, dict) and isinstance(f.get("slot"), dict) and f["slot"].get("key") == key)


def _outcome(w):
    try:
        r = ResolvedFact.from_dict(w)
    except Exception as exc:  # noqa: BLE001 - the class and the rule that refused are the outcome
        return (type(exc).__name__, re.sub(r"\['?reg:[^\]]*\]|'reg:[^']*'", "<ref>", str(exc)))
    return ("ok", r.status.value, r.value.raw if r.value is not None else None)


#: (pack case, slot key, edit, edit args, outcome, the rule). An outcome is ("ok", status, raw) or (exception class, the start of
#: the refusing rule's text with refs shown as <ref>).
_EDITED = [
    ('escaped.relabel.index_fee.ctl=3.4,7=effect|controlling_only', 'index fee', 'step', (0, 'op', 'set'),
     ('ContradictoryFact', "evidence <ref> states a change ('plus'): only a relative cha"),
     "a change that states a sign word ('plus') is only ever a relative change"),
    ('positive.all_statuses', 'monthly fee', 'as_of', ('2023-01-13',),
     ('ok', 'in_force', 'USD 5,600'),
     'a change taking effect on as_of itself is in force'),
    ('positive.all_statuses', 'service credit', 'drop_step', (0,),
     ('ContradictoryFact', 'a deletion basis needs a verified delete change in the chain'),
     'a deletion basis needs the delete step'),
    ('positive.all_statuses', 'monthly fee', 'swap', (0,),
     ('ContradictoryFact', 'the controlling change is the last change applied (after wha'),
     'the chain lists the precedence-ordered changes in applied order'),
    ('conflict.unordered_same_day_in_force', 'monthly fee', 'step', (0, 'op', 'patch'),
     ('ContradictoryFact', 'two changes (patch, set) take effect on 2023-01-13, their or'),
     'an unordered same-day patch and set conflict'),
    ('conflict.unordered_same_day_in_force', 'monthly fee', 'step', (1, 'op', 'patch'),
     ('ContradictoryFact', 'two changes (set, patch) take effect on 2023-01-13, their or'),
     'an unordered same-day set and patch conflict'),
    ('conflict.unordered_same_day_in_force', 'monthly fee', 'pop_item', (2, 'value'),
     ('ContradictoryFact', 'two changes (set, set) take effect on 2023-01-13, their orde'),
     'same-day sets commute only when they state one value'),
    ('conflict.unordered_same_day_in_force', 'monthly fee', 'drop_step', (0,),
     ('ContradictoryFact', '<ref> supersedes <ref>, and neither their dates nor a verifi'),
     'a same-day supersession needs a verified precedence clause on its step'),
    ('positive.lifecycle.revoked_twice', 'support term', 'drop_step', (0,),
     ('ContradictoryFact', 'change <ref> takes effect by as_of and is not in the chain: '),
     'every change in effect by as_of is in the chain'),
    ('positive.all_statuses', 'monthly fee', 'step', (1, 'op', 'relative'),
     ('ContradictoryFact', 'relative change <ref>: its raw form states no sign'),
     "a relative change's raw form states its sign"),
    ('escaped.relabel.index_fee.ctl=3.4,7=effect|controlling_only', 'index fee', 'drop_step', (0,),
     ('ContradictoryFact', 'a relative_change basis needs a verified relative change in '),
     'a relative basis needs the relative step'),
    ('positive.all_statuses', 'monthly fee', 'drop_basis', (0,),
     ('ContradictoryFact', 'two changes (set, set) take effect on 2023-01-13, their orde'),
     'same-day sets of different values need the precedence basis'),
    ('conflict.unordered_same_day_in_force', 'monthly fee', 'pop_item', (5, 'value'),
     ('ContradictoryFact', 'two changes (set, set) take effect on 2023-01-13, their orde'),
     'same-day sets commute only when they state one value'),
    ('positive.all_statuses', 'monthly fee', 'item', (1, 'verification', 'proposed'),
     ('ContradictoryFact', 'a proposed change (<ref>) of the slot keeps its value from b'),
     'a proposed change keeps the value from being current'),
    ('analysis.fact_v1', 'warranty period', 'item', (1, 'effective_from', '2023-02-01'),
     ('ok', 'in_force', '36 months'),
     'a v1 statement dated with its replacement is still replaced'),
    ('escaped.relabel.index_fee.ctl=3.4,7=effect|controlling_only', 'index fee', 'pop_item', (3, 'value'),
     ('ContradictoryFact', 'the in-force value is not what the verified computation give'),
     'a relative change without a delta computes nothing'),
    ('positive.lifecycle.revoked', 'support term', 'pop_item', (1, 'text'),
     ('ContradictoryFact', 'controlling evidence <ref> is not admissible (unverified, un'),
     'a controlling item without its text is not admissible'),
    ('positive.all_statuses', 'cure period', 'item', (0, 'role', 'controlling'),
     ('ContradictoryFact', 'a conditional fact has no evidence labelled as current'),
     'a withheld fact has no controlling evidence'),
    ('positive.confirmed_by_person', 'warranty period', 'drop_item', (3,),
     ('ConfirmationMismatchError', 'chain step <ref> is confirmed by a record its evidence does '),
     'a confirmed chain step whose item is gone is a confirmation mismatch'),
    ('positive.all_statuses', 'cure period', 'drop_item', (0,),
     ('ContradictoryFact', 'alternative cites <ref>, which are not among the evidence'),
     'an alternative cites items of the fact'),
    ('positive.all_statuses', 'monthly fee', 'item', (0, 'verification', 'proposed'),
     ('ok', 'in_force', 'USD 5,600'),
     'a proposed membership item that states nothing leaves the value in force'),
    ('positive.all_statuses', 'monthly fee', 'pop_item', (2, 'signed'),
     ('ContradictoryFact', 'a signing-order precedence clause needs the signing dates of'),
     'a signing-order precedence clause needs both signing dates'),]


@pytest.mark.parametrize("case_id,key,name,args,outcome,rule", _EDITED, ids=[r[5] for r in _EDITED])
def test_one_edit_of_a_pack_fact_meets_its_rule(case_id, key, name, args, outcome, rule):
    got = _outcome(_edit(_pack_fact(case_id, key), name, args))
    if outcome[0] == "ok":
        assert got == outcome, rule
    else:
        assert got[0] == outcome[0] and got[1].startswith(outcome[1]), (rule, got)


# ---------------------------------------------------------------------------------------------- confirmations
from runtime_contracts.graph.resolved import SlotRef, binding_of_item  # noqa: E402


def _confirmed():
    """The pack's person-confirmed warranty fact: item 3 (the controlling change) and its step carry one record."""
    return copy.deepcopy(_pack_fact("positive.confirmed_by_person", "warranty period"))


def _rebind(w, i, record):
    """Bind ``record`` to item ``i`` exactly as a producer would (binding_of_item over the item's content)."""
    item = next(x for x in ResolvedFact.from_dict(_confirmed()).evidence if x.ref == w["evidence"][i]["ref"]) \
        if w["evidence"][i].get("confirmation") else w["evidence"][i]
    record["binding"] = binding_of_item(SlotRef.from_dict(w["slot"]), item, relation=record.get("relation"),
                                        verifier_version=record["verifier_version"], documents=record["documents"])
    return record


def _confirmed_relation(edit):
    w = _confirmed()
    record = copy.deepcopy(w["evidence"][3]["confirmation"])
    edit(record["relation"], w)
    _rebind(w, 3, record)
    w["evidence"][3]["confirmation"] = record
    w["chain"][0]["confirmation"] = record
    return w


def test_a_confirmed_item_applied_by_two_steps_is_a_confirmation_mismatch():
    w = _confirmed()
    w["chain"] = [w["chain"][0], copy.deepcopy(w["chain"][0])]
    assert _outcome(w)[0] == "ConfirmationMismatchError" and "more than one step" in _outcome(w)[1]


def test_a_confirmation_given_at_the_analysis_time_is_current():
    w = _confirmed()
    at = w["analysis"]["analysed_at"]
    w["evidence"][3]["confirmation"]["at"] = at
    w["chain"][0]["confirmation"]["at"] = at
    assert _outcome(w)[0] == "ok"


def test_a_confirmed_relationship_that_takes_effect_on_as_of_needs_its_step():
    w = _confirmed()
    w["chain"], w["as_of"] = [], w["evidence"][3]["effective_from"]
    assert _outcome(w)[0] == "ConfirmationMismatchError" and "applied by no step" in _outcome(w)[1]


@pytest.mark.parametrize("i", [1, 2])
def test_a_confirmed_item_that_no_step_applies_is_confirmed_without_a_relationship(i):
    w = _confirmed()
    record = {k: v for k, v in copy.deepcopy(w["evidence"][3]["confirmation"]).items() if k != "relation"}
    w["evidence"][i]["verification"] = "verified_human"
    w["evidence"][i]["confirmation"] = _rebind(w, i, record)
    assert _outcome(w) == ("ok", "in_force", "36 months")


@pytest.mark.parametrize("edit", [lambda r, w: r.__setitem__("change", w["evidence"][1]["ref"]),
                                  lambda r, w: r.__setitem__("precedence", ""),
                                  lambda r, w: r.__setitem__("target", "")],
                         ids=["another item's change", "an empty precedence", "an empty target"])
def test_a_confirmed_relationship_is_exactly_the_canonical_content_of_that_item_s_step(edit):
    got = _outcome(_confirmed_relation(edit))
    assert got[0] == "ConfirmationMismatchError" and "not exactly a chain step's content for that item" in got[1], got


# ---------------------------------------------------------------------------------------------- conditions
from runtime_contracts.graph.resolved import ConditionState, ContradictoryFact  # noqa: E402


def _met(satisfied=True, state=ConditionState.MET):
    """The warranty fact whose change applies upon a condition, with the condition (and its satisfaction) cited."""
    g = gf.facts()["in_force_later_effective"]
    extra = [gf.item(f"{gf.VARIATION}#k1", ER.CONDITION, FS.NOT_STATED, EK.CONDITION, scope=gf.SCOPE_B)]
    if satisfied:
        extra.append(gf.item(f"{gf.VARIATION}#k2", ER.CONDITION, FS.NOT_STATED, EK.SATISFACTION, scope=gf.SCOPE_B))
    return b.analysed(dataclasses.replace(g, evidence=(*g.evidence, *extra),
                                          chain=(dataclasses.replace(g.chain[0], condition_state=state),)))


def test_a_change_whose_condition_is_met_and_satisfied_is_in_force():
    f = _met()
    assert f.status is FS.IN_FORCE and f.value.raw == "36 months"


@pytest.mark.parametrize("satisfied,state", [(False, ConditionState.MET), (True, ConditionState.NOT_APPLICABLE)],
                         ids=["met without satisfaction", "satisfaction without a met step"])
def test_a_cited_condition_needs_a_met_step_and_its_satisfaction(satisfied, state):
    with pytest.raises(ContradictoryFact, match="cites a condition but no admissible evidence that it was met"):
        _met(satisfied, state)


# ---------------------------------------------------------------------------------------------- labels, membership, supersession
def _gf_item(name, i, **kw):
    g = gf.facts()[name]
    ev = list(g.evidence)
    ev[i] = dataclasses.replace(ev[i], **kw)
    return b.analysed(dataclasses.replace(g, evidence=tuple(ev)))


def test_a_candidate_of_a_withheld_fact_carries_the_fact_s_status():
    with pytest.raises(ContradictoryFact, match="of a conflicted fact cannot be labelled not_stated"):
        _gf_item("conflicted", 1, status=FS.NOT_STATED)


def test_a_register_listing_only_corroborates_family_membership():
    with pytest.raises(ContradictoryFact, match="family membership is not established for 1 contributing instrument"):
        _gf_item("in_force_later_effective", 4, kind=EK.REGISTER_LISTING)


def test_an_undated_superseded_change_is_replaced_only_by_a_dated_or_precedence_ordered_change():
    """A superseded change and its replacement that their dates do not order, and that disagree, conflict."""
    with pytest.raises(ContradictoryFact, match="neither their dates nor a verified precedence clause"):
        _gf_item("deleted", 1, kind=EK.CHANGE)


# ---------------------------------------------------------------------------------------------- precedence clauses (prevails)
def _precedence_wire(rule=None, both=False):
    """The monthly fee fact (two same-day sets, the later-signed one prevailing by the precedence clause)."""
    w = b.base_facts()["in_force_by_precedence"].to_dict()
    p = next(s["precedence"] for s in w["chain"] if s.get("precedence"))
    if both:
        for s in w["chain"]:
            s["precedence"] = p
    if rule is not None:
        next(e for e in w["evidence"] if e.get("prevails"))["prevails"] = rule
    return w


def test_a_clause_on_every_step_still_makes_only_the_later_signed_change_prevail():
    assert _outcome(_precedence_wire())[0] == "ok"
    got = _outcome(_precedence_wire(both=True))
    assert got == ("ContradictoryFact", "the precedence clause makes the other change prevail (a1)")


def test_an_instrument_clause_is_checked_on_every_step_it_orders():
    w = _precedence_wire(both=True)
    first = w["chain"][0]["change"].split("#", 1)[0]
    next(e for e in w["evidence"] if e.get("prevails"))["prevails"] = first
    got = _outcome(w)
    assert got[0] == "ContradictoryFact" and got[1].startswith("the precedence clause makes another instrument prevail"), got


def test_a_v1_clause_without_prevails_never_stops_the_next_clause_from_being_read():
    g = gf.facts()["in_force_by_precedence"]
    p = next(e for e in g.evidence if e.kind is EK.PRECEDENCE_CLAUSE)
    p2 = dataclasses.replace(p, ref=p.ref + "#b", prevails="earlier_signed", signed="2023-01-20")
    signed = {"a": "2022-01-15", "b": "2023-01-02"}
    ev = tuple(dataclasses.replace(e, signed=signed.get(e.source_version[0], "2023-01-20")) for e in g.evidence) + (p2,)
    chain = (dataclasses.replace(g.chain[0], precedence=p.ref), dataclasses.replace(g.chain[1], precedence=p2.ref))
    with pytest.raises(ContradictoryFact, match=r"the precedence clause makes the other change prevail \(a1\)"):
        dataclasses.replace(g, evidence=ev, chain=chain)


# ---------------------------------------------------------------------------------------------- time, labels, status
from runtime_contracts.graph.resolved import Alternative, BasisKind, ResolutionBasis  # noqa: E402


def _gf_item_of(ref, role, status, kind, **kw):
    return gf.item(ref, role, status, kind, scope=gf.SCOPE_B if gf.VARIATION in ref else gf.SCOPE_A, **kw)


def _warranty_with(item):
    g = gf.facts()["in_force_later_effective"]
    return b.analysed(dataclasses.replace(g, evidence=(*g.evidence, item)))


def _statement_controlled(effective_from):
    """The warranty fact controlled by its base clause alone (no chain): 24 months, taking effect on ``effective_from``."""
    g = gf.facts()["in_force_later_effective"]
    ev = [dataclasses.replace(e, role=ER.CONTROLLING, status=FS.IN_FORCE, superseded_by="", effective_from=effective_from)
          if e.ref == f"{gf.MSA}#5.1#a1" else e for e in g.evidence if e.ref != f"{gf.VARIATION}#1#c1"]
    return b.analysed(dataclasses.replace(g, evidence=tuple(ev), chain=(), value=parse_duration("24 months"),
                                          basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),)))


def test_a_controlling_statement_not_yet_in_effect_never_controls():
    assert _statement_controlled("2022-01-15").value.raw == "24 months"
    with pytest.raises(ContradictoryFact, match="takes effect on 2024-06-01, after as_of 2024-01-01"):
        _statement_controlled("2024-06-01")


def test_a_scheduled_item_taking_effect_on_as_of_is_not_scheduled():
    late = _gf_item_of(f"{gf.VARIATION}#9#s", ER.SCHEDULED, FS.NOT_STATED, EK.CLAUSE, value=parse_duration("48 months"),
                       effective_from="2024-01-02")
    assert _warranty_with(late).value.raw == "36 months"
    with pytest.raises(ContradictoryFact, match="takes effect after as_of, or it is applied"):
        _warranty_with(dataclasses.replace(late, effective_from="2024-01-01"))


def test_another_value_that_applies_on_as_of_is_a_stray_value():
    other = _gf_item_of(f"{gf.VARIATION}#9#s", ER.CONTEXT, FS.NOT_STATED, EK.CLAUSE, value=parse_duration("48 months"),
                        effective_from="2024-01-02")
    assert _warranty_with(other).value.raw == "36 months"
    with pytest.raises(ContradictoryFact, match="states another value that applies by as_of"):
        _warranty_with(dataclasses.replace(other, effective_from="2024-01-01"))


def test_every_line_of_an_incomplete_fact_is_labelled_incomplete():
    g = gf.facts()["incomplete"]
    extra = _gf_item_of(f"{gf.VARIATION}#11#passage", ER.CONTEXT, FS.NOT_STATED, EK.PASSAGE)
    with pytest.raises(ContradictoryFact, match="every line of an incomplete fact is labelled incomplete"):
        b.analysed(dataclasses.replace(g, evidence=(*g.evidence, extra)))


def test_a_valueless_alternative_is_dated_by_an_item_it_cites():
    c = gf.facts()["conditional"]
    i = next(k for k, e in enumerate(c.evidence) if e.ref == f"{gf.VARIATION}#2#c1#e")
    ev = tuple(dataclasses.replace(e, effective_from="2023-03-01") if k == i else e for k, e in enumerate(c.evidence))
    f = b.analysed(dataclasses.replace(c, evidence=ev, alternatives=(
        *c.alternatives, Alternative((c.evidence[i].ref,), BasisKind.CONDITION_MET, None, "2023-03-01"))))
    assert f.status is FS.CONDITIONAL


def test_a_deleted_fact_s_basis_is_a_deletion_or_a_revocation():
    d = gf.facts()["deleted"]
    with pytest.raises(ContradictoryFact, match="a deleted fact's basis is a deletion or a revocation"):
        b.analysed(dataclasses.replace(d, basis=(ResolutionBasis(BasisKind.SOLE_STATEMENT),)))


def test_a_not_stated_fact_has_no_candidate():
    n = gf.facts()["not_stated"]
    with pytest.raises(ContradictoryFact, match="a not_stated fact has no parsed statement, change or candidate"):
        b.analysed(dataclasses.replace(n, alternatives=(Alternative((n.evidence[0].ref,), BasisKind.NO_STATEMENT, None),)))


# ---------------------------------------------------------------------------------------------- condition wording (S6)
from runtime_contracts.graph import Extractor  # noqa: E402
from runtime_contracts.graph.models import EvidenceSpan  # noqa: E402
from runtime_contracts.graph.resolved import EvidenceText  # noqa: E402

_WORDING = ", subject to the Customer's consent"


def _with_text(e, text):
    """``e`` bound to ``text`` as build.bind binds an item (its own offset, digit-free extractor version, signing date)."""
    if not e.signed:
        from golden.conformance.lifecycle import HEADINGS as LH
        m = re.search(r"(?:dated|made on|as at) (\d{4}-\d{2}-\d{2})", {**b.HEADINGS, **LH}.get(e.source_version, ""))
        if m:
            e = dataclasses.replace(e, signed=m.group(1))
    start = b._offset(e.source_version, text)
    x = e.extractor
    return dataclasses.replace(e, span=EvidenceSpan.of_quote("lines-" + gf.letters(e.span.locator), text),
                               text=EvidenceText(start, start + len(text), text),
                               extractor=Extractor(x.kind, x.id, "v-" + gf.letters(x.version)))


def _worded(name, change, condition=False, satisfaction=False, extra=()):
    """Fact ``name`` whose change ``change`` (if any) states a condition in its text; its step is met when a condition or a
    satisfaction is cited."""
    g = gf.facts()[name]
    ev = [_with_text(e, e.value.raw + _WORDING) if e.ref == change else e for e in g.evidence]
    if condition:
        ev.append(_gf_item_of(f"{gf.VARIATION}#k1", ER.CONDITION, FS.NOT_STATED, EK.CONDITION))
    if satisfaction:
        ev.append(_gf_item_of(f"{gf.VARIATION}#k2", ER.CONDITION, FS.NOT_STATED, EK.SATISFACTION))
    met = condition or satisfaction
    chain = tuple(dataclasses.replace(s, condition_state=ConditionState.MET) if met and s.change == (change or g.chain[-1].change)
                  else s for s in g.chain)
    return b.analysed(dataclasses.replace(g, evidence=(*ev, *extra), chain=chain))


_W_CHANGE = f"{gf.VARIATION}#1#c1"


def test_conditional_wording_stands_when_its_condition_is_known_to_be_met():
    assert _worded("in_force_later_effective", _W_CHANGE, condition=True, satisfaction=True).value.raw == "36 months"
    # one step met, the other not conditional at all
    assert _worded("in_force_by_precedence", gf.SUPP_5600, condition=True, satisfaction=True).value.raw == "USD 5,600"


@pytest.mark.parametrize("satisfaction", [False, True], ids=["nothing cited", "a satisfaction but no condition"])
def test_conditional_wording_without_a_cited_condition_known_to_be_met_is_unresolved(satisfaction):
    with pytest.raises(ContradictoryFact, match="states a condition and the fact has no condition known to be met"):
        _worded("in_force_later_effective", _W_CHANGE, satisfaction=satisfaction)


def test_a_scheduled_item_s_wording_is_not_read_but_every_other_item_s_is():
    scheduled = _gf_item_of(f"{gf.REGISTER}#s9", ER.SCHEDULED, FS.NOT_STATED, EK.CLAUSE, value=parse_duration("48 months"),
                            effective_from="2024-06-01")
    assert _worded("in_force_later_effective", None,
                   extra=(_with_text(scheduled, "48 months" + _WORDING),)).value.raw == "36 months"
    with pytest.raises(ContradictoryFact, match="states a condition and the fact has no condition known to be met"):
        _worded("in_force_later_effective", _W_CHANGE, extra=(scheduled,))


def test_a_step_s_precedence_orders_only_through_a_precedence_basis():
    """Without its precedence basis, a step's precedence clause orders nothing: two same-day sets of different values conflict."""
    w = _edit(_edit(_pack_fact("positive.all_statuses", "monthly fee"), "drop_basis", (0,)), "swap", (0,))
    got = _outcome(w)
    assert got[0] == "ContradictoryFact" and got[1].startswith("two changes (set, set) take effect on 2023-01-13"), got


# ---------------------------------------------------------------------------------------------- computed values and kinds
from runtime_contracts.graph.resolved import Derivation, apply_relative  # noqa: E402
from runtime_contracts.graph.typed_value import parse_money, parse_percent  # noqa: E402

_FEE_SLOT = SlotRef(gf.FAMILY, "Index Fee", "Index Fee")
_FEE_BASE, _FEE_CH, _FEE_CH2 = f"{gf.MSA}#3.4#a1", f"{gf.VARIATION}#7#c1", f"{gf.VARIATION}#8#c1"
_PLUS_10 = TypedValue.from_dict({**parse_percent("10%").to_dict(), "raw": "plus 10%"})


def _derived_fee(extra=(), raw=None):
    """The pack's derived figure: USD 9,000 raised by a verified 10% relative change (USD 9900), as semantic.derived_response
    builds it."""
    v = apply_relative(parse_money("USD 9,000"), _PLUS_10)
    if raw:
        v = TypedValue.from_dict({**v.to_dict(), "raw": raw})
    f = gf._fact(_FEE_SLOT, FS.IN_FORCE, [
        _gf_item_of(_FEE_BASE, ER.SUPERSEDED, FS.SUPERSEDED, EK.CLAUSE, value=parse_money("USD 9,000"), superseded_by=_FEE_CH),
        _gf_item_of(_FEE_CH, ER.CONTROLLING, FS.IN_FORCE, EK.CHANGE, value=_PLUS_10, effective_from="2023-02-01"),
        *gf.membership(), *extra],
        value=v, chain=(ChainStep(_FEE_CH, "relative", VS.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B), "2023-02-01"),),
        basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))
    return b.analysed(dataclasses.replace(f, derivation=Derivation("relative/v1", (_FEE_BASE, _FEE_CH), v)))


def _replaced_delta(extra=()):
    """The fee raised by 10%, a change a later set of USD 12,000 replaced before it was applied (not in the chain)."""
    f = gf._fact(_FEE_SLOT, FS.IN_FORCE, [
        _gf_item_of(_FEE_BASE, ER.SUPERSEDED, FS.SUPERSEDED, EK.CLAUSE, value=parse_money("USD 9,000"), superseded_by=_FEE_CH2),
        _gf_item_of(_FEE_CH, ER.SUPERSEDED, FS.SUPERSEDED, EK.CHANGE, value=_PLUS_10, effective_from="2023-02-01",
                    superseded_by=_FEE_CH2),
        _gf_item_of(_FEE_CH2, ER.CONTROLLING, FS.IN_FORCE, EK.CHANGE, value=parse_money("USD 12,000"),
                    effective_from="2023-03-01"),
        *gf.membership(), *extra],
        value=parse_money("USD 12,000"),
        chain=(ChainStep(_FEE_CH2, "set", VS.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B), "2023-03-01"),),
        basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))
    return b.analysed(f)


def test_a_computed_value_s_raw_form_is_its_computed_form_or_strictly_parsed_text():
    assert _derived_fee().value.raw == "USD 9900"
    for raw in ("USD 9900 only", "nine thousand nine hundred US dollars"):
        with pytest.raises(ContradictoryFact, match="a computed value's raw form is the fixed computed form"):
            _derived_fee(raw=raw)


def test_besides_the_computing_change_every_controlling_item_restates_the_computed_value():
    def clause(raw):
        return _gf_item_of(f"{gf.VARIATION}#8#a1", ER.CONTROLLING, FS.IN_FORCE, EK.CLAUSE, value=parse_money(raw))
    assert _derived_fee(extra=(clause("USD 9,900"),)).value.raw == "USD 9900"
    with pytest.raises(ContradictoryFact, match="besides the computing change, controlling evidence only restates"):
        _derived_fee(extra=(clause("USD 9,000"),))


def test_a_replaced_relative_change_keeps_its_percent_delta_and_nothing_else_changes_kind():
    assert _replaced_delta().value.raw == "USD 12,000"
    later = _gf_item_of(f"{gf.VARIATION}#9#a1", ER.SUPERSEDED, FS.SUPERSEDED, EK.CLAUSE, value=parse_percent("9%"),
                        superseded_by=_FEE_CH2)
    with pytest.raises(ContradictoryFact, match="states a percent for a slot whose value is a money"):
        _replaced_delta(extra=(later,))
    earlier = _gf_item_of(f"{gf.MSA}#3.3#a1", ER.SUPERSEDED, FS.SUPERSEDED, EK.CLAUSE, value=parse_percent("9%"),
                          superseded_by=_FEE_CH)
    with pytest.raises(ContradictoryFact, match="states a percent for a slot whose value is a money"):
        _derived_fee(extra=(earlier,))


# ---------------------------------------------------------------------------------------------- a relative change's text
def _fee_with_text(text):
    """The derived fee whose relative change is bound to ``text``."""
    v = apply_relative(parse_money("USD 9,000"), _PLUS_10)
    change = _with_text(_gf_item_of(_FEE_CH, ER.CONTROLLING, FS.IN_FORCE, EK.CHANGE, value=_PLUS_10,
                                    effective_from="2023-02-01"), text)
    f = gf._fact(_FEE_SLOT, FS.IN_FORCE, [
        _gf_item_of(_FEE_BASE, ER.SUPERSEDED, FS.SUPERSEDED, EK.CLAUSE, value=parse_money("USD 9,000"), superseded_by=_FEE_CH),
        change, *gf.membership()],
        value=v, chain=(ChainStep(_FEE_CH, "relative", VS.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B), "2023-02-01"),),
        basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))
    return b.analysed(dataclasses.replace(f, derivation=Derivation("relative/v1", (_FEE_BASE, _FEE_CH), v)))


def _fee_raised_twice(text):
    """USD 9,000 raised by 10%, then by 5% (USD 10395); the second change is bound to ``text``."""
    plus5 = TypedValue.from_dict({**parse_percent("5%").to_dict(), "raw": "plus 5%"})
    v = apply_relative(apply_relative(parse_money("USD 9,000"), _PLUS_10), plus5)
    first = _gf_item_of(_FEE_CH, ER.SUPERSEDED, FS.SUPERSEDED, EK.CHANGE, value=_PLUS_10, effective_from="2023-02-01",
                        superseded_by=_FEE_CH2)
    second = _with_text(_gf_item_of(_FEE_CH2, ER.CONTROLLING, FS.IN_FORCE, EK.CHANGE, value=plus5,
                                    effective_from="2023-03-01"), text)
    f = gf._fact(_FEE_SLOT, FS.IN_FORCE, [
        _gf_item_of(_FEE_BASE, ER.SUPERSEDED, FS.SUPERSEDED, EK.CLAUSE, value=parse_money("USD 9,000"), superseded_by=_FEE_CH),
        first, second, *gf.membership()],
        value=v, chain=(ChainStep(_FEE_CH, "relative", VS.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B), "2023-02-01"),
                        ChainStep(_FEE_CH2, "relative", VS.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B), "2023-03-01")),
        basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))
    return b.analysed(dataclasses.replace(f, derivation=Derivation("relative/v1", (_FEE_BASE, _FEE_CH, _FEE_CH2), v)))


def test_a_relative_change_s_text_fixes_its_direction():
    assert _fee_with_text("[7#c1] plus 10%").value.raw == "USD 9900"
    with pytest.raises(ContradictoryFact, match="its sign is not the direction its text states"):
        _fee_with_text("The fee is reduced by plus 10%.")
    with pytest.raises(ContradictoryFact, match="its text states both directions"):
        _fee_with_text("The fee is increased by plus 10%, a reduction for nobody.")


def test_a_computed_value_s_controlling_text_may_state_the_change():
    """The b1 rule (a controlling text stating a change of the value, not the value) is for stated values only."""
    with pytest.raises(ContradictoryFact, match="its sign is not the direction"):
        _fee_with_text("The fee is reduced by plus 10%.")
    assert _fee_with_text("The fee is increased by plus 10%.").value.raw == "USD 9900"


def test_a_relative_figure_that_appears_twice_is_ambiguous():
    with pytest.raises(ContradictoryFact, match="its figure appears more than once in its text"):
        _fee_with_text("The fee rises plus 10%, that is 10% more.")


def test_every_relative_change_of_the_chain_has_its_text_read():
    assert _fee_raised_twice("The fee rises plus 5%.").value.raw == "USD 10395"
    with pytest.raises(ContradictoryFact, match="its sign is not the direction its text states"):
        _fee_raised_twice("The fee is reduced by plus 5%.")


# ---------------------------------------------------------------------------------------------- supersession and chain completeness
_M36, _M48 = parse_duration("36 months"), parse_duration("48 months")


def _warranty(*extra, change_text=None):
    g = gf.facts()["in_force_later_effective"]
    ev = [_with_text(e, change_text) if change_text and e.ref == _W_CHANGE else e for e in g.evidence]
    return b.analysed(dataclasses.replace(g, evidence=(*ev, *extra)))


def _other(ref, role, kind, eff, value=None, text=None, **kw):
    e = _gf_item_of(ref, role, FS.SUPERSEDED if role is ER.SUPERSEDED else FS.NOT_STATED, kind, value=value,
                    effective_from=eff, **kw)
    return _with_text(e, text) if text else e


def test_a_controlling_text_stating_a_signed_adjustment_states_a_change_not_the_value():
    with pytest.raises(ContradictoryFact, match="states a change of the value, not the value"):
        _warranty(change_text="[1#c1] 36 months adjustment (increased)")


@pytest.mark.parametrize("role,kind,text", [(ER.CONTEXT, EK.CLAUSE, "The warranty runs 48 months."),
                                            (ER.EFFECT, EK.EFFECT, "This takes effect for 48 months.")],
                         ids=["unparsed statement (N2)", "figure in an effect (N3)"])
def test_an_unread_figure_that_applies_on_as_of_leaves_the_fact_unresolved(role, kind, text):
    assert _warranty(_other(f"{gf.VARIATION}#9#x", role, kind, "2024-01-02", text=text)).value.raw == "36 months"
    with pytest.raises(ContradictoryFact, match="the fact is unresolved"):
        _warranty(_other(f"{gf.VARIATION}#9#x", role, kind, "2024-01-01", text=text))


def test_a_statement_replaced_by_a_restatement_that_controls_is_replaced():
    r = _other(f"{gf.VARIATION}#8#r", ER.CONTROLLING, EK.RESTATEMENT, "", value=_M36)
    r = dataclasses.replace(r, status=FS.IN_FORCE)
    old = _other(f"{gf.MSA}#9#a9", ER.SUPERSEDED, EK.CLAUSE, "", value=_M48, superseded_by=r.ref)
    assert _warranty(r, old).value.raw == "36 months"


def test_a_change_in_effect_on_as_of_is_in_the_chain():
    with pytest.raises(ContradictoryFact, match="takes effect by as_of and is not in the chain"):
        _warranty(_other(f"{gf.VARIATION}#9#c9", ER.CONTEXT, EK.CHANGE, "2024-01-01", value=_M36))


def test_every_change_in_effect_is_checked_whatever_comes_before_it():
    later = _other(f"{gf.MSA}#9#c9", ER.CONTEXT, EK.CHANGE, "2024-06-01", value=_M48)
    restating = _other(f"{gf.MSA}#9#a9", ER.CONTEXT, EK.CLAUSE, "2023-06-01", value=_M36,
                       text="The warranty is amended to 36 months.")
    missing = _other(f"{gf.VARIATION}#9#c9", ER.CONTEXT, EK.CHANGE, "2023-06-01", value=_M36)
    assert _warranty(restating).value.raw == "36 months"           # a statement restating the in-force value (N5)
    for before in (later, restating):
        with pytest.raises(ContradictoryFact, match="takes effect by as_of and is not in the chain"):
            _warranty(before, missing)


# ---------------------------------------------------------------------------------------------- setref
_REF = f"{gf.VARIATION}#7#r"


def _setref(*extra, ref_kind=EK.CHANGE):
    """The warranty set by reference: its change reads another slot's 48 months (a reference item; no multiplier)."""
    g = gf.facts()["in_force_later_effective"]
    ev = [dataclasses.replace(e, value=None) if e.ref == _W_CHANGE else e for e in g.evidence]
    ev.append(_gf_item_of(_REF, ER.REFERENCE, FS.NOT_STATED, ref_kind, value=_M48, effective_from="2023-02-01"))
    return b.analysed(dataclasses.replace(
        g, evidence=(*ev, *extra), value=_M48, chain=(dataclasses.replace(g.chain[0], op="setref"),),
        basis=(ResolutionBasis(BasisKind.SETREF),), derivation=Derivation("setref/v1", (_REF, _W_CHANGE), _M48)))


def test_a_setref_value_is_the_referenced_value_and_its_reference_is_no_missing_change():
    assert _setref().value.raw == "48 months"
    assert _setref(ref_kind=EK.CLAUSE).value.raw == "48 months"


@pytest.mark.parametrize("ref", [f"{gf.MSA}#9#c9", f"{gf.VARIATION}#9#c9"], ids=["before the reference", "after it"])
def test_a_setref_fact_still_needs_every_other_change_in_its_chain(ref):
    with pytest.raises(ContradictoryFact, match="takes effect by as_of and is not in the chain"):
        _setref(_other(ref, ER.CONTEXT, EK.CHANGE, "2023-06-01", value=_M48))


def test_a_setref_fact_still_refuses_a_stray_value():
    with pytest.raises(ContradictoryFact, match="states another value that applies by as_of"):
        _setref(_other(f"{gf.MSA}#9#a9", ER.CONTEXT, EK.CLAUSE, "2023-06-01", value=_M36))


# ---------------------------------------------------------------------------------------------- signing order and signed slots
def test_a_credit_is_a_relative_change_of_a_signed_slot_only():
    def fee(signed):
        credit = TypedValue.percent("-10", raw="a credit of 10%")
        v = apply_relative(parse_money("USD 9,000"), credit)
        change = _with_text(_gf_item_of(_FEE_CH, ER.CONTROLLING, FS.IN_FORCE, EK.CHANGE, value=credit,
                                        effective_from="2023-02-01"), "[7#c1] a credit of 10%")
        f = gf._fact(dataclasses.replace(_FEE_SLOT, signed=signed), FS.IN_FORCE, [
            _gf_item_of(_FEE_BASE, ER.SUPERSEDED, FS.SUPERSEDED, EK.CLAUSE, value=parse_money("USD 9,000"),
                        superseded_by=_FEE_CH), change, *gf.membership()],
            value=v, chain=(ChainStep(_FEE_CH, "relative", VS.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B), "2023-02-01"),),
            basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))
        return b.analysed(dataclasses.replace(f, derivation=Derivation("relative/v1", (_FEE_BASE, _FEE_CH), v)))
    assert fee(True).value.raw == "USD 8100"
    with pytest.raises(ContradictoryFact, match="a credit is a value of a signed slot only"):
        fee(False)


def test_a_change_taking_effect_on_as_of_is_ordered_by_signing_date():
    w = b.base_facts()["in_force_by_precedence"].to_dict()
    w["as_of"] = "2023-01-13"
    for e in w["evidence"]:
        if e["ref"] == gf.CO_13600:
            e["effective_from"], e["signed"] = "2023-01-01", "2023-01-02"
    for s in w["chain"]:
        if s["change"] == gf.CO_13600:
            s["effective_from"] = "2023-01-01"
    got = _outcome(w)
    assert got[0] == "SigningOrderIncomplete" and "take effect on different dates" in got[1], got


def test_a_change_replaced_by_a_statement_outside_the_chain_is_a_missing_change():
    """A change in effect is applied (a step of the chain) or replaced by a change of the chain; a controlling restatement that
    no step applies does not account for it."""
    r = dataclasses.replace(_other(f"{gf.VARIATION}#8#r", ER.CONTROLLING, EK.RESTATEMENT, "", value=_M36), status=FS.IN_FORCE)
    e = _other(f"{gf.MSA}#9#c9", ER.SUPERSEDED, EK.CHANGE, "2022-06-01", value=_M36, superseded_by=r.ref)
    with pytest.raises(ContradictoryFact, match="takes effect by as_of and is not in the chain"):
        _warranty(r, e)


def test_a_valueless_change_replaced_on_the_same_day_by_a_value_needs_a_precedence_clause():
    e = _other(f"{gf.MSA}#9#c9", ER.SUPERSEDED, EK.CHANGE, "2023-02-01", superseded_by=_W_CHANGE)
    with pytest.raises(ContradictoryFact, match="neither their dates nor a verified precedence clause"):
        _warranty(e)
