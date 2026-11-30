"""``ProviderPolicy`` — what a provider permits, costs, and allows us to do with its data.

A policy is **data**, not code: a window rule, template classes, quotas, a cost model, the operations a provider
supports, whether it is a sandbox or production route, and a data-use class for each kind of derived artefact.
The enforcement lives in the runtime that loads the table (before approval and again before the send); this
contract fixes the vocabulary and the invariants every table must satisfy so two runtimes read it the same way.

Connectivity-mode neutrality: ``mode`` is optional. A policy with no mode describes the provider's own rules and
applies to every mode; a policy with a mode adds that mode's limits and fees (the same WhatsApp rules apply
whether the account is direct or managed; a managed connection can add its operator's limits). A lookup prefers
the exact-mode policy and falls back to the mode-less one. No mode is the default.

Data use. Six data classes cover what a runtime derives from provider traffic. Every policy states a class for
each. **Training and learning are excluded by default** (``default_data_use``). For a ``restricted`` provider
(one whose terms limit use of platform data, such as the WhatsApp Business terms on training AI systems) a
policy may never allow training; it may allow runtime learning only with an explicit ``learning_basis`` that
points at the decision that allowed it. Never allowing is a refusal at construction, not a warning.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, Optional, Tuple

from ..canonical import content_hash
from ._common import IntegrationContractError, no_wildcard, require_ident, require_minor
from .connectivity import ConnectivityMode, Environment

PROVIDER_POLICY_CONTRACT_VERSION = "provider-policy/v1"


class DataClass(str, Enum):
    RAW_MESSAGES = "raw_messages"
    DERIVED_RELATIONSHIPS = "derived_relationships"
    EMBEDDINGS = "embeddings"
    CACHES = "caches"
    EXECUTION_TRACES = "execution_traces"
    RUNTIME_LEARNING = "runtime_learning"


class OutsideWindow(str, Enum):
    TEMPLATE_ONLY = "template_only"  # outside the window only an approved template may be sent
    REFUSED = "refused"              # outside the window nothing may be sent
    FREE_FORM = "free_form"          # no window restriction


class QuotaScope(str, Enum):
    CREDENTIAL = "credential"        # per credential / binding
    RECIPIENT = "recipient"          # per recipient
    PROVIDER = "provider"            # across the provider for the tenant


class MeteredBy(str, Enum):
    NONE = "none"                    # no per-call fee from anyone
    PROVIDER = "provider"            # the provider bills the account holder
    MANAGED_SERVICE = "managed_service"  # the operator of a managed connection bills


@dataclass(frozen=True)
class WindowRule:
    window_hours: int                # e.g. 24: free-form replies only within this many hours of the last inbound message
    outside_window: OutsideWindow = OutsideWindow.TEMPLATE_ONLY
    opt_in_required: bool = True

    def __post_init__(self) -> None:
        if isinstance(self.window_hours, bool) or not isinstance(self.window_hours, int) or self.window_hours <= 0:
            raise IntegrationContractError("window_hours must be a positive integer")

    def canonical_form(self) -> dict[str, Any]:
        return {"window_hours": self.window_hours, "outside_window": self.outside_window.value,
                "opt_in_required": self.opt_in_required}


@dataclass(frozen=True)
class TemplateClassRule:
    name: str                        # "marketing", "utility", "authentication", "service", ...
    cost_minor: int = 0              # per delivered message, in the policy's currency minor units

    def __post_init__(self) -> None:
        no_wildcard(require_ident(self.name, what="template class"), what="template class")
        require_minor(self.cost_minor, what="template class cost_minor")

    def canonical_form(self) -> dict[str, Any]:
        return {"name": self.name, "cost_minor": self.cost_minor}


@dataclass(frozen=True)
class QuotaRule:
    name: str
    limit: int
    period_seconds: int
    scope: QuotaScope = QuotaScope.CREDENTIAL
    operation: str = ""              # empty: counts every send operation of the provider

    def __post_init__(self) -> None:
        require_ident(self.name, what="quota name")
        for what, v in (("limit", self.limit), ("period_seconds", self.period_seconds)):
            if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
                raise IntegrationContractError(f"quota {what} must be a positive integer")

    def canonical_form(self) -> dict[str, Any]:
        return {"name": self.name, "limit": self.limit, "period_seconds": self.period_seconds,
                "scope": self.scope.value, "operation": self.operation}


@dataclass(frozen=True)
class CostModel:
    currency: str = "USD"
    metered_by: MeteredBy = MeteredBy.NONE
    default_cost_minor: int = 0      # per send when a template class does not set its own

    def __post_init__(self) -> None:
        if not (isinstance(self.currency, str) and len(self.currency) == 3 and self.currency.isalpha() and self.currency.isupper()):
            raise IntegrationContractError("currency must be a three-letter upper-case code")
        require_minor(self.default_cost_minor, what="default_cost_minor")

    def canonical_form(self) -> dict[str, Any]:
        return {"currency": self.currency, "metered_by": self.metered_by.value,
                "default_cost_minor": self.default_cost_minor}


@dataclass(frozen=True)
class DataUsePolicy:
    data_class: DataClass
    retention_days: Optional[int] = None   # None: no provider-imposed limit (the tenant's retention policy governs); 0: do not retain
    learning_allowed: bool = False         # may feed runtime learning (selection, ranking, memory)
    training_allowed: bool = False         # may train or fine-tune a model
    learning_basis: str = ""               # pointer to the decision that allowed learning; required when learning_allowed

    def __post_init__(self) -> None:
        if not isinstance(self.data_class, DataClass):
            raise IntegrationContractError("data_class must be a DataClass")
        if self.retention_days is not None:
            require_minor(self.retention_days, what="retention_days")
        if self.learning_allowed and not self.learning_basis.strip():
            raise IntegrationContractError("learning_allowed needs a learning_basis: the decision that allowed it")
        if self.training_allowed and not self.learning_allowed:
            raise IntegrationContractError("training_allowed implies learning_allowed")

    def canonical_form(self) -> dict[str, Any]:
        return {"data_class": self.data_class.value, "retention_days": self.retention_days,
                "learning_allowed": self.learning_allowed, "training_allowed": self.training_allowed,
                "learning_basis": self.learning_basis}


def default_data_use() -> Tuple[DataUsePolicy, ...]:
    """The default for every provider: all six classes kept under the tenant's retention policy, none usable for
    learning or training. A policy has to say otherwise explicitly; a restricted provider may say so only for learning."""
    return tuple(DataUsePolicy(c) for c in DataClass)


@dataclass(frozen=True)
class ProviderPolicy:
    provider: str
    policy_version: str
    supported_operations: Tuple[str, ...]
    environments: Tuple[Environment, ...] = (Environment.SANDBOX, Environment.PRODUCTION)
    mode: Optional[ConnectivityMode] = None
    restricted: bool = False         # the provider's terms limit how platform data may be used
    window: Optional[WindowRule] = None
    template_classes: Tuple[TemplateClassRule, ...] = ()
    quotas: Tuple[QuotaRule, ...] = ()
    cost: CostModel = CostModel()
    data_use: Tuple[DataUsePolicy, ...] = default_data_use()
    terms_ref: str = ""              # where the provider's terms are cited (documentation, not a secret)

    def __post_init__(self) -> None:
        require_ident(self.provider, what="provider")
        require_ident(self.policy_version, what="policy_version")
        if self.mode is not None and not isinstance(self.mode, ConnectivityMode):
            raise IntegrationContractError("mode must be a ConnectivityMode or None")
        ops = tuple(sorted(set(self.supported_operations)))
        for o in ops:
            no_wildcard(require_ident(o, what="operation"), what="operation")
        object.__setattr__(self, "supported_operations", ops)
        envs = tuple(sorted(set(self.environments), key=lambda e: e.value))
        if not envs:
            raise IntegrationContractError("a policy must name at least one environment")
        object.__setattr__(self, "environments", envs)
        object.__setattr__(self, "template_classes", tuple(sorted(self.template_classes, key=lambda t: t.name)))
        object.__setattr__(self, "quotas", tuple(sorted(self.quotas, key=lambda q: q.name)))
        if len({t.name for t in self.template_classes}) != len(self.template_classes):
            raise IntegrationContractError("duplicate template class")
        if len({q.name for q in self.quotas}) != len(self.quotas):
            raise IntegrationContractError("duplicate quota name")
        du = tuple(sorted(self.data_use, key=lambda d: d.data_class.value))
        if [d.data_class for d in du] != sorted(DataClass, key=lambda c: c.value):
            raise IntegrationContractError("data_use must state exactly one policy for each of the six data classes")
        object.__setattr__(self, "data_use", du)
        if self.restricted and any(d.training_allowed for d in du):
            raise IntegrationContractError("a restricted provider's data may never be used for training")

    def data_use_for(self, data_class: DataClass) -> DataUsePolicy:
        return next(d for d in self.data_use if d.data_class is data_class)

    def supports(self, operation: str) -> bool:
        return operation in self.supported_operations

    def canonical_form(self) -> dict[str, Any]:
        return {
            "version": PROVIDER_POLICY_CONTRACT_VERSION,
            "provider": self.provider, "policy_version": self.policy_version,
            "mode": self.mode.value if self.mode else None,
            "environments": [e.value for e in self.environments], "restricted": self.restricted,
            "supported_operations": list(self.supported_operations),
            "window": self.window.canonical_form() if self.window else None,
            "template_classes": [t.canonical_form() for t in self.template_classes],
            "quotas": [q.canonical_form() for q in self.quotas],
            "cost": self.cost.canonical_form(),
            "data_use": [d.canonical_form() for d in self.data_use],
            "terms_ref": self.terms_ref,
        }

    @property
    def content_hash(self) -> str:
        return content_hash(self.canonical_form())


def select_policy(policies: Iterable[ProviderPolicy], *, provider: str, mode: Optional[ConnectivityMode]) -> Optional[ProviderPolicy]:
    """The exact-mode policy if one exists, else the mode-less one, else None. No mode is preferred over another."""
    cands = [p for p in policies if p.provider == provider]
    for p in cands:
        if mode is not None and p.mode is mode:
            return p
    for p in cands:
        if p.mode is None:
            return p
    return None
