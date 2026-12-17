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
| `DelegationCeiling` | `delegation-ceiling/v1` | The most a tenant lets any customer delegation cover: explicit actions, maximum lifetime and calls, accepted consent methods. Set by a person of the tenant. Always forbids `MONEY_MOVEMENT` (`billing.*`, `payments.*`, `*.refund*`, `*.payout*`, `*.transfer*`, `*.charge.create*`). |
| `DelegationGrant` | `delegation-grant/v1` | One customer's delegation to one agent: explicit actions, resources (always `customer_ref` = the customer; other arguments such as `order_id` with explicit values), call limit, expiry, an optional cap on the amount a request may ask for, the ceiling it narrows (pinned by digest), the parent grant when it narrows one, and the customer's consent. |
| `ConsentEvidence` | part of the grant | `method` (`customer_session`, `signed_link`, `support_verified`), `consented_by` (= the customer), `consented_at`, `evidence_ref`, and for `support_verified` the person of the tenant who verified the customer (`witnessed_by`: never an agent, never the customer). |
| `DelegationRevocation` | `delegation-revocation/v1` | Append-only. A revoked grant never becomes valid again. |

`customer_ref` is the tenant's stable customer id. Guest (account-less) customers are not supported in v1.

## Rules

| Operation | Allowed | Refused (code) |
|---|---|---|
| Set a ceiling | a person of the tenant | an agent (`set_by_agent`) |
| Mint a grant (`check_mint`) | asked for by the customer it is for, consent from that customer, inside the ceiling | an agent (`mint_by_agent`), anyone else (`mint_not_by_subject`), a consent method the tenant disabled (`consent_method_disabled`), outside the ceiling (`action_not_in_ceiling`, `forbidden_action`, `lifetime_exceeds_ceiling`, `calls_exceed_ceiling`, `ceiling_changed`) |
| Narrow (`check_narrow`) | the customer or the agent holding the grant; the result no wider in any respect | anyone else (`narrow_not_permitted`); anything wider (`delegation_not_narrowing`) |
| Expand | nobody: a wider grant is a new mint with fresh consent | |
| Revoke (`may_revoke`) | the customer, the agent holding the grant, a person of the tenant | other agents, persons of other tenants |
| Approve what the agent asked for (`may_approve`) | a person of the tenant | any agent, the requester, the customer the agent acts for, the person who witnessed the consent |
| Certify success | an independent check (read-back, verifier) | the agent: what it submits is evidence class `agent_claim`, never verified by being submitted, never superseding authoritative evidence |

`evaluate_delegation(grant, ceiling, tenant=, action=, arguments=, now=, revoked=, ceiling_revoked=, calls_made=)` checks,
in this order, and the first failure names the reason: `revoked`, `ceiling_revoked`, `tenant_mismatch`, `ceiling_changed`,
`not_yet_valid`, `expired`, `forbidden`, `action_not_granted`, `resource_out_of_scope` (a missing argument included; a list
argument is inside only when every element is), `amount_invalid`, `amount_over_limit`, `call_limit_exceeded`, else `allowed`.

## Versioning

Every record carries its version string. A reader accepts the versions in `SUPPORTED_VERSIONS` and refuses any other.
A field is added only in a new version.
