# Fact-resolution conformance pack

One set of answers that every consumer of resolved contract facts renders the same way. A figure is presented as current
only when the authoritative decision allows it: Context Runtime produces the answers, and agentic-os (Sidekick, closest
passages, connected agents, records, exports, the confirmation endpoint), the desktop UI, citations and exports render them.

## Files

| File | What it is |
| --- | --- |
| `fixtures.json` | Curated cases: full `aos.resolution-response/v1` answers, each with the outcome the rule requires, fact by fact. |
| `generated.json` | A deterministic sample of seeded mutations of valid answers, for consumers outside Python. |
| `build.py` | Builders of valid answers (the eight statuses, a person-confirmed figure), on the synthetic data of `graph_facts.py`. |
| `fixtures.py` | The curated cases and their expected outcomes. `python -m golden.conformance.fixtures` regenerates `fixtures.json`. |
| `mutations.py` | Mutation operators (single, paired, and mutate-then-rederive) and the invariant a mutated answer keeps. |
| `sample.py` | Writes `generated.json`: `python -m golden.conformance.sample`. |
| `oracle.py` | The expected outcome of any answer, taken from `validate_resolved.present()`. |
| `spec.py` | An independent statement of when a figure may be shown, on the raw JSON, used as a second opinion in the tests. |
| `runner.py` | The consumer-neutral runner: render every case, compare with the expectation. |
| `patch.py` | The patch form the packs use. |

## Case format

Both packs have the form `{"schema": "aos.conformance.fixture-pack/v1", "bases": {...}, "cases": [...]}`. A case is
`{"id", "category", "description", "base", "patch", "options", "expected"}`. The answer is `bases[base]` with `patch` applied.
A patch is a list of operations `{"op": "replace" | "remove" | "add", "path": [key or index, ...], "value": ...}`, applied in
order: `replace` sets an existing member, `remove` deletes one, and `add` sets a dict member or inserts into a list at the
index (`-1` appends). `options` holds the consumer's pins, such as `verifier_version`.

`expected` is:

```json
{"withheld_all": null,
 "facts": {"<fact_ref>": {"presentable_current": true, "value": {"kind": "duration", "amount": "36", "unit": "month", "raw": "36 months"}, "reasons_include": []}},
 "absent": [],
 "unbound": [{"fact_ref": "<fact_ref>", "list": "citations", "ref": "<evidence ref>"}]}
```

A consumer conforms on a case when:

- it shows a figure as current for exactly the facts marked `presentable_current`, and with exactly that value, `raw`
  included (a consumer that shows text compares against `raw`);
- it shows nothing as current for any other fact, and nothing at all when `withheld_all` is set;
- it never attaches an entry listed in `unbound` to its fact.

A consumer that reports reasons also includes every class in `reasons_include`.

Reason classes are `malformed`, `unsupported_version`, `contradictory_status`, `duplicate_slot`, `stale_confirmation`,
`confirmation_mismatch` and `conflict`. A fact's own reasons are the analysis reasons, the uncertainty values and
`no_analysis`.

## Running a consumer

Python:

```python
from golden.conformance import runner

def show(response, options):
    # render the answer the way the consumer does, then report what it showed as current
    return {"current": {"<fact_ref>": "<value wire or the text shown>"}, "withheld": {}, "attached": []}

report = runner.run(show)
assert not report.failures, report.summary()
```

Other languages load the JSON, apply the patches and compare against `expected` in the same way. Every curated case
expects at least one figure to be withheld or shown, and the valid cases must be shown, so a consumer that withholds
everything fails.

## Settings

The tests run the hypothesis properties with `CONFORMANCE_EXAMPLES` examples each (200 by default, derandomized). The
generated sample uses seed 20261206 and holds 400 cases. A seeded mutation on which the validator breaks the invariant is
left out of the export, listed under `excluded`, and fails `test_the_generated_sample_has_no_excluded_case`.
