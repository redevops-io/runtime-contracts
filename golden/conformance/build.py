"""Builders of valid resolution responses (``aos.resolution-response/v1``) for the conformance pack.

Everything starts from the synthetic facts in :mod:`golden.graph_facts`, upgraded to ``aos.resolved-fact/v2`` with a
complete analysis of their own evidence documents, placed in an ``aos.resolved-context/v2`` and paired with one
``aos.fact-decision/v1`` per fact. Every builder returns plain JSON (dicts and lists), so a fixture is the exact wire a
consumer receives.
"""
from __future__ import annotations

import copy
import dataclasses
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from runtime_contracts.graph import Extractor, ExtractorKind
from runtime_contracts.graph.analysis import DocumentAnalysis, FactAnalysis, HumanConfirmation
from runtime_contracts.graph.decision import CONTRACT_VERSION, DECISION_SCHEMA, ResolutionInputs, decide
from runtime_contracts.graph.resolved import (ResolvedContext, ResolvedFact, SlotRef, VerificationState,
                                              binding_of_item, step_content)
from runtime_contracts.graph.validate_resolved import RESPONSE_SCHEMA
from runtime_contracts.graph.validate_resolved import response as _response

from golden import graph_facts as gf


VERIFIER = "verifier-qc"
ANALYSED_AT = "2026-12-06T22:00:00Z"
CONFIRMED_AT = "2026-12-06T21:00:00Z"
EXTRACTOR_VERSION = "extractor-qb"
LINKER_VERSION = "linker-qb"
MODEL = Extractor(ExtractorKind.MODEL, "change-proposer", "v-" + gf.letters("1"))

#: Name of every base fact, by the slot it resolves. The slots are unique, so one response can carry all of them.
BASE = ("in_force_later_effective", "in_force_by_precedence", "deleted", "conditional", "unresolved_proposed",
        "incomplete", "superseded", "not_stated")
PRESENTABLE = ("in_force_later_effective", "in_force_by_precedence", "deleted")


#: The synthetic stored documents: content hash -> {offset: text}. Every controlling text the builders write is recorded at its
#: own offset, so one stored document per content hash holds all of them (``documents()``), and a source verifier can check that
#: each item's text really is at its offsets in its document.
_PLACED: Dict[str, Dict[str, int]] = {}
_DOC_LEN = 200_000
#: Every stored document opens with its heading (title, parties, signing date), as Context Runtime's extractor reads it; the
#: controlling texts start after it.
HEADINGS = {
    gf.SHA_MSA: "MASTER SERVICES AGREEMENT between Alpha Services Ltd and Beta Holdings plc, made on 2022-01-15.",
    gf.SHA_VAR: "VARIATION AGREEMENT No. 2 between Alpha Services Ltd and Beta Holdings plc, dated 2023-01-02; the changes below "
                "apply from the date of signature.",
    gf.SHA_LETTER: "ORDER OF PRECEDENCE LETTER between Alpha Services Ltd and Beta Holdings plc, dated 2023-01-20.",
    gf.SHA_REG: "CONTRACT REGISTER of Alpha Services Ltd, as at 2023-06-30.",
}
TEXT_BASE = 400
#: The controlling text of particular value-less items, by ref (a revocation's words, an instrument's own heading).
TEXTS: Dict[str, str] = {}
#: The words of a value-less item's controlling text, by kind (what Context Runtime's extractor reads; no document hash).
KIND_WORDS = {"precedence_clause": "The later-signed instrument prevails.",
              "recital": "WHEREAS this agreement is supplemental to the Master Services Agreement dated 15 January 2022.",
              "heading": "MASTER SERVICES AGREEMENT between Alpha Services Ltd and Beta Holdings plc",
              "register_listing": "Variation (Second), listed in the register",
              "condition": "upon the Customer's Consent Notice",
              "passage": "The escrow arrangements are described in the schedule."}


_FROZEN = {"on": False}


def reset_documents() -> None:
    """Forget every placed text: a pack build starts here, so its offsets do not depend on what was built before it."""
    _PLACED.clear()
    _FROZEN["on"] = False


def freeze_documents() -> None:
    """From here on the stored documents are fixed: a text written later (a lie) gets an offset of its own but is not stored,
    so the stored documents hold only what the honest answers cite."""
    _FROZEN["on"] = True


def _offset(sha: str, text: str) -> int:
    if _FROZEN["on"] and text not in _PLACED.get(sha, {}):
        import hashlib as _h
        return 150_000 + int(_h.sha256(text.encode("utf-8")).hexdigest()[:6], 16) % 40_000
    placed = _PLACED.setdefault(sha, {})
    if text not in placed:
        placed[text] = TEXT_BASE + sum(len(t) + 2 for t in placed)
    return placed[text]


def bind(f: ResolvedFact) -> ResolvedFact:
    """``f`` with every evidence item bound to its controlling text (as ``golden.graph_facts.bind``: digit-free locators,
    deletion wording on a deleting item, figures stripped from gaps), each text at its own offset of its document, so the
    stored documents (:func:`documents`) are consistent with every item."""
    from runtime_contracts.graph import Extractor
    from runtime_contracts.graph.models import EvidenceSpan
    from runtime_contracts.graph.resolved import EvidenceText, free_text_problem, strip_figures
    out = []
    for e in f.evidence:
        if e.text is not None:
            out.append(e)
            continue
        loc = "lines-" + gf.letters(e.span.locator)
        # no document hash in a controlling text (a value-less item states its kind), so the stored documents can carry real hashes
        # a lifecycle sentence or a heading (TEXTS) is the verbatim sentence, with no locator tag in front: runtime-contracts
        # reads lifecycle sentences in full and strips nothing but a clause number (tenth #55 review, H2)
        text = TEXTS[e.ref] if e.value is None and e.ref in TEXTS else f"[{e.span.locator}] " + (
            e.value.raw if e.value is not None else KIND_WORDS.get(e.kind.value, e.kind.value.replace("_", " ")))
        if f.status.value == "deleted" and e.role.value == "controlling":
            text += " is deleted"
        start = _offset(e.source_version, text)
        if not e.signed:            # the signing date its document states (Context Runtime's verifier reads it from the heading)
            import re as _re
            from .lifecycle import HEADINGS as _LH
            m = _re.search(r"(?:dated|made on|as at) (\d{4}-\d{2}-\d{2})", {**HEADINGS, **_LH}.get(e.source_version, ""))
            if m:
                e = dataclasses.replace(e, signed=m.group(1))
        if e.kind.value == "precedence_clause" and not e.prevails:
            # the clause's words (KIND_WORDS): "The later-signed instrument prevails."
            e = dataclasses.replace(e, prevails="later_signed")
        ex = e.extractor
        out.append(dataclasses.replace(e, span=EvidenceSpan.of_quote(loc, text), text=EvidenceText(start, start + len(text), text),
                                       extractor=Extractor(ex.kind, ex.id if not free_text_problem(ex.id) else
                                                           "x-" + gf.letters(ex.id), "v-" + gf.letters(ex.version))))
    return dataclasses.replace(f, evidence=tuple(out), gaps=tuple(strip_figures(g) for g in f.gaps))


def documents() -> Dict[str, str]:
    """The stored text of every synthetic document (content hash -> text): each controlling text at its offset, blanks
    elsewhere. Build every base first (the offsets are assigned as texts are bound)."""
    out = {}
    for sha, placed in sorted(_PLACED.items()):
        buf = [" "] * max(start + len(t) for t, start in placed.items())
        from .lifecycle import HEADINGS as _LH
        head = {**HEADINGS, **_LH}.get(sha, "")
        buf[0:len(head)] = list(head)
        for t, start in placed.items():
            buf[start:start + len(t)] = list(t)
        out[sha] = "".join(buf)
    return out


def real_hashes() -> Dict[str, Tuple[str, str, str]]:
    """For every synthetic document: ``fake sha -> (real sha256 of its stored text, its rcv1 content hash, the text)``."""
    from runtime_contracts.canonical import content_hash
    import hashlib
    out = {}
    for sha, text in documents().items():
        out[sha] = (hashlib.sha256(text.encode("utf-8")).hexdigest(), content_hash({"text": text}), text)
    return out


def rehash(obj: Any, table: Dict[str, Tuple[str, str, str]]) -> Any:
    """``obj`` (any JSON) with every synthetic document hash replaced by the real hash of its stored text (and ``rcv1:`` content
    hashes by the real content hash)."""
    import json as _json
    text = _json.dumps(obj, sort_keys=True)
    for fake, (real, chash, _t) in table.items():
        text = text.replace("rcv1:" + fake, chash).replace(fake, real)
    return _json.loads(text)


def reissue(resp: Dict[str, Any]) -> Dict[str, Any]:
    """After :func:`rehash`: every confirmation re-bound and every decision re-derived from its (parsable) fact, as the producer
    issues them for the documents' real hashes."""
    from runtime_contracts.graph.analysis import binding_of
    from runtime_contracts.graph.resolved import item_content
    out = copy.deepcopy(resp)
    if isinstance(out["context"].get("analysis"), list):
        out["context"]["analysis"].sort(key=lambda a: (a.get("source_id", ""), a.get("source_version", "")))
    for i, fw in enumerate(out["context"]["facts"]):
        if not isinstance(fw, dict):
            continue
        for e in fw.get("evidence", []):
            c = e.get("confirmation") if isinstance(e, dict) else None
            if isinstance(c, dict):
                c["binding"] = binding_of(slot=fw["slot"], item=item_content(e), relation=c.get("relation"),
                                          verifier_version=c["verifier_version"], documents=c["documents"])
                for st in fw.get("chain", []):
                    if st.get("change") == e["ref"] and "confirmation" in st:
                        st["confirmation"] = copy.deepcopy(c)
                c["approval_ref"] = approval_ref_of(c["binding"])
                for st in fw.get("chain", []):
                    if st.get("change") == e["ref"] and "confirmation" in st:
                        st["confirmation"] = copy.deepcopy(c)
        try:
            f = ResolvedFact.from_dict(fw)
            out["context"]["facts"][i] = f.to_dict()        # canonical order again (the new hashes sort differently)
            j = decision_index(out, f.slot.ref)
            out["decisions"][j] = decide(f, inputs_of(f)).to_dict()
        except Exception:  # noqa: BLE001 - a fact the contract refuses keeps its decision as it was
            continue
    return out


def analysed(f: ResolvedFact, *, fact_reasons: Sequence[Any] = (), doc_reasons: Optional[Dict[str, Sequence[Any]]] = None,
             counts: Optional[Dict[str, Tuple[int, int]]] = None, extra_docs: Iterable[DocumentAnalysis] = (),
             verifier: str = VERIFIER, at: str = ANALYSED_AT) -> ResolvedFact:
    """``f`` with an analysis of every evidence document (complete unless reasons are given for its content hash)."""
    doc_reasons = doc_reasons or {}
    counts = counts or {}
    f = bind(f)             # every item bound to its controlling text (EvidenceText, required in v2)
    keys = sorted({(e.source_id, e.source_version) for e in f.evidence})
    docs = [DocumentAnalysis(s, v, "", tuple(doc_reasons.get(v, ())), *counts.get(v, (0, 0))) for s, v in keys]
    return dataclasses.replace(f, analysis=FactAnalysis((*docs, *extra_docs), tuple(fact_reasons), verifier, at))


def base_facts() -> Dict[str, ResolvedFact]:
    """Every golden fact with a complete analysis (``aos.resolved-fact/v2``)."""
    return {name: analysed(f) for name, f in gf.facts().items()}


def approval_ref_of(binding: str) -> str:
    """A digit-free approval reference of its own for each binding (agentic-os format: ``fact-approval-`` + letters g-v)."""
    return "fact-approval-" + "".join("ghijklmnopqrstuv"[int(c, 16)] for c in binding[:20])


_SOURCE_ID = {gf.SHA_MSA: "registration-1", gf.SHA_VAR: "registration-2", gf.SHA_LETTER: "registration-1",
              gf.SHA_REG: "registration-1"}


def confirmed(f: ResolvedFact, ref: str, *, documents: Optional[Sequence[str]] = None, verifier: str = VERIFIER,
              at: str = CONFIRMED_AT, binding: Optional[str] = None, person: str = "Reviewer A",
              extra_docs: Iterable[DocumentAnalysis] = ()) -> ResolvedFact:
    """``f`` with evidence ``ref`` read by a model and accepted by a named person, the record correctly bound to what was
    shown (unless ``binding`` overrides it); the chain step of the same change carries the same record."""
    e = next(x for x in f.evidence if x.ref == ref)
    docs = tuple(documents) if documents is not None else tuple(sorted({x.source_version for x in f.evidence}))
    if documents is None and CANONICAL_INPUTS:
        # the record names every document of the family (the golden family: base agreement, variation, letter, register)
        fam = {gf.SHA_MSA, gf.SHA_VAR, gf.SHA_LETTER, gf.SHA_REG}
        docs = tuple(sorted(set(docs) | fam))
        have = {x.source_version for x in f.evidence} | ({x.source_version for x in f.analysis.documents} if f.analysis else set())
        extra_docs = tuple(extra_docs) + tuple(DocumentAnalysis(_SOURCE_ID[d], d) for d in sorted(fam - have))
    step = next((st for st in f.chain if st.change == ref), None)
    rel = step_content(step) if step is not None else None
    b = binding or binding_of_item(f.slot, {**e.to_dict(), "extractor": MODEL.to_dict()}, relation=rel,
                                   verifier_version=verifier, documents=docs)
    c = HumanConfirmation(person, at, b, verifier, docs, approval_ref_of(b), "approvals:signature-alpha", rel)
    ev = tuple(dataclasses.replace(x, extractor=MODEL, verification=VerificationState.VERIFIED_HUMAN, confirmation=c)
               if x.ref == ref else x for x in f.evidence)
    chain = tuple(dataclasses.replace(s, verification=VerificationState.VERIFIED_HUMAN, confirmation=c)
                  if s.change == ref else s for s in f.chain)
    extra_docs = tuple(extra_docs)
    if extra_docs:   # further family documents the confirmation depended on, analysed with the fact
        a = f.analysis
        return dataclasses.replace(f, evidence=ev, chain=chain, analysis=FactAnalysis(
            (*a.documents, *extra_docs), a.reasons, a.verifier_version, a.analysed_at))
    return dataclasses.replace(f, evidence=ev, chain=chain)


def context(facts: Sequence[ResolvedFact], *, extra_docs: Iterable[DocumentAnalysis] = (),
            doc_reasons: Optional[Dict[str, Sequence[Any]]] = None) -> ResolvedContext:
    """A v2 context with the golden passages, the line annotations whose slot is among ``facts``, and a document analysis
    of every document cited or listed by a fact's analysis (complete unless reasons are given by content hash), plus
    ``extra_docs``."""
    extra_docs = tuple(extra_docs)
    g = gf.context(gf.facts())
    slots = {f.slot.ref for f in facts}
    anns = tuple(a for a in g.line_annotations if a.slot in slots)
    cited = {(p.source_id, p.source_version) for p in g.passages}
    cited |= {(e.source_id, e.source_version) for f in facts for e in f.evidence}
    # every document a fact's own analysis lists (a family document a confirmation depended on included)
    cited |= {x.key for f in facts if f.analysis is not None for x in f.analysis.documents}
    cited -= {x.key for x in extra_docs}
    doc_reasons = doc_reasons or {}
    docs = [DocumentAnalysis(s, v, "", tuple(doc_reasons.get(v, ()))) for s, v in sorted(cited)]
    return ResolvedContext(g.snapshot_id, g.as_of, g.reader_scope, g.passages, anns, tuple(facts), (),
                           (*docs, *extra_docs))


# ---------------------------------------------------------------------------------------------- decisions
def fact_ref_of(fact_wire: Dict[str, Any]) -> str:
    """The fact ref of a fact wire: ``SlotRef.from_dict(slot).ref`` (a slot wire carries no ``ref`` of its own)."""
    return SlotRef.from_dict(fact_wire["slot"]).ref


def inputs_of(f: ResolvedFact) -> ResolutionInputs:
    docs = {e.source_version for e in f.evidence}
    if f.analysis is not None:
        docs |= {x.source_version for x in f.analysis.documents}
    bindings = sorted({e.confirmation.binding for e in f.evidence if e.confirmation is not None})
    return ResolutionInputs(tuple(sorted(docs)), EXTRACTOR_VERSION, LINKER_VERSION,
                            f.analysis.verifier_version if f.analysis is not None else VERIFIER, tuple(bindings))


#: Canonical decision inputs: every family document in ``inputs.documents`` (not only the fact's own evidence documents).
#: Context Runtime's source verifier checks the family over the whole reader scope for every fact.
CANONICAL_INPUTS = True


def response(ctx: ResolvedContext) -> Dict[str, Any]:
    """The full answer: the v2 context and the decision of every fact (the producer's output)."""
    if CANONICAL_INPUTS and ctx.analysis is not None:
        # the family's documents: every document a fact of the answer cites, and every document a confirmation depended on
        # (a document of the reader scope that no fact cites, such as an unrelated contract, is not the family's)
        family = tuple(sorted({e.source_version for f in ctx.facts for e in f.evidence} |
                              {d for f in ctx.facts for e in f.evidence if e.confirmation is not None
                               for d in e.confirmation.documents}))
        def inputs(f):
            i = inputs_of(f)
            return ResolutionInputs(tuple(sorted(set(i.documents) | set(family))), i.extractor_version, i.linker_version,
                                    i.verifier_version, i.confirmations)
        return copy.deepcopy(_response(ctx, [decide(f, inputs(f)) for f in ctx.facts]))
    return copy.deepcopy(_response(ctx, [decide(f, inputs_of(f)) for f in ctx.facts]))


def base_response(names: Sequence[str] = BASE) -> Dict[str, Any]:
    fs = base_facts()
    return response(context([fs[n] for n in names]))


def decision_index(resp: Dict[str, Any], fact_ref: str) -> int:
    return next(i for i, d in enumerate(resp["decisions"]) if d.get("fact_ref") == fact_ref)


def fact_index(resp: Dict[str, Any], fact_ref: str) -> int:
    return next(i for i, f in enumerate(resp["context"]["facts"]) if fact_ref_of(f) == fact_ref)


def ref_of(name: str) -> str:
    return gf.facts()[name].slot.ref


__all__ = ["ANALYSED_AT", "BASE", "CONFIRMED_AT", "CONTRACT_VERSION", "DECISION_SCHEMA", "MODEL", "PRESENTABLE",
           "RESPONSE_SCHEMA", "VERIFIER", "analysed", "base_facts", "base_response", "confirmed", "context", "decision_index",
           "fact_index", "fact_ref_of", "inputs_of", "ref_of", "response"]
