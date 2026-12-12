from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import func, insert, select

from hub import crud, retention
from hub.abuse import make_rate_limiter
from hub.crud import amend_trace, contribute_trace
from hub.db import session_scope
from hub.models import ApiKey, AuditLogEntry, Organization, Trace, TraceRelation, Vote

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def orgs(session_factory):
    async with session_scope(session_factory) as session:
        made = {}
        for name in ("a", "b"):
            o = Organization(name=name)
            session.add(o)
            await session.flush()
            made[name] = o.id
        return made


class TestDeleteTrace:
    async def test_deletes_the_trace(self, session_factory, config, orgs):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            trace = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="t",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
        async with session_scope(session_factory) as session:
            deleted = await crud.delete_trace(session, orgs["a"], trace["id"])
        assert deleted is True
        async with session_scope(session_factory) as session:
            assert await session.get(Trace, trace["id"]) is None

    async def test_another_orgs_trace_is_reported_not_found_not_deleted(self, session_factory, config, orgs):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            trace = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="t",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
        async with session_scope(session_factory) as session:
            deleted = await crud.delete_trace(session, orgs["b"], trace["id"])
        assert deleted is False
        async with session_scope(session_factory) as session:
            assert await session.get(Trace, trace["id"]) is not None

    async def test_a_malformed_id_returns_false_not_raises(self, session_factory, orgs):
        async with session_scope(session_factory) as session:
            deleted = await crud.delete_trace(session, orgs["a"], "not-a-uuid-at-all")
        assert deleted is False

    async def test_deleting_the_original_also_removes_its_amendment(self, session_factory, config, orgs):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            original = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="MARKER-ORIGINAL",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
        async with session_scope(session_factory) as session:
            amended = await amend_trace(
                session,
                orgs["a"],
                original["id"],
                config,
                rate_limiter,
                title="MARKER-AMENDED",
                actor="test",
            )
        async with session_scope(session_factory) as session:
            await crud.delete_trace(session, orgs["a"], original["id"])
        async with session_scope(session_factory) as session:
            assert await session.get(Trace, original["id"]) is None
            assert await session.get(Trace, amended["id"]) is None

    async def test_deleting_the_amendment_also_removes_the_original(self, session_factory, config, orgs):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            original = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="t",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
        async with session_scope(session_factory) as session:
            amended = await amend_trace(
                session,
                orgs["a"],
                original["id"],
                config,
                rate_limiter,
                title="amended",
                actor="test",
            )
        async with session_scope(session_factory) as session:
            await crud.delete_trace(session, orgs["a"], amended["id"])
        async with session_scope(session_factory) as session:
            assert await session.get(Trace, original["id"]) is None
            assert await session.get(Trace, amended["id"]) is None

    async def test_cleans_up_a_dangling_relation_pointing_at_it(self, session_factory, config, orgs):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            original = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="original",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
            amended = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="amended",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
            session.add(
                TraceRelation(
                    trace_id=original["id"],
                    related_trace_id=amended["id"],
                    relationship_type="SUPERSEDED_BY",
                )
            )

        async with session_scope(session_factory) as session:
            await crud.delete_trace(session, orgs["a"], amended["id"])

        async with session_scope(session_factory) as session:
            dangling = (
                (await session.execute(select(TraceRelation).where(TraceRelation.related_trace_id == amended["id"])))
                .scalars()
                .all()
            )
        assert dangling == []

    async def test_is_audited(self, session_factory, config, orgs):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            trace = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="t",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
        async with session_scope(session_factory) as session:
            await crud.delete_trace(session, orgs["a"], trace["id"], actor="api-key:unimem_live_abcd")

        async with session_scope(session_factory) as session:
            rows = (
                (await session.execute(select(AuditLogEntry).where(AuditLogEntry.action == "delete_trace")))
                .scalars()
                .all()
            )
        assert len(rows) == 1
        assert rows[0].actor == "api-key:unimem_live_abcd"
        assert rows[0].org_id == orgs["a"]
        assert rows[0].target_id == trace["id"]

    async def test_a_chain_id_belonging_to_another_org_is_never_touched(
        self, session_factory, config, orgs, monkeypatch
    ):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            mine = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="mine",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
            theirs = await contribute_trace(
                session,
                orgs["b"],
                config,
                rate_limiter,
                title="theirs",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
            session.add(
                TraceRelation(
                    trace_id=theirs["id"],
                    related_trace_id=theirs["id"],
                    relationship_type="SUPERSEDED_BY",
                )
            )

        async def _fake_chain(session, trace_id):
            return {mine["id"], theirs["id"]}

        monkeypatch.setattr(crud, "amendment_chain", _fake_chain)

        async with session_scope(session_factory) as session:
            deleted = await crud.delete_trace(session, orgs["a"], mine["id"])
        assert deleted is True

        async with session_scope(session_factory) as session:
            assert await session.get(Trace, mine["id"]) is None
            assert await session.get(Trace, theirs["id"]) is not None
            surviving = (
                (await session.execute(select(TraceRelation).where(TraceRelation.related_trace_id == theirs["id"])))
                .scalars()
                .all()
            )
            assert len(surviving) == 1, "another org's TraceRelation row must survive too"


class TestRequestOrgDeletion:
    async def test_returns_a_token_and_timestamps(self, session_factory, orgs):
        async with session_scope(session_factory) as session:
            result = await crud.request_org_deletion(session, orgs["a"])
        assert result["confirmation_token"]
        assert result["confirm_not_before"]
        assert result["expires_at"]

    async def test_unknown_org_raises(self, session_factory):
        with pytest.raises(ValueError):
            async with session_scope(session_factory) as session:
                await crud.request_org_deletion(session, "00000000-0000-0000-0000-000000000000")

    async def test_the_raw_token_is_never_stored(self, session_factory, orgs):
        async with session_scope(session_factory) as session:
            result = await crud.request_org_deletion(session, orgs["a"])
        async with session_scope(session_factory) as session:
            org = await session.get(Organization, orgs["a"])
        assert org.deletion_token_hash != result["confirmation_token"]

    async def test_a_second_request_invalidates_the_first_token(self, session_factory, orgs):
        async with session_scope(session_factory) as session:
            first = await crud.request_org_deletion(session, orgs["a"])
        async with session_scope(session_factory) as session:
            org = await session.get(Organization, orgs["a"])
            org.deletion_requested_at = datetime.now(timezone.utc) - timedelta(seconds=crud.DELETION_GRACE_SECONDS + 10)
        async with session_scope(session_factory) as session:
            await crud.request_org_deletion(session, orgs["a"])
        async with session_scope(session_factory) as session:
            org = await session.get(Organization, orgs["a"])
            org.deletion_requested_at = datetime.now(timezone.utc) - timedelta(seconds=crud.DELETION_GRACE_SECONDS + 10)
        with pytest.raises(crud.DeletionNotReady):
            async with session_scope(session_factory) as session:
                await crud.confirm_org_deletion(session, orgs["a"], first["confirmation_token"])

    async def test_is_audited(self, session_factory, orgs):
        async with session_scope(session_factory) as session:
            await crud.request_org_deletion(session, orgs["a"], actor="api-key:unimem_live_abcd")
        async with session_scope(session_factory) as session:
            rows = (
                (await session.execute(select(AuditLogEntry).where(AuditLogEntry.action == "request_org_deletion")))
                .scalars()
                .all()
            )
        assert len(rows) == 1
        assert rows[0].org_id == orgs["a"]


class TestCancelOrgDeletion:
    async def test_cancels_a_pending_request(self, session_factory, orgs):
        async with session_scope(session_factory) as session:
            await crud.request_org_deletion(session, orgs["a"])
        async with session_scope(session_factory) as session:
            cancelled = await crud.cancel_org_deletion(session, orgs["a"])
        assert cancelled is True
        async with session_scope(session_factory) as session:
            org = await session.get(Organization, orgs["a"])
        assert org.deletion_token_hash is None
        assert org.deletion_requested_at is None
        assert org.deletion_expires_at is None

    async def test_reports_false_when_nothing_pending(self, session_factory, orgs):
        async with session_scope(session_factory) as session:
            cancelled = await crud.cancel_org_deletion(session, orgs["a"])
        assert cancelled is False

    async def test_a_cancelled_token_no_longer_confirms(self, session_factory, orgs):
        async with session_scope(session_factory) as session:
            result = await crud.request_org_deletion(session, orgs["a"])
        async with session_scope(session_factory) as session:
            org = await session.get(Organization, orgs["a"])
            org.deletion_requested_at = datetime.now(timezone.utc) - timedelta(seconds=crud.DELETION_GRACE_SECONDS + 10)
        async with session_scope(session_factory) as session:
            await crud.cancel_org_deletion(session, orgs["a"])
        with pytest.raises(crud.DeletionNotReady):
            async with session_scope(session_factory) as session:
                await crud.confirm_org_deletion(session, orgs["a"], result["confirmation_token"])
        async with session_scope(session_factory) as session:
            assert await session.get(Organization, orgs["a"]) is not None


class TestConfirmOrgDeletion:
    async def _requested_and_ready(self, session_factory, org_id):
        async with session_scope(session_factory) as session:
            result = await crud.request_org_deletion(session, org_id)
        async with session_scope(session_factory) as session:
            org = await session.get(Organization, org_id)
            org.deletion_requested_at = datetime.now(timezone.utc) - timedelta(seconds=crud.DELETION_GRACE_SECONDS + 10)
        return result["confirmation_token"]

    async def test_no_pending_request_raises(self, session_factory, orgs):
        with pytest.raises(crud.DeletionNotReady):
            async with session_scope(session_factory) as session:
                await crud.confirm_org_deletion(session, orgs["a"], "whatever")

    async def test_too_soon_raises(self, session_factory, orgs):
        async with session_scope(session_factory) as session:
            result = await crud.request_org_deletion(session, orgs["a"])
        with pytest.raises(crud.DeletionNotReady, match="too soon"):
            async with session_scope(session_factory) as session:
                await crud.confirm_org_deletion(session, orgs["a"], result["confirmation_token"])
        async with session_scope(session_factory) as session:
            assert await session.get(Organization, orgs["a"]) is not None

    async def test_wrong_token_raises_and_deletes_nothing(self, session_factory, orgs):
        await self._requested_and_ready(session_factory, orgs["a"])
        with pytest.raises(crud.DeletionNotReady, match="does not match"):
            async with session_scope(session_factory) as session:
                await crud.confirm_org_deletion(session, orgs["a"], "totally-wrong-token")
        async with session_scope(session_factory) as session:
            assert await session.get(Organization, orgs["a"]) is not None

    async def test_expired_token_raises(self, session_factory, orgs):
        token = await self._requested_and_ready(session_factory, orgs["a"])
        async with session_scope(session_factory) as session:
            org = await session.get(Organization, orgs["a"])
            org.deletion_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        with pytest.raises(crud.DeletionNotReady, match="expired"):
            async with session_scope(session_factory) as session:
                await crud.confirm_org_deletion(session, orgs["a"], token)

    async def test_unknown_org_raises_value_error(self, session_factory):
        with pytest.raises(ValueError):
            async with session_scope(session_factory) as session:
                await crud.confirm_org_deletion(
                    session,
                    "00000000-0000-0000-0000-000000000000",
                    "whatever",
                )

    async def test_the_correct_token_after_the_grace_period_deletes_the_org(self, session_factory, orgs):
        token = await self._requested_and_ready(session_factory, orgs["a"])
        async with session_scope(session_factory) as session:
            result = await crud.confirm_org_deletion(session, orgs["a"], token)
        assert result is True
        async with session_scope(session_factory) as session:
            assert await session.get(Organization, orgs["a"]) is None

    async def test_a_legal_hold_blocks_account_deletion_before_stripe_is_called(
        self, session_factory, orgs, monkeypatch
    ):
        token = await self._requested_and_ready(session_factory, orgs["a"])
        called = []

        async def cancel(*args, **kwargs):
            called.append(True)

        monkeypatch.setattr(crud, "cancel_subscription", cancel)
        async with session_scope(session_factory) as session:
            (await session.get(Organization, orgs["a"])).stripe_subscription_id = "sub_current"
            hold = await retention.place_hold(session, orgs["a"], reason="preserve evidence", placed_by="test")
            hold_id = hold.id
        with pytest.raises(crud.DeletionNotReady, match="legal hold"):
            async with session_scope(session_factory) as session:
                await crud.confirm_org_deletion(session, orgs["a"], token)
        assert called == []
        async with session_scope(session_factory) as session:
            assert await session.get(Organization, orgs["a"]) is not None
            await retention.release_hold(session, hold_id)
        async with session_scope(session_factory) as session:
            assert await crud.confirm_org_deletion(session, orgs["a"], token)
        assert called == [True]

    async def test_large_account_deletion_does_not_materialize_an_oversized_in_list(self, session_factory, orgs):
        count = 32768
        async with session_scope(session_factory) as session:
            await session.execute(
                insert(Trace),
                [
                    {"org_id": orgs["a"], "title": "t", "context_text": "c", "solution_text": "s", "agent_type": "code"}
                    for _ in range(count)
                ],
            )
            target = await session.scalar(select(Trace.id).where(Trace.org_id == orgs["a"]).limit(1))
            foreign = Trace(org_id=orgs["b"], title="survivor", context_text="c", solution_text="s", agent_type="code")
            session.add(foreign)
            await session.flush()
            session.add(TraceRelation(trace_id=foreign.id, related_trace_id=target, relationship_type="supports"))
            foreign_id = foreign.id
        token = await self._requested_and_ready(session_factory, orgs["a"])
        async with session_scope(session_factory) as session:
            assert await crud.confirm_org_deletion(session, orgs["a"], token)
        async with session_scope(session_factory) as session:
            assert await session.get(Organization, orgs["a"]) is None
            assert await session.get(Trace, foreign_id) is not None
            assert not list((await session.execute(select(TraceRelation))).scalars())
            summary = await session.scalar(
                select(AuditLogEntry.summary).where(AuditLogEntry.action == "confirm_org_deletion")
            )
            assert f"n_traces={count}" in summary

    async def test_deletion_cascades_to_traces_votes_and_api_keys(self, session_factory, config, orgs):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            trace = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="t",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
            session.add(Vote(trace_id=trace["id"], org_id=orgs["a"], vote_type="up"))
            session.add(ApiKey(org_id=orgs["a"], key_prefix="unimem_live_x", key_hash="h"))

        token = await self._requested_and_ready(session_factory, orgs["a"])
        async with session_scope(session_factory) as session:
            await crud.confirm_org_deletion(session, orgs["a"], token)

        async with session_scope(session_factory) as session:
            assert await session.get(Trace, trace["id"]) is None
            n_votes = await session.scalar(select(func.count()).select_from(Vote))
            n_keys = await session.scalar(select(func.count()).select_from(ApiKey).where(ApiKey.org_id == orgs["a"]))
        assert n_votes == 0
        assert n_keys == 0

    async def test_deletion_cleans_up_a_dangling_relation(self, session_factory, config, orgs):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            original = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="original",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
            amended = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="amended",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )
            session.add(
                TraceRelation(
                    trace_id=original["id"],
                    related_trace_id=amended["id"],
                    relationship_type="SUPERSEDED_BY",
                )
            )

        token = await self._requested_and_ready(session_factory, orgs["a"])
        async with session_scope(session_factory) as session:
            await crud.confirm_org_deletion(session, orgs["a"], token)

        async with session_scope(session_factory) as session:
            dangling = (
                (await session.execute(select(TraceRelation).where(TraceRelation.related_trace_id == amended["id"])))
                .scalars()
                .all()
            )
        assert dangling == []

    async def test_another_orgs_data_is_untouched(self, session_factory, config, orgs):
        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            other_trace = await contribute_trace(
                session,
                orgs["b"],
                config,
                rate_limiter,
                title="t",
                context_text="c",
                solution_text="s",
                tags=[],
                agent_type="code",
            )

        token = await self._requested_and_ready(session_factory, orgs["a"])
        async with session_scope(session_factory) as session:
            await crud.confirm_org_deletion(session, orgs["a"], token)

        async with session_scope(session_factory) as session:
            assert await session.get(Organization, orgs["b"]) is not None
            assert await session.get(Trace, other_trace["id"]) is not None

    async def test_is_audited(self, session_factory, orgs):
        token = await self._requested_and_ready(session_factory, orgs["a"])
        async with session_scope(session_factory) as session:
            await crud.confirm_org_deletion(session, orgs["a"], token, actor="api-key:unimem_live_abcd")
        async with session_scope(session_factory) as session:
            rows = (
                (await session.execute(select(AuditLogEntry).where(AuditLogEntry.action == "confirm_org_deletion")))
                .scalars()
                .all()
            )
        assert len(rows) == 1
        assert rows[0].org_id == orgs["a"]
        assert "irreversible" in rows[0].summary


class TestConfirmOrgDeletionCancelsALiveStripeSubscriptionFirst:
    async def _requested_and_ready(self, session_factory, org_id):
        async with session_scope(session_factory) as session:
            result = await crud.request_org_deletion(session, org_id)
        async with session_scope(session_factory) as session:
            org = await session.get(Organization, org_id)
            org.deletion_requested_at = datetime.now(timezone.utc) - timedelta(seconds=crud.DELETION_GRACE_SECONDS + 10)
        return result["confirmation_token"]

    async def test_no_subscription_never_calls_stripe(self, session_factory, orgs, monkeypatch):
        async def must_not_be_called(*a, **kw):
            raise AssertionError("cancel_subscription must not run when there is nothing to cancel")

        monkeypatch.setattr(crud, "cancel_subscription", must_not_be_called)
        token = await self._requested_and_ready(session_factory, orgs["a"])
        async with session_scope(session_factory) as session:
            result = await crud.confirm_org_deletion(session, orgs["a"], token)
        assert result is True

    async def test_a_live_subscription_is_cancelled_before_the_org_is_deleted(self, session_factory, orgs, monkeypatch):
        async with session_scope(session_factory) as session:
            org = await session.get(Organization, orgs["a"])
            org.stripe_customer_id = "cus_1"
            org.stripe_subscription_id = "sub_1"

        cancelled = {}

        async def fake_cancel(settings, *, subscription_id):
            cancelled["subscription_id"] = subscription_id

        monkeypatch.setattr(crud, "cancel_subscription", fake_cancel)
        token = await self._requested_and_ready(session_factory, orgs["a"])
        async with session_scope(session_factory) as session:
            result = await crud.confirm_org_deletion(session, orgs["a"], token)
        assert result is True
        assert cancelled["subscription_id"] == "sub_1"
        async with session_scope(session_factory) as session:
            assert await session.get(Organization, orgs["a"]) is None

    async def test_a_failed_cancellation_blocks_deletion_entirely(self, session_factory, orgs, monkeypatch):
        async with session_scope(session_factory) as session:
            org = await session.get(Organization, orgs["a"])
            org.stripe_customer_id = "cus_1"
            org.stripe_subscription_id = "sub_1"

        from hub.billing import StripeError

        async def failing_cancel(settings, *, subscription_id):
            raise StripeError("Stripe 500")

        monkeypatch.setattr(crud, "cancel_subscription", failing_cancel)
        token = await self._requested_and_ready(session_factory, orgs["a"])
        with pytest.raises(crud.SubscriptionCancellationFailed):
            async with session_scope(session_factory) as session:
                await crud.confirm_org_deletion(session, orgs["a"], token)
        async with session_scope(session_factory) as session:
            surviving = await session.get(Organization, orgs["a"])
            assert surviving is not None
            assert surviving.stripe_subscription_id == "sub_1"


@pytest.mark.filterwarnings("ignore::pytest.PytestWarning")
class TestDeletionNotReadyErrorShape:
    def test_maps_to_its_own_error_code_not_invalid_request(self):
        from hub.server import _error_response

        body = _error_response(crud.DeletionNotReady("too soon: wait 42 more second(s)"))
        assert body["error"] == "deletion_not_ready"
        assert body["error"] != "invalid_request"

    def test_still_a_value_error_for_callers_that_only_check_that(self):
        assert isinstance(crud.DeletionNotReady("x"), ValueError)


@pytest.mark.filterwarnings("ignore::pytest.PytestWarning")
class TestSubscriptionCancellationFailedErrorShape:
    def test_maps_to_its_own_error_code(self):
        from hub.server import _error_response

        body = _error_response(crud.SubscriptionCancellationFailed("could not reach Stripe"))
        assert body["error"] == "deletion_blocked"
        assert body["error"] not in ("deletion_not_ready", "invalid_request")

    def test_is_not_a_value_error(self):
        assert isinstance(crud.SubscriptionCancellationFailed("x"), RuntimeError)
        assert not isinstance(crud.SubscriptionCancellationFailed("x"), ValueError)


@pytest.mark.asyncio
class TestGdprErasureCascadesAndSubjectExport:
    async def test_delete_trace_cascades_to_comments_assignments_and_notifications(self, session_factory, config, orgs):
        from hub.models import Assignment, Comment, Notification, User

        rate_limiter = make_rate_limiter(config)
        async with session_scope(session_factory) as session:
            trace = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="subject trace",
                context_text="ctx",
                solution_text="sol",
                tags=[],
                agent_type="code",
            )
            user = User(org_id=orgs["a"], email="reviewer@example.test", role="viewer")
            session.add(user)
            await session.flush()
            session.add(
                Comment(
                    org_id=orgs["a"],
                    target_type="trace",
                    target_id=trace["id"],
                    author_user_id=user.id,
                    body="patient@example.test review",
                )
            )
            session.add(
                Assignment(
                    org_id=orgs["a"],
                    target_type="trace",
                    target_id=trace["id"],
                    assignee_user_id=user.id,
                    assigned_by_user_id=user.id,
                )
            )
            session.add(
                Notification(
                    org_id=orgs["a"],
                    user_id=user.id,
                    kind="comment",
                    target_type="trace",
                    target_id=trace["id"],
                    summary="new comment",
                )
            )

        async with session_scope(session_factory) as session:
            assert await crud.delete_trace(session, orgs["a"], trace["id"], actor="api-key:test") is True

        async with session_scope(session_factory) as session:
            assert (await session.execute(select(Comment).where(Comment.target_id == trace["id"]))).all() == []
            assert (await session.execute(select(Assignment).where(Assignment.target_id == trace["id"]))).all() == []
            assert (
                await session.execute(select(Notification).where(Notification.target_id == trace["id"]))
            ).all() == []

    async def test_export_subject_data_returns_complete_audited_bundle(self, session_factory, config, orgs):
        from hub.models import Comment, User

        rate_limiter = make_rate_limiter(config)
        subject_id = "subject-email@example.test"
        async with session_scope(session_factory) as session:
            trace = await contribute_trace(
                session,
                orgs["a"],
                config,
                rate_limiter,
                title="DSAR trace",
                context_text="Full context body",
                solution_text="Full solution body",
                tags=["privacy"],
                agent_type="support",
            )
            await crud.tag_trace_subjects(session, orgs["a"], trace["id"], [subject_id], actor="api-key:test")
            user = User(org_id=orgs["a"], email="dpo@example.test", role="security_admin")
            session.add(user)
            await session.flush()
            session.add(
                Comment(
                    org_id=orgs["a"],
                    target_type="trace",
                    target_id=trace["id"],
                    author_user_id=user.id,
                    body="annotation",
                )
            )

        async with session_scope(session_factory) as session:
            bundle = await crud.export_subject_data(session, orgs["a"], subject_id, actor="api-key:test")

        assert bundle["schema"] == "unimem.dsar-export.v1"
        assert bundle["count"] == 1
        assert len(bundle["digest"]) == 64
        exported = bundle["traces"][0]
        assert exported["context_text"] == "Full context body"
        assert exported["solution_text"] == "Full solution body"
        assert exported["comments"][0]["body"] == "annotation"

        async with session_scope(session_factory) as session:
            rows = (
                (await session.execute(select(AuditLogEntry).where(AuditLogEntry.action == "export_subject_data")))
                .scalars()
                .all()
            )
        assert len(rows) == 1
        assert subject_id not in rows[0].target_id and subject_id not in rows[0].summary

    async def test_erase_user_pseudonymizes_pii_and_removes_bindings(self, session_factory, orgs):
        from hub import manage
        from hub.models import Notification, ScimGroup, ScimGroupMembership, User

        async with session_scope(session_factory) as session:
            user = User(
                org_id=orgs["a"],
                email="departing@example.test",
                display_name="Departing Person",
                role="viewer",
                issuer="https://idp.example.test",
                external_subject="ext-999",
            )
            group = ScimGroup(org_id=orgs["a"], display_name="clinical")
            session.add_all([user, group])
            await session.flush()
            session.add(ScimGroupMembership(org_id=orgs["a"], group_id=group.id, user_id=user.id))
            session.add(
                Notification(
                    org_id=orgs["a"],
                    user_id=user.id,
                    kind="assign",
                    target_type="trace",
                    target_id=user.id,
                    summary="assigned",
                )
            )
            user_id = user.id

        assert await manage.erase_user(user_id, session_factory=session_factory) is True

        async with session_scope(session_factory) as session:
            erased = await session.get(User, user_id)
            assert erased is not None
            assert erased.email.endswith("@redacted.invalid") and "departing" not in erased.email
            assert erased.display_name == ""
            assert erased.issuer == "" and erased.external_subject == ""
            assert erased.disabled_at is not None
            assert (
                await session.execute(select(ScimGroupMembership).where(ScimGroupMembership.user_id == user_id))
            ).all() == []
            assert (await session.execute(select(Notification).where(Notification.user_id == user_id))).all() == []

    async def test_contribute_and_amend_redact_pii_when_compliance_policy_enabled(self, session_factory, config, orgs):
        from dataclasses import replace

        hipaa_config = replace(config, compliance_profile="hipaa", redact_pii=True)
        rate_limiter = make_rate_limiter(hipaa_config)
        async with session_scope(session_factory) as session:
            created = await contribute_trace(
                session,
                orgs["a"],
                hipaa_config,
                rate_limiter,
                title="Patient MRN: MRN-884210",
                context_text="Contact alice@example.test SSN 123-45-6789 DOB: 1984-05-12",
                solution_text="Called 415-555-0199 from 198.51.100.4",
                tags=["patient_email:alice@example.test"],
                agent_type="clinical",
            )
            amended = await crud.amend_trace(
                session,
                orgs["a"],
                created["id"],
                hipaa_config,
                rate_limiter,
                context_text="Followup +44 20 7946 0958",
            )
            stored = await session.get(Trace, created["id"])
            stored_amended = await session.get(Trace, amended["id"])

        for blob in (stored.title, stored.context_text, stored.solution_text, " ".join(stored.tags)):
            assert "MRN-884210" not in blob
            assert "alice@example.test" not in blob
            assert "123-45-6789" not in blob
            assert "1984-05-12" not in blob
            assert "415-555-0199" not in blob
            assert "198.51.100.4" not in blob
        assert "7946" not in stored_amended.context_text
