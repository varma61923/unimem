from __future__ import annotations

import socket
from dataclasses import replace

import httpx
import pytest
from starlette.applications import Starlette

from hub import auth, events, rest, scopes
from hub.abuse import make_rate_limiter
from hub.db import session_scope
from hub.models import Organization

pytestmark = pytest.mark.asyncio


async def _public_resolve(hostname: str) -> list:
    return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("8.8.8.8", 0))]


def _app(session_factory, config) -> Starlette:
    app = Starlette()
    rest.add_rest_routes(app, session_factory, config=config, rate_limiter=make_rate_limiter(config))
    return app


def _client(app: Starlette) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _org_with_key(session_factory, name="Webhook Org"):
    async with session_scope(session_factory, operator=True) as session:
        org = Organization(name=name)
        session.add(org)
        await session.flush()
        issued = await auth.issue_api_key(session, org.id, scopes=[scopes.SCOPE_ADMIN])
        return org.id, issued.raw_key


async def test_webhook_patch_updates_events_enabled_state_and_url(session_factory, config, monkeypatch):
    monkeypatch.setattr(events, "_default_resolve", _public_resolve)
    config = replace(config, ledger_signing_key="webhook-rest-test-signing-key")
    _org_id, raw_key = await _org_with_key(session_factory)
    headers = {"X-API-Key": raw_key}

    async with _client(_app(session_factory, config)) as client:
        created = await client.post(
            "/api/v1/webhooks",
            headers=headers,
            json={"url": "https://receiver-one.example/hooks/unimem", "events": ["trace.created"]},
        )
        assert created.status_code == 201, created.text
        endpoint = created.json()
        endpoint_id = endpoint["id"]
        assert endpoint["secret"]
        assert endpoint["events"] == ["trace.created"]

        listed = await client.get(
            "/api/v1/webhooks",
            headers=headers,
            params={"url": "https://receiver-one.example/hooks/unimem"},
        )
        assert listed.status_code == 200
        assert listed.json()["webhooks"][0]["matches_url"] is True

        updated = await client.patch(
            f"/api/v1/webhooks/{endpoint_id}",
            headers=headers,
            json={"events": ["experiment.verdict"], "enabled": False},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["events"] == ["experiment.verdict"]
        assert updated.json()["enabled"] is False
        assert "secret" not in updated.json()

        moved = await client.patch(
            f"/api/v1/webhooks/{endpoint_id}",
            headers=headers,
            json={"enabled": True, "url": "https://receiver-two.example/hooks/unimem"},
        )
        assert moved.status_code == 200, moved.text
        assert moved.json()["enabled"] is True
        assert moved.json()["destination"] == "https://receiver-two.example/[redacted]"

        relisted = await client.get(
            "/api/v1/webhooks",
            headers=headers,
            params={"url": "https://receiver-two.example/hooks/unimem"},
        )
        assert relisted.json()["webhooks"][0]["matches_url"] is True


async def test_webhook_patch_rejects_invalid_or_cross_tenant_updates(session_factory, config, monkeypatch):
    monkeypatch.setattr(events, "_default_resolve", _public_resolve)
    config = replace(config, ledger_signing_key="webhook-rest-test-signing-key")
    _org_id, raw_key = await _org_with_key(session_factory, "First Org")
    _other_org, other_key = await _org_with_key(session_factory, "Other Org")
    headers = {"X-API-Key": raw_key}

    async with _client(_app(session_factory, config)) as client:
        created = await client.post(
            "/api/v1/webhooks",
            headers=headers,
            json={"url": "https://receiver.example/hooks/unimem", "events": ["trace.created"]},
        )
        endpoint_id = created.json()["id"]

        for body in (
            {},
            {"unknown": True},
            {"events": []},
            {"events": ["trace.exploded"]},
            {"enabled": "true"},
            {"url": ""},
            {"url": "https://[malformed"},
            {"url": "http://receiver.example/insecure"},
        ):
            response = await client.patch(f"/api/v1/webhooks/{endpoint_id}", headers=headers, json=body)
            assert response.status_code == 400, (body, response.text)

        cross_tenant = await client.patch(
            f"/api/v1/webhooks/{endpoint_id}",
            headers={"X-API-Key": other_key},
            json={"enabled": False},
        )
        assert cross_tenant.status_code == 404

        still_enabled = await client.get("/api/v1/webhooks", headers=headers)
        assert still_enabled.json()["webhooks"][0]["enabled"] is True
