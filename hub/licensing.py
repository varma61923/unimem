"""Offline Ed25519 enterprise license verification for self-hosted and SaaS Hub servers."""

from __future__ import annotations

from typing import Any

from unimem import capabilities, entitlements
from unimem.configuration import getenv


def enforce_hub_license(config: Any) -> dict[str, Any] | None:
    """Validate commercial licensing for a running UniMem Hub instance.

    The Hub is a paid edition: compiled (shipped) builds refuse to start without a valid
    license from the pinned authority. Source checkouts verify only when a key is supplied
    or `HUB_COMMERCIAL_LICENSE_REQUIRED` is set, so development and tests run unlicensed.
    """
    features: list[str] = ["hub"]
    if getattr(config, "sso_enabled", False) or getattr(config, "oidc_issuer", ""):
        features.append("sso")
    if getattr(config, "connectors_enabled", False):
        features.append("connectors")
    mode = (getenv("HUB_DEPLOYMENT_MODE", "") or "").strip() or "onprem"
    return capabilities.enforce_commercial_license(
        env_prefix="HUB",
        deployment_mode=mode,
        required_features=features,
        require=entitlements.is_compiled_build(),
    )
