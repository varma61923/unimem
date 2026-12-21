"""Client-side HTTP framing integrity checks."""

from __future__ import annotations

from typing import Any


def content_length_values(headers: Any) -> list[int]:
    """Return every declared Content-Length integer, rejecting malformed values."""
    if headers is None:
        return []
    get_all = getattr(headers, "get_all", None)
    if callable(get_all):
        raw_values = list(get_all("Content-Length", []) or [])
    else:
        get = getattr(headers, "get", None)
        raw = get("Content-Length") if callable(get) else None
        raw_values = [] if raw is None else [raw]
    values: list[int] = []
    for raw in raw_values:
        for piece in str(raw).split(","):
            token = piece.strip()
            if not token or not (token.isascii() and token.isdigit()):
                raise ValueError("upstream response has a malformed Content-Length header")
            values.append(int(token))
    return values


def require_consistent_content_length(response: Any) -> None:
    """Reject the ambiguous framing behind CVE-2026-147483 before a body is consumed.

    CPython versions before the fix arbitrarily choose one of several conflicting
    Content-Length values. The parsed headers retain every value, so the client can
    close and reject the response before interpreting its body or connection reuse.
    Identical repeated values remain valid under RFC 9112.
    """
    try:
        values = content_length_values(getattr(response, "headers", None))
    except ValueError:
        close = getattr(response, "close", None)
        if callable(close):
            close()
        raise
    if len(set(values)) > 1:
        close = getattr(response, "close", None)
        if callable(close):
            close()
        raise ValueError("upstream response has conflicting Content-Length headers")
