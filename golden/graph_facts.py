"""Language-neutral golden vectors for the contract-facts additions to the graph contracts.

Covers ``TypedValue`` (``aos.typed-value/v1``) normalisation and equality, ``Node.value`` identity, the snapshot
with valued nodes, the ``x-contracts`` vocabulary, node types and edge rules, membership evidence, reader scopes,
cross-scope relations, ``ResolvedFact`` (``aos.resolved-fact/v1``) for every status, ``ResolvedContext``
(``aos.resolved-context/v1``) and the rendering table. All data is synthetic. ``golden/graph.json`` is not
touched: a node without a value keeps the id pinned there.

Regenerate with ``python -m golden.graph_facts``. Released vectors are never rewritten.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
from typing import Any, Dict, List

from runtime_contracts import canonical
from runtime_contracts.graph import (Completeness, CoverageRecord, CoverageStatus, Edge, EvidenceSpan, Extractor,
                                     ExtractorKind, Node, Provenance, ScopeRef, Vocabulary, compute_snapshot_id)
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.resolved import (RENDERING, Alternative, BasisKind, ChainStep, ConditionState,
                                              EvidenceItem, EvidenceKind, EvidenceRole, FactStatus, LineAnnotation,
                                              Passage, ResolutionBasis, ResolvedContext, ResolvedFact, SlotRef,
                                              Uncertainty, VerificationState)
from runtime_contracts.graph.typed_value import (TypedValue, compare, parse_duration, parse_money,
                                                 parse_percent)

HERE = pathlib.Path(__file__).parent
PATH = HERE / "graph_facts.json"

T0 = "2026-01-01T00:00:00Z"
AS_OF = "2024-01-01"
SCOPE_A = ScopeRef("tenant-1", "session_document", "registration-1")   # the base agreement's folder
SCOPE_B = ScopeRef("tenant-1", "session_document", "registration-2")   # an amendment registered elsewhere
SCOPE_C = ScopeRef("tenant-1", "session_document", "registration-3")   # a folder this reader may not read
READER = xc.ReaderScope((SCOPE_A, SCOPE_B))
SHA_MSA, SHA_VAR, SHA_LETTER, SHA_REG = ("a" * 64), ("b" * 64), ("c" * 64), ("d" * 64)
MSA = xc.instrument_ref("registration-1", "contracts/master-services-agreement.txt", SHA_MSA)
VARIATION = xc.instrument_ref("registration-2", "variation-second.txt", SHA_VAR)
LETTER = xc.instrument_ref("registration-1", "contracts/order-of-precedence-letter.txt", SHA_LETTER)
REGISTER = xc.instrument_ref("registration-1", "contracts/contract-register.txt", SHA_REG)
FAMILY = xc.family_ref(MSA, ["Alpha Services Ltd", "Beta Holdings plc"], "2022-01-15")
RULES = Extractor(ExtractorKind.RULE, "contract-rules", "1")
SNAPSHOT = "rcv1:" + "5" * 64


def _q(text: str) -> EvidenceSpan:
    return EvidenceSpan.of_quote("lines", text)


def item(ref: str, role: Any, status: Any, kind: Any, *, scope: ScopeRef = SCOPE_A, quote: str = "",
         value: Any = None, effective_from: str = "", superseded_by: str = "",
         verification: Any = VerificationState.VERIFIED_RULE, extractor: Extractor = RULES) -> EvidenceItem:
    reg, _path, sha = xc.parse_instrument_ref(ref.split("#", 1)[0]) if ref.startswith("reg:") else (
        scope.subject, "", SHA_MSA)
    span = EvidenceSpan(f"{ref.split('#', 1)[-1]}", canonical.content_hash({"quote": quote or ref}))
    return EvidenceItem(ref, role, status, kind, scope, reg, sha, "rcv1:" + sha, span, extractor, verification,
                        value, effective_from, superseded_by)


def letters(text: str) -> str:
    """A digit-free name for ``text`` (a locator or reference a v2 object shows as free text): its hash in the letters a-p."""
    return "".join("abcdefghijklmnop"[int(c, 16)] for c in hashlib.sha256(text.encode("utf-8")).hexdigest()[:16])


def bind(f: ResolvedFact) -> ResolvedFact:
    """``f`` with every evidence item bound to a synthetic controlling text (``EvidenceText``): the text states the item's
    value raw form, and the span's quote hash digests it. Locators get digit-free names and gaps lose their figures (the strict
    free-text rule of v2), and so do extractor ids and versions. A ``v2`` fact binds every item; the ``v1`` vectors stay as
    released."""
    import dataclasses
    from runtime_contracts.graph.resolved import EvidenceText, free_text_problem, strip_figures
    out = []
    for e in f.evidence:
        if e.text is not None:
            out.append(e)
            continue
        loc = "lines-" + letters(e.span.locator)
        text = f"[{e.span.locator}] " + (e.value.raw if e.value is not None else e.ref)
        if f.status.value == "deleted" and e.role.value == "controlling":
            text += " is deleted"
        ex = e.extractor
        if e.kind.value == "precedence_clause" and not e.prevails:
            # "the Supplemental Agreement prevails over any Change Order": the variation's instrument prevails
            e = dataclasses.replace(e, prevails=VARIATION)
        out.append(dataclasses.replace(e, span=EvidenceSpan.of_quote(loc, text), text=EvidenceText(100, 100 + len(text), text),
                                       extractor=Extractor(ex.kind, ex.id if not free_text_problem(ex.id) else
                                                           "x-" + letters(ex.id), "v-" + letters(ex.version))))
    return dataclasses.replace(f, evidence=tuple(out), gaps=tuple(strip_figures(g) for g in f.gaps))


def complete() -> Completeness:
    return Completeness((CoverageRecord("registration-1", SHA_MSA, xc.CHANGES, CoverageStatus.COMPLETE),
                         CoverageRecord("registration-2", SHA_VAR, xc.CHANGES, CoverageStatus.COMPLETE)), True)


def partial() -> Completeness:
    return Completeness((CoverageRecord("registration-1", SHA_MSA, xc.CHANGES, CoverageStatus.COMPLETE),
                         CoverageRecord("registration-2", SHA_VAR, xc.CHANGES, CoverageStatus.PARTIAL)), True)


WARRANTY = SlotRef(FAMILY, "Warranty Period", "Warranty Period", "Warranty Period")
FEE = SlotRef(FAMILY, "Monthly Fee", "Monthly Fee")
CURE = SlotRef(FAMILY, "Cure Period", "Cure Period", "Cure Period")
NOTICE = SlotRef(FAMILY, "Notice Period", "Notice Period")
SERVICE_CREDIT = SlotRef(FAMILY, "Service Credit", "Service Credit")
DISCOUNT = SlotRef(FAMILY, "Volume Discount", "Volume Discount")
INTEREST = SlotRef(FAMILY, "Late Payment Interest", "Late Payment Interest")
ESCROW = SlotRef(FAMILY, "Escrow Deposit", "Escrow Deposit")

BASE_24 = f"{MSA}#5.1#a1"
VAR_36 = f"{VARIATION}#1#c1"
FEE_ORIG = f"{MSA}#3.1#a1"
FEE_FORM = f"{MSA}#order-form#a1"
CO_13600 = f"{MSA}#co1-1#c1"
SUPP_5600 = f"{VARIATION}#2#c1"
PRECEDENCE = f"{LETTER}#p"
MEMBER_RECITAL = f"{VARIATION}#recital"
MEMBER_REGISTER = f"{REGISTER}#row-7"
MEMBER_TITLE = f"{MSA}#title"


def membership() -> List[EvidenceItem]:
    """Membership evidence: the Variation's recital, a register listing of it (corroborates only) and the MSA's own
    title (each contributing instrument establishes its own membership)."""
    return [item(MEMBER_RECITAL, EvidenceRole.MEMBERSHIP, FactStatus.NOT_STATED, EvidenceKind.RECITAL, scope=SCOPE_B,
                 quote="supplemental to the Master Services Agreement dated 15 January 2022"),
            item(MEMBER_REGISTER, EvidenceRole.MEMBERSHIP, FactStatus.NOT_STATED, EvidenceKind.REGISTER_LISTING,
                 quote="7 | Variation (Second) | 2023-01-02"),
            item(MEMBER_TITLE, EvidenceRole.MEMBERSHIP, FactStatus.NOT_STATED, EvidenceKind.HEADING,
                 quote="MASTER SERVICES AGREEMENT between Alpha Services Ltd and Beta Holdings plc")]


def _fact(slot: SlotRef, status: Any, evidence: List[EvidenceItem], **kw: Any) -> ResolvedFact:
    kw.setdefault("completeness", complete())
    return ResolvedFact(slot, AS_OF, status, tuple(evidence), kw.pop("completeness"), SNAPSHOT, READER, **kw)


def facts() -> Dict[str, ResolvedFact]:
    m36, m24 = parse_duration("36 months"), parse_duration("24 months")
    usd13600, usd5600 = parse_money("USD 13,600"), parse_money("USD 5,600")
    out: Dict[str, ResolvedFact] = {}
    # in force: a later-effective change from another folder replaces the base clause
    out["in_force_later_effective"] = _fact(WARRANTY, FactStatus.IN_FORCE, [
        item(BASE_24, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE, value=m24,
             superseded_by=VAR_36, effective_from="2022-01-15"),
        item(VAR_36, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=SCOPE_B, value=m36,
             effective_from="2023-02-01"),
        *membership()],
        value=m36, chain=(ChainStep(VAR_36, "set", VerificationState.VERIFIED_RULE, (SCOPE_A, SCOPE_B),
                                    "2023-02-01"),),
        basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))
    # in force: two same-day changes, ordered by a verified order-of-precedence letter
    two_changes = [
        item(FEE_ORIG, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
             value=parse_money("USD 9,000"), superseded_by=SUPP_5600),
        item(FEE_FORM, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.RESTATEMENT,
             value=parse_money("9000 USD"), superseded_by=SUPP_5600),
        item(CO_13600, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CHANGE, value=usd13600,
             superseded_by=SUPP_5600, effective_from="2023-01-13"),
        item(SUPP_5600, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=SCOPE_B,
             value=usd5600, effective_from="2023-01-13"),
        item(PRECEDENCE, EvidenceRole.PRECEDENCE, FactStatus.NOT_STATED, EvidenceKind.PRECEDENCE_CLAUSE,
             quote="the Supplemental Agreement prevails over any Change Order"),
        *membership(),
    ]
    out["in_force_by_precedence"] = _fact(FEE, FactStatus.IN_FORCE, two_changes, value=usd5600, chain=(
        ChainStep(CO_13600, "set", VerificationState.VERIFIED_RULE, (SCOPE_A,), "2023-01-13"),
        ChainStep(SUPP_5600, "set", VerificationState.VERIFIED_RULE, (SCOPE_A, SCOPE_B), "2023-01-13",
                  precedence=PRECEDENCE)),
        basis=(ResolutionBasis(BasisKind.PRECEDENCE_CLAUSE, PRECEDENCE),))
    # conflicted: the same two changes with no precedence clause
    out["conflicted"] = _fact(FEE, FactStatus.CONFLICTED, [
        item(FEE_ORIG, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
             value=parse_money("USD 9,000"), superseded_by=CO_13600),
        item(CO_13600, EvidenceRole.CANDIDATE, FactStatus.CONFLICTED, EvidenceKind.CHANGE, value=usd13600,
             effective_from="2023-01-13"),
        item(SUPP_5600, EvidenceRole.CANDIDATE, FactStatus.CONFLICTED, EvidenceKind.CHANGE, scope=SCOPE_B,
             value=usd5600, effective_from="2023-01-13")],
        chain=(ChainStep(CO_13600, "set", VerificationState.VERIFIED_RULE, (SCOPE_A,), "2023-01-13"),
               ChainStep(SUPP_5600, "set", VerificationState.VERIFIED_RULE, (SCOPE_A, SCOPE_B), "2023-01-13")),
        basis=(ResolutionBasis(BasisKind.SAME_DAY_CONFLICT),),
        alternatives=(Alternative((CO_13600,), BasisKind.SAME_DAY_CONFLICT, usd13600, "2023-01-13"),
                      Alternative((SUPP_5600,), BasisKind.SAME_DAY_CONFLICT, usd5600, "2023-01-13")),
        uncertainty=(Uncertainty.CONFLICTING_CHANGES,))
    # conditional: a change 45 days after a notice nobody says was given
    cond = f"{VARIATION}#k1"
    after = f"{VARIATION}#2#c1#e"
    out["conditional"] = _fact(CURE, FactStatus.CONDITIONAL, [
        item(f"{MSA}#14.2#a1", EvidenceRole.CANDIDATE, FactStatus.CONDITIONAL, EvidenceKind.DEFINITION,
             value=parse_duration("60 days")),
        item(f"{VARIATION}#3#c1", EvidenceRole.CANDIDATE, FactStatus.CONDITIONAL, EvidenceKind.CHANGE,
             scope=SCOPE_B, value=parse_duration("15 days")),
        item(cond, EvidenceRole.CONDITION, FactStatus.CONDITIONAL, EvidenceKind.CONDITION, scope=SCOPE_B,
             quote="upon the Customer's Consent Notice"),
        item(after, EvidenceRole.EFFECT, FactStatus.CONDITIONAL, EvidenceKind.EFFECT, scope=SCOPE_B,
             value=parse_duration("45 days"))],
        chain=(ChainStep(f"{VARIATION}#3#c1", "set", VerificationState.VERIFIED_RULE, (SCOPE_A, SCOPE_B),
                         condition_state=ConditionState.UNKNOWN),),
        basis=(ResolutionBasis(BasisKind.CONDITION_UNKNOWN, cond),),
        alternatives=(Alternative((f"{MSA}#14.2#a1",), BasisKind.CONDITION_UNMET, parse_duration("60 days")),
                      Alternative((f"{VARIATION}#3#c1",), BasisKind.CONDITION_MET, parse_duration("15 days"))),
        uncertainty=(Uncertainty.CONDITION_STATE_UNKNOWN,))
    # unresolved: a model-proposed change the verifier has not passed
    proposed = Extractor(ExtractorKind.MODEL, "change-proposer", "1")
    out["unresolved_proposed"] = _fact(NOTICE, FactStatus.UNRESOLVED, [
        item(f"{MSA}#9.1#a1", EvidenceRole.CANDIDATE, FactStatus.UNRESOLVED, EvidenceKind.CLAUSE,
             value=parse_duration("90 days")),
        item(f"{VARIATION}#4#c1", EvidenceRole.CANDIDATE, FactStatus.UNRESOLVED, EvidenceKind.CHANGE, scope=SCOPE_B,
             value=parse_duration("30 days"), verification=VerificationState.PROPOSED, extractor=proposed)],
        basis=(ResolutionBasis(BasisKind.PROPOSED_ONLY),), uncertainty=(Uncertainty.PROPOSED_ONLY,))
    # deleted: a verified deletion; the value is "none"
    out["deleted"] = _fact(SERVICE_CREDIT, FactStatus.DELETED, [
        item(f"{MSA}#7.4#a1", EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
             value=parse_percent("5%"), superseded_by=f"{VARIATION}#5#c1"),
        item(f"{VARIATION}#5#c1", EvidenceRole.CONTROLLING, FactStatus.DELETED, EvidenceKind.CHANGE, scope=SCOPE_B,
             effective_from="2023-02-01"),
        *membership()],
        value=TypedValue.none(raw="deleted"),
        chain=(ChainStep(f"{VARIATION}#5#c1", "delete", VerificationState.VERIFIED_RULE, (SCOPE_A, SCOPE_B),
                         "2023-02-01"),), basis=(ResolutionBasis(BasisKind.DELETION),))
    # incomplete: one instrument of the family was only partly read; its lines are withheld
    out["incomplete"] = _fact(DISCOUNT, FactStatus.INCOMPLETE, [
        item(f"{MSA}#4.2#a1", EvidenceRole.CANDIDATE, FactStatus.INCOMPLETE, EvidenceKind.CLAUSE,
             value=parse_percent("3 per cent"))],
        completeness=partial(), uncertainty=(Uncertainty.PARTIAL_COVERAGE,),
        basis=(ResolutionBasis(BasisKind.PARTIAL_COVERAGE),), gaps=("variation-second.txt was read in part",))
    # superseded: replaced by a provision whose value is not typed
    out["superseded"] = _fact(INTEREST, FactStatus.SUPERSEDED, [
        item(f"{MSA}#8.3#a1", EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
             value=TypedValue.rate(parse_percent("1.5%"), "month", raw="1.5% per month"),
             superseded_by=f"{VARIATION}#6#c1"),
        item(f"{VARIATION}#6#c1", EvidenceRole.CONTEXT, FactStatus.NOT_STATED, EvidenceKind.CHANGE, scope=SCOPE_B,
             value=TypedValue.of_text("the statutory rate from time to time"))],
        basis=(ResolutionBasis(BasisKind.REPLACED_WITHOUT_VALUE, f"{VARIATION}#6#c1"),))
    # not stated: a passage about the slot, nothing parsed
    out["not_stated"] = _fact(ESCROW, FactStatus.NOT_STATED, [
        item(f"{MSA}#11#passage", EvidenceRole.CONTEXT, FactStatus.NOT_STATED, EvidenceKind.PASSAGE)],
        basis=(ResolutionBasis(BasisKind.NO_STATEMENT),))
    return out


def context(fs: Dict[str, ResolvedFact]) -> ResolvedContext:
    p1 = Passage("p1", SCOPE_A, "registration-1", SHA_MSA, _q("5.1 WARRANTY PERIOD: 24 months"))
    p2 = Passage("p2", SCOPE_B, "registration-2", SHA_VAR, _q("1. The Warranty Period is amended to 36 months"))
    p3 = Passage("p3", SCOPE_A, "registration-1", SHA_MSA, _q("ORDER FORM Monthly Fee 9000 USD"))
    anns = (LineAnnotation("p1:L4", "p1", WARRANTY.ref, BASE_24, FactStatus.SUPERSEDED),
            LineAnnotation("p2:L2", "p2", WARRANTY.ref, VAR_36, FactStatus.IN_FORCE),
            LineAnnotation("p3:L9", "p3", FEE.ref, FEE_FORM, FactStatus.SUPERSEDED),
            LineAnnotation("p1:L12", "p1", DISCOUNT.ref, f"{MSA}#4.2#a1", FactStatus.INCOMPLETE))
    return ResolvedContext(SNAPSHOT, AS_OF, READER, (p1, p2, p3), anns,
                           (fs["in_force_later_effective"], fs["in_force_by_precedence"], fs["incomplete"]))


def _vector(vid: str, why: str, form: Any) -> Dict[str, Any]:
    text = canonical.canonical_json(form)
    return {"id": vid, "why": why, "input": form, "canonical_json": text,
            "sha256_hex": hashlib.sha256(text.encode("utf-8")).hexdigest(), "rcv1": canonical.content_hash(form)}


#: Surface strings and the parser that reads them. Groups name values that must normalise equal.
TYPED_SURFACES = [
    ("money_usd_13600_a", "money", "USD 13,600"), ("money_usd_13600_b", "money", "13600 USD"),
    ("money_usd_13600_c", "money", "USD13,600.00"), ("money_eur_13600", "money", "13,600 EUR"),
    ("money_jpy", "money", "JPY 13,600"), ("money_bhd", "money", "BHD 1.250"),
    ("duration_2y", "duration", "2 years"), ("duration_24m", "duration", "24 months"),
    ("duration_3w", "duration", "3 weeks"), ("duration_21d", "duration", "21 calendar days"),
    ("duration_21bd", "duration", "21 business days"), ("percent_5", "percent", "5%"),
    ("percent_5_0", "percent", "5.0 per cent"),
]
_PARSERS = {"money": parse_money, "duration": parse_duration, "percent": parse_percent}


def cases() -> Dict[str, Any]:
    tv = {vid: _PARSERS[kind](raw) for vid, kind, raw in TYPED_SURFACES}
    tv["none_no_fee"] = TypedValue.none(raw="no fee")
    tv["none_nil"] = TypedValue.none(raw="nil")
    tv["date"] = TypedValue.of_date("2023-01-13", raw="13 January 2023")
    tv["count"] = TypedValue.count(3, raw="three (3) sites")
    tv["rate"] = TypedValue.rate(parse_percent("1.5%"), "month", raw="1.5% per month")
    tv["text_a"] = TypedValue.of_text("as agreed in writing")
    tv["text_b"] = TypedValue.of_text("as  agreed in writing", raw="as agreed in writing")
    typed = {k: {"wire": v.to_dict(), "value_key": v.value_key(), "value_digest": canonical.content_hash(v.value_key())}
             for k, v in tv.items()}
    pairs = [("money_usd_13600_a", "money_usd_13600_b"), ("money_usd_13600_a", "money_usd_13600_c"),
             ("money_usd_13600_a", "money_eur_13600"), ("money_usd_13600_a", "money_jpy"),
             ("duration_2y", "duration_24m"), ("duration_3w", "duration_21d"), ("duration_21d", "duration_21bd"),
             ("percent_5", "percent_5_0"), ("none_no_fee", "none_nil"), ("none_no_fee", "money_usd_13600_a"),
             ("text_a", "text_b"), ("text_a", "money_usd_13600_a")]
    comparisons = [[a, b, compare(tv[a], tv[b]).value] for a, b in pairs]

    # Node.value: a valued node's identity covers its value; an unvalued node keeps the golden/graph.json id
    slot = Node(xc.slot_ref(FAMILY, "Monthly Fee"), "x-contracts.slot", SCOPE_A, T0, "Monthly Fee")
    a1 = Node(FEE_ORIG, "x-contracts.assertion", SCOPE_A, T0, value=tv["money_usd_13600_a"])
    a1_other_raw = Node(FEE_ORIG, "x-contracts.assertion", SCOPE_A, T0, value=tv["money_usd_13600_b"])
    unrelated = Node(f"{xc.family_ref(MSA, ['Gamma Ltd'], '2022-01-15')}#slot:monthly fee#a1",
                     "x-contracts.assertion", SCOPE_A, T0, value=tv["money_usd_13600_a"])
    plain = Node("clause-4.2", "section", ScopeRef("tenant-1", "session_document", "registration-1"), T0)
    prov = Provenance("registration-1", SHA_MSA, "rcv1:" + SHA_MSA, EvidenceSpan.of_quote("3.1", "3.1 MONTHLY FEE: "
                      "USD 13,600"), RULES, "1", T0, SCOPE_A)
    asserts = Edge(xc.ASSERTS, a1.ref, slot.ref, prov)
    cover = [CoverageRecord("registration-1", SHA_MSA, xc.ASSERTS, CoverageStatus.COMPLETE)]

    vocab = xc.contracts_vocabulary()
    cross = xc.CrossScopeRelation(Edge(xc.CHANGES, VAR_36, WARRANTY.ref, Provenance(
        "registration-2", SHA_VAR, "rcv1:" + SHA_VAR, EvidenceSpan.of_quote("1", "The Warranty Period is amended "
        "to 36 months"), RULES, "1", T0, SCOPE_B)), (SCOPE_A, SCOPE_B))
    fs = facts()
    ctx = context(fs)
    return {
        "contract": "aos.graph/v1 contract facts",
        "canonicalization": canonical.CANONICALIZATION_VERSION,
        "how_to_use": (
            "typed_values: each `wire` is the canonical wire form; `value_key` drops `raw`; equality is equality of "
            "value keys, and `text` is never comparable (`comparisons`). nodes: canonicalize `input` under rcv1. "
            "facts and context: `wire` is the to_dict form and `id` its rcv1 digest; every fact obeys the status "
            "rules in docs/graph-contract-facts.md. All data is synthetic."),
        "typed_values": typed,
        "comparisons": comparisons,
        "nodes": {
            "vectors": [
                _vector("valued_node", "a valued node's identity covers the value, raw included",
                        a1.canonical_form()),
                _vector("unvalued_node", "a node without a value has the form it had before Node.value existed",
                        plain.canonical_form()),
            ],
            "ids": {"valued": a1.id, "valued_other_raw": a1_other_raw.id, "unrelated_same_value": unrelated.id,
                    "unvalued": plain.id},
            "different": [["valued", "valued_other_raw"], ["valued", "unrelated_same_value"]],
        },
        "snapshot": {
            "without_values": compute_snapshot_id(SCOPE_A, [asserts], cover, [slot]),
            "without_nodes_argument": compute_snapshot_id(SCOPE_A, [asserts], cover),
            "with_value": compute_snapshot_id(SCOPE_A, [asserts], cover, [slot, a1]),
            "values_input": [[a1.id, "active"]],
        },
        "vocabulary": {
            "document": dict(xc.VOCABULARY_DOCUMENT),
            "document_digest": xc.vocabulary_document_digest(),
            "core_plus_contracts_digest": vocab.digest(),
            "core_digest": Vocabulary.core().digest(),
        },
        "node_types": [r.to_dict() for r in sorted(xc.NODE_TYPES.values(), key=lambda r: r.node_type)],
        "edge_rules": [r.to_dict() for r in sorted(xc.EDGE_RULES.values(), key=lambda r: r.relation_type)],
        "change_targets": dict(sorted(xc.CHANGE_TARGETS.items())),
        "membership": {"establishing": sorted(k.value for k in xc.ESTABLISHING_EVIDENCE),
                       "corroborating_only": sorted(k.value for k in xc.CORROBORATING_ONLY_EVIDENCE)},
        "refs": {"instrument": MSA, "family": FAMILY, "slot": WARRANTY.ref, "term": xc.term_ref(FAMILY, "Cure Period"),
                 "party": xc.party_ref("  Alpha   Services Ltd "), "provision": xc.provision_ref(MSA, "5.1")},
        "reader_scope": {"wire": READER.to_dict(), "digest": READER.digest},
        "cross_scope": {"wire": cross.to_dict(), "id": cross.id,
                        "admissible_for_reader": cross.admissible_for(READER),
                        "admissible_without_b": cross.admissible_for(xc.ReaderScope((SCOPE_A, SCOPE_C)))},
        "facts": {name: {"status": f.status.value, "wire": f.to_dict(), "id": f.id} for name, f in fs.items()},
        "context": {"wire": ctx.to_dict(), "id": ctx.id, "withheld_lines": [list(x) for x in ctx.withheld_lines()]},
        "rendering": [RENDERING[s].to_dict() for s in FactStatus],
    }


def dump(doc: Any) -> str:
    return json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def main() -> None:
    PATH.write_text(dump(cases()), encoding="utf-8")
    print(f"wrote {PATH.name}")


if __name__ == "__main__":
    main()
