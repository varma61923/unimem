"""The `/api/v1/*` REST surface the UniMem Claude Code plugin speaks."""

from __future__ import annotations

import binascii
import hashlib
import json
import logging
import math

from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from hub import audit, auth, collab, commons, crud, events, rbac, scopes
from hub.abuse import RateLimited, TraceRejected, make_named_limiter, rate_limit_key, reject_unstorable_text
from hub.config import HubConfig
from hub.db import session_scope
from hub.market import add_market_routes
from hub.models import Organization, User, WebhookEndpoint
from hub.plans import EntitlementExceeded

logger = logging.getLogger("unimem.hub.rest")

API_PREFIX = "/api/v1"

ACTOR_REST_API = "rest-api"
ACTOR_REST_SIGNUP = "rest-api-signup"

_DEFAULT_SEARCH_LIMIT = 3
_MAX_SEARCH_LIMIT = 50

_MAX_NAME_CHARS = 200

_DEFAULT_AGENT_TYPE = "general"

# The capability a person needs for a route that only names a scope; mirrors
# rbac.TOOL_CAPABILITY (reads are view, writes curate, admin is security).
# Routes with finer needs pass `capability=` to require_scope.
_SCOPE_CAPABILITY = {
    scopes.SCOPE_READ: rbac.CAP_VIEW,
    scopes.SCOPE_WRITE: rbac.CAP_CURATE,
    scopes.SCOPE_ADMIN: rbac.CAP_SECURITY,
}


def _json_error(status: int, error: str, detail: str = "") -> JSONResponse:
    body: dict = {"error": error}
    if detail:
        body["detail"] = detail
    return JSONResponse(body, status_code=status)


async def _read_json(request: Request) -> dict | None:
    try:
        from unimem.frontier_protocol import validate_json_tree

        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate JSON object key")
                result[key] = value
            return result

        def reject_constant(_value):
            raise ValueError("non-finite JSON number")

        payload = json.loads(
            await request.body(),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
        validate_json_tree(payload)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, RecursionError):
        return None
    return payload if isinstance(payload, dict) else None


def _text(value: object, limit: int = 0) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    text = text.strip()
    return text[:limit] if limit else text


def _tags(value: object) -> list[str]:
    if isinstance(value, str):
        return [t.strip() for t in value.split(",") if t.strip()]
    if isinstance(value, list):
        return [_text(t) for t in value if _text(t)]
    return []


def add_rest_routes(
    app,
    session_factory,
    *,
    config: HubConfig,
    rate_limiter,
    trusted_proxy_hops: int = 0,
    signup_enabled: bool = False,
    oblivious_replica_resolver=None,
    oblivious_clearance_resolver=None,
    jwks_cache=None,
) -> None:
    """Register the `/api/v1/*` routes. Call only when the REST API is enabled."""

    from hub import delegation

    delegation.install(app, config)
    auth_limiter = make_named_limiter(config, config.auth_attempts_per_minute, config.auth_attempts_burst, "rest_auth")
    identity_provider = config.identity_provider()
    if jwks_cache is None and identity_provider is not None and identity_provider.jwks_uri:
        from hub.sso import build_jwks_cache

        jwks_cache = build_jwks_cache(identity_provider)
    signup_limiter = make_named_limiter(config, 1, 2, "signup")
    # Per-org ceiling on authenticated calls, the REST twin of the MCP
    # middleware's read limiter: the auth limiter above is refunded for a
    # valid key, so without this one a single key could drive unmetered
    # ranked search and memory queries through /api/v1.
    org_limiter = make_named_limiter(
        config, config.read_rate_limit_per_minute, config.read_rate_limit_burst, "rest_read"
    )

    async def _admit(request: Request, authenticated):
        async def delegated():
            denied = await delegation.admit_request(request, authenticated, config, session_factory)
            return (None, denied) if denied is not None else (authenticated, None)

        allowed, retry_after = await org_limiter.check(authenticated.org_id)
        if allowed:
            return await delegated()
        return None, JSONResponse(
            {"error": "rate_limited", "detail": "too many requests"},
            status_code=429,
            headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
        )

    async def _authenticate(request: Request):
        client_key = rate_limit_key(request, trusted_proxy_hops)
        raw_key = request.headers.get("X-API-Key", "")
        authorization = request.headers.get("authorization", "")
        if not raw_key and authorization.lower().startswith("bearer "):
            candidate = authorization[len("bearer ") :].strip()
            if candidate.startswith(auth._KEY_PREFIX):
                raw_key = candidate

        # Fast path for in-memory verified keys: avoid two DB writes (check + refund) on every request.
        cached = auth.cached_key(raw_key) if raw_key else None
        if cached is not None:
            peek = getattr(auth_limiter, "peek_blocked", None)
            if peek is not None:
                blocked, retry_after = peek(client_key)
                if blocked:
                    return None, JSONResponse(
                        {"error": "rate_limited", "detail": "too many requests"},
                        status_code=429,
                        headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
                    )
            return await _admit(request, cached)

        allowed, retry_after = await auth_limiter.check(client_key)
        if not allowed:
            return None, JSONResponse(
                {"error": "rate_limited", "detail": "too many requests"},
                status_code=429,
                headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
            )
        if not raw_key and authorization.lower().startswith("bearer "):
            bearer = authorization[len("bearer ") :].strip()
            from hub.sso import looks_like_jwt

            if identity_provider is not None and looks_like_jwt(bearer):
                async with session_scope(session_factory, operator=True) as session:
                    person = await auth.verify_user_token(
                        session,
                        bearer,
                        identity_provider,
                        jwks_cache=jwks_cache,
                    )
                if person is not None:
                    from hub import rbac

                    auth_limiter.refund(client_key)
                    return await _admit(
                        request,
                        auth.UserPrincipal(
                            person.org_id,
                            f"user:{person.id}",
                            rbac.scopes_of(person.role),
                            role=person.role,
                        ),
                    )
            return None, _json_error(401, "unauthorized", "OIDC bearer token was rejected or is not linked")
        if not raw_key:
            return None, _json_error(401, "unauthorized", "X-API-Key or linked OIDC bearer token is required")
        async with session_scope(session_factory, operator=True) as session:
            authenticated = await auth.verify_api_key(session, raw_key)
        if authenticated is None:
            return None, _json_error(401, "unauthorized", "that key was not accepted")
        # Cold-cache verification succeeded; refund the attempt token.
        auth_limiter.refund(client_key)
        return await _admit(request, authenticated)

    def _require_scope(authenticated, required: str, capability: str | None = None) -> Response | None:
        if not scopes.satisfies(authenticated.scopes, required):
            return _json_error(
                403,
                "forbidden",
                f"this key does not carry the '{required}' scope",
            )
        if isinstance(authenticated, auth.UserPrincipal):
            # A person is also bound by their role's capabilities, as on MCP:
            # an analyst holds `write` but not `curate`, so without this check
            # REST let them contribute traces and forget memory records.
            needed = capability or _SCOPE_CAPABILITY.get(required, rbac.CAP_SECURITY)
            if not rbac.has_capability(authenticated.role, needed):
                return _json_error(
                    403,
                    "forbidden",
                    f"role '{authenticated.role}' does not grant the '{needed}' capability",
                )
        return None

    def _actor(authenticated) -> str:
        if authenticated.key_prefix.startswith("user:"):
            return authenticated.key_prefix
        return audit.actor_for_api_key(authenticated.key_prefix)

    def _map_exception(exc: Exception) -> Response:
        if isinstance(exc, auth.PersonRequiredError):
            return _json_error(403, "person_required", str(exc))
        if isinstance(exc, PermissionError):
            return _json_error(403, "forbidden", str(exc))
        if isinstance(exc, collab.CollabNotFound):
            return _json_error(404, "not_found", str(exc))
        if isinstance(exc, crud.IdempotencyKeyConflict):
            return _json_error(409, "conflict", str(exc))
        if isinstance(exc, EntitlementExceeded):
            return _json_error(402, "entitlement_exceeded", str(exc))
        if isinstance(exc, RateLimited):
            return JSONResponse(
                {"error": "rate_limited", "detail": str(exc)},
                status_code=429,
                headers={"Retry-After": str(max(1, math.ceil(exc.retry_after or 1)))},
            )
        if isinstance(exc, TraceRejected):
            return _json_error(400, "rejected", str(exc))
        if isinstance(exc, events.EventError):
            return _json_error(400, "bad_request", str(exc))
        if isinstance(exc, (commons.CommonsInputError, collab.CollabError, ValueError, TypeError)):
            return _json_error(400, "bad_request", str(exc))
        raise exc

    async def _require_person(session, authenticated) -> auth.AuthenticatedUser:
        if not isinstance(authenticated, auth.UserPrincipal):
            raise auth.PersonRequiredError(
                "this action requires a signed-in person (an OIDC bearer token "
                "linked via `hub.manage link-sso`), not just an org's API key."
            )
        user_id = authenticated.key_prefix.removeprefix("user:")
        user = await session.get(User, user_id)
        if user is None or user.org_id != authenticated.org_id or user.disabled_at is not None:
            raise PermissionError("signed-in user is unavailable")
        return auth.AuthenticatedUser(id=user.id, org_id=user.org_id, role=user.role, email=user.email)

    async def _gate(
        request: Request,
        required_scope: str,
        capability: str | None = None,
        *,
        require_json_body: bool = False,
    ):
        authenticated, denied = await _authenticate(request)
        if denied is not None:
            return None, None, denied
        denied = _require_scope(authenticated, required_scope, capability)
        if denied is not None:
            return None, None, denied
        if not require_json_body:
            return authenticated, {}, None
        payload = await _read_json(request)
        if payload is None:
            return None, None, _json_error(400, "bad_request", "body must be a JSON object")
        return authenticated, payload, None

    async def create_key(request: Request) -> Response:
        """`POST /api/v1/keys` -> `{"api_key", "org_id"}`."""
        allowed, retry_after = await signup_limiter.check(rate_limit_key(request, trusted_proxy_hops))
        if not allowed:
            return JSONResponse(
                {"error": "rate_limited", "detail": "too many signups from this address"},
                status_code=429,
                headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
            )
        payload = await _read_json(request)
        if payload is None:
            return _json_error(400, "bad_request", "body must be a JSON object")

        email = _text(payload.get("email"), _MAX_NAME_CHARS)
        display_name = _text(payload.get("display_name"), _MAX_NAME_CHARS)
        org_name = display_name or (email.split("@", 1)[0] if email else "")
        if not org_name:
            return _json_error(400, "bad_request", "one of display_name or email is required")
        try:
            reject_unstorable_text(org_name, "display_name")
        except ValueError as exc:
            return _json_error(400, "bad_request", str(exc))

        async with session_scope(session_factory, operator=True) as session:
            org = Organization(name=org_name)
            session.add(org)
            await session.flush()
            issued = await auth.issue_api_key(session, org.id)
            await audit.record(
                session,
                actor=ACTOR_REST_SIGNUP,
                action="create_org",
                org_id=org.id,
                target_type="org",
                target_id=org.id,
                summary=f"name={org_name!r} via {API_PREFIX}/keys",
            )
            org_id = org.id
        return JSONResponse(
            {"api_key": issued.raw_key, "org_id": org_id},
            status_code=201,
            headers={"Cache-Control": "no-store"},
        )

    def _parse_trace_fields(payload: dict) -> tuple[dict | None, Response | None]:
        title = _text(payload.get("title"))
        context_text = _text(payload.get("context_text"))
        solution_text = _text(payload.get("solution_text"))
        missing = [
            name
            for name, value in (
                ("title", title),
                ("context_text", context_text),
                ("solution_text", solution_text),
            )
            if not value
        ]
        if missing:
            return None, _json_error(400, "bad_request", f"missing required field(s): {', '.join(missing)}")
        outcome = payload.get("outcome")
        if outcome is not None and not isinstance(outcome, dict):
            return None, _json_error(400, "bad_request", "outcome must be a JSON object")
        return {
            "title": title,
            "context_text": context_text,
            "solution_text": solution_text,
            "tags": _tags(payload.get("tags")),
            "agent_type": _text(payload.get("agent_type")) or _DEFAULT_AGENT_TYPE,
            "agent_id": _text(payload.get("agent_id")),
            "profile": _text(payload.get("profile")),
            "outcome": outcome,
            "idempotency_key": _text(payload.get("idempotency_key")) or None,
            "scopes": _tags(payload.get("scopes")),
            "valid_from": _text(payload.get("valid_from")) or None,
            "valid_until": _text(payload.get("valid_until")) or None,
        }, None

    async def _commit_trace(authenticated, fields: dict) -> dict:
        actor = authenticated.key_prefix if authenticated.key_prefix.startswith("user:") else ACTOR_REST_API
        async with session_scope(session_factory, org_id=authenticated.org_id) as session:
            return await crud.contribute_trace(
                session,
                authenticated.org_id,
                config,
                rate_limiter,
                actor=actor,
                **fields,
            )

    async def contribute(request: Request) -> Response:
        """`POST /api/v1/traces` -> `{"id", "quarantined", ...}`."""
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_WRITE, rbac.CAP_CURATE, require_json_body=True
        )
        if denied is not None:
            return denied
        fields, err = _parse_trace_fields(payload)
        if err is not None:
            return err
        assert fields is not None
        try:
            result = await _commit_trace(authenticated, fields)
        except (
            TraceRejected,
            crud.IdempotencyKeyConflict,
            EntitlementExceeded,
            RateLimited,
            PermissionError,
            ValueError,
        ) as exc:
            return _map_exception(exc)
        return JSONResponse(result, status_code=201)

    async def search(request: Request) -> Response:
        """`POST /api/v1/traces/search` -> `{"results": [...]}`."""
        authenticated, denied = await _authenticate(request)
        if denied is not None:
            return denied
        denied = _require_scope(authenticated, scopes.SCOPE_READ)
        if denied is not None:
            return denied

        payload = await _read_json(request)
        if payload is None:
            return _json_error(400, "bad_request", "body must be a JSON object")

        query = _text(payload.get("q"))
        if not query:
            return _json_error(400, "bad_request", "q is required")
        try:
            limit = int(payload.get("limit", _DEFAULT_SEARCH_LIMIT))
        except (TypeError, ValueError, OverflowError):
            limit = _DEFAULT_SEARCH_LIMIT
        limit = max(1, min(limit, _MAX_SEARCH_LIMIT))
        scope = _text(payload.get("scope"))
        as_of = _text(payload.get("as_of")) or None

        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                found = await crud.search_traces(
                    session,
                    authenticated.org_id,
                    query=query,
                    limit=limit,
                    brief=True,
                    scope=scope,
                    as_of=as_of,
                )
                if config.audit_read_access:
                    actor = (
                        authenticated.key_prefix
                        if authenticated.key_prefix.startswith("user:")
                        else audit.actor_for_api_key(authenticated.key_prefix)
                    )
                    await audit.record(
                        session,
                        actor=actor,
                        action="search_traces",
                        org_id=authenticated.org_id,
                        target_type="trace",
                        summary=f"results={len(found.get('traces', []))}",
                    )
        except ValueError as exc:
            return _json_error(400, "bad_request", str(exc))
        results = []
        for trace in found.get("traces", []):
            row = dict(trace)
            row["contributor_name"] = trace.get("contributor", "")
            results.append(row)
        return JSONResponse({"results": results})

    async def telemetry(request: Request) -> Response:
        """`POST /api/v1/telemetry/{install,ping,triggers}` -> 204."""
        authenticated, denied = await _authenticate(request)
        if denied is not None:
            return denied
        return Response(status_code=204)

    async def oblivious_pir(request: Request) -> Response:
        """One replica of the two-server XOR-PIR protocol; clearance is key-derived."""
        import base64

        if oblivious_replica_resolver is None or oblivious_clearance_resolver is None:
            return _json_error(503, "unavailable", "oblivious recall is not configured on this Hub replica")
        authenticated, denied = await _authenticate(request)
        if denied is not None:
            return denied
        denied = _require_scope(authenticated, scopes.SCOPE_READ)
        if denied is not None:
            return denied
        try:
            from unimem import oblivious

            ceiling = oblivious_clearance_resolver(authenticated)
            replica = oblivious_replica_resolver(authenticated.org_id, ceiling)
            if not callable(getattr(replica, "handle", None)) or not callable(getattr(replica, "handle_many", None)):
                raise TypeError("oblivious resolver must return a two-server PIR endpoint adapter")
            payload = await _read_json(request)
            if payload is None:
                raise ValueError("body must be a JSON object")
            cluster = payload.get("cluster")
            if not isinstance(cluster, str) or not cluster or len(cluster.encode()) > 96:
                raise ValueError("cluster must be a string of 1..96 bytes")
            encoded_many = payload.get("shares")
            encoded = payload.get("share")
            if encoded_many is not None and encoded is not None:
                raise ValueError("supply share or shares, never both")

            def decode_share(value: object) -> bytes:
                if not isinstance(value, str) or len(value) > 172:
                    raise ValueError("PIR share must be a base64 string of at most 172 characters")
                return base64.b64decode(value, validate=True)

            if encoded_many is not None:
                if not isinstance(encoded_many, list) or len(encoded_many) > oblivious.MAX_BLOCKS_PER_CLUSTER:
                    raise ValueError("PIR shares must be a bounded array")
                shares = [decode_share(item) for item in encoded_many]
                result = await run_in_threadpool(replica.handle_many, cluster, shares)
            else:
                share = None if encoded is None else decode_share(encoded)
                result = await run_in_threadpool(replica.handle, cluster, share)
            if isinstance(result, bytes):
                return JSONResponse({"answer": base64.b64encode(result).decode("ascii")})
            if isinstance(result, list):
                return JSONResponse({"answers": [base64.b64encode(item).decode("ascii") for item in result]})
            return JSONResponse(result)
        except (ValueError, KeyError, TypeError, binascii.Error) as exc:
            return _json_error(400, "bad_request", str(exc))

    from hub.memory_embedding import ProjectionFactory
    from hub.memory_records import add_memory_routes

    if not hasattr(app.state, "memory_projection_factory"):
        app.state.memory_projection_factory = ProjectionFactory(session_factory, config.database_url)
    add_memory_routes(app, session_factory, authenticate=_authenticate, require_scope=_require_scope)
    from hub.learning import add_routes as add_learning_routes

    add_learning_routes(app, session_factory, authenticate=_authenticate, require_scope=_require_scope)
    add_market_routes(app, session_factory, config=config, authenticate=_authenticate, require_scope=_require_scope)
    from hub import transparency

    transparency.add_routes(
        app, session_factory, authenticate=_authenticate, require_scope=_require_scope, config=config
    )
    from hub import incidents

    incidents.add_routes(app, session_factory, authenticate=_authenticate, require_scope=_require_scope, config=config)
    from hub import pooled

    pooled.add_routes(app, session_factory, authenticate=_authenticate, require_scope=_require_scope, config=config)
    from hub import policies

    policies.add_routes(app, session_factory, authenticate=_authenticate, require_scope=_require_scope, config=config)
    from hub import attestation

    attestation.add_routes(
        app, session_factory, authenticate=_authenticate, require_scope=_require_scope, config=config
    )

    async def whoami(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        return JSONResponse(
            {
                "org_id": authenticated.org_id,
                "actor": _actor(authenticated),
                "scopes": list(authenticated.scopes) if authenticated.scopes is not None else list(scopes.ALL_SCOPES),
                "principal_type": "user" if isinstance(authenticated, auth.UserPrincipal) else "api_key",
                **({"role": authenticated.role} if isinstance(authenticated, auth.UserPrincipal) else {}),
            }
        )

    async def usage(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_ANALYZE)
        if denied is not None:
            return denied
        async with session_scope(session_factory, org_id=authenticated.org_id) as session:
            return JSONResponse(await crud.entitlements(session, authenticated.org_id))

    async def list_traces(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        query = _text(request.query_params.get("q"))
        raw_tags = request.query_params.getlist("tags")
        tags = [t for raw in raw_tags for t in _tags(raw)] or None
        try:
            limit = int(request.query_params.get("limit", "20"))
        except (TypeError, ValueError, OverflowError):
            limit = 20
        try:
            offset = int(request.query_params.get("offset", "0"))
        except (TypeError, ValueError, OverflowError):
            offset = 0
        brief = request.query_params.get("brief", "false").lower() in ("1", "true", "yes")
        scope = _text(request.query_params.get("scope"))
        as_of = _text(request.query_params.get("as_of")) or None
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                found = await crud.search_traces(
                    session,
                    authenticated.org_id,
                    query=query,
                    tags=tags,
                    limit=limit,
                    offset=offset,
                    brief=brief,
                    scope=scope,
                    as_of=as_of,
                )
                if config.audit_read_access:
                    await audit.record(
                        session,
                        actor=_actor(authenticated),
                        action="search_traces",
                        org_id=authenticated.org_id,
                        target_type="trace",
                        summary=f"results={len(found.get('traces', []))}",
                    )
        except (ValueError, PermissionError) as exc:
            return _map_exception(exc)
        return JSONResponse(found)

    async def contribute_batch(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_WRITE, rbac.CAP_CURATE, require_json_body=True
        )
        if denied is not None:
            return denied
        items = payload.get("traces")
        if not isinstance(items, list) or not (1 <= len(items) <= 25):
            return _json_error(400, "bad_request", "traces must be a list of 1..25 trace objects")
        results = []
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                results.append({"index": idx, "ok": False, "error": "bad_request", "detail": "item must be an object"})
                continue
            fields, err = _parse_trace_fields(item)
            if err is not None:
                results.append(
                    {
                        "index": idx,
                        "ok": False,
                        "error": "bad_request",
                        "detail": "title, context_text, solution_text (and optional object outcome) must be valid",
                    }
                )
                continue
            assert fields is not None
            try:
                res = await _commit_trace(authenticated, fields)
                results.append({"index": idx, "ok": True, **res})
            except (
                TraceRejected,
                crud.IdempotencyKeyConflict,
                EntitlementExceeded,
                RateLimited,
                PermissionError,
                ValueError,
            ) as exc:
                results.append({"index": idx, "ok": False, "error": type(exc).__name__, "detail": str(exc)})
        return JSONResponse({"results": results})

    async def content_search(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_READ, rbac.CAP_SECURITY, require_json_body=True
        )
        if denied is not None:
            return denied
        pattern = _text(payload.get("pattern"))
        if not pattern:
            return _json_error(400, "bad_request", "pattern is required")
        raw_regex = payload.get("regex", False)
        if type(raw_regex) is not bool:
            return _json_error(400, "bad_request", "regex must be true or false")
        regex = raw_regex
        try:
            limit = int(payload.get("limit", 100))
        except (TypeError, ValueError, OverflowError):
            limit = 100
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                results = await crud.search_trace_content(
                    session, authenticated.org_id, pattern, regex=regex, limit=limit
                )
                if config.audit_read_access:
                    await audit.record(
                        session,
                        actor=_actor(authenticated),
                        action="search_trace_content",
                        org_id=authenticated.org_id,
                        target_type="trace",
                        summary=f"results={len(results)}",
                    )
        except (ValueError, PermissionError) as exc:
            return _map_exception(exc)
        return JSONResponse({"results": results})

    async def get_trace_by_id(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        trace_id = request.path_params["trace_id"]
        async with session_scope(session_factory, org_id=authenticated.org_id) as session:
            trace = await crud.get_trace(session, authenticated.org_id, trace_id)
            if trace is None:
                return _json_error(404, "not_found", f"no trace with id {trace_id}")
            if config.audit_read_access:
                await audit.record(
                    session,
                    actor=_actor(authenticated),
                    action="get_trace",
                    org_id=authenticated.org_id,
                    target_type="trace",
                    target_id=trace_id,
                )
            return JSONResponse(trace)

    async def amend_trace_by_id(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_WRITE, rbac.CAP_CURATE, require_json_body=True
        )
        if denied is not None:
            return denied
        trace_id = request.path_params["trace_id"]
        outcome = payload.get("outcome")
        if outcome is not None and not isinstance(outcome, dict):
            return _json_error(400, "bad_request", "outcome must be a JSON object")
        raw_tags = payload.get("tags")
        if raw_tags is not None and not (
            isinstance(raw_tags, str)
            or (isinstance(raw_tags, list) and all(isinstance(item, str) for item in raw_tags))
        ):
            return _json_error(400, "bad_request", "tags must be a string or list of strings")
        parsed_tags = _tags(raw_tags) if raw_tags is not None else None
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                amended = await crud.amend_trace(
                    session,
                    authenticated.org_id,
                    trace_id,
                    config,
                    rate_limiter,
                    title=payload.get("title"),
                    context_text=payload.get("context_text"),
                    solution_text=payload.get("solution_text"),
                    tags=parsed_tags,
                    outcome=outcome,
                    actor=_actor(authenticated),
                    idempotency_key=_text(payload.get("idempotency_key")) or None,
                )
        except (
            TraceRejected,
            crud.IdempotencyKeyConflict,
            EntitlementExceeded,
            RateLimited,
            PermissionError,
            ValueError,
        ) as exc:
            return _map_exception(exc)
        if amended is None:
            return _json_error(404, "not_found", f"no trace with id {trace_id}")
        return JSONResponse(amended)

    async def vote_trace_by_id(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_WRITE, rbac.CAP_ANALYZE, require_json_body=True
        )
        if denied is not None:
            return denied
        trace_id = request.path_params["trace_id"]
        vote = _text(payload.get("vote"))
        if not vote:
            return _json_error(400, "bad_request", "vote ('up' or 'down') is required")
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                wired = await crud.vote_trace(
                    session,
                    authenticated.org_id,
                    trace_id,
                    vote,
                    _text(payload.get("feedback_tag")),
                    _text(payload.get("feedback_text")),
                    actor=_actor(authenticated),
                )
        except (ValueError, PermissionError) as exc:
            return _map_exception(exc)
        if wired is None:
            return _json_error(404, "not_found", f"no trace with id {trace_id}")
        return JSONResponse(wired)

    async def delete_trace_by_id(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_ADMIN, rbac.CAP_SECURITY)
        if denied is not None:
            return denied
        trace_id = request.path_params["trace_id"]
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                deleted = await crud.delete_trace(session, authenticated.org_id, trace_id, actor=_actor(authenticated))
        except PermissionError as exc:
            return _map_exception(exc)
        if not deleted:
            return _json_error(404, "not_found", f"no trace with id {trace_id}")
        return JSONResponse({"id": trace_id, "deleted": True})

    async def list_all_tags(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        async with session_scope(session_factory, org_id=authenticated.org_id) as session:
            tags = await crud.list_tags(session, authenticated.org_id)
        return JSONResponse({"tags": tags})

    async def holdout_assign_route(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_WRITE, rbac.CAP_DEPLOY, require_json_body=True
        )
        if denied is not None:
            return denied
        trace_ids = payload.get("trace_ids")
        occasion_id = _text(payload.get("occasion_id"))
        pinned = payload.get("pinned")
        if not isinstance(trace_ids, list) or not occasion_id:
            return _json_error(400, "bad_request", "trace_ids (list) and occasion_id are required")
        if pinned is not None and (not isinstance(pinned, list) or any(not isinstance(item, str) for item in pinned)):
            return _json_error(400, "bad_request", "pinned must be a list of trace id strings")
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.holdout_assign(
                    session,
                    authenticated.org_id,
                    trace_ids,
                    occasion_id,
                    actor=_actor(authenticated),
                    pinned=pinned,
                )
        except (ValueError, PermissionError) as exc:
            return _map_exception(exc)
        return JSONResponse(result)

    async def record_outcome_route(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_WRITE, rbac.CAP_ANALYZE, require_json_body=True
        )
        if denied is not None:
            return denied
        occasion_id = _text(payload.get("occasion_id"))
        succeeded = payload.get("succeeded")
        if not occasion_id or not isinstance(succeeded, bool):
            return _json_error(400, "bad_request", "occasion_id and boolean succeeded are required")
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.record_occasion_outcome(
                    session, authenticated.org_id, occasion_id, succeeded, actor=_actor(authenticated)
                )
        except (ValueError, PermissionError) as exc:
            return _map_exception(exc)
        return JSONResponse(result)

    async def fleet_outcomes_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_ANALYZE)
        if denied is not None:
            return denied
        agent_type = _text(request.query_params.get("agent_type"))
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                report = await crud.fleet_outcomes(session, authenticated.org_id, agent_type=agent_type)
                report["causal"] = await crud.causal_effects(session, authenticated.org_id)
        except ValueError as exc:
            return _map_exception(exc)
        return JSONResponse(report)

    async def working_set_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        try:
            budget_chars = int(request.query_params.get("budget_chars", str(crud.DEFAULT_WORKING_SET_CHARS)))
        except (TypeError, ValueError, OverflowError):
            budget_chars = crud.DEFAULT_WORKING_SET_CHARS
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.working_set(session, authenticated.org_id, budget_chars=budget_chars)
        except ValueError as exc:
            return _map_exception(exc)
        return JSONResponse(result)

    async def value_delivered_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_ANALYZE)
        if denied is not None:
            return denied
        raw_vpo = request.query_params.get("value_per_occasion")
        vpo = None
        if raw_vpo is not None and raw_vpo != "":
            try:
                vpo = float(raw_vpo)
            except ValueError:
                return _json_error(400, "bad_request", "value_per_occasion must be a finite number")
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.value_delivered(
                    session,
                    authenticated.org_id,
                    value_per_occasion=vpo,
                    signing_key=config.ledger_signing_key,
                )
        except ValueError as exc:
            return _map_exception(exc)
        return JSONResponse(result)

    async def list_trace_comments(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        trace_id = request.path_params["trace_id"]
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                comments = await collab.list_comments(session, authenticated.org_id, trace_id)
        except (collab.CollabError, collab.CollabNotFound) as exc:
            return _map_exception(exc)
        return JSONResponse({"comments": comments})

    async def add_trace_comment(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_WRITE, rbac.CAP_CURATE, require_json_body=True
        )
        if denied is not None:
            return denied
        trace_id = request.path_params["trace_id"]
        body = _text(payload.get("body"))
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                person = await _require_person(session, authenticated)
                result = await collab.add_comment(session, authenticated.org_id, person, trace_id, body)
        except (auth.PersonRequiredError, PermissionError, collab.CollabError, collab.CollabNotFound) as exc:
            return _map_exception(exc)
        return JSONResponse(result, status_code=201)

    async def assign_trace_route(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_WRITE, rbac.CAP_CURATE, require_json_body=True
        )
        if denied is not None:
            return denied
        trace_id = request.path_params["trace_id"]
        user_id = _text(payload.get("user_id"))
        if not user_id:
            return _json_error(400, "bad_request", "user_id is required")
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                person = await _require_person(session, authenticated)
                result = await collab.assign(session, authenticated.org_id, person, trace_id, user_id)
        except (auth.PersonRequiredError, PermissionError, collab.CollabError, collab.CollabNotFound) as exc:
            return _map_exception(exc)
        return JSONResponse(result)

    async def unassign_trace_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_WRITE, rbac.CAP_CURATE)
        if denied is not None:
            return denied
        trace_id = request.path_params["trace_id"]
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                person = await _require_person(session, authenticated)
                cleared = await collab.unassign(session, authenticated.org_id, person, trace_id)
        except (auth.PersonRequiredError, PermissionError, collab.CollabError, collab.CollabNotFound) as exc:
            return _map_exception(exc)
        return JSONResponse({"cleared": cleared})

    async def list_notifications_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        unread_only = request.query_params.get("unread_only", "false").lower() in ("1", "true", "yes")
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                person = await _require_person(session, authenticated)
                notifications = await collab.list_my_notifications(
                    session, authenticated.org_id, person, unread_only=unread_only
                )
        except (auth.PersonRequiredError, PermissionError) as exc:
            return _map_exception(exc)
        return JSONResponse({"notifications": notifications})

    async def mark_notification_read_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        notification_id = request.path_params["notification_id"]
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                person = await _require_person(session, authenticated)
                found = await collab.mark_notification_read(session, authenticated.org_id, person, notification_id)
        except (auth.PersonRequiredError, PermissionError) as exc:
            return _map_exception(exc)
        if not found:
            return _json_error(404, "not_found", f"no notification with id {notification_id}")
        return JSONResponse({"id": notification_id, "read": True})

    async def tag_subjects_route(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_WRITE, rbac.CAP_SECURITY, require_json_body=True
        )
        if denied is not None:
            return denied
        trace_id = request.path_params["trace_id"]
        subject_ids = payload.get("subject_ids")
        if not isinstance(subject_ids, list):
            return _json_error(400, "bad_request", "subject_ids must be a list")
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.tag_trace_subjects(
                    session, authenticated.org_id, trace_id, subject_ids, actor=_actor(authenticated)
                )
        except (ValueError, PermissionError) as exc:
            return _map_exception(exc)
        if result is None:
            return _json_error(404, "not_found", f"no trace with id {trace_id}")
        return JSONResponse(result)

    async def find_subject_traces_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_SECURITY)
        if denied is not None:
            return denied
        subject_id = request.path_params["subject_id"]
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                results = await crud.find_traces_by_subject(session, authenticated.org_id, subject_id)
                if config.audit_read_access:
                    await audit.record(
                        session,
                        actor=_actor(authenticated),
                        action="find_traces_by_subject",
                        org_id=authenticated.org_id,
                        target_type="subject",
                        summary=f"matches={len(results)}",
                    )
        except ValueError as exc:
            return _map_exception(exc)
        return JSONResponse({"results": results})

    async def export_subject_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_ADMIN, rbac.CAP_SECURITY)
        if denied is not None:
            return denied
        subject_id = request.path_params["subject_id"]
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.export_subject_data(
                    session, authenticated.org_id, subject_id, actor=_actor(authenticated)
                )
        except ValueError as exc:
            return _map_exception(exc)
        return JSONResponse(result)

    async def purge_subject_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_ADMIN, rbac.CAP_SECURITY)
        if denied is not None:
            return denied
        subject_id = request.path_params["subject_id"]
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.purge_traces_by_subject(
                    session, authenticated.org_id, subject_id, actor=_actor(authenticated)
                )
        except (ValueError, PermissionError) as exc:
            return _map_exception(exc)
        return JSONResponse(result)

    def _webhook_summary(endpoint: WebhookEndpoint, *, target_url_hash: str = "") -> dict:
        try:
            decrypted = events.endpoint_url(config.cipher(), endpoint)
            destination = events.destination_label(decrypted)
            url_sha256 = hashlib.sha256(decrypted.encode("utf-8")).hexdigest()
        except Exception:  # noqa: BLE001 - unreadable encrypted URL must not break listing
            destination = "[redacted webhook destination]"
            url_sha256 = ""
        row = {
            "id": endpoint.id,
            "events": list(endpoint.events or ()),
            "enabled": endpoint.enabled,
            "key_version": endpoint.key_version,
            "destination": destination,
            "url_sha256": url_sha256,
            "created_at": endpoint.created_at.isoformat() if endpoint.created_at else None,
        }
        if target_url_hash:
            row["matches_url"] = bool(url_sha256 and url_sha256 == target_url_hash)
        return row

    async def list_webhook_events_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        return JSONResponse(
            {
                "events": [
                    {"name": spec.name, "description": spec.describe, "fields": list(spec.fields)}
                    for spec in events.EVENT_TYPES.values()
                ]
            }
        )

    async def list_webhooks_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_ADMIN, rbac.CAP_SECURITY)
        if denied is not None:
            return denied
        check_url = _text(request.query_params.get("url"))
        target_hash = hashlib.sha256(check_url.encode("utf-8")).hexdigest() if check_url else ""
        async with session_scope(session_factory, org_id=authenticated.org_id) as session:
            endpoints = await events.endpoints_for(session, authenticated.org_id)
        return JSONResponse({"webhooks": [_webhook_summary(ep, target_url_hash=target_hash) for ep in endpoints]})

    def _require_webhook_signer() -> Response | None:
        if config.ledger_signing_key:
            return None
        return _json_error(
            503,
            "webhook_signer_unconfigured",
            "HUB_LEDGER_SIGNING_KEY is required to derive webhook signing secrets",
        )

    async def _find_webhook_endpoint(session, org_id: str, endpoint_id: str) -> WebhookEndpoint | None:
        if not crud._is_uuid(endpoint_id):
            return None
        return (
            await session.execute(
                select(WebhookEndpoint).where(
                    WebhookEndpoint.id == endpoint_id,
                    WebhookEndpoint.org_id == org_id,
                )
            )
        ).scalar_one_or_none()

    async def create_webhook_route(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_ADMIN, rbac.CAP_SECURITY, require_json_body=True
        )
        if denied is not None:
            return denied
        signer_err = _require_webhook_signer()
        if signer_err is not None:
            return signer_err
        url = _text(payload.get("url"))
        if not url:
            return _json_error(400, "bad_request", "url is required")
        raw_events = payload.get("events")
        if raw_events is not None:
            if not isinstance(raw_events, list) or any(not isinstance(item, str) for item in raw_events):
                return _json_error(400, "bad_request", "events must be a list of event type names")
            chosen_events = [item.strip() for item in raw_events if item.strip()]
            if not chosen_events:
                return _json_error(400, "bad_request", "events must contain at least one event type")
        else:
            chosen_events = None
        try:
            await events.validate_destination(
                url,
                allowlist=config.webhook_allowlist(),
                allow_insecure_http=config.webhook_allow_insecure_http,
            )
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                endpoint, secret = await events.add_endpoint(
                    session,
                    authenticated.org_id,
                    url,
                    events=chosen_events,
                    signing_key=config.ledger_signing_key,
                    cipher=config.cipher(),
                    allowlist=config.webhook_allowlist(),
                    allow_insecure_http=config.webhook_allow_insecure_http,
                )
                await audit.record(
                    session,
                    actor=_actor(authenticated),
                    action="webhook.add",
                    org_id=authenticated.org_id,
                    target_type="webhook_endpoint",
                    target_id=endpoint.id,
                    summary=f"{events.destination_label(url)} ({len(endpoint.events)} event types)",
                )
                body = _webhook_summary(endpoint)
        except events.EventError as exc:
            return _map_exception(exc)
        return JSONResponse({**body, "secret": secret}, status_code=201, headers={"Cache-Control": "no-store"})

    async def update_webhook_route(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_ADMIN, rbac.CAP_SECURITY, require_json_body=True
        )
        if denied is not None:
            return denied
        endpoint_id = request.path_params["endpoint_id"]
        allowed_fields = {"events", "enabled", "url"}
        unknown_fields = sorted(set(payload) - allowed_fields)
        if unknown_fields:
            return _json_error(400, "bad_request", f"unknown webhook field(s): {', '.join(unknown_fields)}")
        if not payload:
            return _json_error(400, "bad_request", "at least one of events, enabled, or url is required")

        chosen_events = None
        if "events" in payload:
            raw_events = payload.get("events")
            if not isinstance(raw_events, list) or any(not isinstance(item, str) for item in raw_events):
                return _json_error(400, "bad_request", "events must be a list of event type names")
            chosen_events = sorted({item.strip() for item in raw_events if item.strip()})
            if not chosen_events:
                return _json_error(400, "bad_request", "events must contain at least one event type")
            unknown = [name for name in chosen_events if name not in events.EVENT_TYPES]
            if unknown:
                return _json_error(
                    400,
                    "bad_request",
                    f"unknown event type(s): {', '.join(unknown)}; known types: {', '.join(events.EVENT_NAMES)}",
                )

        enabled = payload.get("enabled")
        if "enabled" in payload and type(enabled) is not bool:
            return _json_error(400, "bad_request", "enabled must be true or false")

        new_url = payload.get("url")
        validated_url = None
        if "url" in payload:
            if not isinstance(new_url, str) or not new_url.strip():
                return _json_error(400, "bad_request", "url must be a nonempty string")
            validated_url = new_url.strip()

        try:
            if validated_url is not None:
                await events.validate_destination(
                    validated_url,
                    allowlist=config.webhook_allowlist(),
                    allow_insecure_http=config.webhook_allow_insecure_http,
                )
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                endpoint = await _find_webhook_endpoint(session, authenticated.org_id, endpoint_id)
                if endpoint is None:
                    return _json_error(404, "not_found", f"no webhook endpoint with id {endpoint_id}")
                if chosen_events is not None:
                    endpoint.events = chosen_events
                if "enabled" in payload:
                    endpoint.enabled = enabled
                if validated_url is not None:
                    endpoint.url = events.encrypt_destination(
                        config.cipher(), authenticated.org_id, endpoint.id, validated_url
                    )
                changed = sorted(payload)
                await audit.record(
                    session,
                    actor=_actor(authenticated),
                    action="webhook.update",
                    org_id=authenticated.org_id,
                    target_type="webhook_endpoint",
                    target_id=endpoint.id,
                    summary=f"fields={','.join(changed)}",
                )
                body = _webhook_summary(endpoint)
        except events.EventError as exc:
            return _map_exception(exc)
        return JSONResponse(body)

    async def delete_webhook_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_ADMIN, rbac.CAP_SECURITY)
        if denied is not None:
            return denied
        endpoint_id = request.path_params["endpoint_id"]
        async with session_scope(session_factory, org_id=authenticated.org_id) as session:
            endpoint = await _find_webhook_endpoint(session, authenticated.org_id, endpoint_id)
            if endpoint is None:
                return _json_error(404, "not_found", f"no webhook endpoint with id {endpoint_id}")
            endpoint.enabled = False
            await audit.record(
                session,
                actor=_actor(authenticated),
                action="webhook.disable",
                org_id=authenticated.org_id,
                target_type="webhook_endpoint",
                target_id=endpoint.id,
            )
        return JSONResponse({"id": endpoint_id, "enabled": False, "deleted": True})

    async def rotate_webhook_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_ADMIN, rbac.CAP_SECURITY)
        if denied is not None:
            return denied
        signer_err = _require_webhook_signer()
        if signer_err is not None:
            return signer_err
        endpoint_id = request.path_params["endpoint_id"]
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                endpoint = await _find_webhook_endpoint(session, authenticated.org_id, endpoint_id)
                if endpoint is None:
                    return _json_error(404, "not_found", f"no webhook endpoint with id {endpoint_id}")
                secret = await events.rotate_secret(session, endpoint.id, signing_key=config.ledger_signing_key)
                key_version = endpoint.key_version
                await audit.record(
                    session,
                    actor=_actor(authenticated),
                    action="webhook.rotate",
                    org_id=authenticated.org_id,
                    target_type="webhook_endpoint",
                    target_id=endpoint.id,
                    summary=f"key_version={key_version}",
                )
        except events.EventError as exc:
            return _map_exception(exc)
        return JSONResponse(
            {"id": endpoint_id, "key_version": key_version, "secret": secret},
            headers={"Cache-Control": "no-store"},
        )

    async def commons_search_route(request: Request) -> Response:
        authenticated, payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW, require_json_body=True)
        if denied is not None:
            return denied
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.commons_search(
                    session,
                    authenticated.org_id,
                    payload.get("query_signature") or [],
                    limit=payload.get("limit", commons.DEFAULT_SEARCH_CANDIDATES),
                    agent_type=_text(payload.get("agent_type")),
                )
        except (commons.CommonsInputError, EntitlementExceeded, ValueError) as exc:
            return _map_exception(exc)
        return JSONResponse(result)

    async def commons_overlap_route(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_READ, rbac.CAP_ANALYZE, require_json_body=True
        )
        if denied is not None:
            return denied
        raw_include_matches = payload.get("include_matches", True)
        if type(raw_include_matches) is not bool:
            return _json_error(400, "bad_request", "include_matches must be true or false")
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.commons_overlap(
                    session,
                    authenticated.org_id,
                    payload.get("failures") or [],
                    threshold=payload.get("threshold", commons.DEFAULT_COMMONS_THRESHOLD),
                    include_matches=raw_include_matches,
                    agent_type=_text(payload.get("agent_type")),
                )
        except (commons.CommonsInputError, EntitlementExceeded, ValueError) as exc:
            return _map_exception(exc)
        return JSONResponse(result)

    async def commons_export_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        try:
            limit = int(request.query_params.get("limit", str(crud.MAX_EXPORT_COMMONS)))
        except (TypeError, ValueError, OverflowError):
            limit = crud.MAX_EXPORT_COMMONS
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.export_commons(session, authenticated.org_id, config, limit=limit)
        except (EntitlementExceeded, ValueError) as exc:
            return _map_exception(exc)
        return JSONResponse(result)

    async def submit_kb_route(request: Request) -> Response:
        authenticated, payload, denied = await _gate(
            request, scopes.SCOPE_WRITE, rbac.CAP_CURATE, require_json_body=True
        )
        if denied is not None:
            return denied
        title = _text(payload.get("title"))
        context_text = _text(payload.get("context_text"))
        solution_text = _text(payload.get("solution_text"))
        if not title or not context_text or not solution_text:
            return _json_error(400, "bad_request", "title, context_text and solution_text are required")
        try:
            async with session_scope(session_factory, org_id=authenticated.org_id) as session:
                result = await crud.submit_kb_entry(
                    session,
                    authenticated.org_id,
                    config,
                    rate_limiter,
                    title=title,
                    context_text=context_text,
                    solution_text=solution_text,
                    tags=_tags(payload.get("tags")),
                    agent_type=_text(payload.get("agent_type")),
                    rationale=_text(payload.get("rationale")),
                    actor=_actor(authenticated),
                    idempotency_key=_text(payload.get("idempotency_key")) or None,
                )
        except (
            TraceRejected,
            crud.IdempotencyKeyConflict,
            EntitlementExceeded,
            RateLimited,
            ValueError,
        ) as exc:
            return _map_exception(exc)
        return JSONResponse(result, status_code=201)

    async def list_kb_route(request: Request) -> Response:
        authenticated, _payload, denied = await _gate(request, scopes.SCOPE_READ, rbac.CAP_VIEW)
        if denied is not None:
            return denied
        try:
            limit = int(request.query_params.get("limit", "50"))
        except (TypeError, ValueError, OverflowError):
            limit = 50
        async with session_scope(session_factory, org_id=authenticated.org_id) as session:
            submissions = await crud.list_my_kb_submissions(session, authenticated.org_id, limit=limit)
        return JSONResponse({"submissions": submissions})

    app.add_route(f"{API_PREFIX}/whoami", whoami, methods=["GET"])
    app.add_route(f"{API_PREFIX}/usage", usage, methods=["GET"])
    app.add_route(f"{API_PREFIX}/traces", list_traces, methods=["GET"])
    app.add_route(f"{API_PREFIX}/traces", contribute, methods=["POST"])
    app.add_route(f"{API_PREFIX}/traces/search", search, methods=["POST"])
    app.add_route(f"{API_PREFIX}/traces/batch", contribute_batch, methods=["POST"])
    app.add_route(f"{API_PREFIX}/traces/content-search", content_search, methods=["POST"])
    app.add_route(f"{API_PREFIX}/traces/{{trace_id}}", get_trace_by_id, methods=["GET"])
    app.add_route(f"{API_PREFIX}/traces/{{trace_id}}/amend", amend_trace_by_id, methods=["POST"])
    app.add_route(f"{API_PREFIX}/traces/{{trace_id}}/vote", vote_trace_by_id, methods=["POST"])
    app.add_route(f"{API_PREFIX}/traces/{{trace_id}}", delete_trace_by_id, methods=["DELETE"])
    app.add_route(f"{API_PREFIX}/traces/{{trace_id}}/comments", list_trace_comments, methods=["GET"])
    app.add_route(f"{API_PREFIX}/traces/{{trace_id}}/comments", add_trace_comment, methods=["POST"])
    app.add_route(f"{API_PREFIX}/traces/{{trace_id}}/assign", assign_trace_route, methods=["POST"])
    app.add_route(f"{API_PREFIX}/traces/{{trace_id}}/assign", unassign_trace_route, methods=["DELETE"])
    app.add_route(f"{API_PREFIX}/traces/{{trace_id}}/subjects", tag_subjects_route, methods=["POST"])
    app.add_route(f"{API_PREFIX}/tags", list_all_tags, methods=["GET"])
    app.add_route(f"{API_PREFIX}/holdout/assign", holdout_assign_route, methods=["POST"])
    app.add_route(f"{API_PREFIX}/outcomes", record_outcome_route, methods=["POST"])
    app.add_route(f"{API_PREFIX}/outcomes/fleet", fleet_outcomes_route, methods=["GET"])
    app.add_route(f"{API_PREFIX}/working-set", working_set_route, methods=["GET"])
    app.add_route(f"{API_PREFIX}/value", value_delivered_route, methods=["GET"])
    app.add_route(f"{API_PREFIX}/notifications", list_notifications_route, methods=["GET"])
    app.add_route(
        f"{API_PREFIX}/notifications/{{notification_id}}/read",
        mark_notification_read_route,
        methods=["POST"],
    )
    app.add_route(f"{API_PREFIX}/subjects/{{subject_id}}/traces", find_subject_traces_route, methods=["GET"])
    app.add_route(f"{API_PREFIX}/subjects/{{subject_id}}/export", export_subject_route, methods=["GET"])
    app.add_route(f"{API_PREFIX}/subjects/{{subject_id}}", purge_subject_route, methods=["DELETE"])
    app.add_route(f"{API_PREFIX}/webhooks/events", list_webhook_events_route, methods=["GET"])
    app.add_route(f"{API_PREFIX}/webhooks", list_webhooks_route, methods=["GET"])
    app.add_route(f"{API_PREFIX}/webhooks", create_webhook_route, methods=["POST"])
    app.add_route(f"{API_PREFIX}/webhooks/{{endpoint_id}}", update_webhook_route, methods=["PATCH"])
    app.add_route(f"{API_PREFIX}/webhooks/{{endpoint_id}}", delete_webhook_route, methods=["DELETE"])
    app.add_route(f"{API_PREFIX}/webhooks/{{endpoint_id}}/rotate", rotate_webhook_route, methods=["POST"])
    if config.commons_enabled:
        app.add_route(f"{API_PREFIX}/commons/search", commons_search_route, methods=["POST"])
        app.add_route(f"{API_PREFIX}/commons/overlap", commons_overlap_route, methods=["POST"])
        app.add_route(f"{API_PREFIX}/commons/export", commons_export_route, methods=["GET"])
        app.add_route(f"{API_PREFIX}/kb/submissions", submit_kb_route, methods=["POST"])
        app.add_route(f"{API_PREFIX}/kb/submissions", list_kb_route, methods=["GET"])
    app.add_route(f"{API_PREFIX}/oblivious/pir", oblivious_pir, methods=["POST"])
    for beacon in ("install", "ping", "triggers"):
        app.add_route(f"{API_PREFIX}/telemetry/{beacon}", telemetry, methods=["POST"])
    if signup_enabled:
        app.add_route(f"{API_PREFIX}/keys", create_key, methods=["POST"])
