"""One relation vocabulary: core types, legacy aliases, declared extensions, refusals."""
from __future__ import annotations

import copy

import pytest

from runtime_contracts.graph import (CORE_TYPES, LEGACY_ALIASES, Directionality, GraphContractError,
                                     UndeclaredRelationType, Vocabulary, legacy_name, parse_vocabulary_document)
from runtime_contracts.protocol.lineage import RelationKind

#: Mirrors ``closure_resolution.contracts.RelationType`` in the benchmarks repository at the time of writing.
#: A member added there must be mapped here (and the mapping is the alias, upper case unchanged).
CLOSURE_RELATION_TYPE_VALUES = (
    "CALLS", "INSTANTIATES", "IMPLEMENTS", "TYPE_OF", "COVERED_BY_TEST", "DEFINES", "USES_DEFINED_TERM",
    "CROSS_REFERENCES", "EXCEPTION_TO", "CONDITION_OF", "SURVIVES", "SEMANTIC_EFFECT", "UNKNOWN")

DOC = {"schema": "aos.graph-vocabulary/v1", "domain": "construction", "types": [
    {"name": "x-construction.answers_rfi", "directionality": "directed", "transitive": False, "closure": True,
     "description": "a submittal answers an RFI"},
    {"name": "x-construction.adjacent_to", "directionality": "symmetric", "transitive": False, "closure": False}]}


class TestUnification:
    def test_every_relation_kind_keeps_its_name_as_an_alias(self):
        v = Vocabulary.core()
        for kind in RelationKind:
            assert v.resolve(kind.value).name == f"core.{kind.value.lower()}" == legacy_name(kind)
            assert v.resolve(kind).name == legacy_name(kind)            # the enum member itself
            assert LEGACY_ALIASES[kind.value] == legacy_name(kind)

    def test_every_closure_relation_type_is_mapped(self):
        v = Vocabulary.core()
        for value in CLOSURE_RELATION_TYPE_VALUES:
            assert v.resolve(value).name == f"core.{value.lower()}"

    def test_relation_memory_types_exist(self):
        v = Vocabulary.core()
        for name in ("decided", "preceded", "caused_failure", "observed_outcome", "prefers"):
            assert v.is_declared(f"core.{name}")

    def test_aliases_are_exactly_the_legacy_spellings(self):
        assert set(LEGACY_ALIASES) == {k.value for k in RelationKind} | set(CLOSURE_RELATION_TYPE_VALUES)
        assert len({t.name for t in CORE_TYPES}) == len(CORE_TYPES)

    def test_semantics_of_existing_kinds_are_preserved(self):
        v = Vocabulary.core()
        assert v.resolve("CONFLICTS_WITH").symmetric and v.resolve("DUPLICATES").symmetric
        assert not v.resolve("DEPENDS_ON").symmetric and v.resolve("DEPENDS_ON").closure and v.resolve("DEPENDS_ON").transitive
        assert v.resolve("EXCEPTION_TO").closure and not v.resolve("SUPERSEDES").closure
        assert not v.resolve("UNKNOWN").closure

    def test_closure_types_are_listed(self):
        assert "core.depends_on" in Vocabulary.core().closure_types() and "core.prefers" not in Vocabulary.core().closure_types()

    def test_lookups_are_exact(self):
        v = Vocabulary.core()
        for bad in ("depends_on", "Depends_On", "core.DEPENDS_ON", "DEPENDS ON", "", "x-foo.bar", "core.", 7, None):
            with pytest.raises(UndeclaredRelationType):
                v.resolve(bad)


class TestExtension:
    def test_a_declared_domain_type_is_accepted_and_carries_its_declaration(self):
        v = Vocabulary.core().extended(DOC)
        t = v.resolve("x-construction.answers_rfi")
        assert t.closure and not t.symmetric and t.domain == "construction"
        assert v.resolve("x-construction.adjacent_to").directionality is Directionality.SYMMETRIC
        assert v.is_declared("core.calls")

    def test_an_undeclared_type_is_refused(self):
        with pytest.raises(UndeclaredRelationType):
            Vocabulary.core().resolve("x-construction.answers_rfi")
        with pytest.raises(UndeclaredRelationType):
            Vocabulary.core().extended(DOC).resolve("x-construction.nope")

    def test_extension_returns_a_new_vocabulary(self):
        core = Vocabulary.core()
        ext = core.extended(DOC)
        assert not core.is_declared("x-construction.answers_rfi") and ext.is_declared("x-construction.answers_rfi")
        assert core.digest() != ext.digest() and ext.digest() == Vocabulary.core().extended(DOC).digest()

    def test_redeclaring_identically_is_idempotent_and_differently_is_refused(self):
        ext = Vocabulary.core().extended(DOC)
        assert ext.extended(DOC).digest() == ext.digest()
        changed = copy.deepcopy(DOC)
        changed["types"][0]["closure"] = False
        with pytest.raises(GraphContractError):
            ext.extended(changed)

    @pytest.mark.parametrize("mutate", [
        lambda d: d.update(schema="aos.graph-vocabulary/v2"),
        lambda d: d.update(domain="core"),
        lambda d: d.update(domain="Construction"),
        lambda d: d.update(types=[]),
        lambda d: d["types"][0].update(name="core.answers_rfi"),
        lambda d: d["types"][0].update(name="x-other.answers_rfi"),
        lambda d: d["types"][0].update(name="x-construction.Answers"),
        lambda d: d["types"][0].update(directionality="both"),
        lambda d: d["types"][0].update(transitive="yes"),
        lambda d: d["types"][0].update(aliases=["ANSWERS"]),
        lambda d: d["types"][0].pop("closure"),
        lambda d: d["types"].append(copy.deepcopy(d["types"][0])),
        lambda d: d.update(extra=1),
    ])
    def test_malformed_documents_are_refused(self, mutate):
        doc = copy.deepcopy(DOC)
        mutate(doc)
        with pytest.raises(GraphContractError):
            parse_vocabulary_document(doc)

    def test_a_domain_cannot_override_a_core_type_or_take_an_alias(self):
        doc = copy.deepcopy(DOC)
        doc["types"][0]["name"] = "core.depends_on"
        with pytest.raises(GraphContractError):
            Vocabulary.core().extended(doc)
