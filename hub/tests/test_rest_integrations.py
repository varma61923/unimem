from __future__ import annotations

import hashlib
import hmac
import json
import socket
from dataclasses import replace

import httpx
import pytest
from sqlalchemy import select
from starlette.applications import Starlette

from hub import auth, events, rest, scopes
from hub.abuse import make_rate_limiter
from hub.db import session_scope
from hub.models import Organization, User, WebhookDelivery

pytestmark = pytest.mark.asyncio

_SIGNING_KEY = "test-signing-key-32-bytes-minimum!"


def _app(session_factory, config) -> Starlette:
    app = Starlette()
    rest.add_rest_routes(
        app,
        session_factory,
        config=config,
        rate_limiter=make_rate_limiter(config),
        signup_enabled=True,
    )
    return app


def _client(app: Starlette) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _org_with_key(session_factory, name="IntegrationsAcme", key_scopes=None):
    async with session_scope(session_factory, operator=True) as session:
        org = Organization(name=name)
        session.add(org)
        await session.flush()
        issued = await auth.issue_api_key(session, org.id, scopes=key_scopes)
        return org.id, issued.raw_key


def _headers(raw_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw_key}"}


class TestIntegrationRestSurface:
    async def test_whoami_and_usage(self, session_factory, config):
        org_id, raw_key = await _org_with_key(session_factory)
        async with _client(_app(session_factory, config)) as client:
            me = await client.get("/api/v1/whoami", headers=_headers(raw_key))
            assert me.status_code == 200
            me_body = me.json()
            assert me_body["org_id"] == org_id
            assert me_body["principal_type"] == "api_key"
            assert set(me_body["scopes"]) >= {scopes.SCOPE_READ, scopes.SCOPE_WRITE}

            usage = await client.get("/api/v1/usage", headers=_headers(raw_key))
            assert usage.status_code == 200
            assert "plan" in usage.json()

    async def test_trace_crud_batch_vote_tags_and_event_emissions(self, session_factory, config, monkeypatch):
        from hub import crud

        emitted_types: list[str] = []
        orig_emit = crud.events.emit

        async def _capture_emit(session, org_id, event_type, payload, **kwargs):
            emitted_types.append(event_type)
            return await orig_emit(session, org_id, event_type, payload, **kwargs)

        monkeypatch.setattr(crud.events, "emit", _capture_emit)
        _org_id, raw_key = await _org_with_key(
            session_factory,
            key_scopes=[scopes.SCOPE_READ, scopes.SCOPE_WRITE, scopes.SCOPE_ADMIN],
        )
        headers = _headers(raw_key)
        async with _client(_app(session_factory, config)) as client:
            created = await client.post(
                "/api/v1/traces",
                headers=headers,
                json={
                    "title": "Integration Retry Lesson",
                    "context_text": "Duplicate webhook events during timeout retry loop",
                    "solution_text": "Attach deterministic idempotency_key header",
                    "tags": ["webhooks", "retries"],
                },
            )
            assert created.status_code == 201
            trace_id = created.json()["id"]

            listed = await client.get("/api/v1/traces", params={"q": "Integration Retry", "limit": 10}, headers=headers)
            assert listed.status_code == 200
            assert any(row["id"] == trace_id for row in listed.json()["traces"])

            fetched = await client.get(f"/api/v1/traces/{trace_id}", headers=headers)
            assert fetched.status_code == 200
            assert fetched.json()["title"] == "Integration Retry Lesson"

            amended = await client.post(
                f"/api/v1/traces/{trace_id}/amend",
                headers=headers,
                json={"solution_text": "Attach deterministic idempotency_key header and deduplicate by event_id"},
            )
            assert amended.status_code == 200

            voted = await client.post(
                f"/api/v1/traces/{trace_id}/vote",
                headers=headers,
                json={"vote": "up", "feedback_tag": "outdated"},
            )
            assert voted.status_code == 200

            tags_res = await client.get("/api/v1/tags", headers=headers)
            assert tags_res.status_code == 200
            tag_names = {entry["tag"] if isinstance(entry, dict) else entry for entry in tags_res.json()["tags"]}
            assert "webhooks" in tag_names

            batch = await client.post(
                "/api/v1/traces/batch",
                headers=headers,
                json={
                    "traces": [
                        {
                            "title": "Batch Item Alpha",
                            "context_text": "UniqueNeedleToken9871 in worker context",
                            "solution_text": "Drain pool before shutdown",
                            "tags": ["batch"],
                        },
                        {"title": "", "context_text": "missing title", "solution_text": "fail item"},
                    ]
                },
            )
            assert batch.status_code == 200
            batch_rows = batch.json()["results"]
            assert batch_rows[0]["ok"] is True
            assert batch_rows[1]["ok"] is False

            content_hits = await client.post(
                "/api/v1/traces/content-search",
                headers=headers,
                json={"pattern": "UniqueNeedleToken9871"},
            )
            assert content_hits.status_code == 200
            assert len(content_hits.json()["results"]) == 1

            deleted = await client.delete(f"/api/v1/traces/{trace_id}", headers=headers)
            assert deleted.status_code == 200
            assert deleted.json()["deleted"] is True

        assert "trace.created" in emitted_types
        assert "trace.deleted" in emitted_types

    async def test_holdout_outcomes_working_set_value_collab_and_subjects(self, session_factory, config, monkeypatch):
        from hub import manage

        org_id, raw_key = await _org_with_key(
            session_factory,
            key_scopes=[scopes.SCOPE_READ, scopes.SCOPE_WRITE, scopes.SCOPE_ADMIN],
        )
        await manage.start_experiment(org_id, "0.5", session_factory=session_factory)
        async with session_scope(session_factory, org_id=org_id) as session:
            curator = User(
                org_id=org_id,
                email="curator@unimem.test",
                role="curator",
                display_name="Curator",
            )
            session.add(curator)
            await session.flush()
            curator_id = curator.id

        cfg = replace(
            config,
            oidc_issuer="https://login.example.test/",
            oidc_audience="https://hub.example.test/mcp",
            oidc_jwks='{"keys": []}',
        )

        async def _verify(_session, _token, _provider, *, jwks_cache=None):
            return auth.AuthenticatedUser(id=curator_id, org_id=org_id, role="curator", email="curator@unimem.test")

        monkeypatch.setattr(auth, "verify_user_token", _verify)
        headers = _headers(raw_key)
        oidc_headers = {"Authorization": "Bearer header.payload.signature"}
        async with _client(_app(session_factory, cfg)) as client:
            tr = await client.post(
                "/api/v1/traces",
                headers=headers,
                json={
                    "title": "Holdout Candidate",
                    "context_text": "Slow query under load",
                    "solution_text": "Add composite index on org_id, created_at",
                },
            )
            assert tr.status_code == 201
            trace_id = tr.json()["id"]

            assigned = await client.post(
                "/api/v1/holdout/assign",
                headers=headers,
                json={"trace_ids": [trace_id], "occasion_id": "occ-int-1"},
            )
            assert assigned.status_code == 200

            outcome = await client.post(
                "/api/v1/outcomes",
                headers=headers,
                json={"occasion_id": "occ-int-1", "succeeded": True},
            )
            assert outcome.status_code == 200

            fleet = await client.get("/api/v1/outcomes/fleet", headers=headers)
            assert fleet.status_code == 200
            assert "causal" in fleet.json()

            ws = await client.get("/api/v1/working-set", params={"budget_chars": 2000}, headers=headers)
            assert ws.status_code == 200
            assert "block" in ws.json()

            val = await client.get("/api/v1/value", params={"value_per_occasion": 12.5}, headers=headers)
            assert val.status_code == 200
            assert "occasions_improved" in val.json()

            # Collaboration endpoints reject shared API keys and accept OIDC person principals
            denied_comment = await client.post(
                f"/api/v1/traces/{trace_id}/comments",
                headers=headers,
                json={"body": "API key cannot impersonate a person"},
            )
            assert denied_comment.status_code == 403

            comment = await client.post(
                f"/api/v1/traces/{trace_id}/comments",
                headers=oidc_headers,
                json={"body": "Verified in staging"},
            )
            assert comment.status_code == 201

            assign_res = await client.post(
                f"/api/v1/traces/{trace_id}/assign",
                headers=oidc_headers,
                json={"user_id": curator_id},
            )
            assert assign_res.status_code == 200

            unassign_res = await client.delete(f"/api/v1/traces/{trace_id}/assign", headers=oidc_headers)
            assert unassign_res.status_code == 200

            tagged = await client.post(
                f"/api/v1/traces/{trace_id}/subjects",
                headers=headers,
                json={"subject_ids": ["cust-gdpr-1"]},
            )
            assert tagged.status_code == 200

            sub_traces = await client.get("/api/v1/subjects/cust-gdpr-1/traces", headers=headers)
            assert sub_traces.status_code == 200
            assert any(r["id"] == trace_id for r in sub_traces.json()["results"])

            sub_export = await client.get("/api/v1/subjects/cust-gdpr-1/export", headers=headers)
            assert sub_export.status_code == 200

            notifs = await client.get("/api/v1/notifications", headers=oidc_headers)
            assert notifs.status_code == 200

            purged = await client.delete("/api/v1/subjects/cust-gdpr-1", headers=headers)
            assert purged.status_code == 200


class TestWebhookRestAndDelivery:
    async def test_webhook_crud_allowlist_and_signed_delivery(self, session_factory, config, monkeypatch):
        async def _fake_resolve(hostname: str) -> list:
            return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 0))]

        monkeypatch.setattr(events, "_default_resolve", _fake_resolve)
        cfg = replace(
            config,
            ledger_signing_key=_SIGNING_KEY,
            webhook_allowlist_hosts=("hooks.local.test",),
            webhook_allow_insecure_http=True,
        )
        org_id, raw_key = await _org_with_key(
            session_factory,
            key_scopes=[scopes.SCOPE_READ, scopes.SCOPE_WRITE, scopes.SCOPE_ADMIN],
        )
        _org2, write_only = await _org_with_key(session_factory, key_scopes=[scopes.SCOPE_READ, scopes.SCOPE_WRITE])
        headers = _headers(raw_key)

        async with _client(_app(session_factory, cfg)) as client:
            catalog = await client.get("/api/v1/webhooks/events", headers=headers)
            assert catalog.status_code == 200
            assert any(ev["name"] == "trace.created" for ev in catalog.json()["events"])

            # Requires admin scope
            denied = await client.post(
                "/api/v1/webhooks",
                headers=_headers(write_only),
                json={"url": "https://example.com/hook", "events": ["trace.created"]},
            )
            assert denied.status_code == 403

            # Rejects un-allowlisted private IP / SSRF target
            blocked = await client.post(
                "/api/v1/webhooks",
                headers=headers,
                json={"url": "http://127.0.0.1:9999/hook", "events": ["trace.created"]},
            )
            assert blocked.status_code == 400

            # Accepts allowlisted insecure HTTP when explicitly enabled
            hook_url = "http://hooks.local.test:5678/webhook/unimem"
            created = await client.post(
                "/api/v1/webhooks",
                headers=headers,
                json={"url": hook_url, "events": ["trace.created"]},
            )
            assert created.status_code == 201
            wh = created.json()
            endpoint_id = wh["id"]
            secret_v1 = wh["secret"]
            assert wh["events"] == ["trace.created"]

            listed = await client.get("/api/v1/webhooks", params={"url": hook_url}, headers=headers)
            assert listed.status_code == 200
            assert listed.json()["webhooks"][0]["matches_url"] is True

            # Contribute a trace -> produces queued delivery -> deliver_pending_decoupled delivers signed request
            tr = await client.post(
                "/api/v1/traces",
                headers=headers,
                json={
                    "title": "Webhook Trigger Trace",
                    "context_text": "Testing delivery",
                    "solution_text": "Verify HMAC signature",
                },
            )
            assert tr.status_code == 201

            received_requests = []

            async def _recorder(url: str, body: str, req_headers: dict) -> None:
                received_requests.append((url, {k.lower(): v for k, v in req_headers.items()}, body.encode("utf-8")))

            stats = await events.deliver_pending_decoupled(
                session_factory,
                _recorder,
                signing_key=cfg.ledger_signing_key,
                cipher=cfg.cipher(),
            )
            assert stats.delivered >= 1
            assert len(received_requests) >= 1
            delivered_url, req_headers, req_body = received_requests[-1]
            assert delivered_url == hook_url
            sig_header = req_headers.get("x-unimem-signature", "")
            parts = dict(part.split("=", 1) for part in sig_header.split(",") if "=" in part)
            expected = hmac.new(
                secret_v1.encode("utf-8"),
                parts["t"].encode("utf-8") + b"." + req_body,
                hashlib.sha256,
            ).hexdigest()
            assert hmac.compare_digest(parts["v1"], expected)
            envelope = json.loads(req_body)
            assert envelope["type"] == "trace.created"

            rotated = await client.post(f"/api/v1/webhooks/{endpoint_id}/rotate", headers=headers)
            assert rotated.status_code == 200
            assert rotated.json()["key_version"] == 2
            assert rotated.json()["secret"] != secret_v1

            removed = await client.delete(f"/api/v1/webhooks/{endpoint_id}", headers=headers)
            assert removed.status_code == 200
            assert removed.json()["deleted"] is True

        async with session_scope(session_factory, operator=True) as session:
            deliveries = list(
                (await session.execute(select(WebhookDelivery).where(WebhookDelivery.org_id == org_id))).scalars().all()
            )
            assert any(d.status == "delivered" and d.event_type == "trace.created" for d in deliveries)
