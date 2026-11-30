"""``ConnectivityBinding`` — which provider, in which mode, with whose credential, a capability is bound to.

``mode`` is one of three values and none is privileged, preferred, defaulted or required: a workflow names a
capability, and a binding says how that capability is reached. ``managed`` is just a value (a third party operates
the connection and may meter it); ``direct`` is a customer's own account with the provider; ``self_hosted`` is a
service the customer or their operator runs.

What a binding is for: grants, idempotency keys, consent provenance and receipts refer to ``binding_id`` rather than to
a provider string or an environment variable. ``authority_fingerprint`` hashes every field whose change must
require a fresh authorization (tenant, provider, mode, credential reference, credential holder, environment,
base URL, metering terms). A different fingerprint is a different connection: nothing granted to the old one carries over, and
no credential is ever moved between bindings by this contract (it only holds a *reference*, never a secret).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ..canonical import content_hash
from ._common import IntegrationContractError, require_ident, require_text

CONNECTIVITY_CONTRACT_VERSION = "connectivity-binding/v1"


class ConnectivityMode(str, Enum):
    DIRECT = "direct"
    SELF_HOSTED = "self_hosted"
    MANAGED = "managed"


class HolderKind(str, Enum):
    """Whose credential it is. Recorded so an audit can say who could act through the binding."""
    CUSTOMER = "customer"            # the tenant's own account, key or OAuth app
    OPERATOR = "operator"            # whoever runs the self-hosted service for the tenant
    MANAGED_SERVICE = "managed_service"  # a third party that operates the connection on the tenant's behalf


class Environment(str, Enum):
    SANDBOX = "sandbox"
    PRODUCTION = "production"


_URL_USERINFO = re.compile(r"^[a-z][a-z0-9+.\-]*://[^/?#]*@", re.IGNORECASE)


@dataclass(frozen=True)
class ConnectivityBinding:
    binding_id: str
    tenant: str
    provider: str
    mode: ConnectivityMode
    credential_ref: str              # a reference (secret-store path, env-var name); never the secret
    holder_kind: HolderKind
    holder_id: str                   # identity of whoever holds the credential
    environment: Environment = Environment.PRODUCTION
    base_url: str = ""               # non-secret endpoint; empty means the provider's default
    cost_model_ref: str = ""         # optional pointer to the metering terms when someone meters this connection

    def __post_init__(self) -> None:
        require_ident(self.binding_id, what="binding_id")
        require_ident(self.tenant, what="tenant")
        require_ident(self.provider, what="provider")
        if not isinstance(self.mode, ConnectivityMode):
            raise IntegrationContractError("mode must be a ConnectivityMode")
        if not isinstance(self.holder_kind, HolderKind) or not isinstance(self.environment, Environment):
            raise IntegrationContractError("holder_kind and environment must be enum values")
        require_ident(self.credential_ref, what="credential_ref")
        require_text(self.holder_id, what="holder_id")
        if self.base_url and _URL_USERINFO.match(self.base_url):
            raise IntegrationContractError("base_url must not carry credentials (user:password@host)")

    def authority_scope(self) -> dict[str, Any]:
        """The fields a grant is bound to. ``binding_id`` is included: a new id is a new connection."""
        return {
            "version": CONNECTIVITY_CONTRACT_VERSION,
            "binding_id": self.binding_id, "tenant": self.tenant, "provider": self.provider,
            "mode": self.mode.value, "credential_ref": self.credential_ref,
            "holder_kind": self.holder_kind.value, "holder_id": self.holder_id,
            "environment": self.environment.value, "base_url": self.base_url,
            "cost_model_ref": self.cost_model_ref,
        }

    def authority_fingerprint(self) -> str:
        return content_hash(self.authority_scope())

    def canonical_form(self) -> dict[str, Any]:
        return self.authority_scope()

    @property
    def content_hash(self) -> str:
        return content_hash(self.canonical_form())


def requires_reauthorization(previous: ConnectivityBinding, current: ConnectivityBinding) -> bool:
    """True when anything granted against ``previous`` may not be assumed to hold for ``current``."""
    return previous.authority_fingerprint() != current.authority_fingerprint()
