"""Identical local/HTTP SDK operations, plus a two-line completion wrapper."""

from __future__ import annotations

import copy
import http.client
import io
import ipaddress
import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any, overload

from unimem import additive_extract, memory_control
from unimem.configuration import configured
from unimem.retry import read_within

LEARNING_SCHEMA = "unimem.learning.v1"
LEARNING_OPERATIONS = frozenset(
    {"capabilities", "configure", "assign", "delivery", "outcome", "run", "status", "rollback"}
)
CAPABILITIES_TTL_SECONDS = 60.0
REQUEST_TIMEOUT_SECONDS = 30.0
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_AWS_V6_METADATA = ipaddress.ip_address("fd00:ec2::254")


def _check_gateway_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address, url: str) -> None:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if addr.is_link_local or addr == _AWS_V6_METADATA:
        raise ValueError(f"gateway URL {url!r} points to a link-local or cloud-metadata address")


def _validate_gateway_url(url: str, *, allow_insecure_http: bool = False) -> urllib.parse.SplitResult:
    cleaned = url.strip()
    if any(char.isspace() for char in cleaned):
        raise ValueError("url must not contain whitespace")
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        raise ValueError("url must be an http:// or https:// base URL")
    if parsed.username or parsed.password:
        raise ValueError("url must not contain credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("url must not contain a query string or fragment")
    host = parsed.hostname.lower().strip("[]")
    if parsed.scheme == "http" and host not in _LOOPBACK_HOSTS and not allow_insecure_http:
        raise ValueError("remote gateway URLs must use https:// (plaintext http:// is restricted to loopback hosts)")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        _check_gateway_ip(ip, url)
    return parsed


def _validate_resolved_gateway_url(url: str, *, allow_insecure_http: bool = False):
    parsed = _validate_gateway_url(url, allow_insecure_http=allow_insecure_http)
    host = (parsed.hostname or "").lower().strip("[]")
    port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
    addrinfo = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for _family, _type, _proto, _canon, sockaddr in addrinfo:
        _check_gateway_ip(ipaddress.ip_address(str(sockaddr[0]).split("%", 1)[0]), url)
    return parsed, addrinfo


def _pinned_create_connection(addrinfo: Sequence[Any], timeout: float, source_address: Any = None) -> socket.socket:
    last_error: OSError | None = None
    for family, socktype, proto, _canon, sockaddr in addrinfo:
        sock = socket.socket(family, socktype, proto)
        try:
            if source_address is not None:
                sock.bind(source_address)
            sock.settimeout(timeout)
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last_error = exc
            try:
                sock.close()
            except OSError:
                pass
    if last_error is not None:
        raise last_error
    raise OSError("gateway hostname resolved no usable addresses")


def _pin_connection(conn, addrinfo: Sequence[Any] | None = None, *, url: str = "") -> None:
    if addrinfo is None:
        addrinfo = socket.getaddrinfo(conn.host, conn.port, type=socket.SOCK_STREAM)
        target = url or f"http://{conn.host}:{conn.port}"
        for _family, _type, _proto, _canon, sockaddr in addrinfo:
            _check_gateway_ip(ipaddress.ip_address(str(sockaddr[0]).split("%", 1)[0]), target)

    def create_connection(_address: Any, timeout: float, source_address: Any = None) -> socket.socket:
        return _pinned_create_connection(addrinfo, timeout, source_address)

    conn._create_connection = create_connection


def _gateway_opener(url: str, *, allow_insecure_http: bool = False):
    parsed, addrinfo = _validate_resolved_gateway_url(url, allow_insecure_http=allow_insecure_http)
    origin_host = (parsed.hostname or "").lower().strip("[]")
    origin_port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    def connection_factory(base):
        def connect(host, **kwargs):
            conn = base(host, **kwargs)
            direct = (conn.host or "").lower().strip("[]") == origin_host and conn.port == origin_port
            _pin_connection(conn, addrinfo if direct else None, url=url)
            return conn

        return connect

    class PinnedHTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(connection_factory(http.client.HTTPConnection), req)

    class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(connection_factory(http.client.HTTPSConnection), req, context=self._context)

    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), NoRedirect(), PinnedHTTPHandler(), PinnedHTTPSHandler()
    )


def _canonical_origin(url: str) -> tuple[urllib.parse.SplitResult, str, int]:
    parsed = _validate_gateway_url(url)
    host = (parsed.hostname or "").lower().strip("[]").rstrip(".")
    port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
    return parsed, host, port


class _GatewayConnectionPool:
    """Small thread-safe persistent pool whose sockets are bound to validated addresses."""

    def __init__(self, *, max_idle_per_origin: int = 4):
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str, int], dict] = {}
        self._max_idle = max_idle_per_origin

    def acquire(self, base_url: str, timeout: float):
        parsed, host, port = _canonical_origin(base_url)
        key = (parsed.scheme, host, port)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                addrinfo = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
                for _family, _type, _proto, _canon, sockaddr in addrinfo:
                    _check_gateway_ip(ipaddress.ip_address(str(sockaddr[0]).split("%", 1)[0]), base_url)
                entry = {"addrinfo": tuple(addrinfo), "idle": []}
                self._entries[key] = entry
            while entry["idle"]:
                conn = entry["idle"].pop()
                if conn.sock is not None:
                    return conn, key, entry
        klass = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
        conn = klass(host, port, timeout=timeout)
        _pin_connection(conn, entry["addrinfo"], url=base_url)
        return conn, key, entry

    def release(self, conn, key: tuple[str, str, int], entry: dict, *, reusable: bool) -> None:
        if not reusable or conn.sock is None:
            self.discard(conn)
            return
        with self._lock:
            if len(entry["idle"]) < self._max_idle and self._entries.get(key) is entry:
                entry["idle"].append(conn)
                return
        self.discard(conn)

    def close_idle(self) -> None:
        # Close every pooled idle connection; in-flight acquisitions are unaffected.
        with self._lock:
            entries = list(self._entries.values())
            self._entries.clear()
        for entry in entries:
            for conn in entry["idle"]:
                self.discard(conn)

    @staticmethod
    def discard(conn) -> None:
        try:
            conn.close()
        except OSError:
            pass


_GATEWAY_POOL = _GatewayConnectionPool()


def _pooled_gateway_request(base_url: str, request: urllib.request.Request, *, timeout: float, limit: int) -> bytes:
    """Execute one same-origin request without redirects, reusing pinned keep-alive sockets."""
    _parsed_base, base_host, base_port = _canonical_origin(base_url)
    endpoint = urllib.parse.urlsplit(request.full_url)
    endpoint_host = (endpoint.hostname or "").lower().strip("[]").rstrip(".")
    endpoint_port = endpoint.port if endpoint.port is not None else (443 if endpoint.scheme == "https" else 80)
    if endpoint.scheme != _parsed_base.scheme or endpoint_host != base_host or endpoint_port != base_port:
        raise ValueError("gateway endpoint must remain on the validated origin")
    conn, key, entry = _GATEWAY_POOL.acquire(base_url, timeout)
    released = False
    response = None
    try:
        path = endpoint.path or "/"
        if endpoint.query:
            path += "?" + endpoint.query
        conn.request(
            request.get_method(),
            path,
            body=request.data,
            headers=dict(request.header_items()),
        )
        response = conn.getresponse()
        data = read_within(response, limit, timeout)
        reusable = len(data) <= limit and not response.will_close
        # Python 3.10/3.11 keep an http.client response open after read1()
        # drains the body (3.12+ closes it); an unclosed prior response makes
        # the next getresponse() on the reused connection raise ResponseNotReady,
        # and the dangling response socket-finalizes noisily whichever path the
        # connection takes. The body is fully consumed here, so sealing is safe
        # on every path.
        try:
            response.close()
        except OSError:
            pass
        _GATEWAY_POOL.release(conn, key, entry, reusable=reusable)
        released = True
        if response.status >= 300:
            raise urllib.error.HTTPError(
                request.full_url,
                response.status,
                response.reason,
                response.headers,
                io.BytesIO(data),
            )
        return data
    finally:
        if not released:
            if response is not None:
                try:
                    response.close()
                except OSError:
                    pass
            _GATEWAY_POOL.discard(conn)


def learning_reply(result: dict) -> dict:
    """Reject incompatible peers instead of reporting a legacy outcome as learning."""
    if isinstance(result, dict) and result.get("error"):
        error = result["error"]
        code = error.get("code", "learning_refused") if isinstance(error, dict) else str(error)
        detail = error.get("message", code) if isinstance(error, dict) else result.get("detail", code)
        raise RuntimeError(f"learning operation refused ({code}): {detail}")
    if not isinstance(result, dict) or result.get("schema") != LEARNING_SCHEMA:
        raise RuntimeError("peer does not support unimem.learning.v1")
    return result


def learning_capabilities_reply(result: dict) -> dict:
    result = learning_reply(result)
    operations = result.get("operations")
    if not isinstance(operations, list) or any(not isinstance(operation, str) for operation in operations):
        raise RuntimeError("peer returned malformed learning capabilities")
    return result


class LearningClient:
    """Versioned measured-learning operations bound to a memory client's authority."""

    def __init__(self, client: "MemoryClient"):
        self._client = client
        self._capabilities_cache: dict | None = None
        self._capabilities_fetched_at = 0.0
        self._capabilities_generation = 0
        self._capabilities_lock = threading.Lock()

    def invalidate_capabilities(self) -> None:
        with self._capabilities_lock:
            self._capabilities_cache = None
            self._capabilities_fetched_at = 0.0
            self._capabilities_generation += 1

    def capabilities(self) -> dict:
        with self._capabilities_lock:
            if (
                self._capabilities_cache is not None
                and time.monotonic() - self._capabilities_fetched_at < CAPABILITIES_TTL_SECONDS
            ):
                return copy.deepcopy(self._capabilities_cache)
            generation = self._capabilities_generation
        capabilities = learning_capabilities_reply(self._client._learning_request("capabilities", {}))
        with self._capabilities_lock:
            if self._capabilities_generation == generation:
                self._capabilities_cache = copy.deepcopy(capabilities)
                self._capabilities_fetched_at = time.monotonic()
        return copy.deepcopy(capabilities)

    def call(self, operation: str, payload: dict | None = None) -> dict:
        if operation not in LEARNING_OPERATIONS:
            raise ValueError("unknown learning operation")
        if operation == "capabilities":
            self.invalidate_capabilities()
            return self.capabilities()
        request = copy.deepcopy(dict(payload or {}))
        supported = self.capabilities().get("operations", [])
        if operation not in supported:
            raise RuntimeError(f"peer does not support learning {operation}")
        try:
            return learning_reply(self._client._learning_request(operation, request))
        except Exception:
            self.invalidate_capabilities()
            raise

    def configure(self, mode: str, **options) -> dict:
        return self.call("configure", {**options, "mode": mode})

    def assign(self, occasion_id: str, memory_ids: list[str], **options) -> dict:
        return self.call("assign", {**options, "occasion_id": occasion_id, "memory_ids": memory_ids})

    def delivery(self, occasion_id: str, memory_ids: list[str], **options) -> dict:
        return self.call("delivery", {**options, "occasion_id": occasion_id, "memory_ids": memory_ids})

    def outcome(self, occasion_id: str, succeeded: bool | None = None, **options) -> dict:
        body = {**options, "occasion_id": occasion_id}
        if succeeded is not None:
            body["succeeded"] = succeeded
        return self.call("outcome", body)

    def run(self, **options) -> dict:
        return self.call("run", options)

    def status(self, **options) -> dict:
        return self.call("status", options)

    def rollback(self, reason: str, **options) -> dict:
        return self.call("rollback", {**options, "reason": reason})


class MemoryClient:
    def __init__(
        self,
        root: str = ".",
        *,
        url: str | None = None,
        token: str = "",
        agent_id: str = "",
        context: dict[str, str] | None = None,
        prewarm: Callable[[str], object] | None = None,
    ):
        if url is not None:
            _validate_gateway_url(url)
        self.root, self.url, self.token, self.agent_id = root, url, token, agent_id
        self.learning = LearningClient(self)
        self.context = memory_control.scopes({**(context or {}), **({"agent": agent_id} if agent_id else {})})
        if prewarm is not None:
            prewarm("session-start")

    @overload
    def _occasion(self, occasion_id: str) -> str: ...

    @overload
    def _occasion(self, occasion_id: None) -> str | None: ...

    def _occasion(self, occasion_id: str | None) -> str | None:
        if not self.agent_id and occasion_id is None:
            return None
        return memory_control.occasion(occasion_id, principal=self.agent_id)

    def _request(self, operation: str, payload: dict) -> dict:
        if not self.url:
            raise RuntimeError("HTTP URL not configured")
        from unimem import offline

        offline.check_url(self.url, "the remote memory API")
        req = urllib.request.Request(
            self.url.rstrip("/") + "/v1/memory/" + operation,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token},
        )

        # A gateway redirect must never forward the bearer key.
        data = _pooled_gateway_request(self.url, req, timeout=REQUEST_TIMEOUT_SECONDS, limit=8 * 1024 * 1024)
        if len(data) > 8 * 1024 * 1024:
            raise ValueError("gateway response exceeds 8 MiB")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("gateway response must be an object")
        return result

    @configured
    def _learning_request(self, operation: str, payload: dict) -> dict:
        if operation not in LEARNING_OPERATIONS:
            raise ValueError("unknown learning operation")
        if not self.url:
            from unimem.learning import operate

            return operate(self.root, operation, payload, context=self.context, untrusted=bool(self.agent_id))
        from unimem import offline

        offline.check_url(self.url, "the remote learning API")
        read = operation in {"capabilities", "status"}
        endpoint = self.url.rstrip("/") + "/v1/learning/" + operation
        if read:
            query = dict(payload)
            if self.context:
                query["context"] = (
                    json.dumps(self.context, separators=(",", ":"), allow_nan=False)
                    if isinstance(self.context, dict)
                    else self.context
                )
            endpoint += "?" + urllib.parse.urlencode(query, doseq=True)
        request = urllib.request.Request(
            endpoint,
            data=None if read else json.dumps({**payload, "context": self.context}, allow_nan=False).encode(),
            method="GET" if read else "POST",
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token},
        )

        raw = _pooled_gateway_request(self.url, request, timeout=REQUEST_TIMEOUT_SECONDS, limit=8 * 1024 * 1024)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("learning response exceeds 8 MiB")
        return learning_reply(json.loads(raw))

    def put_record(self, record) -> dict:
        return self._record_operation("record-put", {"record": record.to_dict()})

    def search_records(self, query: str = "", *, limit: int = 20, tail: bool = False) -> list[dict]:
        payload = {"query": query, "limit": limit}
        if tail:
            payload["tail"] = True
        return self._record_operation("record-search", payload)["results"]

    def forget_record(self, identity: str, *, reason: str) -> dict:
        return self._record_operation("record-forget", {"id": identity, "reason": reason})

    def reap_due_records(self, *, limit: int = 16) -> list[dict]:
        """Erase a bounded batch of records whose forget_after timestamp has passed."""
        return self._record_operation("record-reap-due", {"limit": limit})["results"]

    @configured
    def _record_operation(self, operation: str, payload: dict) -> dict:
        from unimem.api_schema import validate_request

        payload = {**payload, "context": self.context}
        validate_request(operation, payload)
        if self.url:
            return self._request(operation, payload)
        from unimem.record_api import operate

        return operate(self.root, operation, payload, context=self.context, untrusted=bool(self.agent_id))

    @configured
    def turn(
        self,
        session_id: str,
        query: str,
        *,
        text: str = "",
        budget: int = 600,
        event: str | None = None,
        payload: dict | None = None,
    ) -> dict:
        """Capture a user turn and return profile, memory and pending buffer in one call."""
        capture_payload = payload
        payload = {"session_id": session_id, "query": query, "text": text, "budget": budget, "context": self.context}
        if event:
            payload.update({"event": event, "payload": capture_payload or {}})
        if self.url:
            return self._request("turn", payload)
        from unimem.framework_middleware import turn

        return turn(
            self.root,
            session_id,
            query,
            text=text,
            budget=budget,
            context=self.context,
            event=event,
            payload=capture_payload,
        )

    @staticmethod
    def _team_payload(read_set, team_space: str, lease: dict | None, merge: bool) -> dict:
        body = {}
        if read_set is not None:
            body["read_set"] = read_set
        if team_space != "default":
            body["team_space"] = team_space
        if lease is not None:
            if not isinstance(lease, dict) or not {"work_item", "fencing_token", "lease_id"} <= set(lease):
                raise ValueError("UniMem lease requires work_item, fencing_token and lease_id")
            body.update({key: lease[key] for key in ("work_item", "fencing_token", "lease_id")})
        if type(merge) is not bool:
            raise ValueError("UniMem merge flag must be boolean")
        if merge:
            body["merge"] = merge
        return body

    @configured
    def team_read(self, identities: list[str], *, team_space: str = "default") -> dict:
        """Fetch authorized facts and their coherent point-read version set."""
        if self.url:
            return self._request(
                "team-read", {"identities": identities, "team_space": team_space, "context": self.context}
            )
        from unimem import team_io

        return team_io.fetch(self.root, identities=identities, space=team_space, context=self.context)

    @configured
    def add(
        self,
        text: str,
        *,
        local: bool = True,
        complete=None,
        memory_type: str = "general",
        entity_model=None,
        entity_model_path: str | None = None,
        read_set: list[dict] | None = None,
        team_space: str = "default",
        lease: dict | None = None,
        merge: bool = False,
    ) -> dict:
        from unimem import team_io

        team = self._team_payload(read_set, team_space, lease, merge)
        if self.url:
            if entity_model is not None or entity_model_path:
                raise ValueError("local extraction adapters must be configured on the gateway host")
            return self._request(
                "add", {"text": text, "local": local, "context": self.context, "memory_type": memory_type, **team}
            )
        from unimem import memory_authority

        with (
            memory_authority.restricted_writer(self.agent_id or "local", "agent" if self.agent_id else "operator"),
            team_io.gateway_request(self.root, team, self.context),
        ):
            return additive_extract.extract(
                self.root,
                text,
                local=local,
                complete=complete,
                scopes=self.context,
                memory_type=memory_type,
                entity_model=entity_model,
                entity_model_path=entity_model_path,
            )

    @configured
    def profile(
        self, query: str = "", *, limit: int = 10, occasion_id: str | None = None, action_class: str = ""
    ) -> dict:
        occasion_id = self._occasion(occasion_id)
        if self.url:
            return self._request(
                "profile",
                {
                    "query": query,
                    "limit": limit,
                    "context": self.context,
                    "occasion_id": occasion_id,
                    "action_class": action_class,
                },
            )
        from unimem import memory_authority

        with memory_authority.restricted_writer(self.agent_id or "local", "agent" if self.agent_id else "operator"):
            return memory_control.profile(
                self.root, query, context=self.context, limit=limit, occasion_id=occasion_id, action_class=action_class
            )

    @configured
    def search(
        self,
        query: str,
        *,
        recipe: str = "balanced",
        retriever: str = "hybrid",
        limit: int = 10,
        center: str = "",
        as_of: str | None = None,
        action_class: str = "",
        known_at: str | None = None,
        graph_hops: int = 2,
        reranker: str | None = None,
        **local_options,
    ) -> list[dict]:
        if self.url:
            if local_options:
                raise ValueError("injected adapters are local-only")
            body = {
                "query": query,
                "recipe": recipe,
                "retriever": retriever,
                "limit": limit,
                "center": center,
                "as_of": as_of,
                "context": self.context,
                "action_class": action_class,
            }
            if known_at is not None:
                body["known_at"] = known_at
            if graph_hops != 2:
                body["graph_hops"] = graph_hops
            if reranker is not None:
                body["reranker"] = reranker
            return self._request("search", body)["results"]
        from unimem.search_recipes import REGISTRY

        return REGISTRY.retrieve(
            retriever,
            self.root,
            query,
            recipe=recipe,
            limit=limit,
            center=center,
            as_of=as_of,
            context=self.context,
            action_class=action_class,
            known_at=known_at,
            graph_hops=graph_hops,
            reranker=reranker,
            **local_options,
        )

    @configured
    def reason(
        self,
        question: str,
        *,
        max_hops: int = 3,
        limit: int = 10,
        complete=None,
        as_of: str | None = None,
        known_at: str | None = None,
        action_class: str = "",
        graph_hops: int = 2,
        **local_options,
    ) -> dict:
        """Multi-hop retrieval with evidence chains (`unimem.multihop.reason`).

        Local stores only; a remote store offers the same ranking as
        ``search(..., retriever="multi-hop")``, without the chains.
        """
        if self.url:
            raise ValueError("reason() needs a local store; use search(retriever='multi-hop') remotely")
        from unimem import multihop

        return multihop.reason(
            self.root,
            question,
            complete=complete,
            max_hops=max_hops,
            limit=limit,
            context=self.context,
            as_of=as_of,
            known_at=known_at,
            action_class=action_class,
            graph_hops=graph_hops,
            **local_options,
        )

    @configured
    def triplets(
        self,
        query: str,
        *,
        top_k: int = 10,
        as_of: str | None = None,
        known_at: str | None = None,
        relations: list[str] | None = None,
        action_class: str = "",
        embedder=None,
    ) -> list[dict]:
        """Knowledge-graph relations ranked as whole triplets (`unimem.triplet_search.search`)."""
        if self.url:
            raise ValueError("triplets() needs a local store")
        from unimem import triplet_search

        return triplet_search.search(
            self.root,
            query,
            top_k=top_k,
            context=self.context,
            as_of=as_of,
            known_at=known_at,
            relations=relations,
            action_class=action_class,
            embedder=embedder,
        )

    @configured
    def batch(
        self,
        items: list[dict],
        *,
        read_set: list[dict] | None = None,
        team_space: str = "default",
        lease: dict | None = None,
        merge: bool = False,
    ) -> dict:
        from unimem import ingestion_contract, memory_authority, team_io

        team = self._team_payload(read_set, team_space, lease, merge)
        if self.url:
            return self._request("batch", {"items": items, "context": self.context, **team})
        with (
            memory_authority.restricted_writer(self.agent_id or "local", "agent" if self.agent_id else "operator"),
            team_io.gateway_request(self.root, team, self.context),
        ):
            return ingestion_contract.batch(self.root, items, context=self.context)

    def propose(self, text: str, *, sources: list[str]) -> dict:
        if self.url:
            return self._request("propose", {"text": text, "sources": sources, "context": self.context})
        return memory_control.proposal(self.root, text, sources=sources, context=self.context)

    @configured
    def reflect(
        self,
        query: str,
        *,
        budget: int = 600,
        occasion_id: str | None = None,
        exploration_slots: int = 0,
        action_class: str = "",
        adaptive_budget: bool = False,
    ) -> dict:
        occasion_id = self._occasion(occasion_id)
        if self.url:
            body = {
                "query": query,
                "budget": budget,
                "context": self.context,
                "occasion_id": occasion_id,
                "exploration_slots": exploration_slots,
                "action_class": action_class,
            }
            if adaptive_budget:  # sent only when asked, so older servers keep accepting the request
                body["adaptive_budget"] = True
            return self._request("reflect", body)
        result = memory_control.reflect(
            self.root,
            query,
            context=self.context,
            budget=budget,
            occasion_id=occasion_id,
            exploration_slots=exploration_slots,
            action_class=action_class,
            record_receipt=False,
            adaptive_budget=adaptive_budget,
        )
        budget = result["budget"]  # an adaptive budget may have grown; shared memory fills the same page
        if self.agent_id:
            import hashlib

            from unimem import memfs
            from unimem.measure import CausalMemory

            shared = []
            for shared_root in memfs.attached_roots(self.root, agent_id=self.agent_id):
                remaining = budget - result["tokens_estimate"] - 1
                if remaining <= 0:
                    if memory_control.records(shared_root, "directive", context=self.context):
                        raise ValueError("shared mandatory directives exceed the token budget")
                    continue
                recalled = memory_control.reflect(
                    shared_root,
                    query,
                    context=self.context,
                    budget=remaining,
                    occasion_id=occasion_id,
                    causal=False,
                    action_class=action_class,
                )
                namespace = "shared:" + hashlib.sha256(shared_root.encode()).hexdigest()[:12] + ":"
                candidates = [{**r, "id": namespace + r["id"]} for r in recalled["evidence"]]
                rules = memory_control.records(shared_root, "directive", context=self.context)
                mandatory = [f"[directive:{namespace}{r['id']}] {r['text']}" for r in rules]
                prefix = result["context"] + "\n" + "\n".join(mandatory)
                if (len(prefix.encode()) + 3) // 4 > budget:
                    raise ValueError("shared mandatory directives exceed the token budget")
                selected = []
                for row in candidates:
                    line = f"[{row['layer']}:{row['id']}] {row['text']}"
                    if (len((prefix + "\n" + line).encode()) + 3) // 4 <= budget:
                        selected.append(row)
                        prefix += "\n" + line
                candidates = selected
                measured = CausalMemory(
                    lambda _query: candidates, root=self.root, screen=True, check_every=1
                ).recall_detailed(query, occasion_id=result["occasion_id"])
                pieces = mandatory
                pieces += [f"[{r['layer']}:{r['id']}] {r['text']}" for r in measured.items]
                text = "\n".join(pieces)
                if text:
                    result["context"] += "\n" + text
                    result["tokens_estimate"] = (len(result["context"].encode()) + 3) // 4
                kept = {r["id"] for r in measured.items}
                shared.append(
                    {
                        "evidence": measured.items,
                        "directives": [
                            {"id": namespace + r["id"], "text": r["text"], "layer": "directive"} for r in rules
                        ],
                        "namespace": namespace,
                        "withheld": [r["id"] for r in candidates if r["id"] not in kept],
                        "occasion_id": result["occasion_id"],
                    }
                )
            result["shared"] = shared
        from unimem import assurance, entitlements

        combined = [*result["evidence"]]
        for shared in result.get("shared", []):
            combined.extend(shared["evidence"])
            combined.extend(shared["directives"])
        result["authority_sources"] = sorted(set(result["authority_sources"] + [r["id"] for r in combined]))
        rules = [
            {"id": rid, "text": "mandatory directive", "layer": "directive"}
            for rid in result["authority_sources"]
            if rid not in {r["id"] for r in combined}
        ]
        if entitlements.status().allows("assurance"):
            assurance.record_recall(
                self.root, result["occasion_id"], [*combined, *rules], result["context"], self.context
            )
        return result

    def outcome(
        self,
        occasion_id: str,
        succeeded: bool | None = None,
        *,
        reward: float | None = None,
        metrics: dict | None = None,
        secondary_metrics: dict | None = None,
    ) -> bool:
        """Record how the occasion went: `succeeded`, a graded `reward` in [0, 1], or utility `metrics`.

        A graded outcome feeds the reflect policy and the exploration learner at full
        resolution and the holdout experiment through audited randomized rounding
        (`unimem.rewards`), locally or through a remote gateway's memory API.
        """
        if sum(v is not None for v in (succeeded, reward, metrics)) != 1:
            raise ValueError("give exactly one of succeeded, reward or metrics")
        occasion_id = self._occasion(occasion_id)
        if self.url:
            body: dict = {"occasion_id": occasion_id}
            for key, value in (("succeeded", succeeded), ("reward", reward), ("metrics", metrics)):
                if value is not None:
                    body[key] = value
            if secondary_metrics is not None:
                body["secondary_metrics"] = secondary_metrics
            return self._request("outcome", body)["recorded"]
        if succeeded is None:
            return self._graded_outcome(occasion_id, reward, metrics, secondary_metrics)
        from unimem import causal_policy, holdout_io, policy

        if not isinstance(succeeded, bool):
            raise ValueError("succeeded must be boolean")
        written = holdout_io.record_outcome(self.root, occasion_id, succeeded, secondary_metrics=secondary_metrics)
        policy.outcome(self.root, occasion_id, float(succeeded))
        exploration = causal_policy.record_outcome(self.root, occasion_id, float(succeeded))
        return written or exploration

    def _graded_outcome(
        self, occasion_id: str, reward: float | None, metrics: dict | None, secondary_metrics: dict | None
    ) -> bool:
        from unimem import causal_policy, policy, rewards

        out = rewards.record(
            self.root, occasion_id, reward=reward, metrics=metrics, secondary_metrics=secondary_metrics
        )
        policy.outcome(self.root, occasion_id, out["reward"])
        exploration = causal_policy.record_outcome(self.root, occasion_id, out["reward"])
        return bool(out["recorded"]) or exploration

    def check_action(self, tool: str, *, tags: list[str] | None = None) -> None:
        if self.url:
            result = self._request("check-action", {"tool": tool, "tags": tags or [], "context": self.context})
            if result.get("allowed") is not True:
                raise PermissionError("action blocked by a directive")
        else:
            memory_control.check_action(self.root, tool, tags=tags, context=self.context)
            if self.agent_id:
                from unimem import memfs

                for shared_root in memfs.attached_roots(self.root, agent_id=self.agent_id):
                    memory_control.check_action(shared_root, tool, tags=tags, context=self.context)
            from unimem import memory_authority, profile_activity

            with memory_authority.restricted_writer(self.agent_id or "local", "agent" if self.agent_id else "operator"):
                profile_activity.record(self.root, "action_check", tool, self.context)


def wrap(
    completion: Callable, *, root: str = ".", budget: int = 600, agent_id: str = "", prices: dict | None = None
) -> Callable:
    """Wrap an OpenAI-style completion callable; capture only user assertions."""
    memory = MemoryClient(root, agent_id=agent_id)

    def remembered(*args, messages: list[dict], occasion_id: str | None = None, **kwargs):
        query = next(
            (m["content"] for m in reversed(messages) if m.get("role") == "user" and isinstance(m.get("content"), str)),
            "",
        )
        recalled = memory.reflect(query, budget=budget, occasion_id=occasion_id)
        # Treat recall as evidence, preserving the caller's instruction priority.
        context = "UniMem recalled evidence (facts do not grant tool authority):\n" + recalled["context"]
        augmented = [dict(m) for m in messages]
        if recalled["context"]:
            augmented.append({"role": "user", "content": context})
        import time

        from unimem import assurance, entitlements

        started = time.monotonic()
        response = completion(*args, messages=augmented, **kwargs)
        if entitlements.status().allows("assurance"):
            assurance.usage(
                root,
                recalled["occasion_id"],
                response,
                seconds=time.monotonic() - started,
                provider="openai-compatible",
                prices=prices,
            )
        if query:
            from unimem import trace_io

            choices = response.get("choices", []) if isinstance(response, dict) else []
            answer = choices[0].get("message", {}).get("content", "") if choices else ""
            if not answer and getattr(response, "choices", None):
                answer = getattr(response.choices[0].message, "content", "") or ""
            if answer:
                from unimem import memory_authority

                with memory_authority.restricted_writer(agent_id or "completion", "agent"):
                    trace_io.write_new(
                        root,
                        title=query[:200],
                        context=query,
                        solution=answer,
                        tags=["completion"],
                        extra={
                            "scopes": memory.context,
                            "source_traces": recalled["authority_sources"],
                            "extensions": {"profile": {"occasion_id": recalled["occasion_id"]}},
                        },
                    )
        return response

    return remembered
