"""Contract facts: ``TypedValue`` and ``Node.value``, the ``x-contracts`` domain, ``ResolvedFact`` /
``ResolvedContext`` status and rendering rules, golden vectors and JSON Schema.

Property tests use the standard library's seeded ``random`` (no test dependency is added); every loop records its
seed in the assertion message so a failure is reproducible.
"""
from __future__ import annotations

import dataclasses
import json
import random
import re
import sqlite3
from decimal import Decimal

import pytest

import runtime_contracts
from golden import graph as golden_graph
from golden import graph_facts as gf
from runtime_contracts import canonical
from runtime_contracts.graph import (Completeness, CoverageRecord, CoverageStatus, Edge, EvidenceSpan, Extractor,
                                     ExtractorKind, GraphContractError, InMemoryGraphProvider, ItemStatus, Node,
                                     Provenance, ScopeRef, TransactionError, Vocabulary, compute_snapshot_id)
from runtime_contracts.graph import x_contracts as xc
from runtime_contracts.graph.resolved import (RENDERING, VALUE_STATUSES, Alternative, BasisKind, ChainStep,
                                              ConditionState, EvidenceItem, EvidenceKind, EvidenceRole, FactStatus,
                                              LineAnnotation, Passage, ResolutionBasis, ResolvedContext, ResolvedFact,
                                              ResolvedFactError, SlotRef, Uncertainty, VerificationState, render_rule)
from runtime_contracts.graph.schema_export import DEFAULT_PATH
from runtime_contracts.graph.sqlite_provider import SqliteGraphProvider
from runtime_contracts.graph.typed_value import (CURRENCY_EXPONENTS, Comparison, DurationUnit, TypedValue,
                                                 TypedValueError, ValueKind, compare, parse_duration, parse_money,
                                                 parse_percent)
from runtime_contracts.testing.graph_conformance import FakeClock, commit, req, session

GOLDEN = json.loads(gf.PATH.read_text())
SCHEMA = json.loads(DEFAULT_PATH.read_text())
DEFS = SCHEMA["$defs"]
PROPERTY_CASES = 2000


# ============================================================================================== golden and schema
def test_the_committed_golden_file_still_reproduces():
    assert gf.PATH.read_text() == gf.dump(gf.cases())


def test_the_existing_graph_golden_is_untouched_and_unvalued_ids_are_stable():
    assert golden_graph.PATH.read_text() == golden_graph.dump(golden_graph.cases())
    assert GOLDEN["nodes"]["ids"]["unvalued"] == json.loads(golden_graph.PATH.read_text())["ids"]["node"]
    assert GOLDEN["snapshot"]["without_values"] == GOLDEN["snapshot"]["without_nodes_argument"]
    assert GOLDEN["snapshot"]["with_value"] != GOLDEN["snapshot"]["without_values"]


def test_node_vectors_reproduce_from_their_input():
    for v in GOLDEN["nodes"]["vectors"]:
        assert canonical.canonical_json(v["input"]) == v["canonical_json"]
        assert canonical.content_hash(v["input"]) == v["rcv1"]
    ids = GOLDEN["nodes"]["ids"]
    for a, b in GOLDEN["nodes"]["different"]:
        assert ids[a] != ids[b]


def test_golden_typed_values_round_trip_and_comparisons_hold():
    for name, v in GOLDEN["typed_values"].items():
        tv = TypedValue.from_dict(v["wire"])
        assert tv.to_dict() == v["wire"] and tv.value_key() == v["value_key"], name
        assert canonical.content_hash(v["value_key"]) == v["value_digest"]
    vals = {k: TypedValue.from_dict(v["wire"]) for k, v in GOLDEN["typed_values"].items()}
    for a, b, want in GOLDEN["comparisons"]:
        assert compare(vals[a], vals[b]).value == want, (a, b)


def test_golden_facts_and_context_round_trip():
    for name, f in GOLDEN["facts"].items():
        fact = ResolvedFact.from_dict(f["wire"])
        assert fact.to_dict() == f["wire"] and fact.id == f["id"] and fact.status.value == f["status"], name
    ctx = ResolvedContext.from_dict(GOLDEN["context"]["wire"])
    assert ctx.id == GOLDEN["context"]["id"]
    assert [list(x) for x in ctx.withheld_lines()] == GOLDEN["context"]["withheld_lines"]
    assert {f["status"] for f in GOLDEN["facts"].values()} == {s.value for s in FactStatus}, "a vector per status"


def test_golden_vocabulary_and_rules_are_the_registry():
    v = GOLDEN["vocabulary"]
    assert v["document_digest"] == xc.vocabulary_document_digest()
    assert v["core_plus_contracts_digest"] == xc.contracts_vocabulary().digest()
    assert v["core_digest"] == Vocabulary.core().digest() == json.loads(golden_graph.PATH.read_text())["vocabulary"]["digest"]
    assert {r["node_type"] for r in GOLDEN["node_types"]} == set(xc.NODE_TYPES)
    assert {r["relation_type"] for r in GOLDEN["edge_rules"]} == set(xc.EDGE_RULES)
    assert GOLDEN["membership"]["corroborating_only"] == ["register_listing"]
    assert [r["status"] for r in GOLDEN["rendering"]] == [s.value for s in FactStatus]


def _validate(instance, schema, path="$"):
    """The keywords the exporter emits, plus ``oneOf`` (no JSON Schema library is a dependency)."""
    if "$ref" in schema:
        return _validate(instance, DEFS[schema["$ref"].rsplit("/", 1)[1]], path)
    if "oneOf" in schema:
        ok = [s for s in schema["oneOf"] if not _validate(instance, s, path)]
        return [] if len(ok) == 1 else [f"{path}: matches {len(ok)} of oneOf"]
    errors = []
    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in enum")
    kind = schema.get("type")
    if kind == "string":
        if not isinstance(instance, str):
            return errors + [f"{path}: not a string"]
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: pattern")
        if not schema.get("minLength", 0) <= len(instance) <= schema.get("maxLength", 10 ** 9):
            errors.append(f"{path}: length")
    elif kind == "integer":
        if isinstance(instance, bool) or not isinstance(instance, int):
            return errors + [f"{path}: not an integer"]
        if not schema.get("minimum", -10 ** 18) <= instance <= schema.get("maximum", 10 ** 18):
            errors.append(f"{path}: range")
    elif kind == "boolean" and not isinstance(instance, bool):
        errors.append(f"{path}: not a boolean")
    elif kind == "array":
        if not isinstance(instance, list):
            return errors + [f"{path}: not an array"]
        if not schema.get("minItems", 0) <= len(instance) <= schema.get("maxItems", 10 ** 9):
            errors.append(f"{path}: items")
        for i, item in enumerate(instance):
            errors += _validate(item, schema.get("items", {}), f"{path}[{i}]")
    elif kind == "object":
        if not isinstance(instance, dict):
            return errors + [f"{path}: not an object"]
        errors += [f"{path}: missing {r}" for r in schema.get("required", []) if r not in instance]
        for k, v in instance.items():
            if k in schema.get("properties", {}):
                errors += _validate(v, schema["properties"][k], f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected {k}")
    return errors


def ref(name):
    return {"$ref": f"#/$defs/{name}"}


def test_models_emit_what_the_schema_accepts():
    for name, v in GOLDEN["typed_values"].items():
        assert _validate(v["wire"], ref("TypedValue")) == [], name
    for name, f in GOLDEN["facts"].items():
        assert _validate(f["wire"], ref("ResolvedFact")) == [], name
    assert _validate(GOLDEN["context"]["wire"], ref("ResolvedContext")) == []
    assert _validate(GOLDEN["reader_scope"]["wire"], ref("ReaderScope")) == []
    assert _validate(GOLDEN["cross_scope"]["wire"], ref("CrossScopeRelation")) == []
    n = Node("a", "x-contracts.assertion", ScopeRef("t", "session_document", "r"), "2026-01-01T00:00:00Z",
             value=parse_money("USD 1"))
    assert _validate(n.to_dict(), ref("Node")) == []


def test_the_schema_rejects_what_the_contract_refuses():
    money = parse_money("USD 13,600").to_dict()
    assert _validate({**money, "amount": "13600"}, ref("TypedValue")), "a field of another kind"
    assert _validate({k: v for k, v in money.items() if k != "raw"}, ref("TypedValue")), "raw is required"
    assert _validate({**money, "amount_minor": "1360000"}, ref("TypedValue")), "a string amount"
    assert _validate({"kind": "duration", "amount": "1", "unit": "year", "raw": "1 year"}, ref("TypedValue")), \
        "a non-canonical unit"
    fact = GOLDEN["facts"]["in_force_later_effective"]["wire"]
    assert _validate({**fact, "status": "probably"}, ref("ResolvedFact"))
    bad = json.loads(json.dumps(fact))
    bad["evidence"][0]["verification"] = "refuted"
    assert _validate(bad, ref("ResolvedFact")), "a refuted item in a fact"


# ============================================================================================== TypedValue
def test_typed_value_normalisation_examples():
    assert compare(parse_money("USD 13,600"), parse_money("13600 USD")) is Comparison.EQUAL
    assert parse_money("USD 13,600").amount_minor == 1_360_000
    assert parse_money("JPY 13,600").amount_minor == 13_600
    assert parse_money("€ 1,250.50").to_dict() == {"kind": "money", "amount_minor": 125050, "currency": "EUR",
                                                    "minor_exponent": 2, "raw": "€ 1,250.50"}
    assert parse_duration("2 years").value_key() == {"kind": "duration", "amount": "24", "unit": "month"}
    assert parse_duration("1.5 weeks").value_key() == {"kind": "duration", "amount": "10.5", "unit": "day"}
    assert compare(parse_duration("10 working days"), parse_duration("10 business days")) is Comparison.EQUAL
    assert compare(parse_duration("24 hours"), parse_duration("1 day")) is Comparison.DIFFERENT
    assert compare(parse_duration("30 days"), parse_duration("1 month")) is Comparison.DIFFERENT
    assert parse_percent("5.50 %").amount == "5.5"
    rate_y = TypedValue.rate(parse_percent("12%"), "year", raw="12% per annum")
    rate_m = TypedValue.rate(parse_percent("1%"), "month", raw="1% per month")
    assert compare(rate_y, rate_m) is Comparison.DIFFERENT, "rates are never folded across periods"
    assert compare(TypedValue.none(raw="no fee"), TypedValue.money("0", "USD", raw="USD 0")) is Comparison.DIFFERENT


@pytest.mark.parametrize("raw", ["$ 100", "¥100", "100", "USD 1.005", "1.234,56 EUR", "EUR 1,23", "USD 100 EUR",
                                 "USD -5", "one hundred dollars", "USD 12,34,567", "USD", "XYZ 100", ""])
def test_money_parser_refuses_ambiguous_or_unknown_forms(raw):
    with pytest.raises(TypedValueError):
        parse_money(raw)


@pytest.mark.parametrize("raw", ["twelve months", "12 moons", "12", "-3 days", "3 fortnights"])
def test_duration_parser_refuses(raw):
    with pytest.raises(TypedValueError):
        parse_duration(raw)


def test_typed_value_refusals():
    with pytest.raises(TypedValueError):
        TypedValue(ValueKind.MONEY, "x", amount_minor=1, currency="USD", minor_exponent=3)   # USD has 2
    with pytest.raises(TypedValueError):
        TypedValue.money("1", "XYZ", raw="XYZ 1")   # unknown exponent, none stated
    assert TypedValue.money("1", "XYZ", raw="XYZ 1", minor_exponent=0).amount_minor == 1
    with pytest.raises(TypedValueError):
        TypedValue(ValueKind.DURATION, "x", amount="1", unit="day", currency="USD")   # field of another kind
    with pytest.raises(TypedValueError):
        TypedValue(ValueKind.PERCENT, "x", amount=1.5)   # a float
    with pytest.raises(TypedValueError):
        TypedValue.of_date("2023-02-30", raw="30 February 2023")
    with pytest.raises(TypedValueError):
        TypedValue.rate(TypedValue.of_date("2023-01-01", raw="d"), "month", raw="r")
    with pytest.raises(TypedValueError):
        TypedValue.none(raw=" ")
    with pytest.raises(TypedValueError):   # a non-canonical wire form is refused, not normalised silently
        TypedValue.from_dict({"kind": "duration", "amount": "1", "unit": "year", "raw": "1 year"})
    with pytest.raises(TypedValueError):
        TypedValue.from_dict({"kind": "percent", "amount": "5.0", "raw": "5%"})
    with pytest.raises(TypedValueError):
        TypedValue.from_dict({"kind": "none", "raw": "nil", "extra": 1})


def _money_surfaces(rng, minor, currency, exp):
    units, frac = divmod(minor, 10 ** exp)
    digits = str(units)
    grouped = f"{units:,}"
    fracs = [""] if frac == 0 else []
    if exp:
        f = str(frac).rjust(exp, "0")
        fracs += ["." + f, "." + f + "0" * rng.randint(0, 2)]
        if frac == 0:
            fracs.append("." + "0" * exp)
    out = []
    for num in (digits, grouped):
        for fr in fracs:
            n = num + fr
            out += [f"{currency} {n}", f"{n} {currency}", f"{currency}{n}", f"{n}{currency}"]
    return out


def test_property_money_surfaces_normalise_to_one_value():
    currencies = ["USD", "EUR", "GBP", "JPY", "BHD", "KWD", "CHF"]
    for seed in range(PROPERTY_CASES):
        rng = random.Random(seed)
        cur = rng.choice(currencies)
        exp = CURRENCY_EXPONENTS.get(cur, 2)
        minor = rng.choice([0, rng.randint(1, 10 ** 4), rng.randint(1, 10 ** 12)])
        want = TypedValue(ValueKind.MONEY, "ref", amount_minor=minor, currency=cur, minor_exponent=exp)
        surfaces = _money_surfaces(rng, minor, cur, exp)
        for raw in rng.sample(surfaces, min(4, len(surfaces))):
            got = parse_money(raw)
            assert got.value_key() == want.value_key() and compare(got, want) is Comparison.EQUAL, (seed, raw)
            assert TypedValue.from_dict(got.to_dict()) == got, (seed, raw)
        other_amount = TypedValue(ValueKind.MONEY, "o", amount_minor=minor + rng.randint(1, 99), currency=cur,
                                  minor_exponent=exp)
        assert compare(want, other_amount) is Comparison.DIFFERENT, seed
        other_cur = rng.choice([c for c in currencies if c != cur])
        other = TypedValue(ValueKind.MONEY, "o", amount_minor=minor, currency=other_cur,
                           minor_exponent=CURRENCY_EXPONENTS.get(other_cur, 2))
        assert compare(want, other) is Comparison.DIFFERENT, ("no currency conversion", seed)


def test_property_duration_folding_is_exact_and_nothing_else_converts():
    for seed in range(PROPERTY_CASES):
        rng = random.Random(seed)
        n = Decimal(rng.randint(1, 500)) / Decimal(rng.choice([1, 2, 4, 10]))
        s = format(n.normalize(), "f")
        weeks = parse_duration(f"{s} weeks")
        days = TypedValue.duration(n * 7, DurationUnit.DAY, raw="d")
        assert compare(weeks, days) is Comparison.EQUAL, seed
        years = parse_duration(f"{s} {'year' if n == 1 else 'years'}")
        assert compare(years, TypedValue.duration(n * 12, DurationUnit.MONTH, raw="m")) is Comparison.EQUAL, seed
        assert compare(parse_duration(f"{s} business days"), parse_duration(f"{s} days")) is Comparison.DIFFERENT
        assert compare(parse_duration(f"{s} hours"), parse_duration(f"{s} days")) is Comparison.DIFFERENT
        padded = s + (".0" if "." not in s else "0") * rng.randint(0, 1)
        assert compare(parse_duration(f"{padded} months"), parse_duration(f"{s} months")) is Comparison.EQUAL, seed


def test_property_percent_spellings_and_round_trip():
    for seed in range(PROPERTY_CASES):
        rng = random.Random(seed)
        n = Decimal(rng.randint(0, 100_000)) / Decimal(10 ** rng.randint(0, 3))
        s = format(n, "f")
        forms = [f"{s}%", f"{s} %", f"{s} per cent", f"{s} percent", f"{s}{'0' if '.' in s else '.00'}%"]
        vals = [parse_percent(f) for f in forms]
        assert all(compare(vals[0], v) is Comparison.EQUAL for v in vals), (seed, forms)
        assert vals[0].amount == canonical.decimal_string(n), seed
        for v in vals:
            assert TypedValue.from_dict(json.loads(json.dumps(v.to_dict()))) == v


def _random_value(rng):
    k = rng.choice(list(ValueKind))
    if k is ValueKind.MONEY:
        return TypedValue.money(str(rng.randint(0, 10 ** 6)), rng.choice(["USD", "EUR", "JPY"]), raw="m")
    if k is ValueKind.DURATION:
        return TypedValue.duration(rng.randint(0, 99), rng.choice(list(DurationUnit)), raw="d")
    if k is ValueKind.DATE:
        return TypedValue.of_date(f"20{rng.randint(10, 39)}-0{rng.randint(1, 9)}-1{rng.randint(0, 9)}", raw="t")
    if k is ValueKind.COUNT:
        return TypedValue.count(rng.randint(0, 9), raw="c")
    if k is ValueKind.PERCENT:
        return TypedValue.percent(str(rng.randint(0, 20)), raw="p")
    if k is ValueKind.RATE:
        return TypedValue.rate(TypedValue.percent(str(rng.randint(0, 5)), raw="p"), rng.choice(["month", "year"]),
                               raw="r")
    if k is ValueKind.NONE:
        return TypedValue.none(raw=rng.choice(["nil", "no fee", "n/a"]))
    return TypedValue.of_text(rng.choice(["as agreed", "as  agreed", "per schedule"]))


def test_property_comparison_is_symmetric_reflexive_and_text_never_compares():
    for seed in range(PROPERTY_CASES):
        rng = random.Random(seed)
        a, b = _random_value(rng), _random_value(rng)
        assert compare(a, b) is compare(b, a), seed
        if a.kind is ValueKind.TEXT or b.kind is ValueKind.TEXT:
            text = a if a.kind is ValueKind.TEXT else b
            assert compare(a, b) is Comparison.INCOMPARABLE and compare(text, text) is Comparison.INCOMPARABLE, seed
        else:
            assert compare(a, a) is Comparison.EQUAL, seed
            assert (compare(a, b) is Comparison.EQUAL) == (a.value_key() == b.value_key()), seed
        assert TypedValue.from_dict(a.to_dict()) == a and canonical.canonical_json(a.to_dict())


def test_property_equal_values_in_different_slots_are_never_one_fact():
    """Identical values never identify, merge or relate items: only the slot (family + key) does."""
    scope = ScopeRef("t", "session_document", "r")
    for seed in range(500):
        rng = random.Random(seed)
        v = _random_value(rng)
        fam1 = xc.family_ref(gf.MSA, ["Alpha Ltd"], "2022-01-15")
        fam2 = xc.family_ref(gf.MSA, [rng.choice(["Beta Ltd", "Gamma Ltd"])], "2022-01-15")
        key = rng.choice(["Monthly Fee", "Notice Period"])
        n1 = Node(f"{xc.slot_ref(fam1, key)}#a1", "x-contracts.assertion", scope, "2026-01-01T00:00:00Z", value=v)
        n2 = Node(f"{xc.slot_ref(fam2, key)}#a1", "x-contracts.assertion", scope, "2026-01-01T00:00:00Z", value=v)
        assert n1.id != n2.id and fam1 != fam2, seed
        assert xc.slot_ref(fam1, key) != xc.slot_ref(fam2, key)


# ============================================================================================== Node.value in providers
def _valued_scope(p, scope):
    p.open_scope(scope)
    slot = Node("fam#slot:fee", "x-contracts.slot", scope.ref, "2026-01-01T00:00:00Z")
    a = Node("fam#slot:fee#a1", "x-contracts.assertion", scope.ref, "2026-01-01T00:00:00Z",
             value=parse_money("USD 13,600"))
    prov = Provenance("doc", "v1", "rcv1:" + "a" * 64, EvidenceSpan.of_quote("3.1", "USD 13,600"),
                      Extractor(ExtractorKind.RULE, "r", "1"), "1", "2026-01-01T00:00:00Z", scope.ref)
    e = Edge(xc.ASSERTS, a.ref, slot.ref, prov)
    commit(p, scope, [slot, a], [e])
    return a, slot, e


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_providers_store_contract_graphs_with_values(kind, tmp_path):
    vocab = xc.contracts_vocabulary()
    clock = FakeClock()
    p = (InMemoryGraphProvider(clock=clock.now, vocabulary=vocab) if kind == "memory"
         else SqliteGraphProvider(tmp_path / "g", clock=clock.now, vocabulary=vocab))
    s = session(reg=f"reg-{kind}")
    a, slot, e = _valued_scope(p, s)
    r = p.traverse(s, req(a.ref, xc.ASSERTS, depth=2))
    assert {n.ref: n.value for n in r.nodes}[a.ref] == a.value
    assert p.snapshot_id(s) == compute_snapshot_id(s.ref, [e], [], [a, slot])
    with pytest.raises(TransactionError):
        commit(p, s, [dataclasses.replace(a, value=parse_money("USD 5,600"))])
    if kind == "sqlite":
        p.close()


def test_sqlite_store_created_before_node_values_gains_the_table(tmp_path):
    clock = FakeClock()
    s = session(reg="old-store")
    p = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    p.open_scope(s)
    commit(p, s, [Node("x", "entity", s.ref, "2026-01-01T00:00:00Z")])
    before = p.snapshot_id(s)
    path = p._path(s)
    p.close()
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE node_values")        # what a v0.3.18 store looks like
    conn.commit()
    conn.close()
    q = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    assert q.snapshot_id(s) == before, "an old store reads as before"
    commit(q, s, [Node("y", "entity", s.ref, "2026-01-01T00:00:00Z", value=TypedValue.count(3, raw="3"))])
    assert q.get_node(s, "y").value == TypedValue.count(3, raw="3")
    q.close()


# ============================================================================================== x-contracts
def test_vocabulary_document_is_a_valid_domain_extension():
    vocab = xc.contracts_vocabulary()
    for name in xc.RELATION_TYPES:
        assert vocab.resolve(name).domain == "contracts"
    for core in ("core.defines", "core.uses_defined_term", "core.condition_of", "core.supersedes",
                 "core.conflicts_with", "core.unknown"):
        assert vocab.is_declared(core)
    assert not Vocabulary.core().is_declared(xc.ASSERTS), "the domain is opt-in"
    assert set(xc.EDGE_RULES) >= set(xc.RELATION_TYPES)
    for rule in xc.EDGE_RULES.values():
        assert rule.src and rule.dst and vocab.is_declared(rule.relation_type)


def _n(ref, node_type, value=None, scope=gf.SCOPE_A):
    return Node(ref, node_type, scope, "2026-01-01T00:00:00Z", value=value)


def _e(rel, src, dst, *, source_id="registration-1", version=gf.SHA_MSA, kind=ExtractorKind.RULE, scope=gf.SCOPE_A):
    return Edge(rel, src.ref, dst.ref, Provenance(source_id, version, "rcv1:" + "a" * 64,
                                                  EvidenceSpan.of_quote("l1", "quote"), Extractor(kind, "x", "1"),
                                                  "1", "2026-01-01T00:00:00Z", scope))


def test_node_value_rules():
    xc.check_node(_n("a", "x-contracts.assertion", parse_money("USD 1")))
    xc.check_node(_n("c", "x-contracts.change.relative", TypedValue.percent("-5", raw="reduced by 5%")))
    xc.check_node(_n("e", "x-contracts.effect.after", parse_duration("45 days")))
    xc.check_node(_n("k", "x-contracts.condition"))
    bad = [_n("a", "x-contracts.assertion"),                                            # value required
           _n("a", "x-contracts.assertion", TypedValue.percent("-5", raw="-5%")),      # unsigned
           _n("f", "x-contracts.family", TypedValue.none(raw="x")),                    # forbidden
           _n("e", "x-contracts.effect.on_date", parse_duration("3 days")),            # wrong kind
           _n("c", "x-contracts.change.relative", TypedValue.of_text("more")),         # not numeric
           _n("z", "x-contracts.widget")]                                              # undeclared type
    for node in bad:
        with pytest.raises(xc.XContractsError):
            xc.check_node(node)


def test_edge_endpoint_rules():
    inst = _n(gf.MSA, "x-contracts.instrument.base")
    fam = _n(gf.FAMILY, "x-contracts.family")
    slot = _n(gf.WARRANTY.ref, "x-contracts.slot")
    a = _n(gf.BASE_24, "x-contracts.assertion", parse_duration("24 months"))
    patch = _n("p", "x-contracts.change.patch")
    setc = _n("s", "x-contracts.change.set", parse_duration("36 months"))
    xc.check_edge(_e(xc.ASSERTS, a, slot), a, slot)
    xc.check_edge(_e(xc.CHANGES, setc, slot), setc, slot)
    xc.check_edge(_e(xc.CHANGES, patch, setc), patch, setc)
    with pytest.raises(xc.XContractsError):
        xc.check_edge(_e(xc.ASSERTS, a, fam), a, fam)                  # assertion -> family
    with pytest.raises(xc.XContractsError):
        xc.check_edge(_e(xc.CHANGES, patch, slot), patch, slot)        # a patch changes a change
    with pytest.raises(xc.XContractsError):
        xc.check_edge(_e(xc.REFERS_TO, setc, slot), setc, slot)        # only a setref refers to a slot
    with pytest.raises(xc.XContractsError):
        xc.check_edge(_e(xc.INSTRUMENT_OF, inst, fam), slot, fam)      # not the edge's endpoints


def test_membership_is_grounded_in_the_instruments_own_text_and_a_register_only_corroborates():
    var = _n(gf.VARIATION, "x-contracts.instrument.amendment", scope=gf.SCOPE_B)
    fam = _n(gf.FAMILY, "x-contracts.family")
    own = _e(xc.INSTRUMENT_OF, var, fam, source_id="registration-2", version=gf.SHA_VAR, scope=gf.SCOPE_B)
    xc.check_edge(own, var, fam)
    from_register = _e(xc.INSTRUMENT_OF, var, fam, source_id="registration-1", version=gf.SHA_REG)
    with pytest.raises(xc.XContractsError, match="register"):
        xc.check_edge(from_register, var, fam)
    by_person = _e(xc.INSTRUMENT_OF, var, fam, source_id="registration-1", version=gf.SHA_REG,
                   kind=ExtractorKind.HUMAN)
    xc.check_edge(by_person, var, fam)
    row = _n(gf.MEMBER_REGISTER, "x-contracts.provision")
    xc.check_edge(_e(xc.LISTED_IN_REGISTER, row, var, version=gf.SHA_REG), row, var)
    assert not xc.membership_established(["register_listing"])
    assert xc.membership_established(["register_listing", "recital"])
    assert not xc.membership_established([])


def test_refs_and_reader_scopes():
    assert xc.parse_instrument_ref(gf.MSA) == ("registration-1", "contracts/master-services-agreement.txt", gf.SHA_MSA)
    for bad in ("reg:r/doc.txt", "reg:r/doc.txt@" + "A" * 64, "doc.txt@" + "a" * 64):
        with pytest.raises(xc.XContractsError):
            xc.parse_instrument_ref(bad)
    assert xc.slot_ref(gf.FAMILY, ' "Monthly   FEE" ') == xc.slot_ref(gf.FAMILY, "monthly fee")
    assert xc.family_ref(gf.MSA, ["B", "A"], "2022-01-15") == xc.family_ref(gf.MSA, ["a", "b "], "2022-01-15")
    assert xc.family_ref(gf.MSA, ["A"], "2022-01-15") != xc.family_ref(gf.MSA, ["A", "B"], "2022-01-15")
    r1 = xc.ReaderScope((gf.SCOPE_A, gf.SCOPE_B))
    r2 = xc.ReaderScope((gf.SCOPE_B, gf.SCOPE_A, gf.SCOPE_B))
    assert r1.digest == r2.digest and xc.ReaderScope.from_dict(r1.to_dict()) == r1
    with pytest.raises(xc.XContractsError):
        xc.ReaderScope(())


def test_cross_scope_relations_name_their_scopes_and_need_every_one():
    rel = xc.CrossScopeRelation.from_dict(GOLDEN["cross_scope"]["wire"])
    assert rel.id == GOLDEN["cross_scope"]["id"]
    assert rel.admissible_for(xc.ReaderScope((gf.SCOPE_A, gf.SCOPE_B, gf.SCOPE_C)))
    assert not rel.admissible_for(xc.ReaderScope((gf.SCOPE_A,)))
    assert not rel.admissible_for(xc.ReaderScope((gf.SCOPE_B, gf.SCOPE_C)))
    other = xc.CrossScopeRelation(rel.edge, (gf.SCOPE_A, gf.SCOPE_C))
    assert other.id != rel.id, "the spans are part of the relation's identity"
    with pytest.raises(xc.XContractsError):
        xc.CrossScopeRelation(rel.edge, (gf.SCOPE_A,))
    with pytest.raises(xc.XContractsError):
        xc.CrossScopeRelation(rel.edge, (gf.SCOPE_A, ScopeRef("tenant-2", "session_document", "x")))


# ============================================================================================== status rules
FACTS = gf.facts()


def _replace(fact, **kw):
    return dataclasses.replace(fact, **kw)


def test_only_in_force_and_deleted_present_a_value_and_incomplete_withholds_lines():
    assert VALUE_STATUSES == {FactStatus.IN_FORCE, FactStatus.DELETED}
    for status, rule in RENDERING.items():
        assert rule.may_present_value_as_current is False     # H2: the table is never a path to a current figure
        assert rule.may_show_lines == (status is not FactStatus.INCOMPLETE)
    assert render_rule("conflicted").shows == "candidates"
    for f in FACTS.values():
        assert not f.presents_value_as_current          # a v1 fact never presents a value: only a FactDecision does


def test_in_force_refusals():
    f = FACTS["in_force_later_effective"]
    cases = {
        "no value": dict(value=None),
        "uncertainty": dict(uncertainty=(Uncertainty.PARTIAL_COVERAGE,)),
        "incomplete coverage": dict(completeness=gf.partial()),
        "no basis": dict(basis=()),
        "value differs from controlling": dict(value=parse_duration("12 months")),
        "unknown condition in chain": dict(chain=(dataclasses.replace(f.chain[0],
                                                                      condition_state=ConditionState.UNKNOWN),)),
        "proposed change in chain": dict(chain=(dataclasses.replace(f.chain[0],
                                                                    verification=VerificationState.PROPOSED),)),
    }
    for why, kw in cases.items():
        with pytest.raises(ResolvedFactError):
            _replace(f, **kw)
        assert why


def test_a_proposed_item_never_controls_and_a_refuted_one_is_never_evidence():
    with pytest.raises(ResolvedFactError):
        gf.item(gf.VAR_36, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
                verification=VerificationState.PROPOSED, extractor=Extractor(ExtractorKind.MODEL, "m", "1"))
    with pytest.raises(ResolvedFactError):
        gf.item(gf.VAR_36, EvidenceRole.CANDIDATE, FactStatus.UNRESOLVED, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
                verification=VerificationState.REFUTED)
    with pytest.raises(ResolvedFactError):   # verified_rule needs a rule extractor
        gf.item(gf.VAR_36, EvidenceRole.CANDIDATE, FactStatus.UNRESOLVED, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
                extractor=Extractor(ExtractorKind.MODEL, "m", "1"))
    f = FACTS["in_force_later_effective"]
    proposed = gf.item(f"{gf.VARIATION}#9#c1", EvidenceRole.CANDIDATE, FactStatus.UNRESOLVED, EvidenceKind.CHANGE,
                       scope=gf.SCOPE_B, verification=VerificationState.PROPOSED,
                       extractor=Extractor(ExtractorKind.MODEL, "m", "1"))
    with pytest.raises(ResolvedFactError, match="candidate|unresolved"):
        _replace(f, evidence=(*f.evidence, proposed))


def test_precedence_resolves_a_conflict_only_when_verified():
    f = FACTS["in_force_by_precedence"]
    clause = next(e for e in f.evidence if e.role is EvidenceRole.PRECEDENCE)
    unverified = dataclasses.replace(clause, verification=VerificationState.PROPOSED,
                                     extractor=Extractor(ExtractorKind.MODEL, "m", "1"))
    with pytest.raises(ResolvedFactError, match="precedence"):
        _replace(f, evidence=tuple(unverified if e is clause else e for e in f.evidence))
    with pytest.raises(ResolvedFactError):
        ResolutionBasis(BasisKind.PRECEDENCE_CLAUSE)          # the clause is named
    c = FACTS["conflicted"]
    with pytest.raises(ResolvedFactError):
        _replace(c, value=parse_money("USD 5,600"))             # a conflict withholds the value
    with pytest.raises(ResolvedFactError):
        _replace(c, alternatives=c.alternatives[:1])
    with pytest.raises(ResolvedFactError):
        _replace(c, basis=(*c.basis, ResolutionBasis(BasisKind.PRECEDENCE_CLAUSE, gf.PRECEDENCE)))


def test_withholding_statuses_label_evidence_and_never_present_a_value():
    for name in ("conflicted", "conditional", "unresolved_proposed", "incomplete", "superseded", "not_stated"):
        f = FACTS[name]
        assert f.value is None and not f.presents_value_as_current
        assert all(e.status not in VALUE_STATUSES for e in f.evidence), name
        with pytest.raises(ResolvedFactError):
            _replace(f, value=parse_money("USD 1"))
    cond = FACTS["conditional"]
    with pytest.raises(ResolvedFactError):
        _replace(cond, uncertainty=())
    with pytest.raises(ResolvedFactError):
        _replace(cond, chain=(dataclasses.replace(cond.chain[0], condition_state=ConditionState.MET),))
    with pytest.raises(ResolvedFactError):
        _replace(FACTS["incomplete"], completeness=gf.complete(), uncertainty=(Uncertainty.AMBIGUOUS_TARGET,))
    with pytest.raises(ResolvedFactError):
        _replace(FACTS["unresolved_proposed"], uncertainty=())
    d = FACTS["deleted"]
    with pytest.raises(ResolvedFactError):
        _replace(d, value=parse_percent("0%"))                  # a deletion's value is "none"


def test_membership_by_register_alone_cannot_back_an_in_force_value():
    f = FACTS["in_force_later_effective"]
    only_register = tuple(e for e in f.evidence if e.kind is not EvidenceKind.RECITAL)
    with pytest.raises(ResolvedFactError, match="register"):
        _replace(f, evidence=only_register)


def test_reader_scope_bounds_every_evidence_item_and_chain_step():
    f = FACTS["in_force_later_effective"]
    narrow = xc.ReaderScope((gf.SCOPE_A,))
    with pytest.raises(ResolvedFactError, match="outside the reader scope"):
        _replace(f, reader_scope=narrow)
    with pytest.raises(ResolvedFactError, match="spans a scope outside"):
        _replace(f, chain=(dataclasses.replace(f.chain[0], spans=(gf.SCOPE_A, gf.SCOPE_C)),))


def test_superseded_items_name_what_replaced_them():
    with pytest.raises(ResolvedFactError):
        gf.item(gf.BASE_24, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE)
    f = FACTS["in_force_later_effective"]
    dangling = gf.item(f"{gf.MSA}#5.2#a1", EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.RESTATEMENT,
                       superseded_by="nowhere")
    with pytest.raises(ResolvedFactError):
        _replace(f, evidence=(*f.evidence, dangling))


def test_context_binds_one_snapshot_and_labels_every_restatement_with_its_status():
    ctx = gf.context(FACTS)
    # every annotated line carries the status of its evidence item, wherever it is written (order form included)
    for a in ctx.line_annotations:
        assert ctx.fact(a.slot).status_of(a.ref) is a.status
    order_form = next(a for a in ctx.line_annotations if a.ref == gf.FEE_FORM)
    assert order_form.status is FactStatus.SUPERSEDED
    with pytest.raises(ResolvedFactError, match="labelled"):
        dataclasses.replace(ctx, line_annotations=(*ctx.line_annotations[:-1], dataclasses.replace(
            ctx.line_annotations[-1], status=FactStatus.IN_FORCE)))
    moved = _replace(FACTS["incomplete"], snapshot_id="rcv1:" + "6" * 64)
    with pytest.raises(ResolvedFactError, match="snapshot"):
        dataclasses.replace(ctx, facts=(*(f for f in ctx.facts if f.slot != moved.slot), moved))
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(ctx, line_annotations=(*ctx.line_annotations, LineAnnotation(
            "p9:L1", "p9", gf.WARRANTY.ref, gf.VAR_36, FactStatus.IN_FORCE)))
    outside = Passage("p4", gf.SCOPE_C, "registration-3", "e" * 64, EvidenceSpan.of_quote("x", "y"))
    with pytest.raises(ResolvedFactError):
        dataclasses.replace(ctx, passages=(*ctx.passages, outside))
    assert ctx.withheld_lines() == (("p1", "p1:L12"),)


_STATUS_SHAPES = {
    FactStatus.IN_FORCE: "in_force_later_effective", FactStatus.DELETED: "deleted",
    FactStatus.CONFLICTED: "conflicted", FactStatus.CONDITIONAL: "conditional",
    FactStatus.UNRESOLVED: "unresolved_proposed", FactStatus.INCOMPLETE: "incomplete",
    FactStatus.SUPERSEDED: "superseded", FactStatus.NOT_STATED: "not_stated",
}


def test_property_status_rules_hold_for_any_mutation_the_constructor_accepts():
    """Mutate the fields that decide what may be shown, at random. Whatever the constructor accepts obeys the
    rendering rules; whatever breaks them is refused."""
    values = [None, parse_money("USD 5,600"), parse_duration("36 months"), TypedValue.none(raw="none")]
    accepted = refused = 0
    for seed in range(PROPERTY_CASES):
        rng = random.Random(seed)
        base = FACTS[_STATUS_SHAPES[rng.choice(list(FactStatus))]]
        kw = {"status": rng.choice(list(FactStatus))}
        if rng.random() < 0.6:
            kw["value"] = rng.choice(values)
        if rng.random() < 0.3:
            kw["uncertainty"] = tuple(rng.sample(list(Uncertainty), rng.randint(0, 2)))
        if rng.random() < 0.3:
            kw["completeness"] = rng.choice([gf.complete(), gf.partial()])
        try:
            f = _replace(base, **kw)
        except (ResolvedFactError, GraphContractError):
            refused += 1
            continue
        accepted += 1
        assert (f.value is not None) == (f.status in VALUE_STATUSES), seed
        assert f.render.may_present_value_as_current is False, seed
        if f.status not in VALUE_STATUSES:
            assert all(e.status not in VALUE_STATUSES for e in f.evidence), seed
        else:
            assert f.completeness.complete and not f.uncertainty, seed
            assert all(e.verification in (VerificationState.VERIFIED_RULE, VerificationState.VERIFIED_HUMAN)
                       for e in f.evidence if e.role is EvidenceRole.CONTROLLING), seed
        if f.status is FactStatus.DELETED:
            assert f.value.kind is ValueKind.NONE, seed
        assert ResolvedFact.from_dict(f.to_dict()) == f, seed
    assert accepted and refused, (accepted, refused)


# ============================================================================================== additive only
def test_additive_only():
    names = set(runtime_contracts.__all__)
    assert not {"TypedValue", "ResolvedFact", "ResolvedContext"} & names, "the top-level exports are unchanged"
    from runtime_contracts import graph
    assert graph.TypedValue is TypedValue and graph.x_contracts is xc
    # a node built the old way keeps its id and wire form
    n = Node("clause-4.2", "section", ScopeRef("tenant-1", "session_document", "registration-1"),
             "2026-01-01T00:00:00Z")
    assert "value" not in n.to_dict() and "value" not in n.canonical_form()
    assert Node.from_dict(n.to_dict()) == n
    with pytest.raises(GraphContractError):
        Node("a", "x", n.scope, "2026-01-01T00:00:00Z", value={"kind": "none", "raw": "nil"})
    # the empty and one-edge snapshots of golden/graph.json still reproduce through the new signature
    g = json.loads(golden_graph.PATH.read_text())
    scope = ScopeRef("tenant-1", "session_document", "registration-1")
    assert compute_snapshot_id(scope, [], [], []) == g["snapshot"]["empty"]
    cover = [CoverageRecord("contract-7", "v1", "core.depends_on", CoverageStatus.COMPLETE)]
    assert compute_snapshot_id(scope, [golden_graph.edge()], cover, [n]) == g["snapshot"]["one_edge_one_coverage"]


# ============================================================================================== review round 1
def _relative_fact(value):
    base = gf.item(gf.FEE_ORIG, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
                   value=parse_money("USD 9,000"), superseded_by=gf.SUPP_5600)
    cut = gf.item(gf.SUPP_5600, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
                  value=TypedValue.percent("-10", raw="reduced by 10%"), effective_from="2023-01-13")
    return gf._fact(gf.FEE, FactStatus.IN_FORCE, [base, cut, *gf.membership()], value=value,
                    chain=(ChainStep(gf.SUPP_5600, "relative", VerificationState.VERIFIED_RULE,
                                     (gf.SCOPE_A, gf.SCOPE_B), "2023-01-13"),),
                    basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))


def test_a_relative_change_value_is_the_verified_computation():
    assert _relative_fact(parse_money("USD 8,100")).value.amount_minor == 810000
    with pytest.raises(ResolvedFactError, match="computation"):
        _relative_fact(parse_money("USD 8,000"))


def test_a_setref_value_is_the_referenced_value_times_the_multiplier():
    ref_item = gf.item(f"{gf.MSA}#14.2#a1", EvidenceRole.REFERENCE, FactStatus.NOT_STATED, EvidenceKind.DEFINITION,
                       value=parse_duration("15 days"))
    ctrl = gf.item(f"{gf.VARIATION}#7#c1", EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE,
                   scope=gf.SCOPE_B, effective_from="2023-02-01")
    mk = lambda v: gf._fact(gf.NOTICE, FactStatus.IN_FORCE, [ref_item, ctrl, *gf.membership()], value=v,  # noqa: E731
                            chain=(ChainStep(ctrl.ref, "setref", VerificationState.VERIFIED_RULE,
                                             (gf.SCOPE_A, gf.SCOPE_B), "2023-02-01"),),
                            basis=(ResolutionBasis(BasisKind.SETREF),))
    assert mk(parse_duration("15 days")).value.amount == "15"
    with pytest.raises(ResolvedFactError):
        mk(parse_duration("60 days"))


def test_non_controlling_items_of_a_value_fact_are_never_labelled_current():
    f = FACTS["in_force_by_precedence"]
    clause = next(e for e in f.evidence if e.role is EvidenceRole.PRECEDENCE)
    with pytest.raises(ResolvedFactError, match="not_stated"):
        _replace(f, evidence=tuple(dataclasses.replace(clause, status=FactStatus.IN_FORCE) if e is clause else e
                                   for e in f.evidence))
    equal_restatement = gf.item(f"{gf.MSA}#schedule#a1", EvidenceRole.CONTROLLING, FactStatus.IN_FORCE,
                                EvidenceKind.RESTATEMENT, value=parse_money("5600 USD"))
    assert _replace(f, evidence=(*f.evidence, equal_restatement)).status is FactStatus.IN_FORCE


def test_withheld_lines_follow_the_fact_status():
    ctx = gf.context(FACTS)
    assert ("p1", "p1:L12") in ctx.withheld_lines()
    inc = FACTS["incomplete"]
    with pytest.raises(ResolvedFactError):
        _replace(inc, evidence=(dataclasses.replace(inc.evidence[0], status=FactStatus.NOT_STATED),))


def test_value_null_on_the_wire_and_non_nfc_raw():
    n = Node("a", "entity", gf.SCOPE_A, gf.T0)
    with pytest.raises(GraphContractError):
        Node.from_dict({**n.to_dict(), "value": None})
    import unicodedata
    v = TypedValue.money("10", "EUR", raw=unicodedata.normalize("NFD", "Café EUR 10"))
    assert v.raw == unicodedata.normalize("NFC", "Café EUR 10")


def test_check_edge_orders_endpoints_except_for_symmetric_relations():
    a = _n("c1", "x-contracts.change.set", parse_money("USD 1"))
    b = _n("c2", "x-contracts.change.set", parse_money("USD 2"))
    e = _e("core.conflicts_with", a, b)
    xc.check_edge(e, a, b)
    xc.check_edge(e, b, a)
    slot = _n(gf.WARRANTY.ref, "x-contracts.slot")
    with pytest.raises(xc.XContractsError):
        xc.check_edge(_e(xc.CHANGES, a, slot), slot, a)


def test_sqlite_value_rows_attach_by_node_id_only(tmp_path):
    clock = FakeClock()
    s = session(reg="orphan")
    p = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    p.open_scope(s)
    commit(p, s, [Node("fee", "entity", s.ref, "2026-01-01T00:00:00Z", value=parse_money("USD 9,000"))])
    path = p._path(s)
    p.close()
    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM nodes WHERE ref = 'fee'")      # what a writer unaware of node_values leaves behind
    conn.commit()
    conn.close()
    q = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    commit(q, s, [Node("fee", "entity", s.ref, "2026-01-01T00:00:00Z")])
    assert q.get_node(s, "fee").value is None, "a stale value row must never attach to another node"
    commit(q, s, [Node("other", "entity", s.ref, "2026-01-01T00:00:00Z", value=parse_money("USD 1"))])
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM node_values").fetchone()[0] == 1, "orphans are cleaned on write"
    conn.close()
    q.close()


def test_sqlite_read_only_store_without_values_still_reads(tmp_path):
    import os
    clock = FakeClock()
    s = session(reg="ro")
    p = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
    p.open_scope(s)
    commit(p, s, [Node("x", "entity", s.ref, "2026-01-01T00:00:00Z")])
    snap = p.snapshot_id(s)
    path = p._path(s)
    p.close()
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE node_values")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.commit()
    conn.close()
    for f in path.parent.iterdir():
        os.chmod(f, 0o400)
    try:
        q = SqliteGraphProvider(tmp_path / "g", clock=clock.now)
        assert q.snapshot_id(s) == snap and q.get_node(s, "x").value is None
        q.close()
    finally:
        for f in path.parent.iterdir():
            os.chmod(f, 0o600)


# ============================================================================================== review round 2
def _three_step_fee(claimed, names):
    """9,000 (clause) -> 13,600 (change order, 2023-01-13) -> +5% (2023-03-01); ``names`` picks the clause refs, so
    every sort order of the evidence is tried."""
    orig, co, rel = (f"{gf.MSA}#{names[0]}#a1", f"{gf.MSA}#{names[1]}#c1", f"{gf.VARIATION}#{names[2]}#c1")
    ev = [gf.item(orig, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
                  value=parse_money("USD 9,000"), superseded_by=rel),
          gf.item(co, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CHANGE,
                  value=parse_money("USD 13,600"), superseded_by=rel, effective_from="2023-01-13"),
          gf.item(rel, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE, scope=gf.SCOPE_B,
                  value=parse_percent("5%"), effective_from="2023-03-01"), *gf.membership()]
    return gf._fact(gf.FEE, FactStatus.IN_FORCE, ev, value=claimed, chain=(
        ChainStep(co, "set", VerificationState.VERIFIED_RULE, (gf.SCOPE_A,), "2023-01-13"),
        ChainStep(rel, "relative", VerificationState.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B), "2023-03-01")),
        basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))


def test_relative_base_comes_from_the_chain_in_every_ref_ordering():
    import itertools
    for names in itertools.permutations(["a", "m", "z"]):
        assert _three_step_fee(parse_money("USD 14,280"), names).value.amount_minor == 1428000, names
        with pytest.raises(ResolvedFactError):
            _three_step_fee(parse_money("USD 9,450"), names)


def test_disagreeing_original_statements_give_no_base():
    f = _relative_fact(parse_money("USD 8,100"))
    other = gf.item(f"{gf.MSA}#schedule-2#a1", EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.RESTATEMENT,
                    value=parse_money("USD 9,500"), superseded_by=gf.SUPP_5600)
    with pytest.raises(ResolvedFactError, match="computation"):
        _replace(f, evidence=(*f.evidence, other))


def test_scheduled_changes_are_listed_never_applied():
    f = FACTS["in_force_later_effective"]
    future = gf.item(f"{gf.VARIATION}#9#c1", EvidenceRole.SCHEDULED, FactStatus.NOT_STATED, EvidenceKind.CHANGE,
                     scope=gf.SCOPE_B, value=parse_duration("48 months"), effective_from="2030-01-01")
    assert _replace(f, evidence=(*f.evidence, future)).value == f.value
    with pytest.raises(ResolvedFactError):
        _replace(f, evidence=(*f.evidence, dataclasses.replace(future, effective_from="2023-06-01")))


def test_undated_absolute_changes_need_a_precedence_clause():
    p = FACTS["in_force_by_precedence"]
    undated_ev = tuple(dataclasses.replace(e, effective_from="") for e in p.evidence)
    undated_chain = tuple(dataclasses.replace(s, effective_from="") for s in p.chain)
    assert _replace(p, evidence=undated_ev, chain=undated_chain).status is FactStatus.IN_FORCE   # ordered by clause
    with pytest.raises(ResolvedFactError, match="precedence"):
        _replace(p, evidence=undated_ev, chain=tuple(dataclasses.replace(s, precedence="") for s in undated_chain),
                 basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))


def test_negative_values_only_for_signed_slots():
    def mk(slot):
        base = gf.item(gf.FEE_ORIG, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
                       value=parse_money("USD 100"), superseded_by=gf.SUPP_5600)
        cut = gf.item(gf.SUPP_5600, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE,
                      scope=gf.SCOPE_B, value=TypedValue.money("-150", "USD", raw="less USD 150"),
                      effective_from="2023-01-13")
        return gf._fact(slot, FactStatus.IN_FORCE, [base, cut, *gf.membership()],
                        value=TypedValue.money("-50", "USD", raw="USD -50"),
                        chain=(ChainStep(gf.SUPP_5600, "relative", VerificationState.VERIFIED_RULE,
                                         (gf.SCOPE_A, gf.SCOPE_B), "2023-01-13"),),
                        basis=(ResolutionBasis(BasisKind.RELATIVE_CHANGE),))
    with pytest.raises(ResolvedFactError, match="signed"):
        mk(gf.FEE)
    credit = SlotRef(gf.FAMILY, "Account Credit", "Account Credit", signed=True)
    f = mk(credit)
    assert ResolvedFact.from_dict(f.to_dict()) == f and f.to_dict()["slot"]["signed"] is True


@pytest.mark.parametrize("amount", ["1E+61", "1E-61", "1" * 201])
def test_amount_magnitude_and_length_are_bounded(amount):
    with pytest.raises(TypedValueError):
        TypedValue.percent(amount, raw="x")


def test_sqlite_refuses_a_value_row_that_does_not_match_its_node(tmp_path):
    from runtime_contracts.graph.sqlite_provider import GraphStoreError
    s = session(reg="tamper")
    p = SqliteGraphProvider(tmp_path / "g", clock=FakeClock().now)
    p.open_scope(s)
    commit(p, s, [Node("fee", "entity", s.ref, "2026-01-01T00:00:00Z", value=parse_money("USD 9,000"))])
    path = p._path(s)
    p.close()
    conn = sqlite3.connect(path)
    conn.execute("UPDATE node_values SET value_json = ?", (json.dumps(parse_money("USD 1").to_dict()),))
    conn.commit()
    conn.close()
    q = SqliteGraphProvider(tmp_path / "g", clock=FakeClock().now)
    with pytest.raises(GraphStoreError):
        q.get_node(s, "fee")
    q.close()


# ============================================================================================== review round 3
def test_the_chain_binds_the_value_on_every_path():
    f = FACTS["in_force_later_effective"]      # chain: set 36 months
    stale = gf.item(f"{gf.MSA}#order-form#w1", EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.RESTATEMENT,
                    value=parse_duration("24 months"))
    ev = tuple(e for e in f.evidence if e.role is not EvidenceRole.CONTROLLING) + (stale,)
    with pytest.raises(ResolvedFactError, match="chain"):
        _replace(f, evidence=ev, value=parse_duration("24 months"))


def test_a_chain_step_carries_its_items_date_and_never_a_scheduled_item():
    f = FACTS["in_force_later_effective"]
    with pytest.raises(ResolvedFactError, match="date of the item"):
        _replace(f, chain=(dataclasses.replace(f.chain[0], effective_from="2023-01-01"),))
    with pytest.raises(ResolvedFactError, match="date of the item"):
        _replace(f, chain=(dataclasses.replace(f.chain[0], effective_from=""),))
    ctrl = next(e for e in f.evidence if e.role is EvidenceRole.CONTROLLING)
    sched = dataclasses.replace(ctrl, role=EvidenceRole.SCHEDULED, status=FactStatus.NOT_STATED,
                                effective_from="2030-01-01")
    with pytest.raises(ResolvedFactError):
        _replace(f, evidence=(*f.evidence, sched))   # same ref with two labels, or a scheduled item in the chain


def test_same_day_steps_whose_order_matters_need_a_precedence_clause():
    def mk(prec):
        clause = gf.item(gf.PRECEDENCE, EvidenceRole.PRECEDENCE, FactStatus.NOT_STATED, EvidenceKind.PRECEDENCE_CLAUSE)
        ev = [gf.item(gf.FEE_ORIG, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CLAUSE,
                      value=parse_money("USD 9,000"), superseded_by=gf.SUPP_5600),
              gf.item(gf.CO_13600, EvidenceRole.SUPERSEDED, FactStatus.SUPERSEDED, EvidenceKind.CHANGE,
                      value=parse_money("USD 13,600"), superseded_by=gf.SUPP_5600, effective_from="2023-03-01"),
              gf.item(gf.SUPP_5600, EvidenceRole.CONTROLLING, FactStatus.IN_FORCE, EvidenceKind.CHANGE,
                      scope=gf.SCOPE_B, value=parse_percent("5%"), effective_from="2023-03-01"),
              clause, *gf.membership()]
        basis = [ResolutionBasis(BasisKind.RELATIVE_CHANGE)]
        if prec:
            basis.append(ResolutionBasis(BasisKind.PRECEDENCE_CLAUSE, gf.PRECEDENCE))
        return gf._fact(gf.FEE, FactStatus.IN_FORCE, ev, value=parse_money("USD 14,280"), chain=(
            ChainStep(gf.CO_13600, "set", VerificationState.VERIFIED_RULE, (gf.SCOPE_A,), "2023-03-01"),
            ChainStep(gf.SUPP_5600, "relative", VerificationState.VERIFIED_RULE, (gf.SCOPE_A, gf.SCOPE_B),
                      "2023-03-01", precedence=gf.PRECEDENCE if prec else "")), basis=tuple(basis))
    with pytest.raises(ResolvedFactError, match="order changes the result"):
        mk(False)
    assert mk(True).value.amount_minor == 1428000


def test_identical_same_day_sets_commute():
    p = FACTS["in_force_by_precedence"]
    same = tuple(dataclasses.replace(e, value=parse_money("USD 5,600")) if e.ref == gf.CO_13600 else e
                 for e in p.evidence if e.role is not EvidenceRole.PRECEDENCE)
    f = _replace(p, evidence=same, chain=tuple(dataclasses.replace(s, precedence="") for s in p.chain),
                 basis=(ResolutionBasis(BasisKind.LATER_EFFECTIVE),))
    assert f.value.amount_minor == 560000
