"""Edition gating: Community stays free, paid features need a license from the pinned authority."""

from __future__ import annotations

import argparse
import os
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("cryptography")

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat  # noqa: E402

from unimem import _vendor_key, capabilities, cli, entitlements  # noqa: E402


def _keypair() -> tuple[bytes, bytes]:
    priv = Ed25519PrivateKey.generate()
    return (
        priv.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()),
        priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw),
    )


def _license(
    priv: bytes,
    plan: str = "team",
    features: tuple[str, ...] = (),
    days: int = 30,
    deployment_modes: tuple[str, ...] = ("local",),
) -> str:
    now = datetime.now(timezone.utc)
    return capabilities.issue_commercial_license(
        private_key=priv,
        org_id="acme",
        plan=plan,
        deployment_modes=list(deployment_modes),
        max_agents=25,
        features=list(features),
        issued_at=(now - timedelta(days=1)).isoformat(),
        expires_at=(now + timedelta(days=days)).isoformat(),
        license_id="lic-1",
    )


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for name in (
        "UNIMEM_LICENSE_KEY",
        "UNIMEM_LICENSE_FILE",
        "UNIMEM_LICENSE_PUBLIC_KEY",
        "UNIMEM_ENFORCE_ENTITLEMENTS",
        "UNIMEM_COMMERCIAL_LICENSE_REQUIRED",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(_vendor_key, "VENDOR_LICENSE_PUBLIC_KEY", "")
    entitlements._CACHE.clear()
    yield
    entitlements._CACHE.clear()


def test_source_checkout_unlocks_everything_unless_enforcement_requested(monkeypatch):
    assert not entitlements.is_compiled_build()
    entitlements.require("fleet-learning")
    monkeypatch.setenv("UNIMEM_ENFORCE_ENTITLEMENTS", "1")
    with pytest.raises(entitlements.FeatureLocked, match="UniMem Team"):
        entitlements.require("fleet-learning")


def test_plan_implies_lower_tier_features_and_explicit_add_ons(monkeypatch):
    priv, pub = _keypair()
    monkeypatch.setenv("UNIMEM_ENFORCE_ENTITLEMENTS", "1")
    monkeypatch.setenv("UNIMEM_LICENSE_PUBLIC_KEY", pub.hex())
    monkeypatch.setenv("UNIMEM_LICENSE_KEY", _license(priv, "team", features=("assurance",)))
    current = entitlements.status()
    assert current.plan == "team" and current.edition == "Team"
    entitlements.require("fleet-learning")
    entitlements.require("assurance")  # add-on beyond the plan
    with pytest.raises(entitlements.FeatureLocked, match="Enterprise"):
        entitlements.require("incident-response")
    assert (
        entitlements.features_for("enterprise")
        >= entitlements.features_for("scale")
        >= entitlements.features_for("team")
    )


def test_compiled_build_ignores_environment_key_so_licenses_cannot_be_self_signed(monkeypatch):
    attacker_priv, attacker_pub = _keypair()
    vendor_priv, vendor_pub = _keypair()
    monkeypatch.setattr(entitlements, "is_compiled_build", lambda: True)
    monkeypatch.setenv("UNIMEM_LICENSE_PUBLIC_KEY", attacker_pub.hex())
    monkeypatch.setenv("UNIMEM_LICENSE_KEY", _license(attacker_priv, "sovereign"))
    current = entitlements.status()
    assert current.enforced and current.plan == "free"
    assert "no pinned license authority" in current.error
    with pytest.raises(entitlements.FeatureLocked):
        entitlements.require("fleet-learning")
    with pytest.raises(PermissionError, match="no pinned"):
        capabilities.enforce_commercial_license(env_prefix="UNIMEM")

    monkeypatch.setattr(_vendor_key, "VENDOR_LICENSE_PUBLIC_KEY", vendor_pub.hex())
    entitlements._CACHE.clear()
    assert entitlements.status().plan == "free"  # attacker key rejected by the pinned authority
    monkeypatch.setenv("UNIMEM_LICENSE_KEY", _license(vendor_priv, "enterprise"))
    assert entitlements.require("incident-response").plan == "enterprise"
    assert capabilities.enforce_commercial_license(env_prefix="UNIMEM")["org_id"] == "acme"


def test_expired_license_falls_back_to_community_with_reason(monkeypatch):
    priv, pub = _keypair()
    monkeypatch.setenv("UNIMEM_ENFORCE_ENTITLEMENTS", "1")
    monkeypatch.setenv("UNIMEM_LICENSE_PUBLIC_KEY", pub.hex())
    monkeypatch.setenv("UNIMEM_LICENSE_KEY", _license(priv, "team"))
    later = (datetime.now(timezone.utc) + timedelta(days=60)).isoformat()
    current = entitlements.status(now=later)
    assert current.plan == "free" and "expired" in current.error


def test_cli_refuses_paid_command_with_upgrade_message(monkeypatch, capsys):
    monkeypatch.setenv("UNIMEM_ENFORCE_ENTITLEMENTS", "1")
    called = []
    args = argparse.Namespace(command="incident", func=lambda a: called.append(a) or 0, dest=None)
    with pytest.raises(entitlements.FeatureLocked):
        cli._configured_call(args)
    assert not called
    args.command = "recall"
    cli._configured_call(args)
    assert called


def test_activate_saves_verified_key_and_status_reports_it(monkeypatch, capsys):
    priv, pub = _keypair()
    monkeypatch.setenv("UNIMEM_ENFORCE_ENTITLEMENTS", "1")
    monkeypatch.setenv("UNIMEM_LICENSE_PUBLIC_KEY", pub.hex())
    assert cli.main(["license", "activate", "not-a-license"]) == 1
    assert not entitlements.license_file_path().exists()
    assert cli.main(["license", "activate", _license(priv, "scale")]) == 0
    if os.name == "posix":
        assert entitlements.license_file_path().stat().st_mode & 0o077 == 0
    elif os.name == "nt":
        from unimem import windows_acl

        sid = windows_acl.current_user_sid()
        entries = windows_acl.file_dacl(entitlements.license_file_path())
        assert windows_acl.file_owner_sid(entitlements.license_file_path()) == sid
        assert len(entries) == 1 and entries[0][0] == 0 and entries[0][2] == sid
    entitlements._CACHE.clear()
    assert entitlements.status().plan == "scale"
    assert cli.main(["license", "status"]) == 0
    assert "UniMem Scale" in capsys.readouterr().out
    assert cli.main(["license", "deactivate"]) == 0
    entitlements._CACHE.clear()
    assert entitlements.status().plan == "free"


def test_activate_applies_private_acl_before_license_bytes(monkeypatch):
    from unimem import windows_acl

    priv, pub = _keypair()
    monkeypatch.setenv("UNIMEM_LICENSE_PUBLIC_KEY", pub.hex())
    original = windows_acl.make_owner_only
    sizes = []

    def spy(path):
        sizes.append(os.path.getsize(path))
        return original(path)

    monkeypatch.setattr(windows_acl, "make_owner_only", spy)
    assert cli.main(["license", "activate", _license(priv, "scale")]) == 0
    assert sizes == [0]


def test_gates_never_cover_safety_privacy_or_export():
    gated_commands = set(entitlements.COMMAND_FEATURES)
    assert not gated_commands & entitlements.NEVER_GATED_COMMANDS
    assert not set(entitlements.MCP_TOOL_FEATURES) & entitlements.NEVER_GATED_TOOLS
    assert set(entitlements.COMMAND_FEATURES.values()) <= set(entitlements.FEATURES)
    assert set(entitlements.MCP_TOOL_FEATURES.values()) <= set(entitlements.FEATURES)
    assert gated_commands <= set(cli._COMMANDS)
    assert {f.plan for f in entitlements.FEATURES.values()} <= set(entitlements.PLAN_ORDER) - {"free"}
    assert set(entitlements.PLAN_ORDER) == set(capabilities.COMMERCIAL_PLANS)


def test_mcp_paid_tool_returns_structured_upgrade_error(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    from tests.test_mcp_server import call
    from unimem.mcp_server import build_server

    monkeypatch.setenv("UNIMEM_ENFORCE_ENTITLEMENTS", "1")
    server = build_server(str(tmp_path))
    result = call(server, "lineage_explain", id="item")
    assert result["ok"] is False
    assert result["code"] == "upgrade_required" and result["plan"] == "enterprise"
    assert call(server, "store_status").get("code") != "upgrade_required"


def test_compiled_hub_refuses_to_start_without_a_license(monkeypatch):
    licensing = pytest.importorskip("hub.licensing")
    vendor_priv, vendor_pub = _keypair()
    for name in ("HUB_LICENSE_KEY", "HUB_LICENSE_FILE", "HUB_LICENSE_PUBLIC_KEY", "HUB_COMMERCIAL_LICENSE_REQUIRED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HUB_DEPLOYMENT_MODE", "onprem")
    config = argparse.Namespace(sso_enabled=False, oidc_issuer="", connectors_enabled=False)
    assert licensing.enforce_hub_license(config) is None  # source checkout: development runs unlicensed

    monkeypatch.setattr(entitlements, "is_compiled_build", lambda: True)
    monkeypatch.setattr(_vendor_key, "VENDOR_LICENSE_PUBLIC_KEY", vendor_pub.hex())
    with pytest.raises(PermissionError, match="HUB_LICENSE_KEY"):
        licensing.enforce_hub_license(config)
    monkeypatch.setenv("HUB_LICENSE_KEY", _license(vendor_priv, "team", deployment_modes=("onprem",)))
    assert licensing.enforce_hub_license(config)["plan"] == "team"  # Team plan implies the hub feature
    monkeypatch.setenv("HUB_DEPLOYMENT_MODE", "local")
    with pytest.raises(PermissionError, match="Hub license mode"):
        licensing.enforce_hub_license(config)
    monkeypatch.setenv("HUB_DEPLOYMENT_MODE", "saas")
    with pytest.raises(PermissionError, match="does not permit mode"):
        licensing.enforce_hub_license(config)


def test_status_cache_is_thread_safe():
    from concurrent.futures import ThreadPoolExecutor

    entitlements._CACHE.clear()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: entitlements.status(), range(64)))
    assert all(res.plan == results[0].plan for res in results)


def test_frontier_protocol_imports_without_memory_authority_cycle():
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, unimem.frontier_protocol; assert 'unimem.memory_authority' not in sys.modules",
        ],
        check=True,
    )
