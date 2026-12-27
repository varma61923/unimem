"""Zero-dependency HTTP/HTTPS remote client for UniMem Gateway and Hub APIs."""

from __future__ import annotations

import http.client
import ipaddress
import json
import math
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

LEARNING_SCHEMA = "unimem.learning.v1"
LEARNING_OPERATIONS = frozenset(
    {"capabilities", "configure", "assign", "delivery", "outcome", "run", "status", "rollback"}
)
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_DEFAULT_TIMEOUT_SECONDS = 30.0
_MAX_TIMEOUT_SECONDS = 30.0
_DEFAULT_CAPABILITIES_TTL_SECONDS = 60.0
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_AWS_V6_METADATA = ipaddress.ip_address("fd00:ec2::254")


def _require_consistent_content_length(response: http.client.HTTPResponse) -> None:
    headers = getattr(response, "headers", None)
    get_all = getattr(headers, "get_all", None)
    raw_values = list(get_all("Content-Length", []) or []) if callable(get_all) else []
    values: list[int] = []
    for raw in raw_values:
        for piece in str(raw).split(","):
            token = piece.strip()
            if not token or not (token.isascii() and token.isdigit()):
                response.close()
                raise ValueError("upstream response has a malformed Content-Length header")
            values.append(int(token))
    if len(set(values)) > 1:
        response.close()
        raise ValueError("upstream response has conflicting Content-Length headers")


def _check_gateway_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address, url: str) -> None:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        _check_gateway_ip(addr.ipv4_mapped, url)
    if addr.is_link_local or addr == _AWS_V6_METADATA:
        raise ValueError(f"gateway URL {url!r} points to a link-local or cloud-metadata address")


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


def _pin_connection(conn: http.client.HTTPConnection, addrinfo: Sequence[Any]) -> None:
    def create_connection(_address: Any, timeout: float, source_address: Any = None) -> socket.socket:
        return _pinned_create_connection(addrinfo, timeout, source_address)

    conn._create_connection = create_connection  # type: ignore[attr-defined]


def _validate_gateway_url(url: str) -> urllib.parse.SplitResult:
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
    if parsed.scheme == "http" and host not in _LOOPBACK_HOSTS:
        raise ValueError("remote gateway URLs must use https:// (plaintext http:// is restricted to loopback hosts)")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        _check_gateway_ip(ip, url)
    return parsed


class UniMemClientError(RuntimeError):
    """Raised when the remote UniMem peer rejects or returns an invalid payload."""


def _read_bounded(response: Any, limit: int, timeout: float, sock: socket.socket | None = None) -> bytes:
    deadline = time.monotonic() + timeout
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("UniMem remote response exceeded timeout")
            if sock is not None:
                sock.settimeout(remaining)
            chunk = response.read(min(65_536, limit - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise ValueError(f"gateway response exceeds {limit} bytes")
            chunks.append(chunk)
    finally:
        if sock is not None:
            try:
                sock.settimeout(timeout)
            except OSError:
                pass
    return b"".join(chunks)


def _error_snippet(raw: bytes) -> str:
    text = raw[:512].decode("utf-8", errors="replace").strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and parsed.get("error"):
            err = parsed["error"]
            if isinstance(err, dict):
                return str(err.get("message") or err.get("code") or text)[:240]
            return str(err)[:240]
    except Exception:  # noqa: BLE001 - fall back to plain snippet
        pass
    return text[:240]


def _normalize_scope(context: Mapping[str, Any] | Sequence[str] | None, agent_id: str) -> list[str]:
    """Scope labels as the gateway and Hub expect them: ``["tenant:acme", "agent:bot-7"]``.

    Accepts a mapping (``{"tenant": "acme"}``) or ready-made ``"key:value"`` labels.
    """
    labels: list[str] = []
    if isinstance(context, Mapping):
        for key, value in context.items():
            key_text = str(key).strip()
            value_text = str(value).strip()
            if not key_text or not value_text or ":" in key_text:
                raise ValueError("scope keys and values must be non-empty strings (keys without ':')")
            labels.append(f"{key_text}:{value_text}")
    elif context:
        if isinstance(context, (str, bytes)):
            raise ValueError("context must be a mapping or a list of 'key:value' labels")
        for label in context:
            text = str(label).strip()
            key, sep, value = text.partition(":")
            if not sep or not key or not value:
                raise ValueError(f"scope label must look like 'key:value', got {label!r}")
            labels.append(text)
    clean_agent = str(agent_id).strip() if agent_id is not None else ""
    if clean_agent:
        labels = [label for label in labels if not label.startswith("agent:")] + [f"agent:{clean_agent}"]
    return list(dict.fromkeys(labels))


def _learning_reply(result: Any) -> dict[str, Any]:
    if isinstance(result, dict) and result.get("error"):
        error = result["error"]
        code = error.get("code", "learning_refused") if isinstance(error, dict) else str(error)
        detail = error.get("message", code) if isinstance(error, dict) else str(result.get("detail", code))
        raise UniMemClientError(f"learning operation refused ({code}): {detail}")
    if not isinstance(result, dict) or result.get("schema") != LEARNING_SCHEMA:
        raise UniMemClientError("peer does not support unimem.learning.v1")
    return result


class LearningClient:
    """Versioned remote `unimem.learning.v1` operations."""

    def __init__(
        self,
        client: RemoteMemoryClient,
        *,
        capabilities_ttl: float = _DEFAULT_CAPABILITIES_TTL_SECONDS,
    ) -> None:
        self._client = client
        capabilities_ttl = float(capabilities_ttl)
        if not math.isfinite(capabilities_ttl) or capabilities_ttl < 0:
            raise ValueError("capabilities_ttl must be finite and non-negative")
        self._capabilities_ttl = capabilities_ttl
        self._cap_lock = threading.Lock()
        self._cached_caps: tuple[float, dict[str, Any]] | None = None

    def invalidate_capabilities(self) -> None:
        with self._cap_lock:
            self._cached_caps = None

    def capabilities(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._cap_lock:
            if self._capabilities_ttl > 0 and self._cached_caps is not None:
                fetched_at, cached = self._cached_caps
                if now - fetched_at < self._capabilities_ttl:
                    return dict(cached)
        result = _learning_reply(self._client._learning_request("capabilities", {}))
        operations = result.get("operations")
        if not isinstance(operations, list) or any(not isinstance(op, str) for op in operations):
            raise UniMemClientError("peer returned malformed learning capabilities")
        with self._cap_lock:
            self._cached_caps = (time.monotonic(), dict(result))
        return result

    def call(self, operation: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if operation not in LEARNING_OPERATIONS:
            raise ValueError(f"unknown learning operation: {operation!r}")
        if operation == "capabilities":
            self.invalidate_capabilities()
            return self.capabilities()
        supported = self.capabilities().get("operations", [])
        if operation not in supported:
            raise UniMemClientError(f"peer does not support learning {operation}")
        try:
            return _learning_reply(self._client._learning_request(operation, dict(payload or {})))
        except UniMemClientError:
            self.invalidate_capabilities()
            raise

    def configure(self, mode: str, **options: Any) -> dict[str, Any]:
        return self.call("configure", {**options, "mode": mode})

    def assign(self, occasion_id: str, memory_ids: list[str], **options: Any) -> dict[str, Any]:
        return self.call("assign", {**options, "occasion_id": occasion_id, "memory_ids": memory_ids})

    def delivery(self, occasion_id: str, memory_ids: list[str], **options: Any) -> dict[str, Any]:
        return self.call("delivery", {**options, "occasion_id": occasion_id, "memory_ids": memory_ids})

    def outcome(self, occasion_id: str, succeeded: bool | None = None, **options: Any) -> dict[str, Any]:
        body: dict[str, Any] = {**options, "occasion_id": occasion_id}
        if succeeded is not None:
            body["succeeded"] = succeeded
        return self.call("outcome", body)

    def run(self, **options: Any) -> dict[str, Any]:
        return self.call("run", options)

    def status(self, **options: Any) -> dict[str, Any]:
        return self.call("status", options)

    def rollback(self, reason: str, **options: Any) -> dict[str, Any]:
        return self.call("rollback", {**options, "reason": reason})


class RemoteMemoryClient:
    """HTTP/HTTPS client for compiled UniMem Gateways and hosted Hub servers."""

    def __init__(
        self,
        url: str,
        *,
        token: str = "",
        agent_id: str = "",
        context: Mapping[str, Any] | Sequence[str] | None = None,
        container_tag: str = "",
        timeout: float = _DEFAULT_TIMEOUT_SECONDS,
        max_response_bytes: int = _MAX_RESPONSE_BYTES,
    ) -> None:
        parsed = _validate_gateway_url(url)
        if not math.isfinite(timeout) or timeout <= 0 or timeout > _MAX_TIMEOUT_SECONDS:
            raise ValueError("timeout must be positive, finite, and at most 30 seconds")
        self.url = url.strip().rstrip("/")
        self._parsed_url = parsed
        self.token = token
        self.agent_id = agent_id
        self.context = _normalize_scope(context, agent_id)
        self.container_tag = container_tag.strip()
        self.timeout = float(timeout)
        if isinstance(max_response_bytes, bool) or not 1 <= int(max_response_bytes) <= 128 * 1024 * 1024:
            raise ValueError("max_response_bytes must be between 1 and 128 MiB")
        self.max_response_bytes = int(max_response_bytes)
        self._conn_lock = threading.Lock()
        self._conn: http.client.HTTPConnection | None = None
        self.learning = LearningClient(self)

    def close(self) -> None:
        with self._conn_lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def __enter__(self) -> RemoteMemoryClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _headers(self, *, content_type: bool = True) -> dict[str, str]:
        headers: dict[str, str] = {}
        if content_type:
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if self.container_tag:
            headers["X-Container-Tag"] = self.container_tag
        return headers

    def _connect(self, parsed: urllib.parse.SplitResult) -> http.client.HTTPConnection:
        host = (parsed.hostname or "").strip("[]")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addrinfo = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        for _family, _type, _proto, _canon, sockaddr in addrinfo:
            _check_gateway_ip(ipaddress.ip_address(str(sockaddr[0]).split("%", 1)[0]), self.url)
        if parsed.scheme == "https":
            conn: http.client.HTTPConnection = http.client.HTTPSConnection(host, port, timeout=self.timeout)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=self.timeout)
        _pin_connection(conn, addrinfo)
        return conn

    def _send_request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None = None,
    ) -> dict[str, Any]:
        target = urllib.parse.urlsplit(url)
        path = (target.path or "/") + (f"?{target.query}" if target.query else "")
        req_headers = dict(headers)
        use_pool = target.netloc == self._parsed_url.netloc and target.scheme == self._parsed_url.scheme

        def _send(conn: http.client.HTTPConnection) -> tuple[int, str, Any, bytes, bool]:
            remaining = max(0.001, deadline - time.monotonic())
            conn.timeout = remaining
            conn.request(method, path, body=body, headers=req_headers)
            response = conn.getresponse()
            try:
                _require_consistent_content_length(response)
                max_bytes = min(self.max_response_bytes, 65_536) if response.status >= 300 else self.max_response_bytes
                raw = _read_bounded(response, max_bytes, max(0.001, deadline - time.monotonic()), conn.sock)
                will_close = bool(response.will_close)
            except BaseException:
                response.close()
                raise
            return response.status, response.reason, response.msg, raw, will_close

        deadline = time.monotonic() + self.timeout
        cancelled = threading.Event()
        state: dict[str, Any] = {"conn": None, "outcome": None}

        with self._conn_lock:
            pooled = self._conn if use_pool else None
            state["conn"] = pooled

            def _perform_request() -> None:
                conn = pooled
                try:
                    attempts = 2 if (conn is not None and method in {"GET", "HEAD"}) else 1
                    result = None
                    for attempt in range(attempts):
                        if cancelled.is_set():
                            raise TimeoutError("UniMem remote request exceeded timeout")
                        if conn is None:
                            conn = self._connect(target)
                            state["conn"] = conn
                            if cancelled.is_set():
                                conn.close()
                                state["conn"] = None
                                raise TimeoutError("UniMem remote request exceeded timeout")
                        try:
                            result = _send(conn)
                            break
                        except (http.client.HTTPException, OSError):
                            conn.close()
                            if state.get("conn") is conn:
                                state["conn"] = None
                            conn = None
                            if attempt + 1 >= attempts:
                                raise
                        except ValueError:
                            conn.close()
                            if state.get("conn") is conn:
                                state["conn"] = None
                            conn = None
                            raise
                    if result is None:  # pragma: no cover
                        raise RuntimeError("unreachable")
                    state["outcome"] = (True, conn, result)
                except Exception as exc:
                    state["outcome"] = (False, conn, exc)

            worker = threading.Thread(target=_perform_request, name="unimem-remote-request", daemon=True)
            worker.start()
            worker.join(max(0.0, deadline - time.monotonic()))
            if worker.is_alive():
                cancelled.set()
                current = state.get("conn")
                closed: list[http.client.HTTPConnection] = []
                for candidate in (pooled, current):
                    if candidate is not None and not any(candidate is seen for seen in closed):
                        closed.append(candidate)
                        try:
                            candidate.close()
                        except OSError:
                            pass
                if use_pool and self._conn is pooled:
                    self._conn = None
                raise TimeoutError("UniMem remote request exceeded timeout")

            outcome = state.get("outcome")
            if outcome is None:  # pragma: no cover
                raise RuntimeError("remote request worker exited without an outcome")
            succeeded, conn, value = outcome
            if not succeeded:
                if conn is not None:
                    try:
                        conn.close()
                    except OSError:
                        pass
                if use_pool and self._conn is pooled:
                    self._conn = None
                raise value
            status, reason, hdrs, raw, will_close = value
            if use_pool and not will_close:
                self._conn = conn
            else:
                if use_pool and self._conn is pooled:
                    self._conn = None
                if conn is not None:
                    conn.close()

        if status < 200 or status >= 300:
            snippet = _error_snippet(raw)
            msg = f"{reason}: {snippet}" if snippet else reason
            raise urllib.error.HTTPError(url, status, msg, hdrs, None)
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("gateway response must be a JSON object")
        return payload

    def _request(self, operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._send_request(
            "POST",
            f"{self.url}/v1/memory/{operation}",
            self._headers(),
            json.dumps(payload, allow_nan=False).encode("utf-8"),
        )

    def _learning_request(self, operation: str, payload: dict[str, Any]) -> dict[str, Any]:
        if operation not in LEARNING_OPERATIONS:
            raise ValueError(f"unknown learning operation: {operation!r}")
        read_only = operation in {"capabilities", "status"}
        endpoint = f"{self.url}/v1/learning/{operation}"
        body = {**payload, "context": self.context}
        if read_only:
            endpoint += "?" + urllib.parse.urlencode(body, doseq=True)
        return self._send_request(
            "GET" if read_only else "POST",
            endpoint,
            self._headers(content_type=not read_only),
            None if read_only else json.dumps(body, allow_nan=False).encode("utf-8"),
        )

    def health_live(self) -> dict[str, Any]:
        return self._send_request("GET", f"{self.url}/v1/health/live", self._headers(content_type=False))

    def health_ready(self) -> dict[str, Any]:
        return self._send_request("GET", f"{self.url}/v1/health/ready", self._headers(content_type=False))

    def _occasion(self, occasion_id: str | None) -> str | None:
        if occasion_id is not None:
            return occasion_id
        if not self.agent_id:
            return None
        return f"occ-{uuid.uuid4().hex[:16]}"

    def add(self, text: str, *, local: bool = True, memory_type: str = "general", **extra: Any) -> dict[str, Any]:
        reserved = {"text", "local", "context", "memory_type"} & set(extra)
        if reserved:
            raise ValueError(f"reserved add() keys cannot be passed via extra: {', '.join(sorted(reserved))}")
        body = {"text": text, "local": local, "context": self.context, "memory_type": memory_type, **extra}
        return self._request("add", body)

    def profile(
        self,
        query: str = "",
        *,
        limit: int = 10,
        occasion_id: str | None = None,
        action_class: str = "",
    ) -> dict[str, Any]:
        return self._request(
            "profile",
            {
                "query": query,
                "limit": limit,
                "context": self.context,
                "occasion_id": self._occasion(occasion_id),
                "action_class": action_class,
            },
        )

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
    ) -> list[dict[str, Any]]:
        body: dict[str, Any] = {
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

    def reflect(
        self,
        query: str,
        *,
        budget: int = 600,
        occasion_id: str | None = None,
        exploration_slots: int = 0,
        action_class: str = "",
        adaptive_budget: bool = False,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "query": query,
            "budget": budget,
            "context": self.context,
            "occasion_id": self._occasion(occasion_id),
            "exploration_slots": exploration_slots,
            "action_class": action_class,
        }
        if adaptive_budget:
            body["adaptive_budget"] = True
        return self._request("reflect", body)

    def outcome(self, occasion_id: str, result: bool | Mapping[str, Any]) -> bool:
        """Report how a recalled occasion went, so UniMem can measure which memories helped.

        ``result`` is ``True``/``False``, ``{"reward": 0..1}``, or ``{"metrics": {name: number}}``.
        Returns whether the outcome was recorded.
        """
        if not isinstance(occasion_id, str) or not occasion_id.strip():
            raise ValueError("occasion_id is required")
        if isinstance(result, bool):
            graded: dict[str, Any] = {"succeeded": result}
        elif isinstance(result, Mapping) and len(result) == 1 and "reward" in result:
            reward = result["reward"]
            if isinstance(reward, bool) or not isinstance(reward, (int, float)) or not 0 <= reward <= 1:
                raise ValueError("reward must be a number between 0 and 1")
            graded = {"reward": float(reward)}
        elif isinstance(result, Mapping) and len(result) == 1 and isinstance(result.get("metrics"), Mapping):
            metrics = dict(result["metrics"])
            if not 1 <= len(metrics) <= 64 or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf"))
                for v in metrics.values()
            ):
                raise ValueError("metrics must be 1 to 64 finite numbers")
            graded = {"metrics": metrics}
        else:
            raise ValueError("outcome needs a bool, {'reward': x} or {'metrics': {...}}")
        reply = self._request("outcome", {"occasion_id": occasion_id, **graded, "context": self.context})
        return bool(reply.get("recorded"))

    def turn(
        self,
        session_id: str,
        query: str,
        *,
        text: str = "",
        budget: int = 600,
        event: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "session_id": session_id,
            "query": query,
            "text": text,
            "budget": budget,
            "context": self.context,
        }
        if event:
            body.update({"event": event, "payload": payload or {}})
        return self._request("turn", body)

    def propose(self, text: str, *, sources: list[str]) -> dict[str, Any]:
        return self._request("propose", {"text": text, "sources": sources, "context": self.context})

    def put_record(self, record: Mapping[str, Any]) -> dict[str, Any]:
        data = record.to_dict() if hasattr(record, "to_dict") else dict(record)
        return self._request("record-put", {"record": data, "context": self.context})

    def search_records(self, query: str = "", *, limit: int = 20, tail: bool = False) -> list[dict[str, Any]]:
        body: dict[str, Any] = {"query": query, "limit": limit, "context": self.context}
        if tail:
            body["tail"] = True
        return self._request("record-search", body)["results"]

    def forget_record(self, identity: str, *, reason: str) -> dict[str, Any]:
        return self._request("record-forget", {"id": identity, "reason": reason, "context": self.context})

    def reap_due_records(self, *, limit: int = 16) -> list[dict[str, Any]]:
        return self._request("record-reap-due", {"limit": limit, "context": self.context})["results"]

    def team_read(self, identities: list[str], *, team_space: str = "default") -> dict[str, Any]:
        return self._request("team-read", {"identities": identities, "team_space": team_space, "context": self.context})

    def batch(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        return self._request("batch", {"items": items, "context": self.context})


MemoryClient = RemoteMemoryClient
