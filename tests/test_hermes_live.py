"""Live end-to-end tests: the real Hermes memory provider against a real UniMem gateway.

Enabled with UNIMEM_LIVE=1. Defaults target the docker-compose integrations
deployment (deploy/docker-compose.integrations.yml):

    UNIMEM_LIVE_GATEWAY_URL    default http://127.0.0.1:8787
    UNIMEM_LIVE_GATEWAY_TOKEN  default unimem-integrations-gateway-token-123456

Nothing is mocked: the provider's stdlib urllib transport crosses real HTTP,
authentication, scoping and persistence.
"""

from __future__ import annotations

import json
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "distribution", "hermes"))

LIVE = os.environ.get("UNIMEM_LIVE") == "1"
GATEWAY_URL = os.environ.get("UNIMEM_LIVE_GATEWAY_URL", "http://127.0.0.1:8787")
GATEWAY_TOKEN = os.environ.get("UNIMEM_LIVE_GATEWAY_TOKEN", "unimem-integrations-gateway-token-123456")

pytestmark = pytest.mark.skipif(not LIVE, reason="live integration tests require UNIMEM_LIVE=1 and the deployed stack")


@pytest.fixture()
def provider():
    import unimem_hermes

    os.environ["UNIMEM_GATEWAY_URL"] = GATEWAY_URL
    os.environ["UNIMEM_GATEWAY_TOKEN"] = GATEWAY_TOKEN
    instance = unimem_hermes.UniMemMemoryProvider()
    instance.initialize(f"hermes-live-{uuid.uuid4().hex[:8]}", agent_identity="live-test")
    assert instance._gateway is not None, "provider must construct a live gateway client"
    return instance


def test_live_full_memory_lifecycle(provider):
    tag = uuid.uuid4().hex[:8]

    # 1. Store a unique procedure through the real unimem-store tool.
    stored = json.loads(
        provider.handle_tool_call(
            "unimem-store",
            {"text": f"hermes-live-{tag}: always drain the queue before rotating keys", "category": "procedure"},
        )
    )
    assert stored["stored"] >= 1, f"store reply: {stored}"

    # 2. Recall through the real unimem-recall tool.
    recalled = json.loads(
        provider.handle_tool_call(
            "unimem-recall",
            {"query": "what must happen before rotating keys?"},
        )
    )
    assert "occasion_id" in recalled
    assert "unimem_memory" in recalled["context"] or recalled["context"] == "No relevant memory."

    # 3. Report the outcome through the real unimem-feedback tool.
    occasion = recalled.get("occasion_id")
    if occasion:
        feedback = json.loads(
            provider.handle_tool_call(
                "unimem-feedback",
                {"occasion_id": occasion, "succeeded": True},
            )
        )
        assert feedback.get("recorded") is True or feedback.get("occasion_id"), f"feedback reply: {feedback}"


def test_live_prefetch_and_sync_turn_round_trip(provider):
    # prefetch is the automatic per-turn recall path.
    provider.prefetch("how are keys rotated safely?")
    # sync_turn captures the completed turn for real; must not raise.
    provider.sync_turn(
        "how are keys rotated safely?",
        "drain the queue first, then rotate",
        session_id=provider._session,
    )


def test_live_write_disabled_contexts_never_write(provider):
    provider.initialize("hermes-live-flush", agent_context="flush")
    out = provider.handle_tool_call("unimem-store", {"text": "must never persist"})
    assert "disabled" in out


def test_live_wrong_token_is_a_clean_error_not_a_crash():
    import unimem_hermes

    os.environ["UNIMEM_GATEWAY_TOKEN"] = "wrong-token-entirely"
    instance = unimem_hermes.UniMemMemoryProvider()
    instance.initialize("hermes-live-badtoken")
    try:
        out = instance.handle_tool_call("unimem-recall", {"query": "anything"})
        assert "error" in out
    finally:
        os.environ["UNIMEM_GATEWAY_TOKEN"] = GATEWAY_TOKEN
