"""Round 4 audit regressions.

1. `search_trace_content` must apply the active finite policy (and the delegation
   predicate) like every other trace read path: a policy is a per-actor security
   boundary, and content search must not leak snippets from excluded traces.
2. `amend_trace` and `submit_kb_entry` idempotency races must roll back only their
   own row (a savepoint), never the whole transaction: a full rollback destroys
   earlier writes in the same batch and drops the transaction-local tenant binding
   that row-level security reads depend on.
"""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest
import pytest_asyncio

from hub import crud
from hub.abuse import make_rate_limiter
from hub.db import session_scope
from hub.models import KnowledgeBaseSubmission, Organization, Trace
from hub.tests.test_policies import candidate, policy_for, reviewed, second_admin
from hub.tests.test_rest import _app, _client, _key, _org_with_key
from unimem.fingerprints import amend_request_hash, contribute_request_hash


@pytest_asyncio.fixture
async def org(session_factory):
    async with session_scope(session_factory) as session:
        o = Organization(name="round4-org")
        session.add(o)
        await session.flush()
        return o.id


@pytest.mark.asyncio
class TestContentSearchFinitePolicy:
    async def test_content_search_hides_traces_the_active_policy_excludes(self, session_factory, config):
        org, key = await _org_with_key(session_factory)
        visible_id, hidden_id = str(uuid.uuid4()), str(uuid.uuid4())
        async with session_scope(session_factory, operator=True) as session:
            session.add_all(
                [
                    Trace(
                        id=visible_id,
                        org_id=org,
                        title="visible wrist note",
                        context_text="c",
                        solution_text="s",
                        tags=[],
                        agent_type="code",
                        scopes=[],
                    ),
                    Trace(
                        id=hidden_id,
                        org_id=org,
                        title="hidden wrist note",
                        context_text="c",
                        solution_text="s",
                        tags=[],
                        agent_type="code",
                        scopes=["secret-scope"],
                    ),
                ]
            )

        # No active policy: content search sees everything in the org.
        async with session_scope(session_factory, org_id=org) as session:
            hits = await crud.search_trace_content(session, org, "wrist")
        assert {row["id"] for row in hits} == {visible_id, hidden_id}

        # Activate the finite policy whose label sets are exactly [[], ["tenant:<org>"]].
        policy = await policy_for(session_factory, org, key)
        cfg = replace(config, ledger_signing_key="test-policy-key-at-least-thirty-two-bytes-long")
        async with _client(_app(session_factory, cfg)) as client:
            certificate = await candidate(client, key, policy)
            review = await reviewed(client, await second_admin(session_factory, org), certificate)
            response = await client.post(
                "/v1/policy/activate",
                headers=_key(key),
                json={"certificate": certificate, "review_receipt": review},
            )
            assert response.status_code == 200, response.text

        # Production binds the policy actor during request admission; mirror that.
        from hub import auth, policies

        async with session_scope(session_factory, org_id=org) as session:
            principal = await auth.verify_api_key(session, key)
            token = policies.ACTOR.set("key:" + principal.key_id)
            try:
                hits = await crud.search_trace_content(session, org, "wrist")
            finally:
                policies.ACTOR.reset(token)
        assert {row["id"] for row in hits} == {visible_id}


async def _raw_batch_trace(session, org_id, title):
    """An earlier write inside the batch transaction, without any plan-slot locking."""
    row = Trace(
        id=str(uuid.uuid4()),
        org_id=org_id,
        title=title,
        context_text="c",
        solution_text="s",
        tags=[],
        agent_type="code",
    )
    session.add(row)
    await session.flush()
    return row.id


@pytest.mark.asyncio
class TestAmendRaceSavepoint:
    async def test_lost_idempotency_race_preserves_earlier_writes_in_the_transaction(
        self, session_factory, config, org, monkeypatch
    ):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            target = await crud.contribute_trace(
                session,
                org,
                config,
                rate_limiter,
                title="amend target",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
                actor="test",
            )
        target_id = target["id"]

        # The racing request must commit after the loser's idempotency pre-check but
        # before the loser's insert. `_reserve_trace_slot` is the first post-check
        # step in the amend; injecting before its FOR UPDATE acquisition keeps the
        # winner's foreign-key check from blocking on the loser's org-row lock
        # (the batch write below takes only a compatible KEY SHARE lock).
        injected = False
        real_reserve = crud._reserve_trace_slot

        async def inject_then_reserve(session, org_id, plan):
            nonlocal injected
            if not injected:
                injected = True
                async with session_scope(session_factory) as separate:
                    separate.add(
                        Trace(
                            org_id=org_id,
                            title="winning amend",
                            context_text="c",
                            solution_text="s",
                            tags=[],
                            agent_type="code",
                            idempotency_key="race-key",
                            request_hash=amend_request_hash(target_id, "amended title", None, None, None, {}),
                        )
                    )
            return await real_reserve(session, org_id, plan)

        monkeypatch.setattr(crud, "_reserve_trace_slot", inject_then_reserve)

        async with session_scope(session_factory) as session:
            batch_id = await _raw_batch_trace(session, org, "batch write before the race")
            replay = await crud.amend_trace(
                session,
                org,
                target_id,
                config,
                rate_limiter,
                title="amended title",
                actor="test",
                idempotency_key="race-key",
            )

        # The race resolves to the winner's row, and the batch write that preceded
        # the lost race in the same transaction must survive the commit.
        assert injected
        assert replay["title"] == "winning amend"
        async with session_scope(session_factory) as session:
            survivor = await session.get(Trace, batch_id)
        assert survivor is not None, "full rollback destroyed an earlier write in the same transaction"


@pytest.mark.asyncio
class TestKbSubmissionRaceSavepoint:
    async def test_lost_submission_race_preserves_earlier_writes_in_the_transaction(
        self, session_factory, config, org, monkeypatch
    ):
        rate_limiter = make_rate_limiter(config)
        injected = False
        real_reserve = crud._reserve_kb_submission_slot

        async def inject_then_reserve(session, org_id):
            nonlocal injected
            if not injected:
                injected = True
                async with session_scope(session_factory) as separate:
                    separate.add(
                        KnowledgeBaseSubmission(
                            org_id=org_id,
                            title="winning submission",
                            context_text="c",
                            solution_text="s",
                            tags=[],
                            agent_type="code",
                            rationale="r",
                            idempotency_key="kb-race-key",
                            request_hash=contribute_request_hash("kb submission title", "c", "s", [], "code"),
                        )
                    )
            return await real_reserve(session, org_id)

        monkeypatch.setattr(crud, "_reserve_kb_submission_slot", inject_then_reserve)

        async with session_scope(session_factory) as session:
            batch_id = await _raw_batch_trace(session, org, "batch write before the kb race")
            replay = await crud.submit_kb_entry(
                session,
                org,
                config,
                rate_limiter,
                title="kb submission title",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
                rationale="r",
                actor="test",
                idempotency_key="kb-race-key",
            )

        assert injected
        assert replay["title"] == "winning submission"
        async with session_scope(session_factory) as session:
            survivor = await session.get(Trace, batch_id)
        assert survivor is not None, "full rollback destroyed an earlier write in the same transaction"


class TestAuditLogInjection:
    """Audit summaries reach operator terminals (`manage audit-log`), the console
    and SIEM exports. A summary containing newlines forges surrounding entries in
    a terminal view, ANSI escapes manipulate the terminal outright, and bidi or
    zero-width format characters disguise one entry as another. Customer-influenced
    text (SCIM userNames, displayNames, webhook labels, trace titles via submission
    rationales) flows into these summaries, so the write boundary must strip
    Unicode control (Cc) and format (Cf) characters."""

    def test_safe_summary_strips_terminal_control_characters(self):
        from hub.audit import safe_summary

        hostile = "displayName=valid\n\x1b[2J\x1b[Hforged audit line\x07 done"
        clean = safe_summary("scim.create_user", hostile)
        assert "\n" not in clean
        assert "\x1b" not in clean
        assert "\x07" not in clean
        assert "forged audit line" in clean
        assert "displayName=valid" in clean

    def test_safe_summary_strips_bidi_and_zero_width_format_characters(self):
        from hub.audit import safe_summary

        trojan = "userName=admin⁦\u202e⁩\u200bhidden"
        clean = safe_summary("scim.create_user", trojan)
        assert "\u202e" not in clean
        assert "\u200b" not in clean
        assert "admin" in clean

    def test_safe_summary_preserves_ordinary_unicode_text(self):
        from hub.audit import safe_summary

        ordinary = "userName=Zoë ÄÖÜ  emoji☃ end"
        assert safe_summary("scim.create_user", ordinary) == ordinary

    def test_strip_unprintable_helper_is_terminal_safe_for_legacy_rows(self):
        from hub.audit import strip_unprintable

        legacy = "before\r\nafter\x1b[1m\t\x7f\x9fend"
        stripped = strip_unprintable(legacy)
        # the escape byte is gone; its former payload remains as inert literal text
        assert stripped == "beforeafter[1mend"
        assert strip_unprintable("") == ""

    def test_webhook_redaction_still_wins(self):
        from hub.audit import safe_summary

        assert safe_summary("webhook.add", "https://evil.example/\nhook") == "Webhook destination redacted"
