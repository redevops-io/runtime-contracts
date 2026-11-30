# Business contracts

`runtime_contracts.business` (opt-in import; `runtime_contracts.__all__` and every existing golden file are unchanged) is the shared vocabulary that business integrations (CRM, billing, support, commerce, messaging) speak, promoted out of four older copies in the applications. Purpose and implementation only: persistence, matching and enforcement live in the runtime that uses them.

| Piece | Module | What it fixes |
|---|---|---|
| `BusinessObject` family, `Money`, `Extension`, `Provenance` | `objects.py`, `money.py` | One kind vocabulary (`EntityKind`), money in integer minor units, typed vendor fields, `rcv1` identity |
| `ContactPoint` | `contact_point.py` | Email, E.164 phone and channel handle in one normalised key |
| `IdentityRecord`, `ResolutionState` | `identity.py` | The shape of a resolved identity and how sure the match was |
| `SendRequest`, `SendReceipt`, `SendProvider` | `send.py` | A channel-neutral send that generalises the email one |
| `InteractionEvent` (extended), `Channel`, `DeliveryStatus`, `Direction` | `protocol/interaction.py` | The one message model |

Versions: `business-object/v1`, `identity-record/v1`, `send/v1`; `interaction-event/v1` is unchanged (fields were added, none changed). Golden vectors: `golden/business.json` (regenerate with `python -m golden.business`); conformance tests: `tests/test_business_contracts.py`.

## Business objects

`Party`, `Customer`, `Account`, `Contact`, `Lead`, `Opportunity`, `Invoice` (with `InvoiceLine` and `Receivable`), `Payment` (with `Charge` and `Refund`), `Ticket`, `Order`, `Campaign`, `Appointment`, and `BusinessEntity`, the generic carrier for a kind that has no class of its own (an employee, a contract, a subscription).

* Every object has an `entity_kind` that is a `world.EntityKind` value, and an optional `subtype` for a dependent record (`invoice`/`line`, `invoice`/`receivable`, `payment`/`charge`, `payment`/`refund`). `lead`, `message`, `order`, `campaign`, `appointment` and `consent` were added to `EntityKind`; the existing members and their order are unchanged.
* `tenant` is required. `provenance` (`provider`, `provider_ref`, `evidence_refs`, `observed_at`, `known_at`, `realism`) is required and is **not** part of `identity()`: the same facts from two providers or two days are one identity. `content_hash` also covers provenance.
* Money is `Money(amount_minor, currency)`: a non-negative integer and three upper-case letters, or absent. There is no float, and no amount without a currency.
* Vendor fields are `Extension(namespace, name, value)`: the namespace starts `x-`, the value is a string, an integer or a boolean. Extensions are unique per `(namespace, name)`, sorted, and part of identity.
* `Lead`, `Appointment` carry `consent_refs`: `ConsentRecord.record_id` values (the foundation's consent contract). A campaign names the consent `purpose` that every recipient must have granted on its channel; it never states that consent exists.
* `phone` fields are stored in E.164. `contact_points()` returns the normalised points an object states and `rejected_contact_values()` the ones that did not normalise.
* `to_dict()` / `BusinessObject.from_dict()` read a record back; the class is chosen from `entity_kind` and `subtype`.

## A message is an `InteractionEvent`

There is no `Message` business object. `InteractionEvent` is the message model, extended additively:

* `Channel` gains `sms`, `instagram`, `messenger`.
* `DeliveryStatus` is the closed delivery vocabulary (`queued`, `accepted`, `sent`, `delivered`, `read`, `deferred`, `failed`, `bounced`, `complained`, `unsubscribed`, `dropped`, `unknown`). `DeliveryReceipt.status` stays a free string; `DeliveryReceipt.delivery_status` and `normalize_delivery_status` map it onto the vocabulary. `unknown` means the outcome of a submission is not known: reconcile, never retry blindly.
* `InteractionEvent` gains `tenant`, `direction`, `sender_ref`, `recipient_refs`, `subject`, `evidence_refs`, `received_at`. Each is left out of the canonical form while empty, so an event built without them has exactly the hash it had before (pinned in the tests at the v0.3.17 value).

## ContactPoint

* `email`: trimmed, case-folded. Nothing else is rewritten (no dot or `+tag` removal), because that is a provider's rule and guessing it would merge two people. Same rule as consent's `normalize_subject`.
* `phone`: E.164 only. Spaces, dots, hyphens and parentheses are removed; a leading `00` is read as `+`. A number with no country code is refused, never guessed from a region.
* `handle`: a channel plus that channel's own identifier. A leading `@` is removed; case-folded only on channels whose handles are case-insensitive (`instagram`, `telegram`, `x`, `twitter`, `tiktok`).
* `key` (`email:pat@example.org`, `phone:+14155550100`, `handle:instagram:pat`) is what identity stores index.

## Send

`SendRequest` generalises `EmailSendRequest`. Kept: `idempotency_key`, suppression (`SendReceipt.should_suppress`, `SendFailure.SUPPRESSED`), a cost ceiling (now `Money`). Added: a normalised `ContactPoint` recipient whose kind must suit the channel; `purpose` and `check_consent(records, at=)`, which asks the foundation's `consent_decision` for the exact key; `binding_id` and `binding_fingerprint` with `binding_matches(binding)`, false after any change of provider, mode, credential reference or holder; `SendFailure.OUTSIDE_WINDOW`, `TEMPLATE_REQUIRED`, `NO_CONSENT`, `COST_EXCEEDED`, `BINDING_CHANGED`.

`SendRequest.from_email` / `to_email` and `SendReceipt.from_email_receipt` convert from and to the email contract, which keeps working unchanged. A float cost that is not a whole number of minor units is refused, not rounded. `SendReceipt.to_delivery_receipt()` projects onto the message model's `DeliveryReceipt`.

## Not in scope

Storage and matching (the applications), provider adapters, the `ChannelAdapter` seam (still the documented duck type), per-user authorisation (Enterprise).
