# Delegation contracts: external principals and customer delegation

Opt-in: `import runtime_contracts.delegation`. Nothing is re-exported at the top level and no existing hash or golden file
changes. Golden vectors: [`golden/delegation.json`](../golden/delegation.json) (regenerate with `python -m golden.delegation`).

## Why

An agent gateway serves three kinds of agent through one path: a tenant's own agents, an agent acting under authority a
**customer** of that tenant delegated to it, and the runtime's own agents. The first and third already map to a principal
inside the tenant. A customer's agent is different: the customer is not a user of the tenant, the authority is the
customer's own (their orders, their claims), and it must never be wider than what the tenant allows customers to delegate.
These records fix what an implementation enforces for it. The enforcement itself (token verification, authority envelopes,
usage ledgers) stays the implementation's.

## Records

| Record | Version | Purpose |
|---|---|---|
| `ExternalPrincipal` | `external-principal/v1` | Who is calling: `kind` (`tenant_agent`, `customer_agent`, `rails_agent`), tenant, client, and for a customer's agent `delegation_id` and `acting_for`. Every id starts with `agent:`; a customer's agent is `agent:dlg:<grant_id>`. `to_execution_identity()` gives the existing `ExecutionIdentity` view. |
| `DelegationCeiling` | `delegation-ceiling/v1` | The most a tenant lets any customer delegation cover: explicit actions, maximum lifetime and calls, accepted consent methods. Set by a person of the tenant. Always forbids money movement (see "Money" below). |
| `DelegationGrant` | `delegation-grant/v1` | One customer's delegation to one agent: explicit actions, resources (always `customer_ref` = the customer; other arguments such as `order_id` with explicit values), call limit, expiry, an optional cap on the amount a request may ask for, the ceiling it narrows (pinned by digest), the parent grant when it narrows one, and the customer's consent. |
| `ConsentEvidence` | part of the grant | `method` (`customer_session`, `signed_link`, `support_verified`), `consented_by` (= the customer), `consented_at`, `evidence_ref`, and for `support_verified` the person of the tenant who verified the customer (`witnessed_by`: never an agent, never the customer). |
| `DelegationRevocation` | `delegation-revocation/v1` | Append-only. A revoked grant never becomes valid again. |

`customer_ref` is the tenant's stable customer id. Guest (account-less) customers are not supported in v1.

## Rules

| Operation | Allowed | Refused (code) |
|---|---|---|
| Set a ceiling | a person of the tenant | an agent (`set_by_agent`) |
| Mint a grant (`check_mint`) | asked for by the customer it is for, consent from that customer, inside the ceiling | an agent (`mint_by_agent`), anyone else (`mint_not_by_subject`), a consent method the tenant disabled (`consent_method_disabled`), outside the ceiling (`action_not_in_ceiling`, `forbidden_action`, `lifetime_exceeds_ceiling`, `calls_exceed_ceiling`, `ceiling_changed`) |
| Narrow (`check_narrow`) | the customer or the agent holding the grant. The result is no wider in any respect: a subset of actions and resources, no earlier start, no later end, at most the calls the parent has left (`parent_calls_used`), the same consent | anyone else (`narrow_not_permitted`); the parent's own id (`duplicate_grant`); another consent (`consent_changed`); anything wider (`delegation_not_narrowing`). Whether the parent is still live is the implementation's check, in the same transaction that records the child |
| Expand | nobody: a wider grant is a new mint with fresh consent | |
| Revoke (`may_revoke(grant, revoked_by, role=)`) | the customer, the agent holding the grant, a person of the tenant with a role (`role`: what the implementation's verified role registry holds for them at the tenant) | other agents, persons of other tenants, another customer of the same tenant (a user with no role). The roles a `PrincipalRef` asserts are not read |
| Approve what the agent asked for (`may_approve`) | a person of the tenant | any agent, the requester, the customer the agent acts for, the person who witnessed the consent (ids compared without surrounding whitespace and with case folded) |
| Certify success | an independent check (read-back, verifier) | the agent: what it submits is evidence class `agent_claim`, never verified by being submitted, never superseding authoritative evidence |

`evaluate_delegation(grant, ceiling, tenant=, action=, arguments=, now=, revoked=, ceiling_revoked=, calls_made=,
amount_argument="amount_minor", amount_required=False)` checks, in this order, and the first failure names the reason:
`revoked`, `ceiling_revoked`, `tenant_mismatch`, `ceiling_changed`, `not_yet_valid`, `expired` (at `expires_at` exactly),
`forbidden`, `action_not_granted`, `resource_out_of_scope`, `amount_invalid`, `amount_over_limit`, `call_limit_exceeded`,
else `allowed`.

- A missing resource argument is out of scope. A list argument is inside only when every element is. `customer_ref` is
  one value, never a list. A second argument whose name differs from a resource's only in case or punctuation is out of
  scope.
- Under an amount cap the amount is `amount_argument` and nothing else. Another argument whose name says amount is
  `amount_invalid`. With `amount_required` (an action that asks for money), a missing amount is `amount_invalid` too.

The golden file pins every reason and the order between each adjacent pair of reasons (one vector with both faults). It
also pins the boundaries: exactly at `issued_at` and `expires_at`, lifetime and calls equal to the ceiling's, and a child
ending with its parent. It holds the refusal codes of `check_mint`, `check_narrow`, `may_revoke` and `may_approve`.

## Money

`is_money_action(name)` is true when the name:
- holds a money word or word stem anywhere (`MONEY_TOKENS`):
  - billing, capture, cashback, charge, compensat, credit, disburse, funds, giftcard, goodwill, make_whole, payment,
    payout, rebate, refund, reimburs, remit, settle, transfer, voucher;
  - adjust_balance, award, balance_adjust, cashout, coupon, deposit, discount, indemn, make_good, money, paid, payback,
    refnd, reimb, repay, restitut, top_up, waive, write_off;
  - in other languages: dedommag, devoluc, erstattung, pagament, pagar, paiement, reembols, reintegr, rembours, rimbors,
    verguet, vergut, zahlung;
- has a money segment (`MONEY_SEGMENTS`: cash, pay, wire);
- or matches a `MONEY_MOVEMENT` pattern.

Words are matched with case, width, accents and every separator dropped: `make-whole`, `MakeWhole` and `make_whole` are
one spelling, and `Rückzahlung` is `ruckzahlung`. They are matched again with the digits 0, 1, 3, 4, 5 and 7 read as
the letters they stand in for (`r3fund`). A camel-case boundary separates segments (`orders.sendPay`). A name that is
not text counts as money. A ceiling or a grant that includes such an action is refused when it is built, and
`evaluate_delegation` refuses the action as `forbidden`. If a name is refused but moves no money, rename it; it is never
allowed as it is.

This list is a deny-list, so it is defence in depth and never complete. A conforming runtime admits a customer
delegation only for an explicit allow-list of actions that it names itself (a closed vocabulary). The money rule only
refuses; it never adds an action.

## Identifiers

Every id is checked as a whole value (`fullmatch`): a trailing newline or any other character outside the allowed set is
refused. The same fix applies to `runtime_contracts.integration` identifiers.

## Versioning

Every record carries its version string. `ceiling_from_record`, `grant_from_record` and `revocation_from_record` read a
stored record back. They accept only the versions in `SUPPORTED_VERSIONS` and refuse any other with
`unsupported_version`; the golden file holds a vector for it. A field is added only in a new version.
