"""Edition entitlements: which UniMem features the active license unlocks.

UniMem ships one engine in editions (open core). Community (no key) covers a full
single-agent memory: capture, recall, facts, graph, lessons, conversations,
the MCP server, the gateway, hooks, framework integrations, and the randomized
measurement loop. Paid plans add what organizations buy: fleet-wide learning,
shared team memory, compliance evidence and sovereign deployment.

Design rules, enforced by `tests/test_entitlements.py`:

* Never gate safety, privacy for individuals (forget/redact), correctness, or
  data export. A user can always take their memory out.
* Gates fail with an actionable upgrade message rather than silently degrading.
* Compiled builds trust only the license-authority key pinned at build time
  (`unimem/_vendor_key.py`). The `UNIMEM_LICENSE_PUBLIC_KEY` override exists for
  source checkouts (development and tests); honoring it in a compiled build
  would let anyone mint their own license.
* Source checkouts are internal development builds: every feature is unlocked
  unless `UNIMEM_ENFORCE_ENTITLEMENTS=1` asks for edition behavior.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

EXPECTED_DEPLOYMENT_MODE: ContextVar[str] = ContextVar("unimem_deployment_mode", default="local")

PLAN_ORDER = ("free", "team", "scale", "enterprise", "sovereign")
PLAN_RANK = {name: rank for rank, name in enumerate(PLAN_ORDER)}
EDITION_NAMES = {
    "free": "Community",
    "team": "Team",
    "scale": "Scale",
    "enterprise": "Enterprise",
    "sovereign": "Sovereign",
}
# Public 3-tier metered API packaging mapped onto the license-key plan ladder.
COMMERCIAL_TIER_MAP: dict[str, str] = {
    "developer": "free",
    "growth": "team",
    "enterprise": "enterprise",
    "pilot_12w": "enterprise",
}
COMMERCIAL_TIERS: dict[str, str] = {
    "free": "developer",
    "team": "growth",
    "scale": "growth",
    "enterprise": "enterprise",
    "sovereign": "enterprise",
}


def normalize_plan(plan: str | None) -> str:
    """Resolve commercial API tier aliases (developer/growth/pilot_12w) to canonical license plans."""
    key = (plan or "").strip().lower()
    return COMMERCIAL_TIER_MAP.get(key, key or "free")


def commercial_tier(plan: str | None) -> str:
    """Return the customer-facing metered API tier name for a canonical or aliased plan."""
    canonical = normalize_plan(plan)
    return COMMERCIAL_TIERS.get(canonical, "developer")


PRICING_URL = "https://unimem.dev/pricing"


@dataclass(frozen=True)
class Feature:
    name: str
    plan: str
    summary: str


FEATURES: dict[str, Feature] = {
    f.name: f
    for f in (
        # Team: more than one agent, robot or person sharing what was learned.
        Feature("fleet-learning", "team", "Run one experiment across many robots or edge agents and pool the result."),
        Feature("team-memory", "team", "Governed shared memory with writer trials across a team."),
        Feature("change-streams", "team", "Stream admitted changes and erasure acknowledgements downstream."),
        Feature("pooled-evidence", "team", "Pool causal evidence across tenants, sites and agents."),
        # Scale: optimization and operations for large deployments.
        Feature("adaptive-allocation", "scale", "Adaptive holdout that explores uncertain memories faster."),
        Feature("frontier-workflows", "scale", "Outcome valuation, fleet world-model and physical-AI workflows."),
        Feature("managed-residency", "scale", "Hot/warm/cold payload residency tiers."),
        Feature("value-billing", "scale", "Invoice proven value from verified proof packages."),
        # Enterprise: evidence a regulator, auditor or security team asks for.
        Feature("assurance", "enterprise", "Signed, replayable audit of memory operations."),
        Feature("incident-response", "enterprise", "Freeze memory, legal holds and incident evidence export."),
        Feature("certified-erasure", "enterprise", "Verified raw-store deletion certificates."),
        Feature("transfer-quarantine", "enterprise", "Prospective transfer quarantine and forgetting ledger."),
        Feature("lineage-audit", "enterprise", "Authenticated memory derivation audit."),
        Feature("sso", "enterprise", "SAML/OIDC single sign-on and SCIM for the Hub."),
        Feature("connectors", "enterprise", "Managed provider connectors in the Hub."),
        Feature("hub", "team", "Self-hosted multi-tenant Hub control plane."),
        # Sovereign: air-gapped, attested, cryptographically private deployments.
        Feature("attested-keys", "sovereign", "Attested key release for confidential computing."),
        Feature("zero-knowledge", "sovereign", "Zero-knowledge proofs over memory effects."),
    )
}

# CLI command -> feature. Commands not listed are Community.
COMMAND_FEATURES: dict[str, str] = {
    "fleet": "fleet-learning",
    "team": "team-memory",
    "stream": "change-streams",
    "allocate": "adaptive-allocation",
    "frontier": "frontier-workflows",
    "tier": "managed-residency",
    "bill": "value-billing",
    "assurance": "assurance",
    "incident": "incident-response",
    "erasure": "certified-erasure",
    "sentinel": "transfer-quarantine",
    "lineage": "lineage-audit",
}

# MCP tool -> feature. Agent-facing memory tools stay Community.
MCP_TOOL_FEATURES: dict[str, str] = {
    "pooled_effect": "pooled-evidence",
    "incident_timeline": "incident-response",
    "lineage_explain": "lineage-audit",
}

# Never put these behind a paywall (see module docstring).
NEVER_GATED_COMMANDS = frozenset(
    {"safety", "redact", "export", "doctor", "demo", "recall", "query", "capture", "fact", "serve", "gateway"}
)
NEVER_GATED_TOOLS = frozenset(
    {"retrieve", "capture", "safety_context", "should_ask", "conversation_forget", "explain_memory_about_me"}
)


class FeatureLocked(PermissionError):
    """A paid feature was requested without a license that covers it."""

    def __init__(self, feature: str, plan: str, reason: str = ""):
        self.feature = feature
        self.plan = plan
        edition = EDITION_NAMES.get(plan, plan)
        detail = f" ({reason})" if reason else ""
        super().__init__(
            f"'{feature}' is part of UniMem {edition}{detail}. "
            f"Activate a license with `unimem license activate <KEY>` or see {PRICING_URL}"
        )


@dataclass(frozen=True)
class Status:
    plan: str
    enforced: bool
    compiled: bool
    features: frozenset[str]
    claims: Mapping[str, Any] | None = None
    error: str = ""
    authority: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def edition(self) -> str:
        return EDITION_NAMES.get(self.plan, self.plan)

    def allows(self, feature: str) -> bool:
        return not self.enforced or feature in self.features


def is_compiled_build() -> bool:
    """True when this module runs from a compiled extension or frozen binary."""
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return True
    return not str(globals().get("__file__") or "").endswith((".py", ".pyc"))


def _env(name: str) -> str:
    from unimem.configuration import getenv

    return (getenv(name, "") or "").strip()


def enforcement_enabled() -> bool:
    if is_compiled_build():
        return True
    return _env("UNIMEM_ENFORCE_ENTITLEMENTS").lower() in {"1", "true", "yes", "on"}


def license_file_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "unimem" / "license.key"


def authority_key(env_prefix: str = "UNIMEM") -> tuple[bytes | None, str]:
    """Return `(public_key, source)` for verifying licenses in this build."""
    from unimem import _vendor_key, capabilities

    if not is_compiled_build():
        raw = _env(f"{env_prefix}_LICENSE_PUBLIC_KEY")
        if raw:
            return capabilities.parse_ed25519_public_key(raw), "environment"
    pinned = (_vendor_key.VENDOR_LICENSE_PUBLIC_KEY or "").strip()
    if pinned:
        return capabilities.parse_ed25519_public_key(pinned), "pinned"
    return None, ""


def license_token(env_prefix: str = "UNIMEM", *, include_user_file: bool = True) -> str:
    token = _env(f"{env_prefix}_LICENSE_KEY")
    if token:
        return token
    explicit = _env(f"{env_prefix}_LICENSE_FILE")
    path = explicit or (str(license_file_path()) if include_user_file and env_prefix == "UNIMEM" else "")
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read(65_537).strip()
    except FileNotFoundError:
        if not explicit:
            return ""
        raise PermissionError(f"cannot read {env_prefix}_LICENSE_FILE: {path} does not exist") from None
    except OSError as exc:
        raise PermissionError(f"cannot read license file {path}: {exc}") from exc


def features_for(plan: str, explicit: tuple[str, ...] | list[str] = ()) -> frozenset[str]:
    rank = PLAN_RANK.get(plan, -1)
    implied = {name for name, feat in FEATURES.items() if PLAN_RANK[feat.plan] <= rank}
    return frozenset(implied | set(explicit))


# Resolved editions, each with the wall-clock time (epoch seconds) it stays valid until:
# a verified license until its expiry, a refused one briefly (it may become active).
_CACHE: dict[tuple, tuple[Status, float]] = {}
_CACHE_LOCK = threading.Lock()
_REFUSAL_TTL = 60.0


def _reset_cache_after_fork() -> None:
    global _CACHE_LOCK
    _CACHE.clear()
    _CACHE_LOCK = threading.Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_cache_after_fork)


def _license_source(
    env_prefix: str = "UNIMEM", *, include_user_file: bool = True
) -> tuple[str, str, tuple[int, int, int, int] | None]:
    token = _env(f"{env_prefix}_LICENSE_KEY")
    if token:
        return token, "", None
    explicit = _env(f"{env_prefix}_LICENSE_FILE")
    path = explicit or (str(license_file_path()) if include_user_file and env_prefix == "UNIMEM" else "")
    if not path:
        return "", "", None
    try:
        st = os.stat(path)
        return "", path, (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        if not explicit:
            return "", "", None
        raise PermissionError(f"cannot read {env_prefix}_LICENSE_FILE: {path} does not exist") from None
    except OSError as exc:
        raise PermissionError(f"cannot read license file {path}: {exc}") from exc


def status(*, now: str | None = None, deployment_mode: str | None = None) -> Status:
    """Resolve the active edition. Never raises: problems are reported in `error`."""
    enforced, compiled = enforcement_enabled(), is_compiled_build()
    mode = deployment_mode or EXPECTED_DEPLOYMENT_MODE.get()
    try:
        inline_token, file_path, file_stamp = _license_source()
        key, source = authority_key()
    except (PermissionError, ValueError) as exc:
        return Status("free", enforced, compiled, features_for("free"), error=str(exc))
    cache_key = (inline_token, file_path, file_stamp, key, source, enforced, mode, now)
    if now is None:
        with _CACHE_LOCK:
            cached_entry = _CACHE.get(cache_key)
            if cached_entry is not None:
                cached, valid_until = cached_entry
                if time.time() < valid_until:
                    return cached
    try:
        token = inline_token
        if not token and file_path:
            with open(file_path, encoding="utf-8") as handle:
                token = handle.read(65_537).strip()
    except FileNotFoundError:
        token = ""
        if _env("UNIMEM_LICENSE_FILE"):
            return Status(
                "free",
                enforced,
                compiled,
                features_for("free"),
                error=f"cannot read UNIMEM_LICENSE_FILE: {file_path} does not exist",
            )
    except OSError as exc:
        return Status(
            "free",
            enforced,
            compiled,
            features_for("free"),
            error=f"cannot read license file {file_path}: {exc}",
        )
    result = Status("free", enforced, compiled, features_for("free"), authority=source)
    if token:
        if key is None:
            result = Status(
                "free",
                enforced,
                compiled,
                features_for("free"),
                error="this build has no pinned license authority; paid features are unavailable",
            )
        else:
            from unimem import capabilities

            try:
                claims = capabilities.verify_commercial_license(token, public_key=key, now=now, deployment_mode=mode)
            except (PermissionError, ValueError, ImportError) as exc:
                message = str(exc)
                if isinstance(exc, ImportError):
                    message = "license verification needs `pip install 'unimem[security]'`"
                result = Status("free", enforced, compiled, features_for("free"), error=message, authority=source)
            else:
                plan = claims["plan"]
                result = Status(
                    plan,
                    enforced,
                    compiled,
                    features_for(plan, claims.get("features", ())),
                    claims=claims,
                    authority=source,
                )
    if now is None:
        if result.claims:
            from unimem import capabilities

            valid_until = capabilities.moment(result.claims["expires_at"]).timestamp()
        else:
            valid_until = time.time() + _REFUSAL_TTL if token else float("inf")
        with _CACHE_LOCK:
            _CACHE.clear()
            _CACHE[cache_key] = (result, valid_until)
    return result


def assert_agent_quota(active_count: int) -> None:
    """Enforce the license's max_agents cap when entitlements enforcement is active."""
    current = status()
    if not current.enforced or not current.claims:
        return
    limit = current.claims.get("max_agents")
    if isinstance(limit, int) and limit != -1 and active_count >= limit:
        raise PermissionError(f"UniMem commercial license permits at most {limit} active agents")


def require(feature: str) -> Status:
    """Raise `FeatureLocked` unless the active license covers `feature`."""
    info = FEATURES.get(feature)
    if info is None:
        raise KeyError(f"unknown UniMem feature {feature!r}")
    current = status()
    if not current.allows(feature):
        raise FeatureLocked(feature, info.plan, current.error)
    return current


def check_command(command: str) -> None:
    feature = COMMAND_FEATURES.get((command or "").replace("_", "-")) or COMMAND_FEATURES.get(command or "")
    if feature:
        require(feature)


def tool_feature(tool: str) -> str | None:
    return MCP_TOOL_FEATURES.get(tool)


def describe(current: Status | None = None) -> dict[str, Any]:
    current = current or status()
    claims = dict(current.claims or {})
    return {
        "edition": current.edition,
        "plan": current.plan,
        "commercial_tier": commercial_tier(current.plan),
        "enforced": current.enforced,
        "build": "compiled" if current.compiled else "source",
        "license_id": claims.get("license_id"),
        "org_id": claims.get("org_id"),
        "expires_at": claims.get("expires_at"),
        "max_agents": claims.get("max_agents"),
        "error": current.error or None,
        "features": {
            name: {"plan": feat.plan, "unlocked": current.allows(name), "summary": feat.summary}
            for name, feat in sorted(FEATURES.items(), key=lambda item: (PLAN_RANK[item[1].plan], item[0]))
        },
        "pricing": PRICING_URL,
    }
