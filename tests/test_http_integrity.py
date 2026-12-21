"""Regression tests for ambiguous HTTP response framing (CVE-2026-147483)."""

from __future__ import annotations

import email.message
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from unimem.http_integrity import content_length_values, require_consistent_content_length
from unimem.retry import read_within


def _headers(*values: str):
    headers = email.message.Message()
    for value in values:
        headers["Content-Length"] = value
    return headers


class _Response:
    def __init__(self, headers):
        self.headers = headers
        self.closed = False

    def close(self):
        self.closed = True


def test_repeated_identical_content_lengths_remain_valid():
    assert content_length_values(_headers("2", "2, 02")) == [2, 2, 2]
    response = _Response(_headers("2", "2, 02"))
    require_consistent_content_length(response)
    assert not response.closed


@pytest.mark.parametrize("values", [("2", "3"), ("2, 3",), ("2", "+2"), ("2", "abc"), ("²",), ("١٢٣",)])
def test_conflicting_or_malformed_content_lengths_close_before_consumption(values):
    response = _Response(_headers(*values))
    with pytest.raises(ValueError, match="Content-Length"):
        require_consistent_content_length(response)
    assert response.closed


class _ConflictingLengthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.send_header("Content-Length", "3")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def test_urllib_response_is_rejected_before_read_within_blocks_on_framing():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ConflictingLengthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        with urllib.request.build_opener().open(url, timeout=3) as response:
            with pytest.raises(ValueError, match="conflicting Content-Length"):
                read_within(response, 1024, 3)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
