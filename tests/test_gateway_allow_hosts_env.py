"""The gateway command wires UNIMEM_GATEWAY_ALLOW_HOSTS into the server.

Regression coverage for the container topology defect: a gateway bound beyond
loopback refused every non-loopback Host header with no way for docker operators
to configure the allowlist through the environment — the canonical way containers
are configured.
"""

from __future__ import annotations

import argparse

import unimem.gateway
from unimem.commands import platform


def _args(tmp_path):
    return argparse.Namespace(
        dest=str(tmp_path),
        token="tok",
        rotate_token=False,
        revoke_token=False,
        token_ttl=None,
        env=None,
        protect=[],
        stdio=False,
        relaxed_durability=True,
        on_harm=None,
        allow_host=["robot-7.local"],
        allow_approval=False,
        allow_self_signup=False,
        tls_cert=None,
        tls_key=None,
        host="127.0.0.1",
        port=8899,
        print_token=False,
    )


def test_gateway_command_merges_env_allow_hosts(tmp_path, monkeypatch):
    captured = {}

    class FakeGateway:
        def __init__(self, root, **kwargs):
            captured["allowed_hosts"] = kwargs.get("allowed_hosts")
            self.allowed_hosts = frozenset(captured["allowed_hosts"] or ())

    monkeypatch.setattr(unimem.gateway, "Gateway", FakeGateway)
    monkeypatch.setattr(unimem.gateway, "merge_config", lambda root, env, protect: None)
    monkeypatch.setattr(unimem.gateway, "make_http_server", lambda *a, **k: (_ for _ in ()).throw(SystemExit(0)))
    monkeypatch.setenv("UNIMEM_GATEWAY_ALLOW_HOSTS", "host.docker.internal, Gateway.Example.com ,,")

    try:
        platform.gateway_run(_args(tmp_path))
    except SystemExit:
        pass

    hosts = captured["allowed_hosts"]
    assert "host.docker.internal" in hosts
    assert "gateway.example.com" in hosts  # case-normalized, whitespace stripped
    assert "robot-7.local" in hosts  # --allow-host flags still honored; env is additive
    assert "" not in hosts  # empty segments (trailing commas) dropped


def test_gateway_command_without_env_keeps_flag_only_behavior(tmp_path, monkeypatch):
    captured = {}

    class FakeGateway:
        def __init__(self, root, **kwargs):
            captured["allowed_hosts"] = kwargs.get("allowed_hosts")
            self.allowed_hosts = frozenset(captured["allowed_hosts"] or ())

    monkeypatch.setattr(unimem.gateway, "Gateway", FakeGateway)
    monkeypatch.setattr(unimem.gateway, "merge_config", lambda root, env, protect: None)
    monkeypatch.setattr(unimem.gateway, "make_http_server", lambda *a, **k: (_ for _ in ()).throw(SystemExit(0)))
    monkeypatch.delenv("UNIMEM_GATEWAY_ALLOW_HOSTS", raising=False)

    try:
        platform.gateway_run(_args(tmp_path))
    except SystemExit:
        pass

    assert captured["allowed_hosts"] == ("robot-7.local",)
