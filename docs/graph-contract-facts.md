# Contract facts on the graph contracts

Status: additive to `aos.graph/v1`, opt-in (`runtime_contracts.graph.typed_value`, `.x_contracts`, `.resolved`).
Fixtures: `golden/graph_facts.json` (vectors), `golden/graph.schema.json` (wire schema, additions only).
Tests: `tests/test_graph_contract_facts.py` and the `node_values` conformance check.

## Purpose

A contract states facts: "the Monthly Fee is USD 13,600", "the Warranty Period is 24 months". Later instruments
change them, from a date, sometimes on a condition, sometimes in conflict with each other, and the same fact is often
restated in an order form, a schedule or a recital. An answer that quotes passages cannot tell which statement is
current. These contracts give the runtime one fact-level representation to build at indexing time and one output to
render at question time:

* **`TypedValue`**, a closed value type a graph node may carry as `Node.value`, with one canonical spelling per
  value and deterministic equality.
* **The `x-contracts` domain**: a relation vocabulary, closed node types, endpoint rules, ref conventions and
  membership evidence rules, all on the existing graph nodes and edges, scopes and provenance.
* **`ResolvedFact` / `ResolvedContext`**: the resolved state of each slot as of a date, with a status, the
  provenance chain, the resolution basis, the uncertainty, the snapshot and the reader scope, plus the normative
  rendering rule of each status.

Nothing here extracts, links or resolves. An extractor, a verifier, a linker and a resolver live in a runtime; they
write and read these items, and the checks here are structural.

## TypedValue (`aos.typed-value/v1`)

| kind | fields (besides `kind` and `raw`) | canonical form |
|---|---|---|
| `money` | `amount_minor` (int), `currency` (ISO 4217), `minor_exponent` (0..4) | integer minor units; the exponent is stated, and must match ISO 4217 for a known code; the value key is the exact major amount and the currency, so a code with no known exponent has one value per amount whatever exponent is stated |
| `duration` | `amount` (decimal string), `unit` | `week` is stored as 7 `day`, `year` as 12 `month`; `hour`, `day`, `business_day`, `month` are never converted into each other |
| `date` | `date` | `YYYY-MM-DD`, a calendar date |
| `count` | `n` (int) | — |
| `percent` | `amount` (decimal string) | `"5.0 %"` is `5` |
| `rate` | `per` (period), `quantity` (money, percent or count, without `raw`) | periods are never converted: 12% per year is not 1% per month |
| `none` | — | a stated absence: "no fee", "nil", "not applicable" |
| `text` | `text` (NFC, whitespace collapsed) | a value that is not typed |

Rules:

1. `raw` is the verbatim surface text, NFC-normalised on construction (every provider stores and returns the same
   spelling). It is part of a node's identity, and it is **not** part of the value:
   `value_key()` drops it, and equality is equality of value keys. `"USD 13,600"`, `"13600 USD"` and
   `"USD13,600.00"` are one value.
2. `compare(a, b)` returns `equal`, `different` or `incomparable`. `text` is incomparable with everything, itself
   included, so it can never make two statements "the same". Different kinds, currencies or (non-folded) units are
   `different`; nothing is converted (no exchange rates, no month lengths).
3. A value has no identity of its own. Two equal values in different slots are two facts; nothing in these contracts
   relates, merges or links items because their values are equal.
4. A wire form that is not canonical (a `year` unit, `"5.0"`, a field of another kind, a float) is refused, not
   normalised silently. Floats are refused everywhere.
5. Amounts are exact. An amount has at most 60 significant digits, a magnitude within 10^±60 and at most 200
   characters of text (refused beyond, never rounded); its canonical
   decimal string is formatted from its exact digits, and all arithmetic (scaling to minor units, folding, the
   relative and setref computations) runs under a context that raises on any rounding. Digits are ASCII `0-9`
   only, in amounts, dates and refs; other scripts' digits are refused.
6. The parsers `parse_money`, `parse_duration` and `parse_percent` accept only ASCII digit forms: one currency code or an
   unambiguous symbol (`€`, `£`, `US$`, ...; `$` alone and `¥` are refused), comma thousands groups of three, `.` as
   the decimal point. Words for numbers, digits of other scripts, signs and European decimal commas are refused. They make producers and
   consumers normalise the same surface the same way; recognising other surfaces is the extractor's job.

### `Node.value` (decision D-A3)

`Node` gains an optional, closed `value: TypedValue`, rather than a sibling facts table:

* **Identity.** When present the value is part of the node's canonical form and id (`raw` included). When absent it is
  left out of the canonical form, the wire form and every digest, so every existing node id is unchanged (the golden
  test pins the `golden/graph.json` node id).
* **No in-place change.** Re-upserting a ref with a different value (even a different `raw`) is refused by both
  providers, as a different `node_type` already was, and a commit is atomic, so the whole batch is refused. The
  sanctioned correction paths: a `session_document` scope is rebuilt (`drop`, then a full re-index, which is how a
  registration is re-indexed anyway); a changed document is a new instrument version and so new refs; a corrected
  value in a `user_memory` scope is written as a new node (a new ref, for example with a version suffix) with a
  `core.supersedes` edge from the new node to the old one.
* **Snapshot.** `compute_snapshot_id(scope, edges, coverage, nodes=())` adds a `values` key (the `[id, status]` of
  every live valued node) only when at least one node carries a value, so a scope without valued nodes has the
  snapshot id it had before. A value cannot change without the snapshot changing.
* **Providers.** The reference provider keeps it on the node. The SQLite provider stores it in a `node_values` table
  keyed by node **id** (canonical JSON), so a value attaches only to the node it was written with. A store gains the
  table on its first valued write, and a store without it reads as having no values. (Opening a scope with
  `open_scope` writes to the store, as it always has, so a store whose files are read-only does not open.) On read,
  a stored value is re-checked against the node id, and a mismatch (a tampered or corrupted row) raises
  `GraphStoreError`.
  `drop`, `expire`, transactions, export and import cover it, and value rows whose node is gone are removed on the
  next write. The `node_values` conformance check runs against both.
* **Other providers.** A provider written against v0.3.18 accepts a valued `Node` and drops the value, so it fails the
  `node_values` check. The context-runtime DuckDB provider needs value support before it raises its pin to this
  version (planned with the resolver work).
* **Mixed versions.** Do not downgrade a store that holds values: a v0.3.18 provider ignores `node_values` (it reads
  the nodes without values) and its `expire` leaves value rows behind. Those rows never re-attach, because they are
  keyed by node id, and the next write by this version removes them.
* **Grounding.** A value is a claim. It is grounded by the provenance of the edge that connects the node: an
  assertion's value by its `x-contracts.asserts` edge, a change's by its `x-contracts.made_by` edge.

A sibling table would need the same snapshot, transaction and drop work and would split one item across two stores;
the closed field keeps one item, one id, one snapshot.

## The `x-contracts` domain

### Relations

Declared in `x_contracts.VOCABULARY_DOCUMENT` (`aos.graph-vocabulary/v1`, domain `contracts`); open a provider with
`x_contracts.contracts_vocabulary()`. The document digest and the extended vocabulary digest are pinned in the golden
file.

| relation | from -> to | closure |
|---|---|---|
| `x-contracts.instrument_of` | instrument -> family | no |
| `x-contracts.party_to` | party -> family or instrument | no |
| `x-contracts.part_of` | provision -> instrument | no |
| `x-contracts.asserts` | assertion -> slot | yes |
| `x-contracts.made_by` | assertion or change -> provision | yes |
| `x-contracts.changes` | change -> slot (`set`, `relative`, `delete`, `setref`), change (`patch`), instrument (`revoke`, `restate`) | yes |
| `x-contracts.refers_to` | change (`setref`) -> slot | yes |
| `x-contracts.effective` | effect -> change or instrument | yes |
| `x-contracts.counts_from` | effect (`after`) -> condition or instrument | yes |
| `x-contracts.satisfies` | provision -> condition | yes |
| `x-contracts.ranks_higher` / `ranks_lower` | precedence (`ranked`) -> instrument | yes |
| `x-contracts.governs` | precedence -> family | yes |
| `x-contracts.listed_in_register` | provision of a register -> instrument | no |

Core types used with these nodes: `core.defines`, `core.uses_defined_term`, `core.condition_of`, and, written by a
resolver for a materialised view only, `core.supersedes` and `core.conflicts_with`. `core.unknown` records an
ambiguous target and is never part of a closure. Every edge carries the graph `Provenance` it always required.

### Node types

Closed (`x_contracts.NODE_TYPES`); `check_node` refuses any other `x-contracts.*` type and enforces the value rule.

| node type | value |
|---|---|
| `x-contracts.instrument.{base, amendment, restatement, exhibit, register, notice, other}`, `.family`, `.party`, `.provision`, `.term`, `.slot` | none |
| `x-contracts.assertion` | required, any kind, not negative (an unparsed value is `text`) |
| `x-contracts.change.set` | required, any kind, not negative |
| `x-contracts.change.relative` | required: a signed money, percent, duration or count delta |
| `x-contracts.change.setref` | optional percent multiplier |
| `x-contracts.change.patch` | optional |
| `x-contracts.change.{delete, revoke, restate}` | none |
| `x-contracts.effect.{on_date, until, retroactive}` / `effect.after` / `effect.{on_signature, later_of}` | date / duration / none |
| `x-contracts.condition` | optional date of satisfaction |
| `x-contracts.precedence.{ranked, later_prevails, earlier_prevails}` | none |

`check_edge(edge, src, dst)` enforces the endpoint table above, the change-op target (`CHANGE_TARGETS`) and the
membership grounding rule below.

### Refs

| item | ref |
|---|---|
| instrument | `reg:<registration_id>/<path>@<content sha256 hex>`: one version of one document |
| family | `fam:<digest of base instrument ref, normalised parties, base date>` |
| party | `party:<normalised legal name>` |
| provision | `<instrument ref>#<clause>` |
| term / slot | `<family ref>#term:<key>` / `<family ref>#slot:<key>` |

Keys are NFC, case-folded, quotes dropped and whitespace collapsed. Slot identity is the family plus the term or
caption, **never** a value.

### Membership evidence (decision D-A10)

`MembershipEvidence`: `recital`, `heading`, `contract_id`, `human_confirmation` establish membership;
`register_listing` only corroborates (`membership_established(["register_listing"])` is false). It is enforced in two
places:

* `check_edge` refuses an `x-contracts.instrument_of` edge whose provenance is not the instrument's own text
  (`source_id` and `source_version` must be the registration and digest its ref names), unless a person confirmed it
  (`extractor.kind = human`). A register is another document, so it can only write
  `x-contracts.listed_in_register`.
* A `ResolvedFact` with a value needs, for **each** instrument that contributes a controlling item or a change of
  the chain, a verified establishing membership item from that instrument itself (same `source_id` and
  `source_version`), or a person's confirmation recorded against it. One instrument's heading never covers another,
  and a register listing never covers any. This includes the base agreement: a value stated only by the base
  agreement needs the base agreement's own heading or title (its instrument identity) listed as `membership`
  evidence of kind `heading` (or its contract id).

### Reader scopes and cross-scope relations (decision D-A9)

`ReaderScope` is the set of scopes one reader (a person, or an agent) may read; its `digest` names it. A relation
between items of two scopes is a `CrossScopeRelation`: the edge plus the scopes it spans (at least two, one tenant).
Its id covers the spans, and `admissible_for(reader)` is true only if the reader may read every spanned scope and
the scope the edge itself was recorded in (its provenance names a source there). A reader scope never spans tenants,
and scope membership is decided by scope identity (the NFC-normalised key). A
`ChainStep` of a resolved fact carries the same `spans`, and the fact refuses a step that spans a scope outside its
reader scope.

## ResolvedFact (`aos.resolved-fact/v1`) and ResolvedContext (`aos.resolved-context/v1`)

A `ResolvedFact` is one slot as of one date (`as_of`, always stated), over one `snapshot_id` and one `reader_scope`:
`status`, `value` (only for `in_force` and `deleted`), `evidence` (each item: ref, role, status, kind, scope, source,
version, content hash, span, extractor, verification state, optional stated value, effective date and
`superseded_by`), `chain` (each change applied, with op, effective date, condition state, precedence clause,
verification, spans), `basis` (why: `later_effective`, `precedence_clause` naming the clause, `revocation`, ...),
`alternatives` (candidate values of a withheld fact), `uncertainty` (closed reasons), `gaps` (text) and the graph
`completeness`.

Verification states: `verified_rule` (a rule extractor's item that passed the verifier; needs a `rule` extractor),
`verified_human`, `proposed` (not verified) and `refuted` (never part of a fact).

### Status rules (normative; the constructor enforces them)

| status | value | must hold |
|---|---|---|
| `in_force` | required | controlling evidence (kind clause, definition, restatement or change), all `in_force` and verified, none effective after `as_of`; every chain step verified, none effective after `as_of`, none with an unknown condition; no uncertainty; complete coverage; a basis; no candidates; established, verified family membership evidence; the value is what every controlling item states, or what a verified `relative` / `setref` chain step computes exactly from the value it replaces / the `reference` evidence |
| `deleted` | required, kind `none` | as `in_force` (the controlling item is the deleting change), with basis `deletion` or `revocation` |
| `superseded` | withheld | superseded evidence and a basis (the replacement states no typed value) |
| `conditional` | withheld | uncertainty `condition_state_unknown`, a chain step whose condition state is `unknown`, and the candidate values |
| `conflicted` | withheld | uncertainty `conflicting_changes`, at least two candidates; never with a precedence basis |
| `unresolved` | withheld | a stated uncertainty (ambiguous target, proposed-only change, ...) |
| `incomplete` | withheld | incomplete coverage, or uncertainty `partial_coverage` / `instrument_named_not_present` |
| `not_stated` | withheld | no chain and no candidates |

**Labels.** The status every evidence item renders with follows from the fact's status and the item's role:

* role `superseded` and only it is labelled `superseded`, and names its replacement;
* in a fact with a value, only `controlling` items carry the fact's status; every other item (precedence, condition,
  effect, definition, membership, context, reference, scheduled) is labelled `not_stated`; a context or definition
  item that states a value either controls (the same value: a restatement of the current value, including a
  restatement of a computed value), is `superseded`, or takes effect after `as_of`;
* an item that takes effect after `as_of` (a scheduled change) is listed with role `scheduled` (or `context`),
  labelled `not_stated`, and is never applied: it cannot control, be in the chain or replace anything yet;
* in a withheld fact, candidates carry the fact's status, other items the fact's status or `not_stated`; candidates
  exist only in `conditional`, `conflicted` and `unresolved` facts;
* in an `incomplete` fact every item is labelled `incomplete`;
* one ref has one label across its roles.

**Basis and chain.** `relative_change`, `setref`, `deletion`, `revocation`, `patch` and `restatement` bases need a
verified chain step of that op; `later_effective` needs a chain. The chain lists changes in the order they apply
(dated steps in non-decreasing date order). A step carries exactly the date of the item it cites (undated only if
the item is undated), never takes effect after `as_of`, and never cites a `scheduled` item. Two changes of a fact
with a value that take effect on the same day, or of which either has no stated date, need a `precedence_clause`
basis naming the clause on one of those steps when their order can change the result (any pair except two identical
`set` or `delete` changes); without one the fact is `conflicted`. Undated changes are never ordered silently.

**The chain binds the value.** For a fact in force with a chain, the value is what the chain gives when applied in
order (`set` and a `patch` with a stated value give that value; `relative` and `setref` compute it, below), on every
path: a controlling statement (a restatement, an order form) that disagrees with the result of the last change is
refused. A chain with changes whose result this contract does not compute (`revoke`, `restate`, a `patch` without a
value) cannot back an in-force value.

**Computed values.** A `relative` or `setref` step must be the last change of the chain and the only controlling
change; other controlling items may only restate the computed value. The base of a `relative` step is the value in
force right before it, following the chain in its applied order: the value the previous step gives (a `set` step's
stated value, or the previous computation), or, before the first step, the value every original statement agrees on
(superseded items that are not changes of the chain). Disagreeing originals, or none, give no base, and the fact
cannot carry a value. Arithmetic: a delta of the same kind and unit is added (a percent delta of a percent is in
percentage points: 5% "+10%" is 15%); a percent delta of a money, duration or count scales it (13,600 "+5%" is
14,280); the result must be exact (whole minor units). A setref takes the single `reference` item's value, times the
optional percent multiplier. A negative value is in force only for a slot declared `signed` (a credit, a balance).

**Evidence refs.** An evidence item whose ref is an instrument ref (`reg:<registration>/<path>@<digest>#...`) must name
its own `source_id` and `source_version` and, in a `session_document` scope, its scope's registration.

**Scope.** Every evidence item and chain step lies inside the reader scope; every `superseded_by`, chain change,
chain precedence clause, basis ref and alternative ref is among the evidence. `basis.detail` and `gaps` are free text;
a resolver must not name an item outside the reader scope in them.

**Precedence (decision D-A5).** An explicit order-of-precedence clause resolves a conflict only when it is
deterministically verified: a `precedence_clause` basis must name an evidence item of role `precedence` that is
`verified_rule` or `verified_human`. A conflict with no such clause is `conflicted`.

### Rendering obligations (normative)

| status | may show its lines | may present a value as current | consumer conveys |
|---|---|---|---|
| `in_force` | yes | no (only through its decision) | in force as of the date: the value, from the controlling span; the chain |
| `deleted` | yes | no (only through its decision) | deleted by the controlling span from its date; no value applies |
| `superseded` | yes, labelled | no | replaced by what, from when; no current value is stated |
| `conditional` | yes, labelled | no | the new value applies from the condition; whether it happened is not stated |
| `conflicted` | yes, labelled | no | documents change this differently and nothing says which prevails |
| `unresolved` | yes, labelled | no | a change may apply; which provision it changes cannot be told |
| `not_stated` | yes | no | closest passages, not a checked answer |
| `incomplete` | **no** | no | withheld, with the reason |

`conditional`, `conflicted` and `unresolved` withhold the **value** and show the evidence with its status (D-A5).
`incomplete` is the only status that withholds lines. The table is `resolved.RENDERING`; the golden file pins it.
`may_present_value_as_current` is False for every status, and `ResolvedFact.presents_value_as_current` is always False: the
table and the fact are never a path to a current figure. A figure is presented only through its validated decision
(`decision.presentable_value` or `validate_resolved.present`). The golden rendering table changed accordingly; no fact or
context id in the golden file changed with it.

### ResolvedContext

`snapshot_id`, `as_of`, `reader_scope`, `passages`, `line_annotations` and `facts`. It refuses a fact resolved on
another snapshot, as-of date or reader scope (an answer names one snapshot), two facts for one slot, a passage outside
the reader scope, a line annotation whose status differs from the status of the evidence item it cites, and a line
annotation whose evidence item comes from another document (scope, source or version) than its passage. So every
line that states a slot (base clause, order form, schedule, recital) carries that slot's status for that item, wherever
it is written. `withheld_lines()` lists every annotated line of a slot whose fact is `incomplete`, decided by the
fact's status rather than the line's label; a consumer must not show them.

### Analysis completeness and person confirmation (`aos.resolved-fact/v2`, `aos.resolved-context/v2`)

A resolver states how completely it analysed the documents behind a fact, so that no limit can pass for a complete answer.

**Profiles.** A fact with an `analysis` is written `aos.resolved-fact/v2`; a context whose facts carry it is
`aos.resolved-context/v2` and carries its own document analysis. A `v1` object (no analysis) stays readable under its own
id. The required-analysis profile is the schema id: a consumer that needs the analysis
accepts `v2` only, through the shared validator (`runtime_contracts.graph.validate_resolved.validate_fact` /
`validate_context`, `require_analysis=True` by default). A `v2` wire without its analysis, or with `null`, is refused, so a
missing analysis never reads as complete. A schema id was chosen over a consumer-side flag alone because the id travels with
the object: a consumer, a cache or an agent that forwards it cannot drop the requirement silently.

* `FactAnalysis`: `documents` (one `DocumentAnalysis` per document behind the fact), fact-level `reasons`, the
  `verifier_version` the analysis ran with and `analysed_at` (UTC). `complete` is derived: at least one document, and no
  reason anywhere. The documents cover every `(source_id, source_version)` of the fact's evidence; a document that is not
  evidence is listed only with a reason (a family document analysed in part) or when a confirmation of the fact
  depended on it, never as an unrelated complete one.
* `DocumentAnalysis`: a document is identified by `(source_id, source_version)` (registration and content hash); `path` is
  shown, not part of its identity. `unresolved_candidates` above zero needs the reason `unread_candidates`;
  `pending_confirmations` above zero needs `unconfirmed`. Reasons are a list without duplicates, `complete` a boolean.
* `ResolvedContext.analysis` lists every document of the context's passages and facts with its **document-wide** reasons (those
  that apply to every fact the document could affect). A fact cannot be complete over a document the context lists as
  analysed in part.

| reason | meaning |
|---|---|
| `truncated` | a length, count or work bound stopped the reading |
| `timeout` | a deadline or watchdog fired |
| `not_processed` | a document or registration was not analysed, or its analysis is not available |
| `unread_candidates` | sentences that could change the fact were read by no rule and are not resolved |
| `model_negative` | only a model's "no change" answer says a sentence leaves the fact alone |
| `unconfirmed` | a model-proposed reading waits for a person |
| `model_unavailable` | model-assisted reading was configured and gave no answer |
| `model_not_used` | model-assisted reading is not configured |

**Rule (normative; owner decision 2026-12-06).** Every reason withholds the value: a fact that presents a value (`in_force`,
`deleted`) needs a complete analysis. `DISCLOSABLE_REASONS` is empty. A resolver withholds only the facts an unread sentence
could change (`incomplete`, with the reasons); a fact whose documents have nothing unread is shown. The rendering table is
unchanged: `incomplete` shows nothing and conveys "withheld: {reason}", where the reason is the analysis.

**Person confirmation.** `verified_human` is decided by a record, not by the extractor: an evidence item or a chain step that
is `verified_human` carries a `HumanConfirmation`, and a record makes it `verified_human` and nothing else. A model item
relabelled with a `human` or `import` extractor therefore still needs a record, and the record's binding covers the
extractor, so it does not match. The record holds the person, the UTC time, the binding, the verifier version, the content hash
of every family document the decision depended on, `approval_ref`, the approval record issued by the agentic-os identity
and approvals layer, and `signature_ref`, that layer's signature over the binding. The layer authorises the person, signs the
binding and verifies the signature when the fact is used; this contract checks the shape and the binding only. `binding_of` is
public, so a producer can recompute a binding for altered evidence: only the signature makes a record authentic.

The binding recipe (normative, `analysis.binding_of`, `resolved.binding_of_item`): sha256 hex of the canonical JSON of
`{"recipe": "aos.confirmation-binding/v3", "slot": <the slot's wire form>, "item": <the confirmed item's content>,
"relation": <the confirmed relationship or null>, "verifier_version", "documents": <sorted family document hashes>}`. The
item's content (`resolved.item_content`) is its whole wire form except the labels resolution assigns (`role`, `status`,
`superseded_by`, `verification`, the record: `resolved.ITEM_LABEL_FIELDS`); the relationship (`resolved.step_content`) is
the whole wire form of the chain step that applies the item except its verification, precedence and record
(`STEP_LABEL_FIELDS`), and the record carries it (`HumanConfirmation.relation`). So the value and its raw form, the
controlling text and its offsets, the span, the document, the extractor, the ref, the kind, the dates, the operation, the
condition, the scopes and the slot (label, term, signed) are all covered, and so is any field added to those records later.
Every chain step that applies a confirmed item equals the record's relationship, so a confirmed "set" cannot be applied as a
relative change. A fact checks every record against itself: the binding
recomputed from its own slot, value, span, text, document and extractor; every document hash in the record among the fact's current
documents (evidence and analysis), else the record is void; the verifier version equal to the analysis's; the time no later than
`analysed_at`; a chain step's record identical to its evidence item's. A confirmation establishes the item only: time,
condition, conflict, membership and scope rules apply to the fact exactly as for any other item.

**Verifying the record (fail closed).** `present(wire, verifier_version=..., confirmation_verifier=...)` and
`presentable_value(..., confirmation_verifier=...)` take the consumer's check of a person's record:
`confirmation_verifier(confirmation, binding) -> bool`. agentic-os supplies it: the approvals signature over the binding,
the approval record exists, is not revoked and is for this binding, the person was authorised for the tenant and family at
`at`, and the record is not a replay. A fact that applies a record is withheld (`confirmation_mismatch`) when no verifier is
given, or when it says no or fails. The verifier receives only the record and the binding: the consumer establishes the tenant and the family the
person must be authorised for from its own request context.

**Validation.** The JSON schema states structure only. These rules live in the Python models; `validate_resolved` applies them
to a wire object, refuses one that does not round-trip unchanged (a tampered flag, an edited record), and, given
`verifier_version`, refuses an analysis or a confirmation made under another verifier. Every consumer, the UI included, calls it.

### The fact decision (`aos.fact-decision/v1`) and the response (`aos.resolution-response/v1`)

One validated effective-state decision per fact (`runtime_contracts.graph.decision`). A consumer presents a figure as current
only through it, and never promotes evidence to current status on its own.

* `contract_version`: the resolution contract (`"aos.resolution-contract/1"`, the only supported value). Another or a missing
  version fails closed (`UnsupportedContractVersion`); there is no fallback.
* `fact_ref`, `as_of`, `snapshot_id`, `inputs` (`ResolutionInputs`: every family document hash, the extractor, linker and
  verifier versions, the confirmation bindings applied) and `resolution_version`: sha256 hex of the canonical JSON of
  `{"contract_version", "fact_ref", "as_of", "snapshot_id", "inputs"}`.
* `status`, `analysis_complete`, `presentable_current` (derived: a value status, a complete analysis, a supported contract; a
  wire that disagrees is refused), `value` (only when presentable), `reasons` (the analysis reasons, the uncertainty, and
  `unsupported_version` for a fact without one; there is no `no_analysis` reason).
* `citations`, `candidates` (labelled `candidate`), `history` (labelled `not_currently_applicable`) and `confirmations`: entries
  that each carry the decision's `fact_ref` and `resolution_version`. An entry that does not is unbound
  (`validate_resolved.entry_is_bound`) and never promotes its fact.

**Values.** An in-force value equals, in full (raw text included), what an admissible controlling item states. A value computed
by a relative or reference change takes the fixed computed form (`resolved.computed_raw`: `USD 5600.00`, `36 month`, `12.5%`,
`7`) or a text that the strict parser of its kind reads as exactly that value; never free text. A deleted fact's value is
`none` with the fixed raw form `deleted` only. An in-force value is never `none` (an absence or deletion is the status
`deleted`), and keeps the slot's kind: every admissible statement of the slot states the same kind, and only a relative or
setref change states another (a delta, a multiplier). Slot families, keys, labels and terms are in Unicode NFC and hold no
invisible or control character (zero-width, bidi controls).

**Sign words.** A raw form that starts with sign words ("extended by", "reduced by", "less", "plus", "a credit of") states a
relative delta: only a change item does, a set or patch step never applies one, "a credit of" appears only on a signed slot,
and a fact's value never starts with them. A set states a negative value with its minus sign ("USD -500").

**Text and counts.** A `text` value is its raw form and states no figure (the free-text rule). A count's noun is never a unit
or a currency ("36 months" is a duration, "500 dollars" money).

**Strict raw forms (`resolved.raw_states_value`).** Every value-bearing item (controlling, superseded, candidate, reference) and
every fact value states its value faithfully: the raw form is ASCII plus the currency symbols and no-break spaces (no format
or invisible character, no non-ASCII digit, no look-alike letter), and the strict parser of its kind reads it as exactly the
value, with no qualifying text ("not", "except", "(superseded)", "deleted") and no other grouping or decimal form. A no-break
space reads as a space. The sign is stated by a minus sign or a sign word in front of the magnitude (`resolved.SIGN_WORDS`:
"reduced by 10%" is -10%), and a stated sign agrees with the value. A count may carry its number word and one plain noun
("three (3) sites"); a date is ISO, "13 January 2023" or "January 13, 2023"; `none` is one of `resolved.NONE_RAWS`.

**Evidence binding (`resolved.EvidenceText`).** Every evidence item of a `v2` fact carries its controlling text: the verbatim
characters `[start, end)` of the stored document it names (`source_version`, `content_hash`). The contract checks what it can
without the document: the text spans exactly `end - start` characters, the span's `quote_hash` digests it, and a stated value's
raw form is in it as whole tokens (not inside a longer figure, not after a currency code or symbol) at least once without a
negation or former-value word right before it or a deletion right after it (`resolved.raw_in_text`). The text is in NFC
(offsets measured in NFC) and holds no invisible, bidi or control character other than tab and line breaks; offsets are at
most 2^31. A deletion's controlling text carries deletion wording (`resolved.DELETION_WORDING`). It cannot check that the text is really at those offsets of that document, or that the value is the right
reading of it: the producer verifies each binding against the stored document, re-deriving the whole value (amount, currency,
unit, precision, kind) from the span, before it emits a decision (Context Runtime's source verifier). A valid binding proves
where the evidence is; it does not prove that the evidence supports the reading.

**Admissibility (`resolved.admissible`, `resolved.Admitted`).** One gate decides which items may take part in computing
anything: an item is admissible only if it is `verified_rule` by a rule extractor, or `verified_human` with a record bound to it
(checked before anything is computed); its raw form states its value; it carries its controlling text (`v2`); and it is
labelled superseded exactly when its role is superseded, and is not scheduled. A fact computes its admissible set once
(`ResolvedFact.admitted`). The value computation (`resolved.derive`, `resolved.value_after`) takes an `Admitted` set and refuses
anything else; an `Admitted` set is built only by `Admitted.of`, which admits through `admissible` (a direct construction
raises), so an inadmissible item cannot reach it; the value, base, reference, membership, precedence, condition, kind and
alternative checks and the decision's candidate and history values read only that set. Inadmissible items stay in the fact,
labelled, for audit. In a fact with a value, every item a chain step cites is admissible, and every wrapper agrees with the item
it cites: a chain step's verification, date and record; an alternative's value (in full) and date (`applies_from`); a
confirmation entry's ref and label.

**Labels are derived, not trusted (CE5).** Resolution stays with the producer (Context Runtime); the contract re-derives every
label from what a producer cannot relabel freely, and refuses a wire label that disagrees. In a fact with a value:

| label | derivation or rule |
|---|---|
| item `role` | from the evidence kind (`resolved.ROLES_OF_KIND`, every kind listed): a change is controlling, superseded, candidate, scheduled or context; a clause, restatement or definition is a statement role (controlling, superseded, candidate, scheduled, context, reference; a definition also definition), and a reference only when a setref step reads it; a passage is context or candidate; a condition or satisfaction is a condition; an effect an effect; a precedence clause precedence; membership evidence membership. In a fact with a value, any value of the slot that applies by `as_of` and is neither controlling, replaced, nor the setref reference must equal the in-force value (an agreeing restatement), whatever its role or kind; otherwise the fact is conflicted or unresolved. An item whose content states a change (`resolved.states_change`: a change by kind, or a value-bearing item whose text carries change wording) counts as a change whatever its role. Context, definition and effect items state no value that applies by `as_of` |
| item `status` | from the role and the fact's status (rendering labels, `_check_labels`) |
| item `superseded_by` | names a change (by content) that is applied (a chain step or controlling) and prevails over the item by `resolved.applies_before`: across documents, only two different signing dates order them (`signed`, owner decision S1, retroactive effect included; there is no effective-date fallback across documents); within one document, the effective dates, and on one date its text order; two documents' changes on one day, or an undated change, only through a verified precedence clause on the prevailing step. A statement of a later-signed instrument is never superseded by an earlier-signed change. A revocation or void patch supersedes what it voids |
| item `verification` | `verified_rule` only from a rule extractor; `verified_human` only with a bound, verified record; a proposed item that states a change or a value keeps the fact from having a value (unresolved) |
| incomplete signing order | when two changes from different documents take effect on different dates (or one is undated) and their signing dates do not order them (one is missing, or both are the same day), the later-signed rule cannot order them: a figure is refused (`SigningOrderIncomplete`, reported by `present()` with the reason `signing_order_incomplete`), and the producer states `signing_order_incomplete` on an unresolved fact. Revocations need distinct signing dates, each no earlier than the instrument it revokes. A document whose items carry more than one signing date, or that mixes dated and undated changes of the slot, is `signing_order_incomplete` too (either can form an order cycle) |
| item `signed` | the signing date of the item's instrument, bound (part of the item content a confirmation covers); the producer's source verifier re-reads it from the instrument |
| chain `target`, revocation, expiry, void patch | read from the controlling sentence, never taken from the step: a revoke or void step is admissible only when its sentence matches one of `resolved.LIFECYCLE_TEMPLATES` in full (a revocation, an expiry, a withdrawn paragraph, a withdrawn revocation). Nothing is stripped before the template except a clause number (digits and dots, or "Clause N."); a bracket tag or a heading word stays, and then nothing matches. No other clause is allowed in the sentence: no negation, condition, option, scope or "only". The title resolves to exactly one family instrument by its own heading (title, and its date when titles collide; `resolved.resolve_title`), in plain letters, and every family member must show its heading in the evidence for the resolution to count. A kind word alone ("The Amendment") never resolves without its date. The resolved instrument must be the step's target. An expiry names its own instrument by its own kind word or title; a void patch names the target change's instrument and paragraph; a withdrawn revocation of an instrument revoked twice names the revoking instrument. Any other lifecycle sentence is `lifecycle_wording_unparsed` and the fact is unresolved. What acts is computed by `resolved.acting_lifecycle` on the whole voiding relation (order-free; a cycle is refused). Nothing of a revoked instrument controls; a revoked base statement leaves the fact unresolved (or deleted); a patch of an already-replaced change is withheld (owner decision A) |
| sentences that name a family instrument (fail closed) | every item of a fact with a value, whatever its role, kind or label, is checked. A sentence is about a family instrument when it names one by heading title, kind word or its plural ("the Variation", "all prior Amendments"), or self-word ("this Amendment"), compared on the UTS #39 confusable skeleton (`resolved.look_alike_key`, Unicode 18.0.0 data in `_confusables.py`). Unless the sentence is an applied lifecycle step that matched its template, the instrument's own heading (naming no other instrument except the one it amends), a membership recital, or the precedence clause a step is ordered by, it leaves the fact unresolved (`lifecycle_wording_unparsed`). A sentence of an amending instrument that states a lifecycle event (an open set of word stems: ending, voiding, suspending, repealing, superseding, setting aside, ...) leaves it unresolved too, even when it names no instrument. A value-bearing item is refused when it states a lifecycle event and names an instrument. In the base instrument, "this Agreement" refers to the base itself and does not count. A date a sentence states for itself ("with effect from ...", "as of ...") must equal the item's effective date, on every item; "with immediate effect" binds it to the signing date; a scheduled lifecycle sentence whose text states an earlier date is refused |
| relative delta sign | tied to the controlling text: direction words ("reduced by", "shortened by", "N shorter", "adjustment (decreased)"; "increased by", "extended by", "adjustment (increased)") fix the sign, and the raw form must always state the sign (a sign word before the figure, or an adjustment suffix after it): an unsigned raw on a relative step is refused, and a stated sign must agree with the text. Both directions, an option ("... or ..., at the Customer's option") or the figure stated more than once leave the fact unresolved |
| clause `prevails` | a precedence clause states what it makes prevail: an instrument ref, or `later_signed` / `earlier_signed`; the step it orders must be from that instrument, or the later- / earlier-signed of its same-day rivals. The producer re-reads it from the clause's words. A clause no step cites is ignored |
| chain membership | every admissible change effective by `as_of` and not scheduled is a step, exactly once, or is superseded by a later-or-same-dated step (the setref reference, another slot's change, excepted); the controlling change is the last step; a fact with no chain is controlled by statements only. Two changes of one document on one day apply in the document's text order (their controlling texts' offsets); changes of different documents on one day that disagree need a verified precedence clause |
| step `verification`, `effective_from` | equal to the item it cites |
| step `condition_state` | an unknown state is never in force; a cited condition (by kind) needs a met step and admissible satisfaction evidence |
| step `precedence` | names admissible precedence evidence of the fact; a change superseded by a disagreeing same-day change needs the superseding step to name a verified precedence clause (otherwise conflicted); every precedence clause of a fact with a value orders a step (an unused one is refused); for a confirmed change it is part of the confirmed relationship (bound). Whether the clause's text says what the ref claims is re-derived by the producer's source verifier |
| a record's `relation` | exactly a chain step's content for that item (`resolved.RELATION_FIELDS`); applied by exactly one step equal to it, or by none only while the item takes effect after `as_of` |

A statement (clause, definition, restatement) with no value whose text has a number, and an effect, condition, satisfaction,
passage or precedence item whose text states a value-like figure, make a fact with a value unresolved (N2). A controlling
text with condition wording (`resolved.CONDITION_WORDING`: "subject to", "provided that", "upon notice" ...) needs a
condition item and a met step (S6). Change wording (`resolved.CHANGE_WORDING`) is a change phrase ("is amended to",
"increased by", "in place of"), not "as amended" or "from the date of"; a statement that agrees with the in-force value is
never a change to apply. A later change the producer leaves out of the evidence entirely is not visible to the contract:
that is the completeness of the producer's analysis, stated by its analysis-coverage states (N6). A context whose analysis
names a document of a folder outside the reader scope is refused as a whole (`malformed`). Identifiers shown as free text
spell digits losslessly with `resolved.digit_free` (`ResolutionInputs.extractor_version` and `linker_version` too).

The controlling text of a stated value never states it as a delta (sign words right before the raw form). Precedence direction:
the contract cannot read which instrument a precedence clause names as prevailing, so it binds the precedence into a confirmed
relationship (a confirmed change applied under another precedence is void) and leaves the direction of a rule-verified
precedence to the producer, whose source verifier re-reads the clause.

**Conditions.** A fact with a value that cites a condition applies it only as met: a chain step with `condition_state` `met` and
an admissible `satisfaction` item. A step labelled `n/a` never covers a cited condition, and an `unmet` condition is not applied.

**Derivations (`resolved.Derivation`).** A computed value of a `v2` fact carries its derivation: the registered transformation
(`resolved.TRANSFORMATIONS`: `relative/v1`, `setref/v1`), its inputs (the evidence refs read, in the order applied), the rounding
rule (`exact`; a result that is not exactly representable is no value) and the result. The validator recomputes it from the
admissible items and refuses any other transformation, input list or result. A stated value carries no derivation.

**Free text (strict rule, `resolved.free_text_problem`).** In a `v2` fact and context every free-text field holds no
character of Unicode category Nd, No or Nl, no number word (cardinal, ordinal, fraction), no roman numeral next to a unit,
no currency symbol, ISO 4217 code or currency name, and no invisible or control character. The fields are: the slot's label
and term, basis details, gaps (fact and context), every evidence span locator and passage locator, evidence refs that are not
registration refs, a confirmation's person and approval reference, and every analysed document's detail and path.
`resolved.strip_figures` replaces refused words for a producer that builds free text from document text. A `v1` object keeps
the earlier figure check. Decision entry labels are a fixed vocabulary (`decision.ENTRY_LABELS`). `present` refuses a context
with members the contract does not define.

`check_decision(decision, fact, context_documents=...)` checks that the decision is exactly the one `decide` derives from its
fact and inputs: ref, date, snapshot, status, completeness, value in full, reasons, and every citation, candidate and history
entry (a missing, added, altered or repeated entry is refused); that every confirmation depended on exactly the inputs'
documents; and that every input document is covered by the fact's or the context's analysis. A fact without an analysis
(`v1`) gets a withheld decision with the reason `unsupported_version`. `check_decision` also compares the confirmation entries
in full and refuses one binding listed twice. `presentable_value(decision, fact, verifier_version=...)` needs the decision, its
fact and the consumer's approved verifier, and returns the fact's own validated value; there is no decision-only path. A producer returns `{"schema": "aos.resolution-response/v1",
"contract_version", "context": <v2 context>, "decisions": [...]}`; a consumer calls `validate_resolved.present(wire)`, which
applies the granularity rule:

| failure | withholds |
|---|---|
| wrong or missing schema, unsupported or missing contract version, malformed top level, unparsable context analysis | the whole response |
| a malformed fact, decision, analysis, evidence or confirmation; no decision; a decision that contradicts its fact; a fact not resolved on the context's snapshot, as-of date or reader scope; a fact complete over a document the context lists as partial; a quoted line whose label disagrees with its evidence | that fact |
| an entry or a line annotation without, or with another, fact ref or resolution version | nothing: it is unbound and dropped, never the fact's |
| two facts or two decisions for one slot | that slot |

The per-fact context checks are one function (`resolved.check_fact_in_context`, with `resolved.check_annotation` for quoted
lines) used by both `ResolvedContext` and `present`, so the two paths cannot drift. Consumers render lines and citations only
from the decisions' entries. Reason classes: `malformed`, `unsupported_version`, `contradictory_status`, `duplicate_slot`, `stale_confirmation`,
`confirmation_mismatch`, `conflict` (a conflicted fact), each taken from the type of the error (`resolved.ContradictoryFact`,
`StaleConfirmationError`, `ConfirmationMismatchError`, `decision.ContradictoryDecision`, `IncompleteInputs`,
`DecisionConfirmationMismatch`, `UnsupportedContractVersion`), never from message text: a well-formed record whose statuses
contradict each other is `contradictory_status`, a structurally broken one `malformed`, a decision or fact of another schema or
contract version `unsupported_version`. A `v1` answer, or one without decisions, is withheld. `present(wire,
verifier_version=...)` (or `verifiers=`) requires the consumer's approved verifier and withholds anything analysed or confirmed
under another. The envelope has exactly its four members; the context's document analysis is parsed once, by
`validate_resolved.parse_document_analysis`, which refuses a document listed twice.

**JSON Schema is not the validator (normative).** `golden/graph.schema.json` states structure and the rules JSON Schema can
express (if/then: a complete analysis has no reason, a count needs its reason, a decision that is not presentable has no value,
reasons from the enumeration, non-empty inputs; the response's context is a `v2` context of `v2` facts). The other rules are
enforced by the Python models only: a consumer that does not run Python must receive responses already validated by a server
running `validate_resolved`, or call it.

## What is not claimed

These contracts state structure and rendering obligations. They do not claim that any extractor finds every change,
that a resolver's statuses are correct, or that a fact is true; `semantic_verification` stays `not_claimed` on every
traversal.
