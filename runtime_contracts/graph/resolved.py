"""``ResolvedFact`` and ``ResolvedContext``: what a resolver says about a contract fact, and the one contract every
answer-producing consumer renders from.

A *fact* is the value of one slot (family + defined term or caption) as of one date, over one reader's scopes and
one graph snapshot. Its :class:`FactStatus` decides what may be shown:

=============  ==========================  ======================================================================
status         value presented as current  what is shown
=============  ==========================  ======================================================================
``in_force``   yes                         the value, with its controlling evidence and chain
``deleted``    yes ("none")                the deleting evidence; no value applies
``superseded`` no                          labelled evidence: what was replaced, by what, from when
``conditional`` no                         the candidate values and the condition whose state is not stated
``conflicted`` no                          the candidate values; nothing stated decides between them
``unresolved`` no                          labelled evidence of a change whose target cannot be told
``not_stated`` no                          plain evidence, labelled as not a checked answer
``incomplete`` no                          nothing of the slot: its lines are withheld, with the reason
=============  ==========================  ======================================================================

Only ``in_force`` (and ``deleted``, whose value is ``none``) carries a value. ``conditional``, ``conflicted`` and
``unresolved`` withhold the value and expose the evidence with its status. An explicit order-of-precedence clause
may resolve a conflict, and only when the clause is deterministically verified (``verified_rule`` or
``verified_human``); the fact then names it in ``basis``.

The constructors enforce these rules: a fact that would present a value it may not present cannot be built.
Every evidence item carries its provenance (scope, source, version, content hash, span, extractor) and its
verification state; a ``proposed`` item never controls an in-force value, and a ``refuted`` item is never part of
a fact. Everything is bound to one ``snapshot_id`` and one :class:`~.x_contracts.ReaderScope`.
"""
from __future__ import annotations

import enum
import re
import unicodedata
from dataclasses import dataclass
from datetime import date as _date
from decimal import Decimal
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

from ..canonical import canonical_json, content_hash
from ._util import only_keys, req_hash, req_str
from .analysis import AnalysisError, DocumentAnalysis, FactAnalysis, HumanConfirmation, binding_of, parse_utc
from .errors import GraphContractError
from .models import Completeness, EvidenceSpan, Extractor, ExtractorKind, ScopeRef, quote_hash
from .typed_value import _EXACT, TypedValue, TypedValueError, ValueKind
from .x_contracts import (CHANGE_OPS, ESTABLISHING_EVIDENCE, MembershipEvidence, ReaderScope, XContractsError,
                          normalize_key, parse_instrument_ref)

FACT_SCHEMA = "aos.resolved-fact/v1"
CONTEXT_SCHEMA = "aos.resolved-context/v1"
#: The required-analysis profile: a v2 fact carries its ``analysis`` and a v2 context its document analysis and v2 facts only.
#: A v1 object (no analysis) stays readable under its own id; a consumer that needs the analysis refuses v1
#: (:mod:`.validate_resolved`).
FACT_SCHEMA_V2 = "aos.resolved-fact/v2"
CONTEXT_SCHEMA_V2 = "aos.resolved-context/v2"


class ResolvedFactError(GraphContractError):
    """A resolved fact or context breaks a status, provenance or scope rule."""


class FactStatus(str, enum.Enum):
    IN_FORCE = "in_force"
    SUPERSEDED = "superseded"
    CONDITIONAL = "conditional"
    CONFLICTED = "conflicted"
    UNRESOLVED = "unresolved"
    DELETED = "deleted"
    INCOMPLETE = "incomplete"
    NOT_STATED = "not_stated"


class VerificationState(str, enum.Enum):
    VERIFIED_RULE = "verified_rule"    # a rule extractor's item that passed the deterministic verifier
    VERIFIED_HUMAN = "verified_human"  # confirmed by a person
    PROPOSED = "proposed"              # a model or heuristic item the verifier has not passed
    REFUTED = "refuted"                # the verifier failed; never part of a fact


VERIFIED: FrozenSet[VerificationState] = frozenset({VerificationState.VERIFIED_RULE, VerificationState.VERIFIED_HUMAN})


class EvidenceRole(str, enum.Enum):
    CONTROLLING = "controlling"    # makes the fact what it is (in_force or deleted)
    SUPERSEDED = "superseded"      # an earlier statement or change the controlling evidence replaced
    CANDIDATE = "candidate"        # one side of a conditional, conflicted or unresolved fact
    CONDITION = "condition"        # a condition, or a statement that it was satisfied
    EFFECT = "effect"              # when a change applies
    PRECEDENCE = "precedence"      # an order-of-precedence clause
    DEFINITION = "definition"      # the definition of a term the slot uses
    MEMBERSHIP = "membership"      # evidence that an instrument belongs to the family
    CONTEXT = "context"            # a passage about the slot with no parsed statement
    REFERENCE = "reference"        # the value of the slot a setref change takes its value from
    SCHEDULED = "scheduled"        # a change or statement that takes effect after as_of: listed, never applied


class EvidenceKind(str, enum.Enum):
    DEFINITION = "definition"
    CLAUSE = "clause"
    RESTATEMENT = "restatement"            # order form, schedule, summary, recital restating a value
    CHANGE = "change"
    EFFECT = "effect"
    CONDITION = "condition"
    SATISFACTION = "satisfaction"
    PRECEDENCE_CLAUSE = "precedence_clause"
    RECITAL = "recital"
    HEADING = "heading"
    CONTRACT_ID = "contract_id"
    REGISTER_LISTING = "register_listing"
    HUMAN_CONFIRMATION = "human_confirmation"
    PASSAGE = "passage"


#: Membership evidence kinds, by evidence kind (a register listing corroborates only).
_MEMBERSHIP_KIND: Mapping[EvidenceKind, MembershipEvidence] = {
    EvidenceKind.RECITAL: MembershipEvidence.RECITAL, EvidenceKind.HEADING: MembershipEvidence.HEADING,
    EvidenceKind.CONTRACT_ID: MembershipEvidence.CONTRACT_ID,
    EvidenceKind.HUMAN_CONFIRMATION: MembershipEvidence.HUMAN_CONFIRMATION,
    EvidenceKind.REGISTER_LISTING: MembershipEvidence.REGISTER_LISTING,
}


class ConditionState(str, enum.Enum):
    MET = "met"
    UNMET = "unmet"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "n/a"


class BasisKind(str, enum.Enum):
    SOLE_STATEMENT = "sole_statement"            # one verified statement and no change
    LATER_EFFECTIVE = "later_effective"          # the change effective later replaces the earlier
    PRECEDENCE_CLAUSE = "precedence_clause"      # a verified order-of-precedence clause decides (ref names it)
    PATCH = "patch"                              # a change of a change
    RELATIVE_CHANGE = "relative_change"          # a +/- change applied to the earlier value
    SETREF = "setref"                            # the value is taken from another slot
    RESTATEMENT = "restatement"                  # an instrument restates the family
    REVOCATION = "revocation"                    # an instrument was revoked
    DELETION = "deletion"                        # the provision was deleted
    CONDITION_MET = "condition_met"
    CONDITION_UNMET = "condition_unmet"
    CONDITION_UNKNOWN = "condition_unknown"
    SAME_DAY_CONFLICT = "same_day_conflict"
    AMBIGUOUS_TARGET = "ambiguous_target"
    PROPOSED_ONLY = "proposed_only"
    PARTIAL_COVERAGE = "partial_coverage"
    MEMBERSHIP_NOT_ESTABLISHED = "membership_not_established"
    REPLACED_WITHOUT_VALUE = "replaced_without_value"
    NO_STATEMENT = "no_statement"


class Uncertainty(str, enum.Enum):
    CONDITION_STATE_UNKNOWN = "condition_state_unknown"
    CONFLICTING_CHANGES = "conflicting_changes"
    AMBIGUOUS_TARGET = "ambiguous_target"
    PROPOSED_ONLY = "proposed_only"
    PARTIAL_COVERAGE = "partial_coverage"
    INSTRUMENT_NAMED_NOT_PRESENT = "instrument_named_not_present"
    UNPARSED_VALUE = "unparsed_value"
    MEMBERSHIP_CORROBORATED_ONLY = "membership_corroborated_only"
    SIGNING_ORDER_INCOMPLETE = "signing_order_incomplete"   # signing and effective order disagree and a change is unsigned
    OUTSIDE_READER_SCOPE = "outside_reader_scope"


_DATE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})$", re.ASCII)

#: The roles each evidence kind may have (the role follows from the kind; S1-S6). A kind not listed has no restriction beyond
#: the other rules.
_STATEMENT_ROLES = frozenset({EvidenceRole.CONTROLLING, EvidenceRole.SUPERSEDED, EvidenceRole.CANDIDATE, EvidenceRole.SCHEDULED,
                              EvidenceRole.CONTEXT, EvidenceRole.REFERENCE})
_MEMBERSHIP_ROLES = frozenset({EvidenceRole.MEMBERSHIP})
ROLES_OF_KIND: Mapping[EvidenceKind, FrozenSet[EvidenceRole]] = {
    EvidenceKind.CHANGE: _STATEMENT_ROLES,
    EvidenceKind.CLAUSE: _STATEMENT_ROLES,
    EvidenceKind.RESTATEMENT: _STATEMENT_ROLES,
    EvidenceKind.DEFINITION: _STATEMENT_ROLES | {EvidenceRole.DEFINITION},
    EvidenceKind.PASSAGE: frozenset({EvidenceRole.CONTEXT, EvidenceRole.CANDIDATE}),
    EvidenceKind.CONDITION: frozenset({EvidenceRole.CONDITION}),
    EvidenceKind.SATISFACTION: frozenset({EvidenceRole.CONDITION}),
    EvidenceKind.EFFECT: frozenset({EvidenceRole.EFFECT}),
    EvidenceKind.PRECEDENCE_CLAUSE: frozenset({EvidenceRole.PRECEDENCE}),
    EvidenceKind.RECITAL: _MEMBERSHIP_ROLES, EvidenceKind.HEADING: _MEMBERSHIP_ROLES,
    EvidenceKind.CONTRACT_ID: _MEMBERSHIP_ROLES, EvidenceKind.HUMAN_CONFIRMATION: _MEMBERSHIP_ROLES,
    EvidenceKind.REGISTER_LISTING: _MEMBERSHIP_ROLES,
}

#: Evidence kinds that can control a value. A passage, a register listing or a membership recital never does.
CONTROLLING_KINDS: FrozenSet[EvidenceKind] = frozenset({EvidenceKind.CLAUSE, EvidenceKind.DEFINITION,
                                                        EvidenceKind.RESTATEMENT, EvidenceKind.CHANGE})


#: Wording that states a change of a value (an item whose text has it and states a value is a change, whatever its labels).
CHANGE_WORDING = re.compile(
    r"\b(?:(?:is|are|shall\s+be|will\s+be|has\s+been|have\s+been|be)\s+(?:hereby\s+)?(?:amended|varied|changed|modified|"
    r"replaced|revised|substituted|increased|decreased|reduced|raised|lowered|extended|shortened|deleted|restated|adjusted)\b|"
    r"(?:increase[sd]?|decrease[sd]?|reduce[sd]?|raise[sd]?|lower(?:s|ed)?|extend(?:s|ed)?|shorten(?:s|ed)?)\s+(?:by|to)\b|"
    r"\bin\s+place\s+of\b|\binstead\s+of\b|\breplac(?:e|es|ing)\b[^.;]{0,80}\bwith\b|\bnow\s+(?:reads?|is|are)\b|"
    r"\bshall\s+(?:now|henceforth)\s+be\b)", re.I)
#: Wording that makes a value depend on a condition (S6).
CONDITION_WORDING = re.compile(r"\b(?:subject\s+to|provided\s+that|on\s+condition\s+that|conditional\s+(?:up)?on|contingent\s+(?:up)?on|"
                               r"if\s+and\s+when|in\s+the\s+event\s+that|upon\s+(?:the\s+)?(?:[\w']+\s+){0,3}?(?:notice|consent|"
                               r"approval|occurrence|satisfaction))\b", re.I)


def applies_before(a: "EvidenceItem", b: "EvidenceItem", *, strict: bool = True) -> Optional[bool]:
    """Whether change ``a`` applies before change ``b`` (``b`` prevails), decided only by bound fields, or None when they do
    not decide it (the fact is then conflicted or unresolved unless a verified precedence clause orders them).

    Owner decision S1, strict (seventh #55 review, M1): across documents the later-signed change prevails, whatever the
    effective dates (retroactive effect included); two documents' changes are ordered only by two different signing dates,
    never by their effective dates, and two documents' changes that take effect on one day need a precedence clause. Within
    one document the effective dates decide, and on one date (or undated) the document's text order. ``strict=False`` is the
    v1 reading (no signing dates are bound in a v1 fact, which never presents a value): different effective dates decide."""
    same_doc = a.source_version == b.source_version and a.text is not None and b.text is not None
    if same_doc:
        if a.effective_from and b.effective_from and a.effective_from != b.effective_from:
            return a.effective_from < b.effective_from
        return (a.text.start < b.text.start) if a.text.start != b.text.start else None
    if a.effective_from and a.effective_from == b.effective_from:
        return None
    if a.signed and b.signed and a.signed != b.signed:
        return a.signed < b.signed
    if not strict and a.effective_from and b.effective_from:
        return a.effective_from < b.effective_from
    return None


def signing_order_incomplete(changes: Iterable["EvidenceItem"]) -> bool:
    """Owner decision S1 (strict, M1) needs the signing dates: true when two changes from different documents take effect on
    different dates (or one is undated) and their signing dates do not order them (one is missing, or both are the same day).
    Then the later-signed rule cannot order them, and the fact is unresolved (``signing_order_incomplete``)."""
    changes = list(changes)
    for i, a in enumerate(changes):
        for b in changes[i + 1:]:
            if a.source_version == b.source_version:
                continue
            if a.effective_from and a.effective_from == b.effective_from:
                continue                  # one day: ordered only by a precedence clause (conflict rules)
            if not a.signed or not b.signed or a.signed == b.signed:
                return True
    return False


def _inst(ref: str) -> str:
    return ref.split("#", 1)[0]


def _is_void_patch(st: "ChainStep", items: Mapping[str, "EvidenceItem"]) -> bool:
    it = items.get(st.change)
    return st.op == "patch" and (it is None or it.value is None)


def acting_lifecycle(chain: Tuple["ChainStep", ...], items: Mapping[str, "EvidenceItem"]) -> Optional[FrozenSet[int]]:
    """The lifecycle steps (revocations, expiries and void patches) that act, decided on what voids what, never on the order
    the chain lists them in (H4): a revocation acts unless its own instrument is revoked by an acting revocation, or a void
    patch that acts withdraws it (M3); a void patch acts unless its instrument is revoked or it is itself withdrawn by an
    acting void patch. None when the voiding relation has a cycle anywhere (N8-8: decided on the whole relation first, so the
    answer never depends on the order steps are visited); the fact is then unresolved."""
    life = [i for i, st in enumerate(chain) if st.op == "revoke" or _is_void_patch(st, items)]

    def killers(i: int) -> List[int]:
        st = chain[i]
        return [k for k in life if k != i and (
            (chain[k].op == "revoke" and chain[k].target == _inst(st.change)) or
            (chain[k].op == "patch" and chain[k].target == st.change))]

    edges = {i: killers(i) for i in life}
    state: Dict[int, int] = {}

    def cyclic(i: int) -> bool:                # depth-first search over the whole relation
        state[i] = 1
        for k in edges[i]:
            if state.get(k) == 1 or (state.get(k) is None and cyclic(k)):
                return True
        state[i] = 2
        return False

    if any(state.get(i) is None and cyclic(i) for i in life):
        return None
    memo: Dict[int, bool] = {}

    def acting(i: int) -> bool:
        if i not in memo:
            memo[i] = not any(acting(k) for k in edges[i])
        return memo[i]

    return frozenset(i for i in life if acting(i))


def voided_steps(chain: Tuple["ChainStep", ...], items: Mapping[str, "EvidenceItem"]) -> FrozenSet[int]:
    """The chain steps that set no value: every revocation, expiry and void patch (a lifecycle step states no value), every
    step of an instrument an acting revocation voids, the change an acting void patch withdraws, and a patch of a voided
    change. What acts is decided by :func:`acting_lifecycle`, independent of list order: a revocation of a revocation, or a
    void patch of a revocation, reinstates what that revocation voided (M3). A voiding cycle voids every step."""
    acting = acting_lifecycle(chain, items)
    if acting is None:
        return frozenset(range(len(chain)))
    removed = {i for i, st in enumerate(chain) if st.op == "revoke" or _is_void_patch(st, items)}
    revoked = {chain[k].target for k in acting if chain[k].op == "revoke"}
    withdrawn = {chain[k].target for k in acting if chain[k].op == "patch"}
    for i, st in enumerate(chain):
        if _inst(st.change) in revoked or st.change in withdrawn:
            removed.add(i)
    changed = True
    while changed:                       # a patch of a voided change is voided with it
        changed = False
        gone = {chain[j].change for j in removed}
        for i, st in enumerate(chain):
            if i not in removed and st.op == "patch" and st.target in gone:
                removed.add(i)
                changed = True
    return frozenset(removed)


def revoked_instruments(chain: Tuple["ChainStep", ...], items: Mapping[str, "EvidenceItem"]) -> FrozenSet[str]:
    """The instruments an acting revocation voids (an expiry voids its own instrument)."""
    acting = acting_lifecycle(chain, items) or frozenset()
    return frozenset(chain[k].target for k in acting if chain[k].op == "revoke")


#: Wording that revokes, rescinds or ends an instrument (a revocation's or an expiry's controlling text carries it).
REVOCATION_WORDING = re.compile(
    r"\b(?:is|are|shall\s+be|has\s+been|have\s+been)\s+(?:hereby\s+)?(?:revoked|rescinded|cancell?ed|terminated|annulled|"
    r"withdrawn|voided|discharged)\b|\bhereby\s+(?:revokes?|rescinds?|cancels?|terminates?|annuls?|withdraws?)\b|"
    r"\b(?:expires?|expired|lapses?|lapsed)\b|\bshall\s+(?:expire|lapse|cease\s+to\s+(?:apply|have\s+effect))\b|"
    r"\bceases?\s+to\s+(?:apply|have\s+(?:any\s+)?effect|be\s+in\s+force)\b|"
    r"\b(?:applies|apply|remains?\s+in\s+(?:full\s+)?(?:force|effect)|is\s+in\s+force)\s+(?:only\s+)?until\b|\bnull\s+and\s+void\b|\bof\s+no\s+(?:further\s+)?(?:force\s+or\s+)?effect\b",
    re.I)
#: Wording that withdraws a change (a void patch's controlling text carries it).
VOID_WORDING = re.compile(
    r"\b(?:is|are|shall\s+be|has\s+been|have\s+been)\s+(?:hereby\s+)?(?:withdrawn|deleted|struck(?:\s+out)?|removed|"
    r"revoked|rescinded|voided|cancell?ed|disapplied)\b|\bhereby\s+(?:withdraws?|deletes?|revokes?|rescinds?)\b|"
    r"\bof\s+no\s+(?:further\s+)?(?:force\s+or\s+)?effect\b|\bnull\s+and\s+void\b|\bshall\s+(?:no\s+longer|not)\s+apply\b|"
    r"\bno\s+longer\s+appl(?:y|ies)\b", re.I)
#: An instrument ending itself ("This Variation expires ..."): an expiry, the only revocation whose target is its own instrument.
SELF_EXPIRY_WORDING = re.compile(
    r"\bthis\s+(?:[A-Za-z]+\s+){0,3}?(?:shall\s+|will\s+)?(?:expires?|lapses?|terminates?|ceases?|(?:applies|remains\s+in\s+"
    r"(?:full\s+)?(?:force|effect))\s+(?:only\s+)?until|"
    r"(?:is|are|shall\s+be)\s+(?:hereby\s+)?(?:revoked|terminated|rescinded|cancell?ed|withdrawn))\b", re.I)
_TITLE_CUT = re.compile(r"\s+(?:by\s+and\s+)?between\b|\s+dated\b|\s+made\b|\s+entered\b|\s+of\s+even\s+date\b|[,;:(]|\.(?!\s*[0-9])", re.I)


def _norm_words(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).casefold()
    return " " + " ".join(re.findall(r"[^\W_]+", t)) + " "


def instrument_title(heading: str) -> str:
    """The title an instrument's heading gives it ("SECOND VARIATION between ..." -> "second variation"): the heading's words
    before the parties, the date or the first punctuation, without a leading locator or article; "" when there is none."""
    t = re.sub(r"^\s*\[[^\]]*\]\s*", "", unicodedata.normalize("NFKC", heading).translate(_PUNCT))
    t = _TITLE_CUT.split(t, 1)[0]
    words = _norm_words(t).split()
    while words and words[0] in ("the", "this"):
        words = words[1:]
    return " ".join(words) if len(words) >= 2 or (words and len(words[0]) > 3) else ""


_TMONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
            "december")
_TMON = r"(?:" + "|".join(m for m in _TMONTHS) + r"|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)"
_TDAY = r"[0-9]{1,2}(?:st|nd|rd|th)?"
_TDATE = (rf"(?:[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}|{_TDAY} {_TMON}\.?,? [0-9]{{4}}|{_TMON}\.? {_TDAY},? [0-9]{{4}})")
_TTITLE = r"(?P<q>['\"]?)(?P<t>[A-Za-z][A-Za-z0-9.'&-]*(?: [A-Za-z0-9][A-Za-z0-9.'&-]*)*?)(?P=q)"
_NUM_WORDS = {w: str(i) for i, w in enumerate(("zero one two three four five six seven eight nine ten eleven twelve").split())}
_TNUM = rf"\(?(?P<n>[0-9]+(?:\.[0-9]+)*|{'|'.join(_NUM_WORDS)})\)?"
_TDATED = rf"(?:,? dated (?P<d>{_TDATE}),?)?"
_TEFFECT = rf"(?:(?:,| -)? with effect (?:on and )?from (?P<e>{_TDATE})|(?:,| -)? as (?:of|from) (?P<e1>{_TDATE})|,? with immediate effect)?"
#: The kind words an instrument is called by ("the Variation", "this Amendment"). A lifecycle sentence that uses one is about a
#: family instrument; an expiry's self-word must be one of its own heading's kind words; a single-word title resolves only
#: through one of them (with its date).
KIND_WORDS = frozenset(("agreement", "amendment", "variation", "revocation", "deed", "letter", "addendum", "contract", "order",
                        "document", "instrument", "supplement", "memorandum", "novation", "extension", "renewal",
                        "restatement"))
#: The lifecycle templates (eighth and ninth #55 reviews): a revocation, an expiry or a void patch is read only from a controlling
#: sentence that matches one of these IN FULL (after a strict clause number or a digit-bearing locator). Nothing else is
#: allowed in the sentence: no negation, condition, option, scope or "only".
LIFECYCLE_TEMPLATES: Mapping[str, "re.Pattern[str]"] = {
    "void": re.compile(
        rf"(?:paragraph|para\.|clause|section) {_TNUM} (?:of|in) (?:the )?{_TTITLE}{_TDATED} (?:is|shall be) (?:hereby )?"
        rf"(?:withdrawn|deleted|revoked|rescinded)(?: in (?:its|their) entirety| in full)?(?: and (?:is |shall be )?of no"
        rf"(?: further)? effect)?{_TEFFECT}\.", re.I),
    "void_revocation": re.compile(
        rf"the revocation of (?:the )?{_TTITLE}{_TDATED}(?: by (?:the )?(?P<bq>['\"]?)(?P<by>[A-Za-z][A-Za-z0-9.'&-]*"
        rf"(?: [A-Za-z0-9][A-Za-z0-9.'&-]*)*?)(?P=bq))? is (?:hereby )?withdrawn{_TEFFECT}\.", re.I),
    "expiry": re.compile(
        rf"(?:this|the) {_TTITLE} (?:expires|will expire|shall expire|shall automatically expire|terminates|shall terminate|"
        rf"will terminate|lapses|shall lapse|ceases to apply|shall cease to apply|ceases to have effect|shall cease to have "
        rf"effect|ceases to be in force) (?:at midnight )?on (?P<e>{_TDATE})\.", re.I),
    "expiry_until": re.compile(rf"(?:this|the) {_TTITLE} (?:shall remain in force|remains in force|applies|shall apply) until "
                               rf"(?P<e>{_TDATE})\.", re.I),
    "revocation_dated": re.compile(
        rf"(?:the parties agree that )?(?:the )?{_TTITLE}{_TDATED} (?:shall|will) be (?:hereby )?(?:revoked|rescinded|terminated|"
        rf"cancell?ed)(?: in (?:its|their) entirety)? with effect from (?P<e>{_TDATE})\.", re.I),
    "revocation": re.compile(
        rf"(?:the parties agree that )?(?:with effect from (?P<e0>{_TDATE}), )?(?:the )?{_TTITLE}{_TDATED} (?:is|are) (?:hereby )?"
        rf"(?:revoked|rescinded|terminated|cancell?ed|annulled|withdrawn)(?: in (?:its|their) entirety)?(?: and (?:shall|will) cease "
        rf"to have effect| and is of no (?:further )?effect)?{_TEFFECT}\.", re.I),
}
_PUNCT = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'", "–": "-", "—": "-",
                        "−": "-", " ": " "})
_LOCATOR = re.compile(r"^\s*(?:clause )?[0-9]+(?:\.[0-9]+)*\.?\s+", re.I)   # the producer's clause numbers only; nothing else stripped


def _ascii_letters(text: str) -> bool:
    """Whether every letter of ``text`` (NFKC) is an ASCII letter: a title is read only in plain letters, so a look-alike from
    another script (a homoglyph) can never pass for one (N8-7)."""
    return all(ch.isascii() for ch in unicodedata.normalize("NFKC", text) if ch.isalpha())


def lifecycle_sentence(text: str) -> str:
    """The controlling sentence of a lifecycle item, normalised for the templates: NFKC, typographic quotes and dashes as plain
    ones, single spaces, and only a strict clause number ("1.1 ") or a digit-bearing locator ("[1#c1]") before it. Nothing
    else is stripped: "[DRAFT]", "not)" or "[If ...:]" stay, and no template matches them."""
    t = unicodedata.normalize("NFKC", text).translate(_PUNCT)
    t = " ".join(t.split())
    return _LOCATOR.sub("", t, count=1)


_ORD = re.compile(r"(?<=[0-9])(?:st|nd|rd|th)\b", re.I)


def parse_date(text: str) -> str:
    """An ISO date from a template date (2023-06-01, 1 June 2023, 1st June 2023, 1 Jun 2023, June 1, 2023, 1 June, 2023); ""
    when it is not a valid date. A numeric d/m/y form is never read (its order cannot be told)."""
    t = " ".join(_ORD.sub("", text.lower()).replace(",", " ").replace(".", " ").split())
    m = re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", t)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        parts = t.split()
        if len(parts) != 3:
            return ""
        d, mon, y = parts if parts[0].isdigit() else (parts[1], parts[0], parts[2])
        mo = next((k + 1 for k, name in enumerate(_TMONTHS) if mon == name or (len(mon) >= 3 and name.startswith(mon))), 0)
        if not mo or not d.isdigit() or not y.isdigit():
            return ""
        y, d = int(y), int(d)
    try:
        return _date(y, mo, d).isoformat()
    except ValueError:
        return ""


def match_lifecycle(text: str) -> Optional[Tuple[str, Dict[str, str]]]:
    """``(template, fields)`` when the whole sentence matches a lifecycle template: ``t`` the title words (normalised), ``d`` the
    date the title is dated, ``e`` the effective date (ISO), ``n`` a paragraph number, ``by`` the revoking instrument's title.
    None when nothing matches, a date cannot be read, or the title holds a letter outside ASCII (a homoglyph)."""
    t = lifecycle_sentence(text)
    if not t:
        return None
    for name, rx in LIFECYCLE_TEMPLATES.items():
        m = rx.fullmatch(t)
        if m is None:
            continue
        g = {k: (v or "") for k, v in m.groupdict().items() if k not in ("q", "bq")}
        for alt in ("e0", "e1"):
            if g.get(alt):
                if g.get("e"):
                    return None
                g["e"] = g[alt]
            g.pop(alt, None)
        if not _ascii_letters(g["t"]) or not _ascii_letters(g.get("by", "")):
            return None
        for k in ("d", "e"):
            if g.get(k):
                g[k] = parse_date(g[k])
                if not g[k]:
                    return None
        g["t"] = _norm_words(g["t"]).strip()
        if g.get("by"):
            g["by"] = _norm_words(g["by"]).strip()
        if "n" in g:
            g["n"] = _NUM_WORDS.get(g["n"].lower(), g["n"])
        return ("expiry" if name == "expiry_until" else "revocation" if name == "revocation_dated" else name), g
    return None


def resolve_title(title: str, dated: str, heads: Mapping[str, Tuple[str, str]]) -> Optional[str]:
    """The one family instrument a template's title (and date) names, by its full heading: the title words equal to its
    heading's title, and the date (when given) its signing date; a single KIND word with a date ("the Amendment dated ...")
    names the one instrument of that kind signed that day. None when no instrument, or more than one, is named: identical
    titles the date does not separate are unresolved (N8-3)."""
    if title in KIND_WORDS and not dated:
        return None                  # a kind word alone ("The Amendment") never names one instrument without its date (H3)

    def named(t: str) -> bool:      # the heading's title, or its part before "to the <agreement>" ("Amendment No. 1 to the MSA")
        return t == title or re.match(rf"{re.escape(title)} to (?:the )?\S", t) is not None
    hits = [i for i, (t, signed) in heads.items() if named(t) and (not dated or signed == dated)]
    if not hits and dated and title in KIND_WORDS:
        # the instrument's own kind word: in its title before "to the <agreement>" (an Amendment to an Agreement is no Agreement)
        hits = [i for i, (t, signed) in heads.items() if title in re.split(r" to (?:the )?", t, 1)[0].split() and signed == dated]
    return hits[0] if len(hits) == 1 else None


#: Words of a lifecycle event (any form): with a reference to an instrument they make a sentence a lifecycle sentence about it.
#: Words of a lifecycle event. Not a closed vocabulary of verbs: stems of ending, voiding, suspending and replacing an
#: instrument, read on the confusable-folded text. With a reference to a family instrument they make a sentence a lifecycle
#: sentence about it; in an amending instrument they make any sentence one.
LIFECYCLE_WORDS = re.compile(
    r"\b(?:expir\w*|terminat\w*|laps\w*|ceas\w*|revok\w*|revocation\w*|rescind\w*|rescission\w*|withdr[ae]w\w*|annul\w*|"
    r"cancel\w*|void\w*|delet\w*|discharg\w*|until|repeal\w*|abrogat\w*|nullif\w*|invalid\w*|suspen\w*|revers\w*|undo\w*|"
    r"unw[io]\w*|supersed\w*|end(?:s|ed|ing)?|stop\w*|struck|strik\w*|remov\w*|reinstat\w*|restor\w*|valid\s+(?:through|until|to)|"
    r"runs?\s+(?:to|until)|effective\s+only|set\s+aside|no\s+longer|no\s+(?:further\s+)?(?:force|effect)|of\s+no\s+(?:further\s+)?"
    r"(?:force|effect)|have\s+no\s+effect|curtail\w*|abridg\w*|discontinu\w*|wound\s+up|termination)\b", re.I)


def _confusables() -> Dict[str, str]:
    global _CONF
    if _CONF is None:
        from . import _confusables as _c
        out: Dict[str, str] = {}
        for item in "".join(_c.CONFUSABLES).split(";"):
            src, _, tgt = item.partition(">")
            out[chr(int(src, 16))] = "".join(chr(int(t, 16)) for t in tgt.split())
        _CONF = out
    return _CONF


_CONF: Optional[Dict[str, str]] = None


def look_alike_key(text: str) -> str:
    """The UTS #39 confusable skeleton of ``text``, case-folded between two passes (as agentic-os ``confusables.look_alike_key``):
    two strings that look alike on a screen have the same key, whatever script their letters come from."""
    m = _confusables()

    def sk(t: str) -> str:
        t = unicodedata.normalize("NFD", t)
        return unicodedata.normalize("NFD", "".join(m.get(ch, ch) for ch in t))
    return sk(sk(text.casefold()).casefold())    # case folded first too: "I" and "i" must reach the same prototype


def _latin(text: str) -> str:
    """``text`` with every non-ASCII letter whose skeleton is plain ASCII letters replaced by them (a homoglyph read as the
    letter it imitates), so the lifecycle words are found whatever script spells them."""
    m = _confusables()
    out = []
    for ch in unicodedata.normalize("NFKC", text).translate(_PUNCT):
        if not ch.isascii():
            t = unicodedata.normalize("NFD", m.get(ch, ch))
            t = "".join(c for c in t if not unicodedata.combining(c))
            if t and t.isascii():
                ch = t
        out.append(ch)
    return "".join(out)


def _folded_words(text: str) -> str:
    return " " + " ".join(re.findall(r"[^\W_]+", look_alike_key(unicodedata.normalize("NFKC", text).translate(_PUNCT)))) + " "


_DIRECTION_NEG = re.compile(r"\b(?:reduced|decreased|lowered|shortened|cut|diminished)\s+by\b|\b(?:shorter|less|lower|fewer)\b|"
                            r"\badjustment\s*\((?:decreased|reduced|lowered)\)|\breduction\b|\bdecrease\b", re.I)
_DIRECTION_POS = re.compile(r"\b(?:increased|extended|raised|lengthened|augmented)\s+by\b|\b(?:longer|more|higher|greater)\b|"
                            r"\badjustment\s*\((?:increased|raised)\)|\bextension\b|\bincrease\b", re.I)
_OPTION = re.compile(r"\bor\b[^.;]*\boption\b|\boption\b[^.;]*\bor\b|\bat\s+(?:the|its|their)\s+[\w' ]{0,40}\boption\b", re.I)
#: An amended and restated agreement's marker sentence ("This Agreement amends, restates and supersedes the Master Services
#: Agreement made on 2022-05-06."): a change the producer applies as a restate step.
RESTATEMENT_TEMPLATE = re.compile(rf"this (?:agreement|instrument|contract) (?:hereby )?amends, restates and supersedes (?:the )?"
                                  rf"{_TTITLE}(?:,? (?:made on|dated) {_TDATE})?\.", re.I)
_DELETION_ONLY = re.compile(r"(?:delet\w*)(?: delet\w*)*")
_EFFECT_FROM = re.compile(rf"\bwith effect (?:on and )?from (?P<d>{_TDATE})|\bas (?:of|from) (?P<d2>{_TDATE})|"
                          rf"\b(?P<imm>with immediate effect|forthwith)\b", re.I)


def _stated_effect(text: str) -> str:
    """The effective date a sentence states for itself ("with effect from 1 June 2023", "as of ..."), "immediate" for "with
    immediate effect", or "" when it states none. Two different stated dates leave nothing to bind: "conflict"."""
    t = " ".join(unicodedata.normalize("NFKC", text).translate(_PUNCT).split())
    found = set()
    for m in _EFFECT_FROM.finditer(t):
        if m.group("imm"):
            found.add("immediate")
        else:
            d = parse_date(m.group("d") or m.group("d2"))
            found.add(d or "unreadable")
    if not found:
        return ""
    if len(found) > 1 or "unreadable" in found:
        return "conflict"
    return next(iter(found))


def refers_to_instrument(text: str, titles: Iterable[str], *, base: bool) -> bool:
    """Whether ``text`` refers to a family instrument by any means: a heading title, a kind word or its plural ("the Variation",
    "all prior Amendments", "this Amendment"), compared on the UTS #39 confusable skeleton, so a look-alike spelling still refers.
    In the base instrument's own text, "this Agreement" refers to itself and does not count."""
    norm = _folded_words(text)
    if any(_folded_words(x).strip() and _folded_words(x) in norm for x in titles if x):
        return True
    if base:
        for this in (" this agreement ", _folded_words("this agreement")):
            norm = norm.replace(this, " ")
    kinds = {_folded_words(k) for k in KIND_WORDS} | {_folded_words(k + "s") for k in KIND_WORDS}
    return any(k in norm for k in kinds)


def _without_qualified(text: str, mine: Iterable[str], other: str) -> str:
    """``text`` (normalised) with "<target title> to / of / under the <other title>" reduced to the target title: naming the
    agreement a revoked instrument amends ("Amendment No. 1 to the Master Services Agreement") names one instrument."""
    t = _norm_words(text)
    for m in mine:
        t = re.sub(rf" {re.escape(m)} (?:to|of|under|amending|varying|supplemental to) (?:the )?{re.escape(other)} ", f" {m} ", t)
    return t


def names_title(text: str, title: str) -> bool:
    """Whether ``text`` names the instrument titled ``title`` (its words, in order, as whole words)."""
    return bool(title) and f" {title} " in _norm_words(text)


def states_change(item: "EvidenceItem") -> bool:
    """Whether an item's content states a change of the slot's value: a change by kind, or a value-bearing item whose
    controlling text carries change wording (CE5: decided on content, never on the role or status label alone)."""
    if item.kind is EvidenceKind.CHANGE:
        return True
    return item.value is not None and item.text is not None and bool(CHANGE_WORDING.search(item.text.text))


#: What a precedence clause may say prevails, besides a named instrument (``reg:`` ref).
PREVAILS_RULES = ("later_signed", "earlier_signed")

#: Wording that states a deletion or revocation (a deletion's controlling text carries it).
DELETION_WORDING = re.compile(r"\b(?:delet\w*|remov\w*|struck|strike\w*|revok\w*|revocation|rescind\w*|cancel\w*|"
                              r"terminat\w*|no\s+longer\s+appl\w*|cease\w*\s+to\s+(?:apply|have\s+effect)|void)\b", re.I)

#: The raw form of a deleted fact's value (its evidence states no text a consumer could check, so the form is fixed).
DELETED_RAW = "deleted"


def computed_raw(v: TypedValue) -> str:
    """The fixed raw form of a computed value, derived from its parts (never free text): ``USD 5600.00``, ``36 month``,
    ``12.5%``, ``7``."""
    if v.kind is ValueKind.MONEY:
        return f"{v.currency} {v.major_amount}"
    if v.kind is ValueKind.DURATION:
        return f"{v.amount} {v.unit.value}"
    if v.kind is ValueKind.PERCENT:
        return f"{v.amount}%"
    if v.kind is ValueKind.COUNT:
        return str(v.n)
    return "computed"


#: A figure in free text: a currency marker next to a number, a number with a percent or a period unit, or a number with
#: grouping or decimals. Free-text fields (a slot's label and term, a basis detail, a gap) never carry one (L2): a consumer
#: shows them as they are, and a figure there would be a figure no decision validated.
_FIGURE_RE = re.compile(
    r"(?:\b[A-Z]{3}\s?|US\$|[A-Z]{1,2}\$|[$€£₹₩¥])\s?-?[0-9]|[0-9]\s?(?:%|per\s?cent|percent)|"
    r"\b[0-9]+(?:\.[0-9]+)?\s?(?:calendar\s|business\s|working\s)?(?:days?|weeks?|months?|years?|hours?)\b|"
    r"[0-9],[0-9]{3}|[0-9]\.[0-9]", re.I)


#: The public name of the figure pattern, for producers that replace figures in free text before they build a fact.
FIGURE_RE = _FIGURE_RE


def carries_figure(text: str) -> bool:
    """Whether free ``text`` states a figure (:data:`_FIGURE_RE`), or holds an invisible or control character."""
    t = unicodedata.normalize("NFKC", text)
    return bool(_FIGURE_RE.search(t)) or any(unicodedata.category(ch) in ("Cf", "Cc", "Co") and ch not in "\t\n" for ch in text)


#: Number words, cardinal and ordinal (and fractions a figure is written with).
NUMBER_WORDS: FrozenSet[str] = frozenset("""
zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen
nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million billion trillion lakh crore dozen
first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth
seventeenth eighteenth nineteenth twentieth thirtieth fortieth fiftieth sixtieth seventieth eightieth ninetieth hundredth
thousandth millionth half halves quarter quarters third thirds once twice thrice double triple quadruple k m bn mn
""".split())
#: Currency names (a figure's unit).
CURRENCY_NAMES: FrozenSet[str] = frozenset("""
dollar dollars usd euro euros eur pound pounds sterling gbp yen jpy yuan renminbi rmb cny rupee rupees inr won krw franc
francs chf cent cents pence penny pennies peso pesos krona kronor krone kroner real reais rand dirham dirhams riyal riyals
ruble rubles rouble roubles lira lire shekel shekels baht ringgit rupiah dinar dinars dong zloty forint koruna bucks quid
""".split())
#: ISO 4217 codes in use.
CURRENCY_CODES: FrozenSet[str] = frozenset("""
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD CAD CDF CHF CLP CNY COP
CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR
ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN
MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD
SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VES VND VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWL
XAU XAG
""".split())
_ROMAN_UNIT = re.compile(r"\b[IVXLCDM]+\b\s*-?\s*(?:%|per\s?cent|percent|days?|weeks?|months?|years?|hours?|mos?|yrs?)\b", re.I)
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


_UNIT = r"(?:calendar\s+|business\s+|working\s+|banking\s+)?(?:days?|weeks?|months?|years?|hours?|quarters?)\b"


def states_value_figure(text: str) -> bool:
    """Whether ``text`` states a value a slot could have: an amount of money (a currency code, name or symbol next to a
    number), a percentage, or a number (in digits or words) of a period unit. Codes and numbers that are not such a value (a
    contract number, a register row, a date) are not; used on items whose kind states no value (a membership heading or
    recital, H1)."""
    t = unicodedata.normalize("NFKC", text)
    if re.search(r"[0-9]\s?(?:%|per\s?cent\b|percent\b)|\b[0-9][0-9,.]*\s?(?:-\s?)?" + _UNIT +
                 r"|(?:US\$|[A-Z]{1,2}\$|[$€£₹₩¥])\s?-?[0-9]", t, re.I):
        return True
    for m in re.finditer(r"\b([A-Za-z]{3})\s?-?\s?[0-9]", t):
        if m.group(1).upper() in CURRENCY_CODES and m.group(1).isupper():
            return True
    words = [w.casefold() for w in _WORD.findall(t)]
    for i, w in enumerate(words[:-1]):
        if (w in NUMBER_WORDS and w not in ("first", "second", "third", "k", "m", "once", "half") and
                re.fullmatch(_UNIT, words[i + 1])) or (w in CURRENCY_NAMES and i and words[i - 1] in NUMBER_WORDS):
            return True
    return False


def free_text_problem(text: str) -> str:
    """Why ``text`` is not free text a consumer may show as it is, or "" (the strict rule, L2/N6): no digit or other number
    character (Unicode Nd, No, Nl), no number word (cardinal, ordinal, fraction), no roman numeral next to a unit, no currency
    symbol (Sc), ISO 4217 code or currency name, and no invisible or control character."""
    if not isinstance(text, str):
        return "not a string"
    for ch in text:
        cat = unicodedata.category(ch)
        if cat in ("Nd", "No", "Nl"):
            return "a number character"
        if cat == "Sc":
            return "a currency symbol"
        if cat in ("Cf", "Cc", "Co", "Cs", "Cn") and ch not in "\t\n":
            return "an invisible or control character"
    t = unicodedata.normalize("NFKC", text)
    for w in _WORD.findall(t):
        low = w.lower()
        if low in NUMBER_WORDS or low.split("-")[0] in NUMBER_WORDS:
            return "a number word"
        if low in CURRENCY_NAMES or w in CURRENCY_CODES:
            return "a currency"
    for part in re.split(r"[-\s]+", t.lower()):
        if part in NUMBER_WORDS:
            return "a number word"
    if _ROMAN_UNIT.search(t):
        return "a roman numeral with a unit"
    return ""


def strip_figures(text: str, *, replacement: str = "...") -> str:
    """``text`` with every word that :func:`free_text_problem` refuses replaced (for producers that build free text from
    document text: a gap quoting a sentence, a path)."""
    t = "".join(ch for ch in unicodedata.normalize("NFKC", text) if unicodedata.category(ch) not in ("Cf", "Cc", "Co", "Cs", "Cn")
                or ch in "\t\n")
    out = re.sub(r"\S+", lambda m: replacement if free_text_problem(m.group(0)) else m.group(0), t)
    out = _ROMAN_UNIT.sub(replacement, out)
    return out if not free_text_problem(out) else re.sub(r"\S+", replacement, out)


_DIGIT_LETTERS = "abcdefghij"


def digit_free(text: str) -> str:
    """A lossless, digit-free spelling of an identifier (an extractor id or version, a linker version) for the wire, where
    free text holds no digit (N4): "q" is written "qq" and each digit d "q" + "abcdefghij"[d], so versions "1" and "2" stay
    distinct ("qb", "qc") and :func:`digit_spelled` reads the original back."""
    out = []
    for ch in text:
        if ch == "q":
            out.append("qq")
        elif "0" <= ch <= "9":
            out.append("q" + _DIGIT_LETTERS[ord(ch) - 48])
        else:
            out.append(ch)
    return "".join(out)


def digit_spelled(text: str) -> str:
    """The inverse of :func:`digit_free`."""
    out, i = [], 0
    while i < len(text):
        if text[i] == "q" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append("q" if nxt == "q" else str(_DIGIT_LETTERS.index(nxt)))
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def free_text(value: Any, name: str, *, max_len: int) -> str:
    v = req_str(value, name, max_len=max_len, allow_empty=True)
    if carries_figure(v):
        raise ResolvedFactError(f"{name} is free text and never states a figure (L2)")
    return v


_ALLOWED_NON_ASCII = set("€£₹₩\u00a0\u202f")


def raw_is_plain(raw: str) -> bool:
    """No format or invisible character (bidi controls, zero-width), no non-ASCII digit or look-alike letter: ASCII, plus
    the currency symbols and no-break spaces."""
    return isinstance(raw, str) and all(ord(ch) < 128 or ch in _ALLOWED_NON_ASCII for ch in raw) and \
        not any(unicodedata.category(ch) in ("Cf", "Cc") for ch in raw)


_MONTHS = {m: i for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                        "september", "october", "november", "december"), 1)}
_RATE_SUFFIX = re.compile(r"^(?P<head>.+?)\s*(?:per\s+(?P<per>hour|day|week|month|year|annum)|(?P<ly>hourly|daily|weekly|monthly|"
                          r"yearly|annually))$", re.I | re.ASCII)
_RATE_PER = {"hour": "hour", "hourly": "hour", "day": "day", "daily": "day", "week": "week", "weekly": "week",
             "month": "month", "monthly": "month", "year": "year", "yearly": "year", "annum": "year", "annually": "year"}


def _date_states(raw: str, iso: str) -> bool:
    text = " ".join(raw.split())
    if text == iso:
        return True
    m = re.fullmatch(r"(\d{1,2}) ([A-Za-z]+) (\d{4})", text, re.ASCII) or None
    if m:
        d, mon, y = m.group(1), m.group(2), m.group(3)
    else:
        m = re.fullmatch(r"([A-Za-z]+) (\d{1,2}), (\d{4})", text, re.ASCII)
        if not m:
            return False
        mon, d, y = m.group(1), m.group(2), m.group(3)
    month = _MONTHS.get(mon.lower())
    return month is not None and f"{int(y):04d}-{month:02d}-{int(d):02d}" == iso


#: Words that state the sign of a change or a signed value in front of its magnitude ("reduced by 10%", "a credit of USD 500").
SIGN_WORDS: Mapping[str, int] = {
    "reduced by": -1, "decreased by": -1, "lowered by": -1, "shortened by": -1, "less": -1, "minus": -1,
    "a credit of": -1, "increased by": 1, "raised by": 1, "extended by": 1, "plus": 1}
#: Words after the magnitude that state its sign: "50% adjustment (decreased)" is -50%. They are sign words as much as the
#: ones in front (:func:`sign_word` reports them): only a relative change states them.
SIGN_SUFFIXES: Mapping[str, int] = {
    "adjustment (decreased)": -1, "adjustment (reduced)": -1, "adjustment (lowered)": -1,
    "adjustment (increased)": 1, "adjustment (raised)": 1}
#: The raw forms of a stated absence (kind ``none``); ``deleted`` is the fixed form of a deletion.
NONE_RAWS: FrozenSet[str] = frozenset({"none", "nil", "n/a", "not applicable", "no fee", "no fees", "no charge",
                                       "free of charge", "waived", DELETED_RAW})
_NUMBER_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
                 "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty")
_QUALIFIERS = frozenset({"not", "no", "except", "excluding", "unless", "superseded", "deleted", "void", "replaced", "until",
                         "before", "after", "former", "previous", "old", "draft", "proposed"})
#: Nouns that make a number a duration, a percent or a rate, never a count.
_UNIT_NOUNS = frozenset({"day", "days", "week", "weeks", "month", "months", "year", "years", "hour", "hours", "percent",
                         "per", "cent", "pct", "mo", "mos", "yr", "yrs", "minute", "minutes", "second", "seconds"})
_COUNT_RE = re.compile(r"(?:(?P<w>[a-z]+(?:-[a-z]+)?) \()?(?P<n>[0-9]+)\)?(?: (?P<noun>[a-z]+))?", re.ASCII)
_SIGN_RE = re.compile(r"^(?P<pre>(?:[A-Z]{3}|US\$|[A-Z]{1,2}\$|[€£₹₩])?\s?)-(?=[0-9])")


def sign_word(raw: str) -> str:
    """The sign words a raw form starts with (:data:`SIGN_WORDS`), or ""."""
    low = " ".join(raw.replace("\u00a0", " ").split()).lower()
    return next((w for w in sorted(SIGN_WORDS, key=len, reverse=True) if low.startswith(w + " ")), "") or \
        next((w for w in sorted(SIGN_SUFFIXES, key=len, reverse=True) if low.endswith(" " + w)), "")


def _split_sign(text: str) -> Tuple[str, int, bool]:
    """``text`` without the words or the minus sign that state its sign, the sign, and whether a sign was stated."""
    low = text.lower()
    for words, sign in sorted(SIGN_WORDS.items(), key=lambda kv: -len(kv[0])):
        if low.startswith(words + " "):
            return text[len(words) + 1:], sign, True
    for words, sign in sorted(SIGN_SUFFIXES.items(), key=lambda kv: -len(kv[0])):
        if low.endswith(" " + words):
            return text[:-(len(words) + 1)], sign, True
    m = _SIGN_RE.match(text)
    if m:
        return m.group("pre") + text[m.end():], -1, True
    return text, 1, False


def _negated(v: TypedValue) -> Dict[str, Any]:
    key = v.value_key()
    if "amount" in key and isinstance(key["amount"], str):
        key["amount"] = key["amount"][1:] if key["amount"].startswith("-") else "-" + key["amount"]
    if "n" in key:
        key["n"] = -key["n"]
    return key


def raw_states_value(v: TypedValue) -> bool:
    """``v.raw`` is plain (:func:`raw_is_plain`) and, read by the strict parser of its kind, gives exactly ``v``: a faithful
    rendering, with no qualifying text and no other grouping or decimal form (G10). A no-break space reads as a space.

    The sign is stated by a minus sign, by one of :data:`SIGN_WORDS` in front of the magnitude ("reduced by 10%" is -10%) or by
    one of :data:`SIGN_SUFFIXES` after it ("10% adjustment (decreased)");
    a negative value needs a stated negative sign and a stated sign must agree with the value. A count may carry its number
    word and one plain noun ("three (3) sites"); a date is ISO or "13 January 2023" / "January 13, 2023"; ``none`` is one of
    :data:`NONE_RAWS`. A ``text`` value has no typed reading and states no figure."""
    from .typed_value import DOLLAR_CURRENCIES, parse_duration, parse_money, parse_percent
    if not isinstance(v, TypedValue) or not raw_is_plain(v.raw):
        return False
    text = " ".join(v.raw.replace("\u00a0", " ").replace("\u202f", " ").split())
    if v.kind is ValueKind.TEXT:
        # N2: a text value is its raw form, and states no figure
        return _plain_compare(v.raw) == _plain_compare(v.text) and not free_text_problem(v.raw)
    if v.kind is ValueKind.NONE:
        return text.lower() in NONE_RAWS
    if v.kind is ValueKind.DATE:
        return _date_states(text, v.date)
    body, sign, stated = _split_sign(text)
    if v.kind is ValueKind.RATE:
        m = _RATE_SUFFIX.match(body)
        if not m or v.quantity is None or v.per is None or \
                _RATE_PER[(m.group("per") or m.group("ly")).lower()] != v.per.value:
            return False
        head = ("-" if sign < 0 else "") + m.group("head") if stated else m.group("head")
        try:
            q = TypedValue.from_dict({**v.quantity.to_dict(), "raw": head})
        except (TypedValueError, ValueError):
            return False
        return raw_states_value(q)
    if v.kind is ValueKind.COUNT:
        m = _COUNT_RE.fullmatch(body)
        noun = (m.group("noun") or "") if m else ""
        if not m or noun in _QUALIFIERS or noun in CURRENCY_NAMES or noun.upper() in CURRENCY_CODES or noun in _UNIT_NOUNS:
            return False
        n = int(m.group("n"))
        w = m.group("w")
        if w is not None and (n >= len(_NUMBER_WORDS) or _NUMBER_WORDS[n] != w):
            return False
        return (sign * n) == v.n and (sign < 0) == (v.n < 0)
    parser = {ValueKind.MONEY: parse_money, ValueKind.DURATION: parse_duration, ValueKind.PERCENT: parse_percent}.get(v.kind)
    if parser is None:
        return False
    try:
        if v.kind is ValueKind.MONEY and v.currency in DOLLAR_CURRENCIES:
            got = parse_money(body, dollar=v.currency).value_key()      # "$24,100" states a dollar currency the family chose
        else:
            got = parser(body).value_key()
    except (TypedValueError, ValueError):
        return False
    return got == (_negated(v) if sign < 0 else v.value_key()) and (sign < 0) == _is_negative(v)


def _computed(v: Optional[TypedValue]) -> Optional[TypedValue]:
    return None if v is None else TypedValue.from_dict({**v.to_dict(), "raw": computed_raw(v)})


def _scale(base: TypedValue, factor: Decimal) -> Optional[TypedValue]:
    """``base`` x ``factor``, exactly; None when the result is not representable (sub-minor money, a kind that
    does not scale)."""
    try:
        if base.kind is ValueKind.MONEY:
            minor = _EXACT.multiply(Decimal(base.amount_minor), factor)
            if minor != minor.to_integral_value(context=_EXACT):
                return None
            return _computed(TypedValue(ValueKind.MONEY, "computed", amount_minor=int(minor), currency=base.currency,
                                        minor_exponent=base.minor_exponent))
        if base.kind in (ValueKind.DURATION, ValueKind.PERCENT):
            amount = _EXACT.multiply(Decimal(base.amount), factor)
            return _computed(TypedValue(base.kind, "computed", amount=amount, unit=base.unit))
        if base.kind is ValueKind.COUNT:
            n = _EXACT.multiply(Decimal(base.n), factor)
            return _computed(TypedValue.count(int(n), raw="computed")) if n == n.to_integral_value(context=_EXACT) else None
    except (ArithmeticError, TypedValueError):
        return None
    return None


def _is_negative(v: TypedValue) -> bool:
    if v.kind is ValueKind.MONEY:
        return v.amount_minor < 0
    if v.kind in (ValueKind.DURATION, ValueKind.PERCENT):
        return v.amount.startswith("-")
    if v.kind is ValueKind.COUNT:
        return v.n < 0
    if v.kind is ValueKind.RATE:
        return _is_negative(v.quantity)
    return False


def apply_relative(base: TypedValue, delta: TypedValue) -> Optional[TypedValue]:
    """The value a relative change gives: ``base + delta`` for the same kind and unit (percent: percentage points),
    or ``base x (100 + delta) / 100`` for a percent delta of a money, duration or count. None when the change cannot
    be computed exactly (different currencies or units, other kinds)."""
    try:
        if delta.kind is ValueKind.PERCENT and base.kind is not ValueKind.PERCENT:
            return _scale(base, _EXACT.divide(_EXACT.add(Decimal(100), Decimal(delta.amount)), Decimal(100)))
        if base.kind is not delta.kind:
            return None
        if base.kind is ValueKind.MONEY:
            if base.currency != delta.currency:
                return None
            exp = max(base.minor_exponent, delta.minor_exponent)
            total = (base.amount_minor * 10 ** (exp - base.minor_exponent)
                     + delta.amount_minor * 10 ** (exp - delta.minor_exponent))
            return _computed(TypedValue(ValueKind.MONEY, "computed", amount_minor=total, currency=base.currency,
                                        minor_exponent=base.minor_exponent)) if exp == base.minor_exponent else None
        if base.kind in (ValueKind.DURATION, ValueKind.PERCENT):
            if base.unit != delta.unit:
                return None
            return _computed(TypedValue(base.kind, "computed", amount=_EXACT.add(Decimal(base.amount), Decimal(delta.amount)),
                                        unit=base.unit))
        if base.kind is ValueKind.COUNT:
            return _computed(TypedValue.count(base.n + delta.n, raw="computed"))
    except (ArithmeticError, TypedValueError):
        return None
    return None


def apply_setref(referenced: TypedValue, multiplier: Optional[TypedValue]) -> Optional[TypedValue]:
    """The value a setref change gives: the referenced slot's value, times ``multiplier`` percent (100 if none)."""
    if multiplier is None:
        return referenced
    if multiplier.kind is not ValueKind.PERCENT:
        return None
    try:
        return _scale(referenced, _EXACT.divide(Decimal(multiplier.amount), Decimal(100)))
    except ArithmeticError:
        return None


def _req_date(value: Any, name: str, *, allow_empty: bool = False) -> str:
    if value == "" and allow_empty:
        return ""
    m = _DATE.match(value) if isinstance(value, str) else None
    if not m:
        raise ResolvedFactError(f"{name} must be a date YYYY-MM-DD, got {value!r}")
    try:
        _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        raise ResolvedFactError(f"{name} is not a calendar date: {value!r}") from None
    return value


def _enum(cls: Any, value: Any, name: str) -> Any:
    try:
        return cls(value)
    except ValueError:
        raise ResolvedFactError(f"{name} must be one of {[m.value for m in cls]}, got {value!r}") from None


def _value_dict(v: Optional[TypedValue]) -> Optional[Dict[str, Any]]:
    return None if v is None else v.to_dict()


def _value_from(d: Any) -> Optional[TypedValue]:
    return None if d is None else TypedValue.from_dict(d)


# ---------------------------------------------------------------------------------------------- parts
@dataclass(frozen=True)
class SlotRef:
    """The fact being resolved: a family and a slot key (defined term or caption), never a value."""

    family: str
    key: str
    label: str
    term: str = ""
    signed: bool = False   # the slot's value may be negative (a credit, a balance); otherwise a negative is refused

    def __post_init__(self) -> None:
        req_str(self.family, "slot.family")
        if unicodedata.normalize("NFC", self.family) != self.family:
            raise ResolvedFactError("slot.family is not in Unicode NFC form")
        for n in ("family", "key", "label", "term"):
            v = getattr(self, n)
            if isinstance(v, str) and any(unicodedata.category(ch) in ("Cf", "Cc", "Co", "Cn") for ch in v):
                # L3: an invisible character (zero-width, bidi control) would make two keys of one slot look alike
                raise ResolvedFactError(f"slot.{n} contains an invisible or control character")
        object.__setattr__(self, "key", normalize_key(req_str(self.key, "slot.key")))
        if unicodedata.normalize("NFC", self.key) != self.key:
            raise ResolvedFactError("slot.key is not in Unicode NFC form")
        req_str(self.label, "slot.label", max_len=500)
        free_text(self.label, "slot.label", max_len=500)
        free_text(self.term, "slot.term", max_len=500)
        if not isinstance(self.signed, bool):
            raise ResolvedFactError("slot.signed is a boolean")

    @property
    def ref(self) -> str:
        return f"{self.family}#slot:{self.key}"

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"family": self.family, "key": self.key, "label": self.label}
        if self.term:
            d["term"] = self.term
        if self.signed:
            d["signed"] = True
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "SlotRef":
        d = only_keys(data, required=("family", "key", "label"), optional=("term", "signed"), ctx="slot")
        return cls(d["family"], d["key"], d["label"], d.get("term", ""), d.get("signed", False))


class ContradictoryFact(ResolvedFactError):
    """A well-formed fact whose statuses, labels, value, time, scope or analysis contradict each other (a structurally broken
    record raises another error)."""


class SigningOrderIncomplete(ContradictoryFact):
    """A fact with a value whose changes the signing dates cannot order (owner S1, strict): refused, and reported with the
    reason ``signing_order_incomplete``."""


class _SigningOrderError(ResolvedFactError):
    pass


class StaleConfirmationError(ResolvedFactError):
    """A confirmation no longer matches the current documents, verifier or analysis time: it is void."""


class ConfirmationMismatchError(ResolvedFactError):
    """A confirmation is bound to something else than the item that carries it."""


def _check_confirmation_state(verification: Any, confirmation: Any, ctx: str) -> None:
    """``verified_human`` is decided by the record, never by the extractor: a person-verified item or relationship carries a
    :class:`~.analysis.HumanConfirmation`, and a record makes it ``verified_human`` and nothing else. So an item relabelled
    (a model item given a ``human`` or ``import`` extractor) cannot escape: it needs a record, and the record's binding covers
    the extractor."""
    if confirmation is not None and not isinstance(confirmation, HumanConfirmation):
        raise ResolvedFactError(f"{ctx}.confirmation must be a HumanConfirmation")
    if confirmation is not None and verification is not VerificationState.VERIFIED_HUMAN:
        raise ResolvedFactError(f"a person's confirmation makes the {ctx} verified_human")
    if verification is VerificationState.VERIFIED_HUMAN and confirmation is None:
        raise ResolvedFactError(f"{'an' if ctx[0] in 'aeiou' else 'a'} {ctx} verified by a person carries the recorded "
                                "confirmation")


#: Longest controlling text an evidence item carries.
MAX_EVIDENCE_TEXT = 4000
#: Largest character offset a controlling text may start or end at.
MAX_DOCUMENT_OFFSET = 1 << 31


def _plain_compare(text: str) -> str:
    return " ".join(text.replace("\u00a0", " ").replace("\u202f", " ").split())


_NEGATION_BEFORE = re.compile(r"\b(?:not|no|never|except|excluding|other\s+than|instead\s+of|rather\s+than|formerly|previously|"
                              r"was|were|replacing)\s*$", re.I)


_NEGATION_AFTER = re.compile(r"\W*(?:(?:is|are|shall\s+be|has\s+been|have\s+been|be|was|were)\s+(?:hereby\s+)?(?:deleted|removed|"
                             r"struck|void|revoked|cancelled|canceled|replaced|superseded|withdrawn)\b|(?:no\s+longer|shall\s+not|"
                             r"does\s+not|will\s+not|is\s+not|are\s+not)\b)", re.I)


def raw_in_text(raw: str, text: str) -> bool:
    """``raw`` occurs in ``text`` as whole tokens (never inside a longer figure: "36 months" is not in "136 months", nor after a
    currency: "USD 36 months"), at least once without a negation or a former-value word right before it ("not 36 months", "was
    36 months") and without a deletion or negation right after it ("36 months is deleted")."""
    r, t = _plain_compare(raw), _plain_compare(text)
    if not r:
        return False
    at = t.find(r)
    while at >= 0:
        end = at + len(r)
        b1 = t[at - 1] if at > 0 else " "
        b2 = t[at - 2] if at > 1 else " "
        a1 = t[end] if end < len(t) else " "
        a2 = t[end + 1] if end + 1 < len(t) else " "
        bounded = not b1.isalnum() and not (b1 in ".,-" and b2.isdigit()) and \
            not a1.isalnum() and not (a1 in ".,-" and a2.isdigit())
        prev = re.search(r"(\S+)\s*$", t[:at])
        if prev and (prev.group(1).upper() in CURRENCY_CODES or unicodedata.category(prev.group(1)[-1]) == "Sc"):
            bounded = False                  # "USD 36 months": the figure is read with another unit than the raw states
        if bounded and not _NEGATION_BEFORE.search(t[max(0, at - 30):at]) and not _NEGATION_AFTER.match(t[end:end + 60]):
            return True
        at = t.find(r, at + 1)
    return False


@dataclass(frozen=True)
class EvidenceText:
    """The controlling text of an evidence item: the verbatim characters ``[start, end)`` of the stored document the item
    names (``source_version`` / ``content_hash``). The contract checks that the text is what the span's ``quote_hash``
    digests and that a stated value's raw form is in it; it cannot read the document, so whether the text is really at
    those offsets is checked by the producer's source verifier (Context Runtime's ``verify_response_against_sources``)."""

    start: int
    end: int
    text: str

    def __post_init__(self) -> None:
        for n in ("start", "end"):
            v = getattr(self, n)
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= MAX_DOCUMENT_OFFSET:
                raise ResolvedFactError(f"evidence.text.{n} is an integer from 0 to {MAX_DOCUMENT_OFFSET}")
        if not isinstance(self.text, str) or not self.text:
            raise ResolvedFactError("evidence.text.text is the verbatim controlling text")
        if unicodedata.normalize("NFC", self.text) != self.text:
            raise ResolvedFactError("evidence.text.text is in Unicode NFC form, and its offsets are measured in NFC")
        if any(unicodedata.category(ch) in ("Cf", "Co", "Cs", "Cn") or (unicodedata.category(ch) == "Cc" and ch not in "\t\n\r")
               for ch in self.text):
            raise ResolvedFactError("evidence.text.text holds an invisible, bidi or control character")
        if len(self.text) > MAX_EVIDENCE_TEXT:
            raise ResolvedFactError(f"evidence.text.text is longer than {MAX_EVIDENCE_TEXT} characters")
        if self.end - self.start != len(self.text):
            raise ResolvedFactError("evidence.text spans exactly its text (end - start = its length)")

    def to_dict(self) -> Dict[str, Any]:
        return {"start": self.start, "end": self.end, "text": self.text}

    @classmethod
    def from_dict(cls, data: Any) -> "EvidenceText":
        d = only_keys(data, required=("start", "end", "text"), ctx="evidence.text")
        return cls(d["start"], d["end"], d["text"])


@dataclass(frozen=True)
class EvidenceItem:
    """One labelled piece of evidence: a graph item (``ref``) with its provenance, its role in the fact, the status
    it is rendered with, and its verification state. ``value`` is the value stated at this span (shown labelled,
    never as current unless the item controls an in-force fact)."""

    ref: str
    role: EvidenceRole
    status: FactStatus
    kind: EvidenceKind
    scope: ScopeRef
    source_id: str
    source_version: str
    content_hash: str
    span: EvidenceSpan
    extractor: Extractor
    verification: VerificationState
    value: Optional[TypedValue] = None
    effective_from: str = ""
    superseded_by: str = ""
    confirmation: Optional[HumanConfirmation] = None     # who accepted a model item, bound to what was shown
    text: Optional[EvidenceText] = None                  # the controlling text, bound to the span (required in v2)
    signed: str = ""                                     # the date its instrument was signed (later-signed wins, owner S1)
    prevails: str = ""                                   # a precedence clause: later_signed | earlier_signed | an instrument ref

    def __post_init__(self) -> None:
        req_str(self.ref, "evidence.ref")
        for n, cls in (("role", EvidenceRole), ("status", FactStatus), ("kind", EvidenceKind),
                       ("verification", VerificationState)):
            object.__setattr__(self, n, _enum(cls, getattr(self, n), f"evidence.{n}"))
        if not isinstance(self.scope, ScopeRef):
            raise ResolvedFactError("evidence.scope is required")
        req_str(self.source_id, "evidence.source_id")
        req_str(self.source_version, "evidence.source_version", max_len=200)
        req_hash(self.content_hash, "evidence.content_hash")
        if not isinstance(self.span, EvidenceSpan) or not isinstance(self.extractor, Extractor):
            raise ResolvedFactError("evidence needs its span and extractor")
        if self.value is not None and not isinstance(self.value, TypedValue):
            raise ResolvedFactError("evidence.value must be a TypedValue")
        _req_date(self.effective_from, "evidence.effective_from", allow_empty=True)
        req_str(self.superseded_by, "evidence.superseded_by", allow_empty=True)
        if self.verification is VerificationState.REFUTED:
            raise ResolvedFactError("a refuted item is kept for audit and is never part of a fact")
        if self.verification is VerificationState.VERIFIED_RULE and self.extractor.kind is not ExtractorKind.RULE:
            raise ResolvedFactError("verified_rule needs a rule extractor; a model item is verified by a person")
        _check_confirmation_state(self.verification, self.confirmation, "evidence item")
        if self.confirmation is not None and self.source_version not in self.confirmation.documents:
            raise ResolvedFactError("the confirmation does not cover this version of the evidence's document")
        if self.role is EvidenceRole.CONTROLLING and self.verification not in VERIFIED:
            raise ResolvedFactError("a proposed item never controls a fact")
        if self.status is FactStatus.SUPERSEDED and not self.superseded_by:
            raise ResolvedFactError("a superseded item names what superseded it")
        if self.ref.startswith("reg:"):
            try:
                reg, _path, sha = parse_instrument_ref(self.ref.split("#", 1)[0])
            except XContractsError as exc:
                raise ResolvedFactError(f"evidence.ref: {exc}") from None
            if (reg, sha) != (self.source_id, self.source_version):
                raise ResolvedFactError("evidence.ref names another document than its source_id / source_version")
            if self.scope.kind.value == "session_document" and self.scope.subject != reg:
                raise ResolvedFactError("evidence.ref names another registration than its scope")
        if self.role is EvidenceRole.SCHEDULED and not self.effective_from:
            raise ResolvedFactError("a scheduled item states the date it takes effect")
        if self.role is EvidenceRole.MEMBERSHIP and self.kind not in _MEMBERSHIP_KIND:
            raise ResolvedFactError(f"membership evidence is one of {sorted(k.value for k in _MEMBERSHIP_KIND)}")
        _req_date(self.signed, "evidence.signed", allow_empty=True)
        req_str(self.prevails, "evidence.prevails", allow_empty=True)
        if self.prevails and (self.kind is not EvidenceKind.PRECEDENCE_CLAUSE or not (
                self.prevails in PREVAILS_RULES or self.prevails.startswith("reg:"))):
            raise ResolvedFactError("evidence.prevails is a precedence clause's later_signed, earlier_signed or instrument ref")
        allowed = ROLES_OF_KIND[self.kind]
        if self.role not in allowed:
            # the role follows from the kind: a condition is never context, a change never a reference or an effect (S1-S6)
            raise ResolvedFactError(f"evidence {self.ref!r}: a {self.kind.value} item cannot have the role {self.role.value}")
        if self.value is not None and not raw_states_value(self.value):
            # G10: every value-bearing item's raw is a faithful rendering of its value, checked by the strict parser
            raise ResolvedFactError(f"evidence {self.ref!r}: its raw form {self.value.raw!r} does not state its value")
        if self.text is not None:
            if not isinstance(self.text, EvidenceText):
                raise ResolvedFactError("evidence.text must be an EvidenceText")
            if quote_hash(self.text.text) != self.span.quote_hash:
                raise ResolvedFactError(f"evidence {self.ref!r}: its controlling text is not what its span's quote_hash digests")
            if self.value is not None and self.value.raw != DELETED_RAW and not raw_in_text(self.value.raw, self.text.text):
                raise ResolvedFactError(f"evidence {self.ref!r}: its value's raw form is not in its controlling text (as whole "
                                        "tokens, unnegated)")

    @property
    def membership_kind(self) -> Optional[MembershipEvidence]:
        return _MEMBERSHIP_KIND.get(self.kind) if self.role is EvidenceRole.MEMBERSHIP else None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "ref": self.ref, "role": self.role.value, "status": self.status.value, "kind": self.kind.value,
            "scope": self.scope.to_dict(), "source_id": self.source_id, "source_version": self.source_version,
            "content_hash": self.content_hash, "span": self.span.to_dict(), "extractor": self.extractor.to_dict(),
            "verification": self.verification.value}
        if self.value is not None:
            d["value"] = self.value.to_dict()
        if self.effective_from:
            d["effective_from"] = self.effective_from
        if self.superseded_by:
            d["superseded_by"] = self.superseded_by
        if self.confirmation is not None:
            d["confirmation"] = self.confirmation.to_dict()
        if self.text is not None:
            d["text"] = self.text.to_dict()
        if self.signed:
            d["signed"] = self.signed
        if self.prevails:
            d["prevails"] = self.prevails
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "EvidenceItem":
        d = only_keys(data, required=("ref", "role", "status", "kind", "scope", "source_id", "source_version",
                                      "content_hash", "span", "extractor", "verification"),
                      optional=("value", "effective_from", "superseded_by", "confirmation", "text", "signed", "prevails"),
                      ctx="evidence")
        return cls(d["ref"], d["role"], d["status"], d["kind"], ScopeRef.from_dict(d["scope"]), d["source_id"],
                   d["source_version"], d["content_hash"], EvidenceSpan.from_dict(d["span"]),
                   Extractor.from_dict(d["extractor"]), d["verification"], _value_from(d.get("value")),
                   d.get("effective_from", ""), d.get("superseded_by", ""),
                   HumanConfirmation.from_dict(d["confirmation"]) if "confirmation" in d else None,
                   EvidenceText.from_dict(d["text"]) if "text" in d else None, d.get("signed", ""), d.get("prevails", ""))


#: Item fields resolution assigns (labels), which a confirmation does not cover; every other field is covered.
ITEM_LABEL_FIELDS = ("role", "status", "superseded_by", "verification", "confirmation")
#: Chain step fields a confirmation does not cover: its label and the record itself. The precedence clause that orders it is
#: covered: a confirmed change applied under another precedence is another relationship (a1).
STEP_LABEL_FIELDS = ("verification", "confirmation")
#: The fields of a confirmed relationship (``HumanConfirmation.relation``): exactly a chain step's content.
RELATION_FIELDS = ("change", "op", "spans", "effective_from", "condition_state", "precedence", "target")


def item_content(item: Any) -> Dict[str, Any]:
    """What a person confirms of an evidence item: its whole wire form except :data:`ITEM_LABEL_FIELDS`. ``item`` is an
    :class:`EvidenceItem` or its wire dict (a producer builds the same dict before the item exists)."""
    d = item.to_dict() if hasattr(item, "to_dict") else dict(item)
    return {k: v for k, v in d.items() if k not in ITEM_LABEL_FIELDS}


def step_content(step: Any) -> Dict[str, Any]:
    """What a person confirms of a relationship: a chain step's whole wire form except :data:`STEP_LABEL_FIELDS`."""
    d = step.to_dict() if hasattr(step, "to_dict") else dict(step)
    return {k: v for k, v in d.items() if k not in STEP_LABEL_FIELDS}


def binding_of_item(slot: "SlotRef", item: Any, *, relation: Optional[Dict[str, Any]], verifier_version: str,
                    documents: Iterable[str]) -> str:
    """:func:`~.analysis.binding_of` (v3) for an evidence item of the fact of ``slot``: the slot's wire form, the item's content
    (:func:`item_content`) and the confirmed relationship (:func:`step_content` of the step that applies it, or None)."""
    return binding_of(slot=slot.to_dict(), item=item_content(item), relation=relation, verifier_version=verifier_version,
                      documents=documents)


def admissible(item: EvidenceItem, *, bound: bool) -> bool:
    """Whether ``item`` may take part in computing anything of a fact (its value, its base, a reference, a status, an
    alternative, a decision entry's value). True only for an item that is

    * verified: ``verified_rule`` by a rule extractor (no confirmation), or ``verified_human`` with its person's record
      (the record's binding is checked against the item by the fact before anything is computed);
    * bound: its value's raw form states its value (strict parse), and, when ``bound`` (a ``v2`` fact), it carries its
      controlling text (:class:`EvidenceText`, checked against its span when the item was built);
    * consistent in role and status: superseded exactly when labelled superseded; never a scheduled item (listed, never applied).

    Everything that computes reads :class:`Admitted` items only; inadmissible items are kept for labelling and audit."""
    if item.verification is VerificationState.VERIFIED_RULE:
        if item.extractor.kind is not ExtractorKind.RULE or item.confirmation is not None:
            return False
    elif item.verification is VerificationState.VERIFIED_HUMAN:
        if item.confirmation is None:
            return False
    else:
        return False
    if (item.role is EvidenceRole.SUPERSEDED) != (item.status is FactStatus.SUPERSEDED):
        return False
    if item.role is EvidenceRole.SCHEDULED:
        return False
    if item.value is not None and not raw_states_value(item.value):
        return False
    if bound and item.text is None:
        return False
    return True


_ADMITTED_TOKEN = object()


class Admitted(tuple):
    """The admissible items of one fact (:func:`admissible`), computed once. The functions that compute values take this
    type and refuse a plain tuple of evidence items, so an inadmissible item cannot reach them. It can only be built by
    :meth:`of`, which filters through :func:`admissible` (N8): a direct construction raises."""

    __slots__ = ()

    def __new__(cls, items: Iterable[EvidenceItem] = (), seal: Any = None) -> "Admitted":
        if seal is not _ADMITTED_TOKEN:
            raise TypeError("Admitted is built only by Admitted.of, which admits through resolved.admissible")
        return super().__new__(cls, items)

    @classmethod
    def of(cls, evidence: Iterable[EvidenceItem], *, bound: bool) -> "Admitted":
        return cls(tuple(e for e in evidence if admissible(e, bound=bound)), _ADMITTED_TOKEN)

    def ref(self, ref: str) -> Tuple[EvidenceItem, ...]:
        return tuple(e for e in self if e.ref == ref)


def _need_admitted(items: Any) -> "Admitted":
    if not isinstance(items, Admitted) or not all(isinstance(e, EvidenceItem) and admissible(e, bound=e.text is not None)
                                                   for e in items):
        raise TypeError("value computation reads only the admissible items of a fact (Admitted), never its raw evidence")
    return items


#: The registered transformations a derived value may come from. Each is exact: no rounding is applied, and a result that is
#: not exactly representable (a sub-minor money amount) is no value at all.
TRANSFORMATIONS: Mapping[str, str] = {
    "relative/v1": "base + delta for the same kind and unit (percent: percentage points), or base x (100 + delta) / 100 for a "
                   "percent delta of a money, duration or count; exact",
    "setref/v1": "the referenced value x multiplier / 100 (the referenced value when there is no multiplier); exact",
}
ROUNDING_EXACT = "exact"


@dataclass(frozen=True)
class Derivation:
    """How a derived (computed) value was obtained: the registered ``transformation``, its ``inputs`` (the evidence refs
    read, in the order they were applied: the original statements, then each change of the chain), the ``rounding`` rule
    (always ``exact``) and the ``result``. The validator recomputes it from the fact's admissible items."""

    transformation: str
    inputs: Tuple[str, ...]
    result: TypedValue
    rounding: str = ROUNDING_EXACT

    def __post_init__(self) -> None:
        if self.transformation not in TRANSFORMATIONS:
            raise ResolvedFactError(f"derivation.transformation is one of {sorted(TRANSFORMATIONS)}")
        inputs = (self.inputs,) if isinstance(self.inputs, str) else tuple(self.inputs)
        if not inputs:
            raise ResolvedFactError("a derivation names its inputs")
        for r in inputs:
            req_str(r, "derivation.inputs[]")
        object.__setattr__(self, "inputs", inputs)
        if not isinstance(self.result, TypedValue):
            raise ResolvedFactError("derivation.result is a TypedValue")
        if self.rounding != ROUNDING_EXACT:
            raise ResolvedFactError(f"derivation.rounding is {ROUNDING_EXACT!r}")

    def to_dict(self) -> Dict[str, Any]:
        return {"transformation": self.transformation, "inputs": list(self.inputs), "result": self.result.to_dict(),
                "rounding": self.rounding}

    @classmethod
    def from_dict(cls, data: Any) -> "Derivation":
        d = only_keys(data, required=("transformation", "inputs", "result", "rounding"), ctx="derivation")
        if not isinstance(d["inputs"], list):
            raise ResolvedFactError("derivation.inputs is a list")
        return cls(d["transformation"], tuple(d["inputs"]), TypedValue.from_dict(d["result"]), d["rounding"])


def derive(chain: Tuple["ChainStep", ...], index: int, items: Admitted, *,
           signed: bool) -> Tuple[Optional[TypedValue], Tuple[str, ...], str]:
    """The value in force right after chain step ``index`` (following the chain in its applied order), computed from the
    admissible ``items`` only, with the refs it read and the transformation of the last computing step ("" when the step
    sets a stated value). Before the first step it is the value every admissible original statement (superseded, not a
    change of the chain) agrees on; statements that disagree, or none at all, give no value."""
    items = _need_admitted(items)
    if index < 0:
        changes = {s.change for s in chain}
        originals = [e for e in items if e.role is EvidenceRole.SUPERSEDED and e.ref not in changes and e.value is not None
                     and e.kind is not EvidenceKind.CHANGE]
        if not originals or any(e.value.value_key() != originals[0].value.value_key() for e in originals):
            return None, (), ""
        return originals[0].value, tuple(sorted({e.ref for e in originals})), ""
    step = chain[index]
    cited = items.ref(step.change)
    if step.verification not in VERIFIED or not cited:
        return None, (), ""
    by_ref = {e.ref: e for e in items}
    removed = voided_steps(chain[:index + 1], by_ref)
    if removed:
        # a revocation or a void patch: the value is the chain without what is voided (owner decision B)
        kept = tuple(st for i, st in enumerate(chain[:index + 1]) if i not in removed)
        voided = {st.change for i, st in enumerate(chain[:index + 1]) if i in removed}
        rest = Admitted.of((e for e in items if e.ref not in voided), bound=False)
        if kept:
            return derive(kept, len(kept) - 1, rest, signed=signed)
        # everything was voided: the original statements apply again, as they all state it
        restored = [e for e in rest if e.kind is not EvidenceKind.CHANGE and e.value is not None and
                    e.role in (EvidenceRole.SUPERSEDED, EvidenceRole.CONTROLLING)]
        if not restored or any(e.value.value_key() != restored[0].value.value_key() for e in restored):
            return None, (), ""
        return restored[0].value, tuple(sorted({e.ref for e in restored})), ""
    stated = next((e.value for e in cited if e.value is not None), None)
    if step.op in ("set", "patch"):   # a patch with a stated value sets that value at its place in the chain
        return stated, (step.change,) if stated is not None else (), ""
    if step.op == "relative":
        base, used, _t = derive(chain, index - 1, items, signed=signed)
        result = apply_relative(base, stated) if base is not None and stated is not None else None
        used, transformation = (*used, step.change), "relative/v1"
    elif step.op == "setref":
        refs = [e for e in items if e.role is EvidenceRole.REFERENCE and e.value is not None]
        result = apply_setref(refs[0].value, stated) if len(refs) == 1 else None
        used, transformation = (refs[0].ref, step.change) if len(refs) == 1 else (), "setref/v1"
    else:
        return None, (), ""
    if result is None or (not signed and _is_negative(result)):
        return None, (), ""
    return result, used, transformation


def value_after(chain: Tuple["ChainStep", ...], index: int, items: Admitted, *, signed: bool) -> Optional[TypedValue]:
    """:func:`derive`'s value."""
    return derive(chain, index, items, signed=signed)[0]


@dataclass(frozen=True)
class ChainStep:
    """One change in the order it was applied. ``spans`` names the scopes the change and its target live in (two
    when the change is registered in another folder than what it changes)."""

    change: str
    op: str
    verification: VerificationState
    spans: Tuple[ScopeRef, ...]
    effective_from: str = ""
    condition_state: ConditionState = ConditionState.NOT_APPLICABLE
    precedence: str = ""
    confirmation: Optional[HumanConfirmation] = None     # a person-verified relationship carries the record
    target: str = ""                                     # revoke: the instrument ref it voids; patch: the change ref

    def __post_init__(self) -> None:
        req_str(self.change, "chain.change")
        req_str(self.target, "chain.target", allow_empty=True)
        if self.target and self.op not in ("revoke", "patch"):
            raise ResolvedFactError("only a revocation or a patch names a target")
        if self.op == "revoke" and not self.target.startswith("reg:"):
            raise ResolvedFactError("a revocation names the instrument it voids (a reg: ref)")
        if self.op not in CHANGE_OPS:
            raise ResolvedFactError(f"chain.op must be one of {list(CHANGE_OPS)}, got {self.op!r}")
        object.__setattr__(self, "verification", _enum(VerificationState, self.verification, "chain.verification"))
        if self.verification is VerificationState.REFUTED:
            raise ResolvedFactError("a refuted change is never part of a chain")
        object.__setattr__(self, "condition_state", _enum(ConditionState, self.condition_state,
                                                          "chain.condition_state"))
        spans = (self.spans,) if isinstance(self.spans, ScopeRef) else tuple(self.spans)
        if not spans or not all(isinstance(s, ScopeRef) for s in spans):
            raise ResolvedFactError("chain.spans names at least one scope")
        uniq = {s.key(): s for s in spans}
        object.__setattr__(self, "spans", tuple(uniq[k] for k in sorted(uniq)))
        _req_date(self.effective_from, "chain.effective_from", allow_empty=True)
        req_str(self.precedence, "chain.precedence", allow_empty=True)
        _check_confirmation_state(self.verification, self.confirmation, "chain step")

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"change": self.change, "op": self.op, "verification": self.verification.value,
                             "spans": [s.to_dict() for s in self.spans],
                             "condition_state": self.condition_state.value}
        if self.effective_from:
            d["effective_from"] = self.effective_from
        if self.precedence:
            d["precedence"] = self.precedence
        if self.confirmation is not None:
            d["confirmation"] = self.confirmation.to_dict()
        if self.target:
            d["target"] = self.target
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "ChainStep":
        d = only_keys(data, required=("change", "op", "verification", "spans", "condition_state"),
                      optional=("effective_from", "precedence", "confirmation", "target"), ctx="chain step")
        return cls(d["change"], d["op"], d["verification"], tuple(ScopeRef.from_dict(s) for s in d["spans"]),
                   d.get("effective_from", ""), d["condition_state"], d.get("precedence", ""),
                   HumanConfirmation.from_dict(d["confirmation"]) if "confirmation" in d else None, d.get("target", ""))


@dataclass(frozen=True)
class ResolutionBasis:
    """Why the fact has its status: ``later_effective``, ``precedence_clause`` (``ref`` = the clause), ...."""

    kind: BasisKind
    ref: str = ""
    detail: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", _enum(BasisKind, self.kind, "basis.kind"))
        req_str(self.ref, "basis.ref", allow_empty=True)
        free_text(self.detail, "basis.detail", max_len=500)
        if self.kind is BasisKind.PRECEDENCE_CLAUSE and not self.ref:
            raise ResolvedFactError("a precedence basis names the precedence clause")

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"kind": self.kind.value}
        if self.ref:
            d["ref"] = self.ref
        if self.detail:
            d["detail"] = self.detail
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "ResolutionBasis":
        d = only_keys(data, required=("kind",), optional=("ref", "detail"), ctx="basis")
        return cls(d["kind"], d.get("ref", ""), d.get("detail", ""))


@dataclass(frozen=True)
class Alternative:
    """A candidate value of a fact that withholds its value: before/after a condition, or one side of a conflict."""

    refs: Tuple[str, ...]
    basis: BasisKind
    value: Optional[TypedValue] = None
    applies_from: str = ""

    def __post_init__(self) -> None:
        refs = (self.refs,) if isinstance(self.refs, str) else tuple(self.refs)
        if not refs:
            raise ResolvedFactError("an alternative names the evidence it comes from")
        for r in refs:
            req_str(r, "alternative.ref")
        object.__setattr__(self, "refs", tuple(sorted(set(refs))))
        object.__setattr__(self, "basis", _enum(BasisKind, self.basis, "alternative.basis"))
        if self.value is not None and not isinstance(self.value, TypedValue):
            raise ResolvedFactError("alternative.value must be a TypedValue")
        _req_date(self.applies_from, "alternative.applies_from", allow_empty=True)

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"refs": list(self.refs), "basis": self.basis.value}
        if self.value is not None:
            d["value"] = self.value.to_dict()
        if self.applies_from:
            d["applies_from"] = self.applies_from
        return d

    @classmethod
    def from_dict(cls, data: Any) -> "Alternative":
        d = only_keys(data, required=("refs", "basis"), optional=("value", "applies_from"), ctx="alternative")
        return cls(tuple(d["refs"]), d["basis"], _value_from(d.get("value")), d.get("applies_from", ""))


# ---------------------------------------------------------------------------------------------- rendering
@dataclass(frozen=True)
class RenderRule:
    """The normative rendering obligation of one status. ``label`` is the meaning a consumer must convey (its
    wording may differ; its content may not). ``may_present_value_as_current`` is False for every status (H2): the table is
    not a path to a current figure; only a validated decision is."""

    status: FactStatus
    may_show_lines: bool
    may_present_value_as_current: bool
    shows: str          # value | candidates | evidence | nothing
    label: str

    def to_dict(self) -> Dict[str, Any]:
        return {"status": self.status.value, "may_show_lines": self.may_show_lines,
                "may_present_value_as_current": self.may_present_value_as_current, "shows": self.shows,
                "label": self.label}


RENDERING: Mapping[FactStatus, RenderRule] = {r.status: r for r in (
    RenderRule(FactStatus.IN_FORCE, True, False, "value",
               "in force as of {as_of}: {value} (from {controlling}); the chain is listed"),
    RenderRule(FactStatus.DELETED, True, False, "value",
               "deleted by {controlling} from {effective_from}; no value applies"),
    RenderRule(FactStatus.SUPERSEDED, True, False, "evidence",
               "replaced by {superseded_by} from {effective_from}; no current value is stated"),
    RenderRule(FactStatus.CONDITIONAL, True, False, "candidates",
               "{new} applies from {condition}; whether {condition} happened is not stated in the documents"),
    RenderRule(FactStatus.CONFLICTED, True, False, "candidates",
               "documents change this differently and nothing in them says which prevails"),
    RenderRule(FactStatus.UNRESOLVED, True, False, "evidence",
               "a change in {source} may apply to this; which provision it changes cannot be told"),
    RenderRule(FactStatus.NOT_STATED, True, False, "evidence",
               "closest passages, not a checked answer"),
    RenderRule(FactStatus.INCOMPLETE, False, False, "nothing",
               "withheld: {reason}"),
)}

#: Statuses whose fact carries a value that may be presented as current.
VALUE_STATUSES: FrozenSet[FactStatus] = frozenset({FactStatus.IN_FORCE, FactStatus.DELETED})


def render_rule(status: Any) -> RenderRule:
    return RENDERING[_enum(FactStatus, status, "status")]


# ---------------------------------------------------------------------------------------------- the fact
def _tuple(value: Any, cls: Any, name: str) -> tuple:
    items = tuple(value) if not isinstance(value, (str, cls)) else (value,)
    if not all(isinstance(i, cls) for i in items):
        raise ResolvedFactError(f"{name} must hold {cls.__name__} values")
    return items


@dataclass(frozen=True)
class ResolvedFact:
    """The resolved state of one slot as of one date, for one reader scope and snapshot. See the module doc for
    the status rules; :meth:`__post_init__` enforces them."""

    slot: SlotRef
    as_of: str
    status: FactStatus
    evidence: Tuple[EvidenceItem, ...]
    completeness: Completeness
    snapshot_id: str
    reader_scope: ReaderScope
    value: Optional[TypedValue] = None
    chain: Tuple[ChainStep, ...] = ()
    basis: Tuple[ResolutionBasis, ...] = ()
    alternatives: Tuple[Alternative, ...] = ()
    uncertainty: Tuple[Uncertainty, ...] = ()
    gaps: Tuple[str, ...] = ()
    analysis: Optional[FactAnalysis] = None      # how completely the documents behind the fact were analysed
    derivation: Optional[Derivation] = None      # how a computed value was derived (required for one in v2)

    def __post_init__(self) -> None:
        if not isinstance(self.slot, SlotRef):
            raise ResolvedFactError("slot must be a SlotRef")
        _req_date(self.as_of, "as_of")
        object.__setattr__(self, "status", _enum(FactStatus, self.status, "status"))
        if not isinstance(self.completeness, Completeness):
            raise ResolvedFactError("completeness must be a graph Completeness")
        req_hash(self.snapshot_id, "snapshot_id")
        if not isinstance(self.reader_scope, ReaderScope):
            raise ResolvedFactError("reader_scope must be a ReaderScope")
        if self.value is not None and not isinstance(self.value, TypedValue):
            raise ResolvedFactError("value must be a TypedValue or None")
        object.__setattr__(self, "evidence", tuple(sorted(_tuple(self.evidence, EvidenceItem, "evidence"),
                                                          key=lambda e: (e.ref, e.role.value))))
        object.__setattr__(self, "chain", _tuple(self.chain, ChainStep, "chain"))
        object.__setattr__(self, "basis", _tuple(self.basis, ResolutionBasis, "basis"))
        object.__setattr__(self, "alternatives", _tuple(self.alternatives, Alternative, "alternatives"))
        object.__setattr__(self, "uncertainty", tuple(sorted(
            {_enum(Uncertainty, u, "uncertainty") for u in (self.uncertainty or ())}, key=lambda u: u.value)))
        gaps = tuple(self.gaps)
        for g in gaps:
            req_str(g, "gap", max_len=500)
            free_text(g, "gap", max_len=500)
        object.__setattr__(self, "gaps", gaps)
        if self.analysis is not None and not isinstance(self.analysis, FactAnalysis):
            raise ResolvedFactError("analysis must be a FactAnalysis")
        if self.derivation is not None and not isinstance(self.derivation, Derivation):
            raise ResolvedFactError("derivation must be a Derivation")
        # the confirmations are checked first: a person-verified item is admissible only with a record bound to it
        self._check_confirmations()
        try:
            self._check_scope()
            self._check_status()
            self._check_analysis()
        except (StaleConfirmationError, ConfirmationMismatchError):
            raise
        except _SigningOrderError as exc:
            raise SigningOrderIncomplete(str(exc)) from None
        except ResolvedFactError as exc:
            # a well-formed fact whose statuses, labels, value, time or scope contradict each other
            raise ContradictoryFact(str(exc)) from None

    def _check_analysis(self) -> None:
        """The analysis covers every document of the evidence, lists no unrelated complete document, and a value is shown only
        on a complete analysis (every reason withholds: owner decision 2026-12-06)."""
        a = self.analysis
        if a is None:
            return
        unbound = sorted(e.ref for e in self.evidence if e.text is None)
        if unbound:
            raise ResolvedFactError(f"{len(unbound)} evidence item(s) carry no controlling text; a v2 fact binds every item "
                                    "to its text")
        self._check_free_text()
        if self.status is FactStatus.DELETED:
            for c in self.evidence:
                if c.role is EvidenceRole.CONTROLLING and not DELETION_WORDING.search(c.text.text):
                    raise ResolvedFactError("a deletion's controlling text states a deletion (N11)")
        keys = {x.key for x in a.documents}
        cited = {(e.source_id, e.source_version) for e in self.evidence}
        missing = sorted(cited - keys)
        if missing:
            raise ResolvedFactError(f"the analysis does not cover {len(missing)} document(s) of the evidence")
        confirmed = {d for e in self.evidence if e.confirmation is not None for d in e.confirmation.documents}
        for x in a.documents:
            # a document that is not evidence is related only if something in it is unresolved, or a confirmation of the
            # fact depended on it (its family documents); any other listing is unrelated
            if x.key not in cited and x.complete and x.source_version not in confirmed:
                raise ResolvedFactError("the analysis lists a complete document that is not evidence of the fact")
        if self.status in VALUE_STATUSES and not a.complete:
            raise ResolvedFactError(f"a {self.status.value} fact needs a complete analysis; "
                                    f"{sorted(r.value for r in a.all_reasons) or ['no document analysed']} withholds its value")

    def _check_confirmations(self) -> None:
        """Every confirmation is bound to this fact's slot, the item's value, span, document and extractor, and to the
        current documents and verifier (:func:`~.analysis.binding_of`); a chain step's record is its evidence item's."""
        current = {e.source_version for e in self.evidence}
        if self.analysis is not None:
            current |= {x.source_version for x in self.analysis.documents}
        by_ref: Dict[str, HumanConfirmation] = {}
        for e in self.evidence:
            c = e.confirmation
            if c is None:
                continue
            stale = sorted(set(c.documents) - current)
            if stale:
                raise StaleConfirmationError(f"the confirmation of {e.ref!r} names {len(stale)} document version(s) that are "
                                             "not current; it is void")
            want = binding_of_item(self.slot, e, relation=c.relation, verifier_version=c.verifier_version,
                                   documents=c.documents)
            if want != c.binding:
                raise ConfirmationMismatchError(f"the confirmation of {e.ref!r} is bound to something else (the slot, the item "
                                                "or its relationship, the verifier or the documents)")
            applying = [st for st in self.chain if st.change == e.ref]
            if c.relation is not None:
                try:
                    as_step = ChainStep.from_dict({**c.relation, "verification": "verified_rule"})
                except (GraphContractError, KeyError, TypeError, ValueError):
                    raise ConfirmationMismatchError(f"the confirmed relationship of {e.ref!r} is not a chain step's content") from None
                if step_content(as_step) != c.relation or set(c.relation) - set(RELATION_FIELDS) or as_step.change != e.ref:
                    raise ConfirmationMismatchError(f"the confirmed relationship of {e.ref!r} is not exactly a chain step's content "
                                                    "for that item")
            if len(applying) > 1:
                raise ConfirmationMismatchError(f"the confirmed item {e.ref!r} is applied by more than one step")
            for st in applying:
                if c.relation is None or step_content(st) != c.relation:
                    raise ConfirmationMismatchError(f"chain step {st.change!r} applies the confirmed item in another relationship "
                                                    "than the one confirmed (operation, date, condition or scopes)")
            if c.relation is not None and not applying and not (e.effective_from and e.effective_from > self.as_of):
                # CE5: a confirmed relationship whose step is gone (and that is not merely scheduled after as_of) is void
                raise ConfirmationMismatchError(f"the confirmed relationship of {e.ref!r} is applied by no step of the chain")
            if self.analysis is not None:
                if c.verifier_version != self.analysis.verifier_version:
                    raise StaleConfirmationError(f"the confirmation of {e.ref!r} was given under another verifier version")
                if parse_utc(c.at, "confirmation.at") > parse_utc(self.analysis.analysed_at, "analysis.analysed_at"):
                    raise StaleConfirmationError(f"the confirmation of {e.ref!r} is dated after the analysis")
            prev = by_ref.setdefault(e.ref, c)
            if prev != c:
                raise ConfirmationMismatchError(f"evidence {e.ref!r} carries two different confirmations")
        for s in self.chain:
            if s.confirmation is not None and by_ref.get(s.change) != s.confirmation:
                raise ConfirmationMismatchError(f"chain step {s.change!r} is confirmed by a record its evidence does not carry")

    # ------------------------------------------------------------------ rules
    def _check_scope(self) -> None:
        """Every item lies inside the reader scope, and every ref a fact names is one of its evidence items."""
        keys = [(e.ref, e.role) for e in self.evidence]
        if len(set(keys)) != len(keys):
            raise ResolvedFactError("an evidence item is listed twice in the same role")
        labels: Dict[str, FactStatus] = {}
        for e in self.evidence:
            if labels.setdefault(e.ref, e.status) is not e.status:
                raise ResolvedFactError(f"evidence {e.ref!r} is listed with two different statuses")
            if not self.reader_scope.contains(e.scope):
                raise ResolvedFactError(f"evidence {e.ref!r} comes from a scope outside the reader scope")
        refs = {e.ref for e in self.evidence}
        for step in self.chain:
            if not all(self.reader_scope.contains(s) for s in step.spans):
                raise ResolvedFactError(f"chain step {step.change!r} spans a scope outside the reader scope")
            if step.change not in refs:
                raise ResolvedFactError(f"chain step {step.change!r} is not among the evidence")
            cited = [e for e in self.evidence if e.ref == step.change]
            # a wrapper's label is never trusted over the item it cites: the step's verification is its item's
            if any(e.verification is not step.verification for e in cited):
                raise ResolvedFactError(f"chain step {step.change!r} is labelled {step.verification.value}, but the item it "
                                        "cites is not")
            if step.verification is VerificationState.VERIFIED_HUMAN and \
                    any(e.confirmation is None or e.confirmation != step.confirmation for e in cited):
                raise ResolvedFactError(f"chain step {step.change!r} is person-verified without its item's bound record")
            if any(e.extractor.kind is ExtractorKind.MODEL and e.confirmation is None for e in cited) and \
                    self.status in VALUE_STATUSES:
                raise ResolvedFactError(f"chain step {step.change!r} cites an unconfirmed model item")
            if any(e.role is EvidenceRole.SCHEDULED for e in cited):
                raise ResolvedFactError(f"chain step {step.change!r} cites a scheduled item, which is never applied")
            if self.status in VALUE_STATUSES and len(self.admitted.ref(step.change)) != len(cited):
                raise ResolvedFactError(f"chain step {step.change!r} cites an item that is not admissible (unverified, "
                                        "unbound or mislabelled); a fact with a value applies admissible changes only")
            if any(e.effective_from != step.effective_from for e in cited):
                raise ResolvedFactError(f"chain step {step.change!r} is dated {step.effective_from or 'nothing'}, "
                                        "not the date of the item it cites")
            if step.effective_from > self.as_of:
                raise ResolvedFactError(f"chain step {step.change!r} takes effect after as_of; it is not applied")
            if step.precedence and step.precedence not in self._precedence_refs():
                raise ResolvedFactError(f"chain step {step.change!r} names a precedence clause that is not verified "
                                        "precedence evidence of this fact")
        for e in self.evidence:
            if e.superseded_by and e.superseded_by not in refs:
                raise ResolvedFactError(f"evidence {e.ref!r} is superseded by {e.superseded_by!r}, which is not "
                                        "among the evidence")
        for a in self.alternatives:
            missing = [r for r in a.refs if r not in refs]
            if missing:
                raise ResolvedFactError(f"alternative cites {missing}, which are not among the evidence")
            self._check_alternative(a)
        self._check_sign_words()
        for b in self.basis:
            if b.ref and b.ref not in refs:
                raise ResolvedFactError(f"basis {b.kind.value} names {b.ref!r}, which is not among the evidence")
            if b.kind is BasisKind.PRECEDENCE_CLAUSE and b.ref not in self._precedence_refs():
                raise ResolvedFactError("a precedence basis needs the clause as verified precedence evidence")

    def _check_sign_words(self) -> None:
        """N5x: sign words ("extended by", "less", "a credit of", ...) state a relative delta only: an item whose raw form starts
        with them is a change, never applied by a set or patch step; "a credit of" only on a signed slot; and a fact's value
        never starts with them (a stated in-force value is a value, not a delta)."""
        if self.value is not None and sign_word(self.value.raw):
            raise ResolvedFactError("a fact's value states a value, never a change of one (sign words)")
        ops = {}
        for st in self.chain:
            ops.setdefault(st.change, set()).add(st.op)
        for e in self.evidence:
            w = sign_word(e.value.raw) if e.value is not None else ""
            if not w:
                continue
            if e.kind is not EvidenceKind.CHANGE or ops.get(e.ref, set()) & {"set", "patch"}:
                raise ResolvedFactError(f"evidence {e.ref!r} states a change ({w!r}): only a relative change does")
            if w == "a credit of" and not self.slot.signed:
                raise ResolvedFactError("a credit is a value of a signed slot only")

    def _check_free_text(self) -> None:
        """N6: in a v2 fact every free-text field follows the strict rule (:func:`free_text_problem`)."""
        fields = [("slot.label", self.slot.label), ("slot.term", self.slot.term)]
        fields += [("basis.detail", b.detail) for b in self.basis] + [("gap", g) for g in self.gaps]
        for e in self.evidence:
            fields.append(("evidence.span.locator", e.span.locator))
            fields += [("evidence.extractor.id", e.extractor.id), ("evidence.extractor.version", e.extractor.version)]
            if not e.ref.startswith("reg:"):
                fields.append(("evidence.ref", e.ref))
            if e.confirmation is not None:
                fields += [("confirmation.person", e.confirmation.person),
                           ("confirmation.approval_ref", e.confirmation.approval_ref),
                           ("confirmation.signature_ref", e.confirmation.signature_ref)]
        for x in self.analysis.documents:
            fields += [("analysis.detail", x.detail), ("analysis.path", x.path)]
        for name, text in fields:
            why = free_text_problem(text or "")
            if why:
                raise ResolvedFactError(f"{name} is free text and holds {why} (the strict free-text rule)")

    @property
    def admitted(self) -> "Admitted":
        """The admissible items (:func:`admissible`), derived from the evidence on every access: no stored set to replace."""
        return Admitted.of(self.evidence, bound=self.analysis is not None)

    def _check_alternative(self, a: "Alternative") -> None:
        """An alternative is exactly a cited admissible item's value and date (CE3): its value, raw included, is the value an
        admissible cited item states, every cited item that states a value agrees with it, and ``applies_from`` is that
        item's effective date. A wrapper never carries a figure its items do not."""
        cited = [e for e in self.evidence if e.ref in a.refs]
        stated = [e for e in cited if e.value is not None]
        if a.value is None:
            if a.applies_from and not any(e.effective_from == a.applies_from for e in self.admitted if e.ref in a.refs):
                raise ResolvedFactError("an alternative's date is the date of an admissible item it cites")
            return
        source = [e for e in self.admitted if e.ref in a.refs and e.value is not None and
                  e.value.to_dict() == a.value.to_dict()]
        if not source:
            raise ResolvedFactError("an alternative's value is not, in full (raw included), what an admissible item it cites "
                                    "states")
        if any(e.value.value_key() != a.value.value_key() for e in stated):
            raise ResolvedFactError("an alternative cites items that state other values")
        if not any(e.effective_from == a.applies_from for e in source):
            raise ResolvedFactError("an alternative's applies_from is not the effective date of the item it cites")

    def _precedence_refs(self) -> FrozenSet[str]:
        return frozenset(e.ref for e in self.admitted if e.role is EvidenceRole.PRECEDENCE)

    def _check_labels(self) -> None:
        """The label every evidence item renders with follows from the fact's status and the item's role. No item
        but a controlling one is ever labelled current; every restatement or replaced statement carries the slot's
        computed status."""
        st = self.status
        for e in self.evidence:
            if (e.role is EvidenceRole.SUPERSEDED) != (e.status is FactStatus.SUPERSEDED):
                raise ResolvedFactError(f"evidence {e.ref!r}: a superseded item is labelled superseded, and only it")
            if st is FactStatus.INCOMPLETE:
                if e.status is not FactStatus.INCOMPLETE and e.role is not EvidenceRole.SUPERSEDED:
                    raise ResolvedFactError("every line of an incomplete fact is labelled incomplete (withheld)")
                if e.role is EvidenceRole.SUPERSEDED:
                    raise ResolvedFactError("an incomplete fact states nothing about what superseded what")
                continue
            if e.role in (EvidenceRole.CONTROLLING, EvidenceRole.SUPERSEDED):
                continue
            if st in VALUE_STATUSES:
                if e.role is EvidenceRole.CANDIDATE:
                    raise ResolvedFactError("a fact with a value has no candidates; a candidate means the value is "
                                            "withheld")
                if e.status is not FactStatus.NOT_STATED:
                    raise ResolvedFactError(f"evidence {e.ref!r} ({e.role.value}) of a {st.value} fact is labelled "
                                            "not_stated; only controlling evidence is labelled current")
                if e.role is EvidenceRole.SCHEDULED and not e.effective_from > self.as_of:
                    raise ResolvedFactError(f"scheduled evidence {e.ref!r} takes effect after as_of, or it is applied")
                self._check_stray_value(e)
            else:
                if e.role is EvidenceRole.CANDIDATE and st not in (FactStatus.CONDITIONAL, FactStatus.CONFLICTED,
                                                                   FactStatus.UNRESOLVED):
                    raise ResolvedFactError(f"a {st.value} fact has no candidates")
                allowed = {st} if e.role is EvidenceRole.CANDIDATE else {st, FactStatus.NOT_STATED}
                if e.status not in allowed:
                    raise ResolvedFactError(f"evidence {e.ref!r} of a {st.value} fact cannot be labelled "
                                            f"{e.status.value}")

    def _check_stray_value(self, e: "EvidenceItem") -> None:
        """CE6: in a fact with a value, a value of the slot that applies by as_of and is neither controlling, replaced, nor the
        setref reference disagrees with the in-force value, whatever its role or kind: the fact is conflicted or unresolved."""
        setref = any(st.op == "setref" for st in self.chain)
        if e.role is EvidenceRole.REFERENCE and not setref:
            raise ResolvedFactError(f"evidence {e.ref!r} is a reference, and no setref change reads it")
        if (e.value is not None and not e.effective_from > self.as_of
                and not (e.role is EvidenceRole.REFERENCE and setref)
                and not (self.value is not None and e.value.value_key() == self.value.value_key())):
            raise ResolvedFactError(f"evidence {e.ref!r} states another value that applies by as_of: it either controls "
                                    "(the same value), is superseded, is the setref reference, or is scheduled after as_of")

    def _check_time(self) -> None:
        """Nothing that takes effect after ``as_of`` decides a value."""
        if self.status not in VALUE_STATUSES:
            return
        by_ref = {e.ref: e for e in self.evidence}
        for e in self.evidence:
            if e.role is EvidenceRole.CONTROLLING and e.effective_from > self.as_of:
                raise ResolvedFactError(f"controlling evidence {e.ref!r} takes effect on {e.effective_from}, after "
                                        f"as_of {self.as_of}")
            if e.superseded_by:
                rep = by_ref[e.superseded_by]
                if rep.effective_from > self.as_of:
                    raise ResolvedFactError(f"{e.ref!r} is replaced only from {rep.effective_from}, after as_of")
        for s in self.chain:
            if s.effective_from > self.as_of:
                raise ResolvedFactError(f"chain step {s.change!r} takes effect on {s.effective_from}, after as_of "
                                        f"{self.as_of}; a change not yet effective is not applied")

    def _check_basis_against_chain(self) -> None:
        ops = {s.op for s in self.chain if s.verification in VERIFIED}
        need = {BasisKind.RELATIVE_CHANGE: "relative", BasisKind.SETREF: "setref", BasisKind.DELETION: "delete",
                BasisKind.REVOCATION: "revoke", BasisKind.PATCH: "patch", BasisKind.RESTATEMENT: "restate"}
        for b in self.basis:
            op = need.get(b.kind)
            if op is not None and op not in ops:
                raise ResolvedFactError(f"a {b.kind.value} basis needs a verified {op} change in the chain")
            if b.kind is BasisKind.PRECEDENCE_CLAUSE and not any(s.precedence == b.ref for s in self.chain):
                raise ResolvedFactError("a precedence basis names the chain step the clause decides")
            if b.kind is BasisKind.LATER_EFFECTIVE and not self.chain:
                raise ResolvedFactError("a later-effective basis needs the change in the chain")
        if self.status in VALUE_STATUSES:
            prec = {b.ref for b in self.basis if b.kind is BasisKind.PRECEDENCE_CLAUSE}
            stated = {e.ref: e.value for e in self.admitted if e.value is not None}
            by_ref_items = {e.ref: e for e in self.evidence}
            for i, a in enumerate(self.chain):
                for b in self.chain[i + 1:]:
                    ia, ib = by_ref_items.get(a.change), by_ref_items.get(b.change)
                    order = applies_before(ia, ib, strict=self.analysis is not None) if ia is not None and ib is not None else None
                    if order is False:
                        raise ResolvedFactError("the chain lists changes in the order they apply (later-signed last; by "
                                                "effective date when signing does not decide)")
                    if order is True or (a.precedence and a.precedence in prec) or (b.precedence and b.precedence in prec):
                        continue
                    if a.op == "revoke" or b.op == "revoke" or (a.op == "patch" and a.target == b.change) or \
                            (b.op == "patch" and b.target == a.change):
                        continue                 # a revocation or a patch names what it acts on
                    va, vb = stated.get(a.change), stated.get(b.change)
                    commutes = (a.op == b.op and a.op in ("set", "delete") and
                                (va.value_key() if va else None) == (vb.value_key() if vb else None))
                    if not commutes:
                        when = a.effective_from if a.effective_from == b.effective_from else ""
                        raise ResolvedFactError(f"two changes ({a.op}, {b.op}) take effect on "
                                                f"{when or 'an unstated date'}, their order changes the result, and "
                                                "no verified precedence clause orders them: the fact is conflicted")

    def _check_value(self, controlling: List[EvidenceItem]) -> None:
        """The value of an in-force fact is what its admissible controlling evidence states, or what a verified relative or
        setref change computes from admissible stated values (:func:`derive`). Nothing else switches this check off."""
        adm = self.admitted
        steps = {s.change: s for s in self.chain if s.verification in VERIFIED}
        for c in controlling:
            if c.kind not in CONTROLLING_KINDS:
                raise ResolvedFactError(f"a {c.kind.value} cannot control a value (a passage is not_stated at most)")
        if self.status is FactStatus.DELETED:
            if not all(c.kind is EvidenceKind.CHANGE for c in controlling):
                raise ResolvedFactError("a deletion is controlled by the deleting change")
            if self.value.raw != DELETED_RAW:
                raise ResolvedFactError(f"a deleted fact's value is the fixed form {DELETED_RAW!r} (M2)")
            if self.derivation is not None:
                raise ResolvedFactError("a deletion is not derived")
            return
        if self.value.kind is ValueKind.NONE:
            raise ResolvedFactError("an in-force fact states a value; an absence or deletion is the status 'deleted' (G11)")
        if not self.slot.signed and _is_negative(self.value):
            raise ResolvedFactError("a negative value is in force only for a slot declared signed")
        self._check_kind()
        last = self._last_applied()
        computed = [c for c in controlling if c.ref in steps and steps[c.ref].op in ("relative", "setref") and
                    last is not None and last.change == c.ref]
        if computed:
            if len(computed) != 1:
                raise ResolvedFactError("a computed value has exactly one controlling change")
            c = computed[0]
            last = self._last_applied()
            if last is None or last.change != c.ref:
                raise ResolvedFactError("the computing change is the last change applied")
            result, used, transformation = derive(self.chain, len(self.chain) - 1, adm, signed=self.slot.signed)
            if result is None or result.value_key() != self.value.value_key():
                raise ResolvedFactError("the in-force value is not what the verified computation gives")
            if self.value.raw != computed_raw(self.value) and not raw_states_value(self.value):
                raise ResolvedFactError("a computed value's raw form is the fixed computed form, or text that the strict "
                                        "parser reads as exactly that value; never free text")
            d = self.derivation
            if d is None:
                if self.analysis is not None:
                    raise ResolvedFactError("a computed value carries its derivation (inputs, transformation, rounding)")
            elif (d.transformation, d.inputs, d.result.to_dict()) != (transformation, used, self.value.to_dict()):
                raise ResolvedFactError("the derivation is not the one the fact's admissible items give (transformation, "
                                        "inputs or result)")
            for other in controlling:
                if other is c:
                    continue
                if other.kind is EvidenceKind.CHANGE or other.value is None or \
                        other.value.value_key() != self.value.value_key():
                    raise ResolvedFactError("besides the computing change, controlling evidence only restates the "
                                            "computed value")
            return
        if self.derivation is not None:
            raise ResolvedFactError("a stated value is not derived; only a relative or setref change is")
        stated = [c.value for c in controlling if c.value is not None]
        if not stated:
            raise ResolvedFactError("controlling evidence states the in-force value")
        for v in stated:
            if v.value_key() != self.value.value_key():
                raise ResolvedFactError("the in-force value is not the value its controlling evidence states")
        if not any(v.to_dict() == self.value.to_dict() for v in stated):
            raise ResolvedFactError("the in-force value is not, in full (raw text included), what a controlling item states")
        if self.chain:
            result = value_after(self.chain, len(self.chain) - 1, adm, signed=self.slot.signed)
            if result is None or result.value_key() != self.value.value_key():
                raise ResolvedFactError("the in-force value is not what the chain gives: a statement that disagrees "
                                        "with the last change applied cannot control")

    def _check_kind(self) -> None:
        """G12: the value keeps the slot's kind. Every admissible statement of the slot (a clause, definition or restatement,
        and every change that sets a value) states the same kind as the in-force value; only a relative or setref change
        (a delta, a multiplier) states another kind, and its result is computed in the base's kind; an earlier relative
        change that a later change replaced keeps its percent delta."""
        computing = {s.change for s in self.chain if s.op in ("relative", "setref")}
        for e in self.admitted:
            if e.value is None or e.ref in computing or e.role not in (EvidenceRole.CONTROLLING, EvidenceRole.SUPERSEDED,
                                                                       EvidenceRole.REFERENCE):
                continue
            if e.role is EvidenceRole.SUPERSEDED and e.kind is EvidenceKind.CHANGE and e.value.kind is ValueKind.PERCENT:
                continue        # an earlier relative change (its delta) that a later change replaced
            if e.value.kind is not self.value.kind:
                raise ResolvedFactError(f"evidence {e.ref!r} states a {e.value.kind.value} for a slot whose value is a "
                                        f"{self.value.kind.value}; a value never changes kind")

    def _check_membership(self, controlling: List[EvidenceItem]) -> None:
        """Every instrument that contributes a controlling item or a change of the chain is established as a member
        of the family by admissible evidence from that instrument itself (or a person). A register listing only
        corroborates, and one instrument's heading never covers another instrument."""
        established = {(e.source_id, e.source_version) for e in self.admitted
                       if e.role is EvidenceRole.MEMBERSHIP and e.membership_kind in ESTABLISHING_EVIDENCE}
        by_ref = {e.ref: e for e in self.evidence}
        contributors = {(c.source_id, c.source_version) for c in controlling}
        contributors |= {(by_ref[s.change].source_id, by_ref[s.change].source_version) for s in self.chain}
        missing = sorted(contributors - established)
        if missing:
            raise ResolvedFactError(f"family membership is not established for {len(missing)} contributing "
                                    "instrument(s): each needs a verified recital, heading, contract id or a "
                                    "person's confirmation of its own; a register listing only corroborates")

    def _check_supersession(self, controlling: List[EvidenceItem]) -> None:
        """CE5: the labels that say what replaced what are tied to dates and to the chain, never taken on the producer's word.

        * supersession runs forward: an item superseded by X is dated no later than X, and X is applied (a change of the
          chain, or a controlling item);
        * the chain is complete: every admissible change of the slot that takes effect by ``as_of`` and is not scheduled is a
          step of the chain, or is superseded by a later-or-same-dated change of the chain (it was replaced, not skipped);
        * the controlling change is the last change applied; a fact with no chain is controlled by statements only."""
        by_ref = {e.ref: e for e in self.evidence}
        if len({st.change for st in self.chain}) != len(self.chain):
            raise ResolvedFactError("a change is applied once: the chain lists a change twice (b2)")
        for e in self.evidence:
            if e.verification is VerificationState.PROPOSED and (states_change(e) or e.value is not None):
                raise ResolvedFactError(f"a proposed change ({e.ref!r}) of the slot keeps its value from being current, whatever "
                                        "its role (S4)")
        last = self._last_applied()
        if self.value is not None and not (last is not None and last.op in ("relative", "setref")):
            for c in controlling:
                if c.text is not None and c.value is not None and \
                        (any(f"{w} {_plain_compare(c.value.raw).lower()}" in _plain_compare(c.text.text).lower() for w in SIGN_WORDS) or
                         any(f"{_plain_compare(c.value.raw).lower()} {w}" in _plain_compare(c.text.text).lower() for w in SIGN_SUFFIXES)):
                    raise ResolvedFactError(f"controlling text of {c.ref!r} states a change of the value, not the value (b1)")
        for e in self.evidence:
            if e.kind in (EvidenceKind.CLAUSE, EvidenceKind.DEFINITION, EvidenceKind.RESTATEMENT) and e.value is None and \
                    e.text is not None and free_text_problem(e.text.text) and e.role is not EvidenceRole.SCHEDULED and \
                    not (e.effective_from and e.effective_from > self.as_of):
                # N2: a statement of the slot that states a figure no rule read: the value is unparsed, never in force
                raise ResolvedFactError(f"statement {e.ref!r} states a figure with no parsed value: the fact is unresolved")
            if e.kind in (EvidenceKind.EFFECT, EvidenceKind.PASSAGE, EvidenceKind.PRECEDENCE_CLAUSE) and e.text is not None and \
                    carries_figure(e.text.text) and \
                    not (e.effective_from and e.effective_from > self.as_of):
                # a value-like figure in an item whose kind states none (a relabelled change, N3): unparsed, never in force
                raise ResolvedFactError(f"{e.kind.value} {e.ref!r} states a figure: the fact is unresolved")
        conditions_known = any(e.kind is EvidenceKind.CONDITION for e in self.evidence) and \
            all(st.condition_state is ConditionState.MET for st in self.chain if st.condition_state is not ConditionState.NOT_APPLICABLE) \
            and any(st.condition_state is ConditionState.MET for st in self.chain)
        for c in self.evidence:
            if c.kind in (EvidenceKind.CONDITION, EvidenceKind.SATISFACTION) or c.role is EvidenceRole.SCHEDULED:
                continue
            if c.text is not None and CONDITION_WORDING.search(c.text.text) and not conditions_known:
                # S6: any item of the fact whose text makes it depend on a condition, whatever its kind or role: the value is in
                # force only with the condition, known to be met
                raise ResolvedFactError(f"the text of {c.ref!r} states a condition and the fact has no condition known to be "
                                        "met: the fact is unresolved")
        applied = {st.change for st in self.chain} | {c.ref for c in controlling}
        chain_refs = {st.change for st in self.chain}
        for e in self.evidence:
            if not e.superseded_by:
                continue
            x = by_ref[e.superseded_by]
            if not (states_change(x) or x.kind is EvidenceKind.RESTATEMENT or x.ref in chain_refs):
                raise ResolvedFactError(f"evidence {e.ref!r} is superseded by {x.ref!r}, which states no change (S7): only a "
                                        "change or a restatement of the contract replaces a statement")
            if x.ref not in applied:
                raise ResolvedFactError(f"evidence {e.ref!r} is superseded by {x.ref!r}, which is not applied")
            if states_change(e):
                order = applies_before(e, x, strict=self.analysis is not None)
            elif e.source_version != x.source_version and e.signed and x.signed and e.signed != x.signed:
                order = e.signed < x.signed      # strict S1 (M1): across documents the signing dates order a statement too
            else:
                order = (None if not e.effective_from or not x.effective_from or e.effective_from == x.effective_from
                         else e.effective_from < x.effective_from)
            if order is False and not (x.ref in chain_refs and self._revokes(x.ref, e)):
                raise ResolvedFactError(f"evidence {e.ref!r} is superseded by {x.ref!r}, which applies before it: supersession "
                                        "runs forward only (the later-signed change, or the later-effective one)")
            agree = (e.value is None and x.value is None) or (e.value is not None and x.value is not None
                                                             and e.value.value_key() == x.value.value_key())
            if order is None and states_change(e) and not agree and not self._revokes(x.ref, e):
                # a change on the same day, or undated (N1), prevails only by a verified precedence clause on its step
                steps = [st for st in self.chain if st.change == x.ref]
                if not steps or not all(st.precedence and st.precedence in self._precedence_refs() for st in steps):
                    raise ResolvedFactError(f"{x.ref!r} supersedes {e.ref!r}, and neither their dates nor a verified precedence "
                                            "clause on its step decide which prevails: the fact is conflicted")
        for e in self.admitted:
            if not states_change(e) or e.role is EvidenceRole.SCHEDULED or e.ref in chain_refs:
                continue
            if e.role is EvidenceRole.REFERENCE and any(st.op == "setref" for st in self.chain):
                continue                         # the referenced slot's value, read by the setref step (another slot's change)
            if e.effective_from and e.effective_from > self.as_of:
                continue
            if e.kind is not EvidenceKind.CHANGE and e.value is not None and \
                    self.value is not None and e.value.value_key() == self.value.value_key():
                continue                         # a statement that restates the in-force value ("henceforth be ...") (N5)
            x = by_ref.get(e.superseded_by)
            if x is None or x.ref not in chain_refs or applies_before(e, x, strict=self.analysis is not None) is False:
                raise ResolvedFactError(f"change {e.ref!r} takes effect by as_of and is not in the chain: the chain is "
                                        "incomplete, and an older value is never in force")
        self._check_prevails(by_ref)
        live = [e for e in self.admitted if states_change(e) and e.role is not EvidenceRole.SCHEDULED and
                not (e.effective_from and e.effective_from > self.as_of)]
        if self.analysis is not None and signing_order_incomplete(live):
            raise _SigningOrderError("signing_order_incomplete: two documents' changes are not ordered by their signing dates; "
                                    "the later-signed rule cannot order them, so the fact is unresolved")
        changes = [c for c in controlling if c.kind is EvidenceKind.CHANGE]
        removed = voided_steps(self.chain, by_ref)
        effective = [st for i, st in enumerate(self.chain) if i not in removed]
        if effective:
            if any(c.ref != effective[-1].change for c in changes):
                raise ResolvedFactError("the controlling change is the last change applied (after what is voided)")
        elif changes:
            raise ResolvedFactError("a change controls a fact only as a step of its chain")

    def _check_relative_text(self) -> None:
        """Ninth review #6: the sign of a relative change is tied to its controlling TEXT, not only its raw form. Direction words
        in the text ("reduced by", "shortened by", "N shorter", "adjustment (decreased)"; "increased by", "extended by", ...)
        fix the sign: the delta has that sign and its raw form states it (an unsigned raw is refused when the text states a
        direction). A text with both directions, an option ("... or ..., at the Customer's option") or the raw form more than
        once leaves the fact unresolved."""
        if self.analysis is None:
            return
        by_ref = {e.ref: e for e in self.evidence}
        for st in self.chain:
            e = by_ref.get(st.change)
            if st.op != "relative" or e is None or e.value is None or e.text is None:
                continue
            t = unicodedata.normalize("NFKC", e.text.text)
            neg, pos = bool(_DIRECTION_NEG.search(t)), bool(_DIRECTION_POS.search(t))
            if neg and pos:
                raise ResolvedFactError(f"relative change {e.ref!r}: its text states both directions; the fact is unresolved")
            if _OPTION.search(t):
                raise ResolvedFactError(f"relative change {e.ref!r}: its text states an option; the fact is unresolved")
            body = e.value.raw[len(sign_word(e.value.raw)):].strip() if sign_word(e.value.raw) else e.value.raw
            if len(re.findall(re.escape(_plain_compare(body).lower()), _plain_compare(t).lower())) > 1:
                raise ResolvedFactError(f"relative change {e.ref!r}: its figure appears more than once in its text; which one "
                                        "applies cannot be told")
            signed_raw = bool(sign_word(e.value.raw)) or "-" in e.value.raw
            if not signed_raw:
                # tenth review H5: a relative delta's raw form always states its sign; an unsigned raw is never read as a level
                raise ResolvedFactError(f"relative change {e.ref!r}: its raw form states no sign")
            if not (neg or pos):
                continue
            if _is_negative(e.value) != neg:
                raise ResolvedFactError(f"relative change {e.ref!r}: its sign is not the direction its text states")

    def _check_lifecycle(self, controlling: List[EvidenceItem]) -> None:
        """What a revocation, an expiry or a void patch does is read from its controlling sentence by positive parsing, never
        taken from the step's ``op`` or ``target`` (seventh and eighth #55 reviews).

        * A revoke or void step is admissible only if its controlling sentence matches IN FULL one of
          :data:`LIFECYCLE_TEMPLATES`; nothing else may be in the sentence (no negation, condition, option, scope, "only"). Any
          other wording is ``lifecycle_wording_unparsed``: the fact is unresolved.
        * The instrument a template names resolves to exactly one family instrument by its full heading (title, and the date when
          titles collide; plain letters only, so a homoglyph never resolves), and it is the step's target: a revocation's
          instrument, an expiry's own instrument, a void patch's change (that instrument's paragraph), or the revocation a
          withdrawal withdraws. A template's effective date equals the step's.
        * A lifecycle sentence about a family instrument (a template sentence, or revocation wording naming an instrument by its
          heading) that no step applies leaves the fact unresolved; generic wording ("until this Agreement expires") does not.
          A membership item whose text states a figure is unparsed.
        * H3: nothing of a revoked instrument controls; a revoked base statement leaves the fact unresolved (or deleted).
        * H4/M4: revocations are ordered by distinct signing dates, each no earlier than the instrument it revokes. M2: every
          revocation, expiry and void patch is dated. H5 (owner decision A): a patch of an already-replaced change is withheld.

        What acts is computed by :func:`acting_lifecycle`, so the order the chain lists its steps in never changes the result."""
        by_ref = {e.ref: e for e in self.evidence}
        v2 = self.analysis is not None
        chain = self.chain
        acting = acting_lifecycle(chain, by_ref)
        if acting is None:
            raise ResolvedFactError("the revocations and withdrawals of the chain void each other in a cycle: the fact is "
                                    "unresolved")
        removed = voided_steps(chain, by_ref)

        def signed_of(inst: str) -> Optional[str]:
            dates = {e.signed for e in self.evidence if _inst(e.ref) == inst and e.signed}
            return next(iter(dates)) if len(dates) == 1 else None

        heads: Dict[str, Tuple[str, str]] = {}
        plain_heads = True
        for e in self.evidence:
            if e.kind is EvidenceKind.HEADING and e.text is not None:
                raw_title = _TITLE_CUT.split(re.sub(r"^\s*\[[^\]]*\]\s*", "", e.text.text), 1)[0]
                if not _ascii_letters(raw_title):
                    plain_heads = False          # a look-alike title: no lifecycle sentence of the fact can be resolved
                t = instrument_title(e.text.text)
                if t:
                    heads[_inst(e.ref)] = (t, signed_of(_inst(e.ref)) or "")

        members = {_inst(e.ref) for e in self.evidence if e.role is EvidenceRole.MEMBERSHIP and
                   e.kind is not EvidenceKind.REGISTER_LISTING}          # a register lists members; it is not one
        all_headed = members <= set(heads)     # H3: every family member counts for uniqueness, so each must show its heading

        def unparsed(ref: str, why: str) -> ResolvedFactError:
            return ResolvedFactError(f"lifecycle_wording_unparsed: {ref!r}: {why}; the fact is unresolved")

        for i, st in enumerate(chain):
            it = by_ref.get(st.change)
            if it is None:
                continue
            text = it.text.text if it.text is not None else None
            void = _is_void_patch(st, by_ref)
            if st.op == "revoke" or void:
                if it.value is not None:
                    raise ResolvedFactError(f"revocation {st.change!r} states a value: a revocation sets none (H1)")
                if not st.effective_from:
                    raise ResolvedFactError(f"{st.op} {st.change!r} is undated: the fact is unresolved (M2)")
            if st.op == "patch":
                if st.target == st.change:
                    raise ResolvedFactError(f"patch {st.change!r} targets itself (H2)")
                later = any(k > i and k not in removed and chain[k].op in ("set", "restate", "delete") for k in range(len(chain)))
                if not void and later:
                    continue             # a later change that holds sets the value again: this patch decides nothing
                earlier = [k for k in range(i) if chain[k].change == st.target]
                if not later:
                    if not earlier:
                        raise ResolvedFactError(f"patch {st.change!r} targets {st.target!r}, which no earlier step of this "
                                                "chain applies (H2)")
                    for k in range(earlier[0] + 1, i):
                        o = chain[k]
                        if o.op in ("set", "relative", "setref", "restate", "delete") or (o.op == "patch" and not
                                                                                          _is_void_patch(o, by_ref)):
                            raise ResolvedFactError(f"patch {st.change!r} changes {st.target!r}, which a later change already "
                                                    "replaced: the fact is unresolved (owner decision A, H5)")
            if not v2 or not (st.op == "revoke" or void):
                continue
            if not plain_heads:
                raise unparsed(st.change, "a family heading is not in plain letters (a look-alike title cannot be resolved)")
            got = match_lifecycle(text or "")
            if got is None:
                raise unparsed(st.change, "its sentence matches no lifecycle template in full")
            if not all_headed:
                raise unparsed(st.change, "a family member shows no heading, so a title cannot be resolved to exactly one instrument")
            name, g = got
            if g.get("e") and g["e"] != st.effective_from:
                raise unparsed(st.change, "the date its sentence states is not the step's effective date (N8-5)")
            own = _inst(st.change)
            if st.op == "revoke":
                if name == "expiry":
                    title = heads.get(own, ("", ""))[0]
                    this = lifecycle_sentence(text or "").lower().startswith("this ")
                    kinds = {w for w in re.split(r" to (?:the )?", title, 1)[0].split() if w in KIND_WORDS} | {"instrument"}
                    if st.target != own or not (g["t"] == title or (this and g["t"] in kinds)):
                        raise unparsed(st.change, "an expiry ends its own instrument, named by its own title or its own kind word")
                elif name == "revocation":
                    named = resolve_title(g["t"], g.get("d", ""), heads)
                    if named is None or named != st.target or named == own:
                        raise unparsed(st.change, "the instrument its sentence revokes is not exactly the step's target "
                                                  "(resolved by full heading)")
                else:
                    raise unparsed(st.change, "a revocation's sentence is a revocation or an expiry")
                target_signed = signed_of(st.target)
                if st.target != own:
                    if not it.signed or target_signed is None:
                        raise _SigningOrderError(f"signing_order_incomplete: revocation {st.change!r} or the instrument it "
                                                 "revokes has no signing date (H4)")
                    if it.signed < target_signed:
                        raise ResolvedFactError(f"revocation {st.change!r} is signed before the instrument it revokes (M4)")
            else:
                named = resolve_title(g["t"], g.get("d", ""), heads)
                if name == "void":
                    parts = st.target.split("#")
                    if named is None or len(parts) < 3 or parts[0] != named or parts[1] != g["n"]:
                        raise unparsed(st.change, "the paragraph its sentence withdraws is not exactly the step's target")
                elif name == "void_revocation":
                    revokers = [o for o in chain if o.op == "revoke" and o.target == named]
                    by = resolve_title(g["by"], "", heads) if g.get("by") else None
                    if g.get("by") and by is None:
                        raise unparsed(st.change, "the revoking instrument its sentence names is not exactly one instrument")
                    if by is None and len(revokers) != 1:
                        raise unparsed(st.change, "the instrument was revoked more than once: which revocation is withdrawn "
                                                  "is ambiguous unless the sentence names the revoking instrument")
                    if named is None or not any(o.change == st.target and (by is None or _inst(o.change) == by)
                                                for o in revokers):
                        raise unparsed(st.change, "the revocation its sentence withdraws is not the step's target")
                else:
                    raise unparsed(st.change, "a void patch's sentence withdraws a paragraph or a revocation")
        revs = [by_ref[st.change] for st in chain if st.op == "revoke" and st.change in by_ref]
        signs = [r.signed for r in revs]
        if v2 and revs and (not all(signs) or len(set(signs)) != len(signs)):
            raise _SigningOrderError("signing_order_incomplete: the revocations are not ordered by distinct signing dates (H4)")
        accounted = {st.change for st in chain if st.op in ("revoke", "delete", "restate") or _is_void_patch(st, by_ref)}
        chain_refs = {st.change for st in chain}
        applied_insts = {_inst(r) for r in chain_refs} | {_inst(c.ref) for c in controlling}
        titles = {q: t for q, (t, _d) in heads.items()}
        stepped = {_inst(st.change) for st in chain}
        bases = {_inst(e.ref) for e in self.evidence if e.kind in (EvidenceKind.CLAUSE, EvidenceKind.DEFINITION)} - stepped
        # an undated lifecycle sentence may still take effect later than its signing date (its instrument's own effect clause, in
        # the heading): that date is bound by Context Runtime's source verifier, which re-derives it from the stored text
        precedence_used = {st.precedence for st in chain if st.precedence}
        # instruments whose relation to another is read by a step: a revocation, a withdrawal, or an amended and restated
        # agreement (its heading names the agreement it restates)
        lifecycle_insts = {_inst(st.change) for st in chain if st.op in ("revoke", "restate") or _is_void_patch(st, by_ref)}
        for e in self.evidence:
            if e.text is None:
                continue
            t = e.text.text
            if e.kind in _MEMBERSHIP_KIND and e.value is None and states_value_figure(t):
                raise ResolvedFactError(f"{e.kind.value} {e.ref!r} states a figure: the fact is unparsed (H1)")
            if not v2:
                continue                 # a v1 fact carries no controlling texts of its own and never presents a value
            # tenth review H4/M1: a date the text states binds the item's own effective date, on every item, before any skip
            stated = _stated_effect(t)
            if stated == "immediate":
                if e.signed and e.effective_from and e.effective_from != e.signed:
                    raise ResolvedFactError(f"{e.ref!r} takes effect immediately (on signing), not on {e.effective_from}")
            elif stated:
                if e.effective_from != stated:
                    raise ResolvedFactError(f"{e.ref!r}: its text states the effective date {stated}, not "
                                            f"{e.effective_from or 'none'}")
            if e.ref in accounted:
                continue                 # an applied revocation, expiry, withdrawal or deletion: read with its template above
            # the slot's own name is not wording about an instrument ("Termination Notice" names the slot, not an ending)
            t_wo = t
            for name in {self.slot.label, self.slot.term, self.slot.key} - {""}:
                t_wo = re.sub(re.escape(name), " ", t_wo, flags=re.I)
            lw_words = {m.group(0).lower() for m in LIFECYCLE_WORDS.finditer(_latin(t_wo))}
            lw = bool(lw_words or REVOCATION_WORDING.search(t_wo) or VOID_WORDING.search(t_wo))
            own = _inst(e.ref)
            if e.kind is EvidenceKind.HEADING:
                mine = _folded_words(titles.get(own, ""))
                # another instrument's title, unless it is (part of) this heading's own title (identical titles collide by name)
                others = [x for q, x in titles.items() if q != own and _folded_words(x) != mine]
                bare = _folded_words(t)
                for x in others:        # "Amendment No. 1 to the Master Services Agreement" names the agreement it amends
                    bare = bare.replace(" to the" + _folded_words(x), " ").replace(" to" + _folded_words(x), " ")
                if any(_folded_words(x) in bare for x in others) and own not in lifecycle_insts:
                    raise ResolvedFactError(f"heading {e.ref!r} names another family instrument and no step reads what it does to "
                                            "it: lifecycle_wording_unparsed, the fact is unresolved")
                continue
            if e.kind in _MEMBERSHIP_KIND:
                if lw:
                    raise ResolvedFactError(f"{e.kind.value} {e.ref!r} states a lifecycle event: lifecycle_wording_unparsed, the "
                                            "fact is unresolved")
                continue
            if e.role is EvidenceRole.SUPERSEDED and e.superseded_by in chain_refs and \
                    (match_lifecycle(t) or ("", {}))[0] == "void":
                continue                 # a withdrawal (template) of a paragraph that a later applied change replaced
            if e.kind is EvidenceKind.CHANGE and RESTATEMENT_TEMPLATE.fullmatch(lifecycle_sentence(t)):
                continue                 # an amended and restated agreement's marker (its restate step is held by chain completeness)
            if e.kind in (EvidenceKind.CONDITION, EvidenceKind.SATISFACTION) and \
                    any(st.condition_state is ConditionState.MET for st in chain):
                continue                 # the condition and its satisfaction a met step applies (_check_conditions holds them)
            if e.kind is EvidenceKind.PRECEDENCE_CLAUSE and e.ref in precedence_used:
                continue                 # the clause a step is ordered by (its wording is re-read by the source verifier)
            refers = refers_to_instrument(t, titles.values(), base=own in bases)
            if e.role is EvidenceRole.SCHEDULED and e.effective_from > self.as_of and match_lifecycle(t) is not None:
                continue                 # a lifecycle template sentence that takes effect after as_of: listed, never applied
            if e.value is not None:
                if lw and refers:
                    raise ResolvedFactError(f"{e.ref!r} states a value and a lifecycle event of a family instrument: "
                                            "lifecycle_wording_unparsed, the fact is unresolved")
                continue
            if own in bases:
                if refers:
                    raise ResolvedFactError(f"{e.ref!r} refers to another family instrument and is not understood: "
                                            "lifecycle_wording_unparsed, the fact is unresolved")
                continue
            if not (refers or lw):
                continue
            if not refers and lw_words and all(w.startswith("delet") for w in lw_words) and \
                    any(n and n.lower() in t.lower() for n in (self.slot.label, self.slot.term)):
                continue                 # a deletion of this slot itself ("The Warranty Period is deleted"): a change of the slot,
                #                          held to the chain-completeness rules like any other change
            if e.role is EvidenceRole.SUPERSEDED and e.superseded_by in chain_refs and not refers and \
                    _DELETION_ONLY.fullmatch(" ".join(sorted({m.group(0).lower() for m in LIFECYCLE_WORDS.finditer(_latin(t))}))):
                continue                 # a deletion a later applied change replaced (it names no instrument)
            raise ResolvedFactError(f"{e.ref!r} in an amending instrument refers to a family instrument or states a lifecycle "
                                    "event that no step applies: lifecycle_wording_unparsed, the fact is unresolved (tenth H6)")
        revoked = {chain[k].target for k in acting if chain[k].op == "revoke"}
        if self.status is FactStatus.IN_FORCE:
            for c in controlling:
                if _inst(c.ref) in revoked:
                    raise ResolvedFactError(f"{c.ref!r} comes from a revoked instrument and never controls (H3)")
        for e in self.evidence:
            # a statement of an instrument that applies no step of its own (the base agreement), revoked
            if e.kind in (EvidenceKind.CLAUSE, EvidenceKind.DEFINITION, EvidenceKind.RESTATEMENT) and e.value is not None and \
                    _inst(e.ref) in revoked and _inst(e.ref) not in stepped and self.status is not FactStatus.DELETED:
                raise ResolvedFactError(f"the instrument of {e.ref!r} is revoked: the fact is unresolved, or deleted (H3)")

    def _last_applied(self) -> Optional["ChainStep"]:
        """The last step that is not voided (a revocation, an expiry or a void patch states no value)."""
        removed = voided_steps(self.chain, {e.ref: e for e in self.evidence})
        kept = [st for i, st in enumerate(self.chain) if i not in removed]
        return kept[-1] if kept else None

    def _revokes(self, x_ref: str, e: "EvidenceItem") -> bool:
        """Whether step ``x_ref`` voids ``e`` (a revocation of e's instrument, or a void patch of e)."""
        patched = {p.target for p in self.chain if p.change == e.ref and p.op == "patch"}   # what e itself patches
        return any(st.change == x_ref and ((st.op == "revoke" and (e.ref.split("#", 1)[0] == st.target or
                                                                   any(t.split("#", 1)[0] == st.target for t in patched))) or
                                           (st.op == "patch" and st.target == e.ref)) for st in self.chain)

    def _check_prevails(self, by_ref: Dict[str, "EvidenceItem"]) -> None:
        """a1: a step ordered by a precedence clause is the one the clause's bound ``prevails`` names: an instrument (the
        step's change comes from it), or the later- or earlier-signed of the same-day changes it is ordered against. In a v2
        fact the clause states it. A clause cited by no step is ignored (N5)."""
        for st in self.chain:
            if not st.precedence:
                continue
            clause = by_ref.get(st.precedence)
            if clause is None:
                continue
            rule = clause.prevails
            if not rule:
                if self.analysis is not None:
                    raise ResolvedFactError("a precedence clause of a v2 fact states what it makes prevail (prevails)")
                continue
            mine = by_ref.get(st.change)
            if mine is None:
                continue
            if rule.startswith("reg:"):
                if mine.ref.split("#", 1)[0] != rule:
                    raise ResolvedFactError("the precedence clause makes another instrument prevail than the step's (a1)")
                continue
            rivals = [by_ref[o.change] for o in self.chain if o.change != st.change and o.change in by_ref and
                      o.effective_from == st.effective_from] + \
                     [e for e in self.evidence if e.superseded_by == st.change and states_change(e)]
            for r in rivals:
                if not mine.signed or not r.signed or mine.signed == r.signed:
                    raise ResolvedFactError("a signing-order precedence clause needs the signing dates of both changes")
                if (mine.signed > r.signed) != (rule == "later_signed"):
                    raise ResolvedFactError("the precedence clause makes the other change prevail (a1)")

    def _check_conditions(self) -> None:
        """M4: a fact with a value that cites a condition applies it only as met, on admissible satisfaction evidence: a chain
        step with ``condition_state`` met, and an admissible ``satisfaction`` item. A step labelled met needs the same
        evidence; a step labelled n/a never covers a cited condition."""
        conditions = [e for e in self.evidence if e.kind is EvidenceKind.CONDITION]           # by kind: a label cannot hide one
        satisfied = [e for e in self.admitted if e.kind is EvidenceKind.SATISFACTION]
        met = [s for s in self.chain if s.condition_state is ConditionState.MET]
        if conditions and (not met or not satisfied):
            raise ResolvedFactError("the fact cites a condition but no admissible evidence that it was met: the fact is "
                                    "'conditional'")
        if met and not satisfied:
            raise ResolvedFactError("a change applied as its condition met needs admissible satisfaction evidence")
        if any(e.kind is EvidenceKind.SATISFACTION for e in self.evidence) and not met:
            raise ResolvedFactError("satisfaction evidence belongs to a change applied as its condition met")
        if any(s.condition_state is ConditionState.UNMET for s in self.chain):
            raise ResolvedFactError("a change whose condition is unmet is not applied")

    def _check_status(self) -> None:
        st = self.status
        controlling = [e for e in self.evidence if e.role is EvidenceRole.CONTROLLING]
        unc = set(self.uncertainty)
        basis = {b.kind for b in self.basis}
        self._check_labels()
        if st in VALUE_STATUSES and self.analysis is not None:
            live = [e for e in self.admitted if states_change(e) and e.role is not EvidenceRole.SCHEDULED and
                    not (e.effective_from and e.effective_from > self.as_of)]
            if signing_order_incomplete(live):
                raise _SigningOrderError("signing_order_incomplete: two documents' changes take effect on different dates and "
                                         "their signing dates do not order them (one is missing, or they are the same day)")
            by_doc: Dict[str, set] = {}
            for e in self.evidence:
                if e.signed:
                    by_doc.setdefault(e.source_version, set()).add(e.signed)
            if any(len(v) > 1 for v in by_doc.values()):
                # ORDER-7: one document signed on two dates cannot be ordered against the others
                raise _SigningOrderError("signing_order_incomplete: a document's items carry more than one signing date")
            dated: Dict[str, set] = {}
            for e in live:
                dated.setdefault(e.source_version, set()).add(bool(e.effective_from))
            if any(len(v) > 1 for v in dated.values()):
                # ORDER-8: within one document dated changes go by date and an undated one by text position, which can cycle
                raise _SigningOrderError("signing_order_incomplete: a document mixes dated and undated changes of this slot")
        self._check_basis_against_chain()
        if st in VALUE_STATUSES:
            if self.value is None:
                raise ResolvedFactError(f"a {st.value} fact carries its value")
            if st is FactStatus.DELETED and self.value.kind is not ValueKind.NONE:
                raise ResolvedFactError("a deleted fact's value is 'none'")
            if not controlling or any(e.status is not st for e in controlling):
                raise ResolvedFactError(f"a {st.value} fact has controlling evidence with status {st.value}")
            inadmissible = [c.ref for c in controlling if c not in self.admitted]
            if inadmissible:
                raise ResolvedFactError(f"controlling evidence {inadmissible} is not admissible (unverified, unbound or "
                                        "mislabelled)")
            if unc:
                raise ResolvedFactError(f"a {st.value} fact has no uncertainty; {sorted(u.value for u in unc)} "
                                        "means its value must be withheld")
            if not self.completeness.complete:
                raise ResolvedFactError(f"a {st.value} fact needs complete coverage; partial coverage is "
                                        "'incomplete'")
            if not self.basis:
                raise ResolvedFactError(f"a {st.value} fact states its resolution basis")
            if any(e.verification is VerificationState.PROPOSED
                   and e.role in (EvidenceRole.CANDIDATE, EvidenceRole.CONTROLLING) for e in self.evidence):
                raise ResolvedFactError("a proposed change of the slot makes it 'unresolved', never in force")
            if any(s.verification not in VERIFIED for s in self.chain):
                raise ResolvedFactError("every change in the chain of a fact with a value is verified")
            if any(s.condition_state is ConditionState.UNKNOWN for s in self.chain):
                raise ResolvedFactError("a change with an unknown condition state makes the fact 'conditional'")
            self._check_conditions()
            self._check_relative_text()
            self._check_lifecycle(controlling)
            self._check_supersession(controlling)
            self._check_membership(controlling)
            if st is FactStatus.DELETED and not basis & {BasisKind.DELETION, BasisKind.REVOCATION}:
                raise ResolvedFactError("a deleted fact's basis is a deletion or a revocation")
            self._check_time()
            self._check_value(controlling)
            return
        # every other status withholds the value
        if self.value is not None:
            raise ResolvedFactError(f"a {st.value} fact withholds its value; candidates go in alternatives")
        if self.derivation is not None:
            raise ResolvedFactError(f"a {st.value} fact has no derived value")
        if any(e.status in VALUE_STATUSES for e in self.evidence) or controlling:
            raise ResolvedFactError(f"a {st.value} fact has no evidence labelled as current")
        if st is FactStatus.SUPERSEDED:
            if not any(e.status is FactStatus.SUPERSEDED for e in self.evidence) or not self.basis:
                raise ResolvedFactError("a superseded fact lists the superseded evidence and its basis")
        elif st is FactStatus.CONDITIONAL:
            if Uncertainty.CONDITION_STATE_UNKNOWN not in unc or not self.alternatives:
                raise ResolvedFactError("a conditional fact states the unknown condition and its candidate values")
            if not any(s.condition_state is ConditionState.UNKNOWN for s in self.chain):
                raise ResolvedFactError("a conditional fact's chain has a change whose condition state is unknown")
        elif st is FactStatus.CONFLICTED:
            if Uncertainty.CONFLICTING_CHANGES not in unc or len(self.alternatives) < 2:
                raise ResolvedFactError("a conflicted fact states the conflict and at least two candidates")
            if BasisKind.PRECEDENCE_CLAUSE in basis:
                raise ResolvedFactError("a verified precedence clause resolves the conflict: the fact is in force")
        elif st is FactStatus.UNRESOLVED:
            if not unc:
                raise ResolvedFactError("an unresolved fact states why")
        elif st is FactStatus.INCOMPLETE:
            if self.completeness.complete and not unc & {Uncertainty.PARTIAL_COVERAGE,
                                                         Uncertainty.INSTRUMENT_NAMED_NOT_PRESENT}:
                raise ResolvedFactError("an incomplete fact has incomplete coverage or a named instrument missing")
        elif st is FactStatus.NOT_STATED:
            if self.alternatives or self.chain:
                raise ResolvedFactError("a not_stated fact has no parsed statement, change or candidate")

    # ------------------------------------------------------------------ rendering
    @property
    def render(self) -> RenderRule:
        return RENDERING[self.status]

    @property
    def presents_value_as_current(self) -> bool:
        """Deprecated and always False (H2): there is no decision-free path to a current figure. A consumer presents a figure
        only through its validated ``FactDecision`` (:func:`~.decision.presentable_value` with the fact and the approved
        verifier, or :func:`~.validate_resolved.present`)."""
        return False

    def status_of(self, ref: str) -> Optional[FactStatus]:
        """The status an evidence item renders with (the first role it appears in, by role order)."""
        for e in self.evidence:
            if e.ref == ref:
                return e.status
        return None

    # ------------------------------------------------------------------ forms
    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "schema": FACT_SCHEMA if self.analysis is None else FACT_SCHEMA_V2, "slot": self.slot.to_dict(), "as_of": self.as_of, "status": self.status.value,
            "evidence": [e.to_dict() for e in self.evidence], "completeness": self.completeness.to_dict(),
            "snapshot_id": self.snapshot_id, "reader_scope": self.reader_scope.to_dict(),
            "chain": [s.to_dict() for s in self.chain], "basis": [b.to_dict() for b in self.basis],
            "alternatives": [a.to_dict() for a in self.alternatives],
            "uncertainty": [u.value for u in self.uncertainty], "gaps": list(self.gaps)}
        if self.value is not None:
            d["value"] = self.value.to_dict()
        if self.analysis is not None:
            d["analysis"] = self.analysis.to_dict()
        if self.derivation is not None:
            d["derivation"] = self.derivation.to_dict()
        return d

    def canonical_form(self) -> Dict[str, Any]:
        return self.to_dict()

    @property
    def id(self) -> str:
        return content_hash(self.canonical_form())

    @classmethod
    def from_dict(cls, data: Any) -> "ResolvedFact":
        d = only_keys(data, required=("schema", "slot", "as_of", "status", "evidence", "completeness", "snapshot_id",
                                      "reader_scope", "chain", "basis", "alternatives", "uncertainty", "gaps"),
                      optional=("value", "analysis", "derivation"), ctx="resolved fact")
        if d["schema"] == FACT_SCHEMA and "analysis" in d:
            raise ResolvedFactError(f"a {FACT_SCHEMA} fact carries no analysis; one with an analysis is {FACT_SCHEMA_V2}")
        if d["schema"] == FACT_SCHEMA_V2 and not isinstance(d.get("analysis"), dict):
            raise ResolvedFactError(f"a {FACT_SCHEMA_V2} fact carries its analysis")
        if d["schema"] not in (FACT_SCHEMA, FACT_SCHEMA_V2):
            raise ResolvedFactError(f"unsupported resolved fact schema {d['schema']!r}")
        return cls(SlotRef.from_dict(d["slot"]), d["as_of"], d["status"],
                   tuple(EvidenceItem.from_dict(e) for e in d["evidence"]), Completeness.from_dict(d["completeness"]),
                   d["snapshot_id"], ReaderScope.from_dict(d["reader_scope"]), _value_from(d.get("value")),
                   tuple(ChainStep.from_dict(s) for s in d["chain"]),
                   tuple(ResolutionBasis.from_dict(b) for b in d["basis"]),
                   tuple(Alternative.from_dict(a) for a in d["alternatives"]), tuple(d["uncertainty"]),
                   tuple(d["gaps"]), FactAnalysis.from_dict(d["analysis"]) if "analysis" in d else None,
                   Derivation.from_dict(d["derivation"]) if "derivation" in d else None)


# ---------------------------------------------------------------------------------------------- the context
@dataclass(frozen=True)
class Passage:
    """A retrieved passage the reply may quote, grounded by its span digest."""

    id: str
    scope: ScopeRef
    source_id: str
    source_version: str
    span: EvidenceSpan

    def __post_init__(self) -> None:
        req_str(self.id, "passage.id")
        if not isinstance(self.scope, ScopeRef) or not isinstance(self.span, EvidenceSpan):
            raise ResolvedFactError("a passage needs its scope and span")
        req_str(self.source_id, "passage.source_id")
        req_str(self.source_version, "passage.source_version", max_len=200)

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "scope": self.scope.to_dict(), "source_id": self.source_id,
                "source_version": self.source_version, "span": self.span.to_dict()}

    @classmethod
    def from_dict(cls, data: Any) -> "Passage":
        d = only_keys(data, required=("id", "scope", "source_id", "source_version", "span"), ctx="passage")
        return cls(d["id"], ScopeRef.from_dict(d["scope"]), d["source_id"], d["source_version"],
                   EvidenceSpan.from_dict(d["span"]))


@dataclass(frozen=True)
class LineAnnotation:
    """A quoted line that states (part of) a fact: which slot, which evidence item, and the status it is rendered
    with. Every line that asserts a slot carries the slot's status for that item, wherever it is written."""

    line_id: str
    passage_id: str
    slot: str
    ref: str
    status: FactStatus

    def __post_init__(self) -> None:
        for n in ("line_id", "passage_id", "slot", "ref"):
            req_str(getattr(self, n), f"annotation.{n}")
        object.__setattr__(self, "status", _enum(FactStatus, self.status, "annotation.status"))

    def to_dict(self) -> Dict[str, Any]:
        return {"line_id": self.line_id, "passage_id": self.passage_id, "slot": self.slot, "ref": self.ref,
                "status": self.status.value}

    @classmethod
    def from_dict(cls, data: Any) -> "LineAnnotation":
        d = only_keys(data, required=("line_id", "passage_id", "slot", "ref", "status"), ctx="annotation")
        return cls(d["line_id"], d["passage_id"], d["slot"], d["ref"], d["status"])


def check_fact_in_context(f: "ResolvedFact", *, snapshot_id: str, as_of: str, reader_scope: ReaderScope,
                          analysis_by_key: Optional[Mapping[Tuple[str, str], DocumentAnalysis]]) -> None:
    """The per-fact checks of a context, shared by :class:`ResolvedContext` and the consumer validator (one function, so the
    two paths cannot drift): the fact is resolved on the context's snapshot, as-of date and reader scope; in a ``v2`` context
    (``analysis_by_key`` given) it carries its analysis, the context's analysis covers every document of its evidence, and it
    is not complete over a document the context lists as analysed in part."""
    if f.snapshot_id != snapshot_id:
        raise ResolvedFactError("every fact is resolved on the context's snapshot (no mixed snapshots)")
    if f.as_of != as_of or f.reader_scope.digest != reader_scope.digest:
        raise ResolvedFactError("every fact shares the context's as-of date and reader scope")
    if analysis_by_key is None:
        return
    if f.analysis is None:
        raise ResolvedFactError(f"every fact of a {CONTEXT_SCHEMA_V2} context carries its analysis")
    keys = {(e.source_id, e.source_version) for e in f.evidence} | {x.key for x in f.analysis.documents}
    # a document analysed only in part withholds the facts that depend on it (evidence, chain, the fact's own analysis, which
    # holds every document a confirmation names), never unrelated ones (coordinator decision 2026-12-08)
    for k in sorted(keys):
        x = analysis_by_key.get(k)
        if x is None:
            raise ResolvedFactError(f"the context's analysis does not cover {k[0]}@{k[1]}")
        if f.analysis.complete and not x.complete:
            raise ResolvedFactError(f"fact {f.slot.ref!r} is complete over {k[0]}@{k[1]}, which the context says was "
                                    f"analysed in part ({[r.value for r in x.reasons]})")


def check_annotation(a: "LineAnnotation", fact: "ResolvedFact", passage: "Passage") -> None:
    """A quoted line's label agrees with its fact: it cites evidence of the slot, from its passage's document, with that
    evidence's status (and an incomplete slot's lines are withheld)."""
    want = fact.status_of(a.ref)
    if want is None:
        raise ResolvedFactError(f"line {a.line_id!r} cites {a.ref!r}, which is not evidence of its slot")
    item = next(e for e in fact.evidence if e.ref == a.ref)
    if (item.scope.key(), item.source_id, item.source_version) != (passage.scope.key(), passage.source_id,
                                                                   passage.source_version):
        raise ResolvedFactError(f"line {a.line_id!r} cites evidence from another document than its passage")
    if fact.status is FactStatus.INCOMPLETE and a.status is not FactStatus.INCOMPLETE:
        raise ResolvedFactError(f"line {a.line_id!r} states an incomplete slot and is withheld")
    if a.status is not want:
        raise ResolvedFactError(f"line {a.line_id!r} is labelled {a.status.value}, but its evidence is {want.value}")


@dataclass(frozen=True)
class ResolvedContext:
    """The one contract an answer renders from: passages, the status of every line that states a fact, and the
    resolved facts, all bound to one snapshot, one as-of date and one reader scope."""

    snapshot_id: str
    as_of: str
    reader_scope: ReaderScope
    passages: Tuple[Passage, ...] = ()
    line_annotations: Tuple[LineAnnotation, ...] = ()
    facts: Tuple[ResolvedFact, ...] = ()
    gaps: Tuple[str, ...] = ()
    analysis: Optional[Tuple[DocumentAnalysis, ...]] = None   # v2: every document of the reader scope, document-wide reasons

    def __post_init__(self) -> None:
        req_hash(self.snapshot_id, "snapshot_id")
        _req_date(self.as_of, "as_of")
        if not isinstance(self.reader_scope, ReaderScope):
            raise ResolvedFactError("reader_scope must be a ReaderScope")
        passages = _tuple(self.passages, Passage, "passages")
        anns = _tuple(self.line_annotations, LineAnnotation, "line_annotations")
        facts = _tuple(self.facts, ResolvedFact, "facts")
        object.__setattr__(self, "passages", tuple(sorted(passages, key=lambda p: p.id)))
        object.__setattr__(self, "line_annotations",
                           tuple(sorted(anns, key=lambda a: (a.passage_id, a.line_id, a.slot, a.ref))))
        object.__setattr__(self, "facts", tuple(sorted(facts, key=lambda f: f.slot.ref)))
        gaps = tuple(self.gaps)
        for g in gaps:
            req_str(g, "gap", max_len=500)
            free_text(g, "gap", max_len=500)
        object.__setattr__(self, "gaps", gaps)
        if self.analysis is not None:
            try:
                from .analysis import _documents
                object.__setattr__(self, "analysis", _documents(tuple(self.analysis), "context analysis"))
            except AnalysisError as exc:
                raise ResolvedFactError(str(exc)) from None
        ids = [p.id for p in self.passages]
        if len(set(ids)) != len(ids):
            raise ResolvedFactError("passage ids are unique")
        for p in self.passages:
            if not self.reader_scope.contains(p.scope):
                raise ResolvedFactError(f"passage {p.id!r} comes from a scope outside the reader scope")
        slots = [f.slot.ref for f in self.facts]
        if len(set(slots)) != len(slots):
            raise ResolvedFactError("one fact per slot")
        by_key = {x.key: x for x in self.analysis} if self.analysis is not None else None
        for f in self.facts:
            check_fact_in_context(f, snapshot_id=self.snapshot_id, as_of=self.as_of, reader_scope=self.reader_scope,
                                  analysis_by_key=by_key)
        by_slot = {f.slot.ref: f for f in self.facts}
        by_id = {p.id: p for p in self.passages}
        seen = set()
        for a in self.line_annotations:
            key = (a.passage_id, a.line_id, a.slot, a.ref)
            if key in seen:
                raise ResolvedFactError("a line annotation is listed twice")
            seen.add(key)
            if a.passage_id not in ids:
                raise ResolvedFactError(f"annotation of line {a.line_id!r} names an unknown passage")
            fact = by_slot.get(a.slot)
            if fact is None:
                raise ResolvedFactError(f"line {a.line_id!r} states slot {a.slot!r}, which has no resolved fact")
            check_annotation(a, fact, by_id[a.passage_id])
        self._check_analysis()

    def _check_analysis(self) -> None:
        """v2: the context lists every document of its passages and facts (document-wide reasons), every fact carries its
        analysis, and no fact is complete over a document the context says was analysed in part."""
        if self.analysis is None:
            if any(f.analysis is not None for f in self.facts):
                raise ResolvedFactError(f"a context with analysed facts is {CONTEXT_SCHEMA_V2} and carries its document analysis")
            return
        by_key = {x.key: x for x in self.analysis}
        need = {(p.source_id, p.source_version) for p in self.passages}
        missing = sorted(need - set(by_key))
        if missing:
            raise ResolvedFactError(f"the context's analysis does not cover {len(missing)} document(s) it cites")
        readable = {sc.subject for sc in self.reader_scope.scopes}
        if any(x.source_id not in readable for x in self.analysis):
            raise ResolvedFactError("the context's analysis names a document outside the reader scope")
        fields = [("context.gap", g) for g in self.gaps] + [("passage.span.locator", p.span.locator) for p in self.passages]
        for x in self.analysis:
            fields += [("context.analysis.detail", x.detail), ("context.analysis.path", x.path)]
        for name, text in fields:
            why = free_text_problem(text or "")
            if why:
                raise ResolvedFactError(f"{name} is free text and holds {why} (the strict free-text rule)")

    def withheld_lines(self) -> Tuple[Tuple[str, str], ...]:
        """``(passage_id, line_id)`` of every line a consumer must not show: every annotated line of a slot whose
        fact is ``incomplete``, decided by the fact's status, whatever a label says."""
        incomplete = {f.slot.ref for f in self.facts if f.status is FactStatus.INCOMPLETE}
        return tuple(sorted({(a.passage_id, a.line_id) for a in self.line_annotations
                             if a.slot in incomplete or a.status is FactStatus.INCOMPLETE}))

    def fact(self, slot_ref: str) -> Optional[ResolvedFact]:
        for f in self.facts:
            if f.slot.ref == slot_ref:
                return f
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {"schema": CONTEXT_SCHEMA if self.analysis is None else CONTEXT_SCHEMA_V2, "snapshot_id": self.snapshot_id,
                "as_of": self.as_of,
                "reader_scope": self.reader_scope.to_dict(), "passages": [p.to_dict() for p in self.passages],
                "line_annotations": [a.to_dict() for a in self.line_annotations],
                "facts": [f.to_dict() for f in self.facts], "gaps": list(self.gaps),
                **({"analysis": [x.to_dict() for x in self.analysis]} if self.analysis is not None else {})}

    def canonical_form(self) -> Dict[str, Any]:
        return self.to_dict()

    @property
    def id(self) -> str:
        return content_hash(self.canonical_form())

    @classmethod
    def from_dict(cls, data: Any) -> "ResolvedContext":
        d = only_keys(data, required=("schema", "snapshot_id", "as_of", "reader_scope", "passages",
                                      "line_annotations", "facts", "gaps"), optional=("analysis",), ctx="resolved context")
        if d["schema"] == CONTEXT_SCHEMA and "analysis" in d:
            raise ResolvedFactError(f"a {CONTEXT_SCHEMA} context carries no analysis")
        if d["schema"] == CONTEXT_SCHEMA_V2 and not isinstance(d.get("analysis"), list):
            raise ResolvedFactError(f"a {CONTEXT_SCHEMA_V2} context carries its document analysis (a list)")
        if d["schema"] not in (CONTEXT_SCHEMA, CONTEXT_SCHEMA_V2):
            raise ResolvedFactError(f"unsupported resolved context schema {d['schema']!r}")
        return cls(d["snapshot_id"], d["as_of"], ReaderScope.from_dict(d["reader_scope"]),
                   tuple(Passage.from_dict(p) for p in d["passages"]),
                   tuple(LineAnnotation.from_dict(a) for a in d["line_annotations"]),
                   tuple(ResolvedFact.from_dict(f) for f in d["facts"]), tuple(d["gaps"]),
                   tuple(DocumentAnalysis.from_dict(x) for x in d["analysis"]) if "analysis" in d else None)
