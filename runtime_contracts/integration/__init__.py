"""Integration-foundation contracts (opt-in: ``import runtime_contracts.integration``).

Four records that business integrations share, independent of which provider or connectivity mode is in use:

* :class:`ConsentRecord` — append-only, purpose- and channel-specific, revocable consent, never inferred.
* :class:`ConnectivityBinding` — provider + mode (``direct`` | ``self_hosted`` | ``managed``) + credential
  reference + who holds it. No mode is privileged.
* :class:`ProviderPolicy` — window, template classes, quotas, cost, supported operations, sandbox/production,
  and the data-use class of each kind of derived data (learning and training excluded by default).
* :class:`StandingGrantTerms` — operations, spend limit, expiry, bound to a binding's authority fingerprint.

Additive: ``runtime_contracts.__all__`` and every existing golden file are unchanged.
"""
from ._common import IntegrationContractError
from .connectivity import (
    CONNECTIVITY_CONTRACT_VERSION, ConnectivityBinding, ConnectivityMode, Environment, HolderKind,
    requires_reauthorization,
)
from .consent import (
    CONSENT_CONTRACT_VERSION, ConsentDecision, ConsentReason, ConsentRecord, ConsentState, consent_decision,
    normalize_subject,
)
from .provider_policy import (
    PROVIDER_POLICY_CONTRACT_VERSION, CostModel, DataClass, DataUsePolicy, MeteredBy, OutsideWindow,
    ProviderPolicy, QuotaRule, QuotaScope, TemplateClassRule, WindowRule, default_data_use, select_policy,
)
from .standing_grant import (
    STANDING_GRANT_CONTRACT_VERSION, GrantDecision, GrantReason, StandingGrantTerms, evaluate_grant,
)

__all__ = [
    "IntegrationContractError",
    "CONNECTIVITY_CONTRACT_VERSION", "ConnectivityBinding", "ConnectivityMode", "Environment", "HolderKind",
    "requires_reauthorization",
    "CONSENT_CONTRACT_VERSION", "ConsentDecision", "ConsentReason", "ConsentRecord", "ConsentState",
    "consent_decision", "normalize_subject",
    "PROVIDER_POLICY_CONTRACT_VERSION", "CostModel", "DataClass", "DataUsePolicy", "MeteredBy", "OutsideWindow",
    "ProviderPolicy", "QuotaRule", "QuotaScope", "TemplateClassRule", "WindowRule", "default_data_use",
    "select_policy",
    "STANDING_GRANT_CONTRACT_VERSION", "GrantDecision", "GrantReason", "StandingGrantTerms", "evaluate_grant",
]
