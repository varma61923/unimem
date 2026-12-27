"""Verify commercial Hub deployment licenses at startup and during runtime requests."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from unimem import capabilities, entitlements
from unimem.configuration import getenv

HUB_DEPLOYMENT_MODES = frozenset({"onprem", "saas", "sovereign-airgapped"})


class HubLicenseState:
    """Live runtime license state for a running Hub process, re-checked across expiry."""

    def __init__(self, config: Any, claims: dict[str, Any] | None, *, features: list[str], mode: str, require: bool):
        self._config = config
        self.claims = dict(claims) if claims is not None else None
        self.features = list(features)
        self.mode = mode
        self.require = require
        self._expires_at = capabilities.moment(claims["expires_at"]) if claims is not None else None

    @property
    def max_agents(self) -> int | None:
        if self.claims is None:
            return None
        value = self.claims.get("max_agents")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def ensure_active(self, *, now: datetime | None = None) -> dict[str, Any] | None:
        """Verify license has not expired at runtime; reload updated credentials if rotated."""
        if self.claims is None and not self.require:
            return None
        current_time = now or datetime.now(timezone.utc)
        if self._expires_at is not None and current_time < self._expires_at:
            return self.claims
        fresh = capabilities.enforce_commercial_license(
            env_prefix="HUB",
            deployment_mode=self.mode,
            required_features=self.features,
            now=current_time.isoformat(),
            require=self.require,
        )
        self.claims = dict(fresh) if fresh is not None else None
        self._expires_at = capabilities.moment(fresh["expires_at"]) if fresh is not None else None
        return self.claims


_ACTIVE_LICENSE: ContextVar[HubLicenseState | None] = ContextVar("hub_active_license", default=None)


@contextmanager
def using(state: HubLicenseState | None) -> Iterator[None]:
    token = _ACTIVE_LICENSE.set(state)
    try:
        yield
    finally:
        _ACTIVE_LICENSE.reset(token)


def effective_max_agents(plan_limit: int) -> int:
    """Enforce license max_agents as a hard ceiling above the org's plan tier."""
    state = _ACTIVE_LICENSE.get()
    cap = state.max_agents if state is not None else None
    if cap is None or cap == -1:
        return plan_limit
    if plan_limit == -1:
        return cap
    return min(plan_limit, cap)


def tier_capabilities(plan: str | None) -> dict[str, bool]:
    """Return capability boundaries for developer, growth, and enterprise Hub tiers."""
    tier = entitlements.commercial_tier(plan)
    is_growth_plus = tier in ("growth", "enterprise")
    is_enterprise = tier == "enterprise"
    return {
        "local_core": True,
        "holdout_testing": True,
        "auto_withdrawal": True,
        "managed_hub": is_growth_plus,
        "shared_team_memory": is_growth_plus,
        "sso_oidc_scim": is_enterprise,
        "kms_envelope_encryption": is_enterprise,
        "long_term_audit_export": is_enterprise,
        "managed_connectors": is_enterprise,
        "enterprise_sla": is_enterprise,
    }


def _hub_features(config: Any) -> list[str]:
    features: list[str] = ["hub"]
    if (
        getattr(config, "sso_enabled", False)
        or getattr(config, "scim_enabled", False)
        or getattr(config, "oidc_issuer", "")
    ):
        features.append("sso")
    if getattr(config, "connectors_enabled", False):
        features.append("connectors")
    return features


def _hub_mode(config: Any) -> str:
    configured = getattr(config, "deployment_mode", None)
    raw = configured if isinstance(configured, str) and configured else (getenv("HUB_DEPLOYMENT_MODE", "") or "")
    mode = raw.strip() or "onprem"
    if mode not in HUB_DEPLOYMENT_MODES:
        raise PermissionError(f"UniMem Hub license mode must be one of {sorted(HUB_DEPLOYMENT_MODES)}, got {mode!r}")
    return mode


def enforce_hub_license(config: Any) -> dict[str, Any] | None:
    features = _hub_features(config)
    mode = _hub_mode(config)
    return capabilities.enforce_commercial_license(
        env_prefix="HUB",
        deployment_mode=mode,
        required_features=features,
        require=entitlements.is_compiled_build(),
    )


def activate_hub_license(config: Any) -> HubLicenseState:
    features = _hub_features(config)
    mode = _hub_mode(config)
    require = entitlements.is_compiled_build()
    claims = capabilities.enforce_commercial_license(
        env_prefix="HUB",
        deployment_mode=mode,
        required_features=features,
        require=require,
    )
    return HubLicenseState(config, claims, features=features, mode=mode, require=require)
