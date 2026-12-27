"""Verifying a bearer JWT came from a trusted OIDC issuer."""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlsplit

import jwt

ALLOWED_ALGORITHMS = ("RS256", "RS384", "RS512", "ES256", "ES384", "ES512")

DEFAULT_JWKS_TTL_SECONDS = 3600

DEFAULT_CLOCK_SKEW_SECONDS = 60

UNKNOWN_KID_REFETCH_SECONDS = 60

MAX_JWKS_BYTES = 1_048_576

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# How long a cached key set may stand in for an unreachable JWKS endpoint.
# Bounded so that blocking the fetch cannot keep a rotated-out key trusted
# indefinitely (the same ceiling unimem/oauth.py applies locally).
MAX_STALE_JWKS_SECONDS = 24 * 3600

_KTY_FOR_ALG_PREFIX = {"RS": "RSA", "ES": "EC"}

logger = logging.getLogger("unimem.hub.sso")


class IdentityError(Exception):
    """A bearer token could not be verified as issued by a trusted IdP."""


@dataclass(frozen=True)
class IdentityClaims:
    """What a verified token says about who is calling."""

    issuer: str
    subject: str
    email: str
    raw: dict = field(default_factory=dict)


@dataclass(frozen=True)
class IdentityProvider:
    """One trusted OIDC issuer this deployment accepts tokens from."""

    issuer: str
    audience: str
    jwks: dict | None = None
    jwks_uri: str = ""


def protected_resource_metadata(provider: IdentityProvider) -> dict:
    """RFC 9728 metadata consumed by remote MCP clients during OAuth sign-in.

    UniMem is the resource server; the customer's configured OIDC issuer
    remains the authorization server and owns the interactive login and token
    issuance flow.
    """
    return {
        "resource": provider.audience,
        "authorization_servers": [provider.issuer],
        "bearer_methods_supported": ["header"],
    }


def protected_resource_metadata_paths(provider: IdentityProvider) -> tuple[str, ...]:
    """RFC 9728 well-known paths for a resource whose audience has a path."""
    path = urlsplit(provider.audience).path.rstrip("/")
    bare = "/.well-known/oauth-protected-resource"
    return (bare, bare + path) if path else (bare,)


def protected_resource_metadata_url(provider: IdentityProvider) -> str | None:
    """Absolute metadata URL suitable for a WWW-Authenticate challenge."""
    parts = urlsplit(provider.audience)
    if parts.scheme not in ("https", "http") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}{protected_resource_metadata_paths(provider)[-1]}"


class JWKSCache:
    """A JWKS document, refetched only after `ttl_seconds` has elapsed."""

    def __init__(
        self,
        fetch: Callable[[str], dict],
        *,
        ttl_seconds: int = DEFAULT_JWKS_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._fetch = fetch
        self._ttl = max(1, ttl_seconds)
        self._clock = clock
        self._cached: dict[str, tuple[float, dict]] = {}
        self._retry_not_before: dict[str, float] = {}
        # Verification runs in worker threads; without this every request that
        # arrives as the TTL lapses (or the IdP is down) makes its own blocking
        # fetch. One thread refetches while the others wait and reuse its result.
        self._refetch_lock = threading.Lock()

    def _fresh(self, jwks_uri: str, now: float, window: float) -> tuple[float, dict] | None:
        cached = self._cached.get(jwks_uri)
        # A freshness TTL or retry backoff may never extend the absolute
        # trust lifetime of keys that the issuer can no longer refresh.
        if (
            cached is not None
            and now - cached[0] <= MAX_STALE_JWKS_SECONDS
            and (now - cached[0] < window or now < self._retry_not_before.get(jwks_uri, now))
        ):
            return cached
        return None

    def get(self, jwks_uri: str) -> dict:
        now = self._clock()
        fresh = self._fresh(jwks_uri, now, self._ttl)
        if fresh is not None:
            return fresh[1]
        seen = self._cached.get(jwks_uri)
        with self._refetch_lock:
            current = self._cached.get(jwks_uri)
            if current is not seen and current is not None and current[0] + self._ttl > now:
                return current[1]
            fresh = self._fresh(jwks_uri, now, self._ttl)
            if fresh is not None:
                return fresh[1]
            return self._refetch(jwks_uri, now, current)

    def refresh_for_unknown_kid(self, jwks_uri: str) -> dict | None:
        now = self._clock()
        if self._fresh(jwks_uri, now, UNKNOWN_KID_REFETCH_SECONDS) is not None:
            return None
        seen = self._cached.get(jwks_uri)
        with self._refetch_lock:
            current = self._cached.get(jwks_uri)
            if current is not seen and current is not None:
                # Another thread refreshed while this one waited: its document is
                # the fresh one this caller wanted.
                return current[1]
            if self._fresh(jwks_uri, now, UNKNOWN_KID_REFETCH_SECONDS) is not None:
                return None
            return self._refetch(jwks_uri, now, current)

    def _refetch(self, jwks_uri: str, now: float, cached: tuple[float, dict] | None) -> dict:
        """Fetch a fresh document; on failure keep serving the last good one.

        An IdP outage or a network blip must not turn every signed-in request
        into an unhandled 500, nor throw away keys that still verify. With a
        previous document the stale copy is served and the next attempt is
        deferred by UNKNOWN_KID_REFETCH_SECONDS, so a down IdP does not cost a
        blocking fetch per request. With none, it is an IdentityError -- a 401
        the caller can retry -- never an exception escaping the middleware.
        """
        try:
            document = self._fetch(jwks_uri)
            if not isinstance(document, dict):
                raise ValueError(f"JWKS document is a {type(document).__name__}, not an object")
        except Exception as exc:  # noqa: BLE001 - every fetch failure is handled the same way
            # Network I/O (and contention before it) can cross the trust
            # deadline. Decide fallback eligibility at the time of failure.
            now = self._clock()
            if cached is not None and now - cached[0] <= MAX_STALE_JWKS_SECONDS:
                logger.warning(
                    "JWKS refresh from %s failed (%s); serving the cached key set", jwks_uri, type(exc).__name__
                )
                self._retry_not_before[jwks_uri] = now + UNKNOWN_KID_REFETCH_SECONDS
                return cached[1]
            raise IdentityError(
                f"could not fetch the identity provider's signing keys ({type(exc).__name__})"
            ) from None
        self._cached[jwks_uri] = (now, document)
        self._retry_not_before.pop(jwks_uri, None)
        return document

    def invalidate(self, jwks_uri: str = "") -> None:
        """Force the next `get` to refetch. `""` clears every entry."""
        with self._refetch_lock:
            if jwks_uri:
                self._cached.pop(jwks_uri, None)
                self._retry_not_before.pop(jwks_uri, None)
            else:
                self._cached.clear()
                self._retry_not_before.clear()


def _validate_remote_jwks_host(hostname: str, port: int) -> list[str]:
    import ipaddress
    import socket

    if not hostname or hostname == "localhost" or hostname.endswith(".localhost"):
        raise ValueError("OIDC JWKS URI must not resolve to loopback or internal addresses")
    try:
        addresses = [ipaddress.ip_address(hostname)]
    except ValueError:
        try:
            answers = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError(f"OIDC JWKS host lookup failed for {hostname!r}") from exc
        addresses = []
        for answer in answers:
            addr_raw = answer[4][0]
            if isinstance(addr_raw, str):
                addresses.append(ipaddress.ip_address(addr_raw.split("%", 1)[0]))
    if not addresses:
        raise ValueError("OIDC JWKS URI did not resolve to any network address")
    normalized: list[str] = []
    for raw_addr in addresses:
        addr = (
            raw_addr.ipv4_mapped
            if isinstance(raw_addr, ipaddress.IPv6Address) and raw_addr.ipv4_mapped is not None
            else raw_addr
        )
        if not (addr.is_global and not addr.is_multicast and not getattr(addr, "is_site_local", False)):
            raise ValueError("OIDC JWKS URI must resolve to public network addresses only")
        normalized.append(str(addr))
    return normalized


def fetch_jwks(uri: str, *, timeout_seconds: float = 5.0) -> dict:
    """Fetch an OIDC JWKS document over HTTPS (or loopback HTTP) without redirects or unbounded reads."""
    parts = urlsplit(uri)
    hostname = (parts.hostname or "").rstrip(".").lower()
    is_loopback = hostname in _LOOPBACK_HOSTS
    if parts.scheme != "https" and not (parts.scheme == "http" and is_loopback):
        raise ValueError("OIDC JWKS URI must use https (or http for localhost)")
    if not parts.netloc:
        raise ValueError("OIDC JWKS URI must include a host")
    addresses: list[str] = []
    if not is_loopback:
        addresses = _validate_remote_jwks_host(hostname, parts.port or 443)

    import httpcore
    import httpx

    class _PinnedSyncBackend(httpcore.NetworkBackend):
        def __init__(self, pinned_addresses: list[str]) -> None:
            self._addresses = tuple(pinned_addresses)
            self._backend = httpcore.SyncBackend()

        def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            last_error: Exception | None = None
            for address in self._addresses:
                try:
                    return self._backend.connect_tcp(
                        address,
                        port,
                        timeout=timeout,
                        local_address=local_address,
                        socket_options=socket_options,
                    )
                except Exception as exc:  # noqa: BLE001 - try next validated address
                    last_error = exc
            if last_error is not None:
                raise last_error
            raise OSError("DNS returned no addresses for JWKS host")

        def connect_unix_socket(self, path, timeout=None, socket_options=None):
            raise OSError("Unix sockets are not allowed for remote JWKS fetch")

        def sleep(self, seconds: float) -> None:
            self._backend.sleep(seconds)

    client_kwargs: dict = {
        "timeout": timeout_seconds,
        "follow_redirects": False,
        "trust_env": False,
    }
    if addresses:
        transport = httpx.HTTPTransport(trust_env=False)
        transport._pool._network_backend = _PinnedSyncBackend(addresses)  # type: ignore[attr-defined]
        client_kwargs["transport"] = transport

    with httpx.Client(**client_kwargs) as client:
        with client.stream("GET", uri) as response:
            response.raise_for_status()
            buf = bytearray()
            for chunk in response.iter_bytes():
                buf.extend(chunk)
                if len(buf) > MAX_JWKS_BYTES:
                    raise ValueError(f"OIDC JWKS document exceeds {MAX_JWKS_BYTES} bytes")
    document = json.loads(bytes(buf).decode("utf-8"))
    if not isinstance(document, dict):
        raise ValueError("OIDC JWKS response must be a JSON object")
    return document


def build_jwks_cache(provider: IdentityProvider | None) -> JWKSCache | None:
    """Construct a JWKSCache bound to the hardened JWKS fetcher when a provider carries a jwks_uri."""
    if provider is not None and provider.jwks_uri:
        return JWKSCache(fetch_jwks)
    return None


class UnknownKid(IdentityError):
    """No key in the JWKS document carries the token's `kid`."""


def _key_for(jwks_document: dict, kid: str | None, alg: str = "RS256"):
    keys = jwks_document.get("keys") if isinstance(jwks_document, dict) else None
    if not isinstance(keys, list):
        raise IdentityError("JWKS document has no usable 'keys' list")
    if kid is None:
        raise IdentityError(
            "token header carries no 'kid'; this verifier requires one to select the matching key rather than guessing"
        )
    for entry in keys:
        if isinstance(entry, dict) and entry.get("kid") == kid:
            expected_kty = _KTY_FOR_ALG_PREFIX.get(alg[:2])
            if entry.get("kty") != expected_kty:
                raise IdentityError(
                    f"JWK kid={kid!r} has kty={entry.get('kty')!r}, but the token is signed "
                    f"with {alg}, which needs kty={expected_kty!r}"
                )
            if "alg" in entry and entry["alg"] != alg:
                raise IdentityError(f"JWK kid={kid!r} is published for {entry['alg']!r}, not the token's {alg!r}")
            if entry.get("use", "sig") != "sig":
                raise IdentityError(f"JWK kid={kid!r} is not a signing key (use={entry.get('use')!r})")
            try:
                return jwt.algorithms.get_default_algorithms()[alg].from_jwk(entry)
            except Exception as exc:  # noqa: BLE001 - a malformed JWK is a verification failure
                raise IdentityError(f"could not parse JWK for kid={kid!r}: {exc}") from None
    raise UnknownKid(f"no key in this issuer's JWKS matches kid={kid!r}")


def verify_bearer_token(
    token: str,
    provider: IdentityProvider,
    *,
    jwks_cache: JWKSCache | None = None,
    now: float | None = None,
    clock_skew_seconds: int = DEFAULT_CLOCK_SKEW_SECONDS,
) -> IdentityClaims:
    """Verify `token` was issued by `provider` and return its claims."""
    try:
        header = jwt.get_unverified_header(token)
    except Exception as exc:  # noqa: BLE001 - any parse failure is an identity failure
        raise IdentityError(f"malformed token: {exc}") from None

    alg = header.get("alg")
    if alg not in ALLOWED_ALGORITHMS:
        raise IdentityError(
            f"algorithm {alg!r} is not accepted (allowed: {', '.join(ALLOWED_ALGORITHMS)}); "
            "this most often means either a misconfigured IdP or a forged token"
        )

    jwks_document = provider.jwks
    if jwks_document is None:
        if not provider.jwks_uri:
            raise IdentityError(
                f"identity provider {provider.issuer!r} has neither a static JWKS nor a jwks_uri configured"
            )
        if jwks_cache is None:
            raise IdentityError(
                "a jwks_uri provider requires a JWKSCache to fetch through -- "
                "verifying without one would mean fetching on every request"
            )
        jwks_document = jwks_cache.get(provider.jwks_uri)

    try:
        key = _key_for(jwks_document, header.get("kid"), alg)
    except UnknownKid:
        if provider.jwks is not None or jwks_cache is None:
            raise
        refreshed = jwks_cache.refresh_for_unknown_kid(provider.jwks_uri)
        if refreshed is None:
            raise
        key = _key_for(refreshed, header.get("kid"), alg)

    try:
        payload = jwt.decode(
            token,
            key=key,
            algorithms=[alg],
            audience=provider.audience,
            issuer=provider.issuer,
            leeway=clock_skew_seconds,
            options={
                "require": ["exp", "iat", "sub"],
                **({"verify_exp": False, "verify_nbf": False} if now is not None else {}),
            },
        )
    except jwt.ExpiredSignatureError as exc:
        raise IdentityError("token has expired") from exc
    except jwt.InvalidAudienceError as exc:
        raise IdentityError(
            f"token audience does not match this deployment's configured audience {provider.audience!r}"
        ) from exc
    except jwt.InvalidIssuerError as exc:
        raise IdentityError(f"token issuer does not match the configured provider {provider.issuer!r}") from exc
    except jwt.PyJWTError as exc:
        raise IdentityError(f"signature or claim verification failed: {exc}") from exc

    if now is not None:
        exp = payload.get("exp")
        if isinstance(exp, bool) or not isinstance(exp, (int, float)) or float(exp) + clock_skew_seconds < now:
            raise IdentityError("token has expired")
        nbf = payload.get("nbf")
        if nbf is not None and (
            isinstance(nbf, bool) or not isinstance(nbf, (int, float)) or float(nbf) - clock_skew_seconds > now
        ):
            raise IdentityError("signature or claim verification failed: token not yet valid")

    subject = str(payload.get("sub", ""))
    if not subject:
        raise IdentityError("token carries no 'sub' claim")

    return IdentityClaims(
        issuer=str(payload.get("iss", provider.issuer)),
        subject=subject,
        email=str(payload.get("email", "")),
        raw=dict(payload),
    )


def looks_like_jwt(token: str) -> bool:
    parts = token.split(".")
    return len(parts) == 3 and all(parts)
