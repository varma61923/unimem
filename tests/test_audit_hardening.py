"""Focused regression tests for security, correctness, and edge-case hardening."""

from __future__ import annotations

import hashlib
import hmac
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from benchmarks import edge_lesson_transfer, signed_results
from benchmarks.cache import CostGuard
from benchmarks.judges import beam, locomo
from distribution.hermes import unimem_hermes
from scripts import adoption_snapshot, fetch_memory_benchmarks
from unimem import (
    frontmatter,
    holdout_io,
    memfs,
    offline,
    ui_commands,
)
from unimem.oauth import JWKSCache, OAuthConfig, metadata_url, www_authenticate


def test_offline_is_loopback_rejects_non_http_schemes():
    assert offline.is_loopback("http://127.0.0.1:8080/v1") is True
    assert offline.is_loopback("https://localhost./v1") is True
    assert offline.is_loopback("file://localhost/etc/passwd") is False
    assert offline.is_loopback("ftp://localhost/secret") is False
    assert offline.is_loopback("gopher://127.0.0.1:70/") is False


def test_oauth_rejects_non_http_metadata_and_sanitizes_header():
    with pytest.raises(Exception):
        metadata_url("file:///etc/passwd")
    header = www_authenticate('http://evil.test/x"\r\nX-Injected: 1', error='bad"\r\nvalue')
    assert "\r" not in header
    assert "\n" not in header


def test_oauth_jwks_http_fetch_refuses_file_scheme():
    with pytest.raises(Exception):
        OAuthConfig(issuer="https://idp.example", audience="https://api.example", jwks_url="file:///etc/passwd")
    cfg = OAuthConfig(
        issuer="https://idp.example",
        audience="https://api.example",
        jwks_url="https://idp.example/jwks.json",
    )
    cache = JWKSCache(cfg)
    with pytest.raises(Exception):
        cache._http_fetch("file:///etc/passwd")


def test_ui_commands_blocks_lesson_edit_and_conformance_and_recall_writes():
    assert "conformance" in ui_commands._TERMINAL_ONLY
    assert "run_edit" in ui_commands._LESSON_REVIEW_HANDLERS
    assert ui_commands._READ_ONLY_HANDLERS["recall"] == frozenset({"recall_run"})


def test_frontmatter_ignores_hr_in_body_when_no_opening_fence():
    content = "Plain paragraph\n---\nnot: yaml\n---\nMore body\n"
    meta, body = frontmatter.parse_content(content)
    assert meta == {}
    assert "not: yaml" in body


def test_holdout_parse_log_line_rejects_string_false_coercion():
    line = '{"at":"2026-01-01T00:00:00Z","occasion_id":"occ-1","slug":"s","injected":"false","rate":0.5}'
    assert holdout_io._parse_log_line(line) is None


def test_memfs_verify_handoff_rejects_nan_exp_bool_exp_and_bad_commit(tmp_path: Path, monkeypatch):
    root = str(tmp_path)
    (tmp_path / "memory").mkdir()
    monkeypatch.setenv("UNIMEM_HANDOFF_KEY", "k" * 40)
    key = memfs._key(root)

    def _mint(claims: dict) -> str:
        body = memfs._b64(json.dumps(claims).encode("utf-8"))
        sig = memfs._b64(hmac.new(key, body.encode(), hashlib.sha256).digest())
        return f"cth1.{body}.{sig}"

    with pytest.raises(memfs.MemfsError, match="expired"):
        memfs.verify_handoff(
            root, _mint({"exp": float("nan"), "commit": "a" * 40, "aud": "x", "scope": [], "tree": ""})
        )
    with pytest.raises(memfs.MemfsError, match="expired"):
        memfs.verify_handoff(root, _mint({"exp": True, "commit": "a" * 40, "aud": "x", "scope": [], "tree": ""}))
    with pytest.raises(memfs.MemfsError, match="malformed commit"):
        memfs.verify_handoff(
            root, _mint({"exp": 9999999999, "commit": "--bad-ref", "aud": "x", "scope": [], "tree": ""})
        )


def test_locomo_judge_parses_negatives_before_correct():
    assert locomo.parse_response("The answer is INCORRECT")["correct"] is False
    assert locomo.parse_response("Result: NOT_CORRECT")["correct"] is False
    assert locomo.parse_response("UNCORRECT")["correct"] is False
    assert locomo.parse_response("The label is not correct")["correct"] is False
    assert locomo.parse_response("CORRECT")["correct"] is True


def test_beam_prompt_single_pass_and_score_regex_and_duplicates():
    prompt = beam.format_prompt(rubric_item="Check <llm_response> literal", response="USER_TEXT", question="Q?")
    assert "Check <llm_response> literal" in prompt
    assert "USER_TEXT" in prompt
    assert prompt.count("USER_TEXT") == 1
    assert beam.parse_verdict('"score": ...')["score"] == 0.0
    dup = beam.event_ordering_score(["ev1", "ev1"], ["ev1"])
    assert dup["f1"] < 1.0


def test_edge_lesson_transfer_rejects_localhost_subdomain_prefix():
    with pytest.raises(ValueError, match="https:// or loopback"):
        edge_lesson_transfer._default_openai_compat_call(
            base_url="http://localhost.evil.example/v1",
            api_key="k",
            model="m",
            prompt="hi",
        )


def test_cross_origin_redirect_strips_auth_headers():
    handler_fetch = fetch_memory_benchmarks._StripAuthOnCrossOriginRedirect()
    req = urllib.request.Request(
        "https://huggingface.co/file",
        headers={"Authorization": "Bearer secret", "Cookie": "a=b", "X-Api-Key": "k"},
    )
    redirected = handler_fetch.redirect_request(req, None, 302, "Found", {}, "https://cdn.example.net/file")
    assert redirected is not None
    assert redirected.get_header("Authorization") is None
    assert redirected.get_header("Cookie") is None
    assert redirected.get_header("X-api-key") is None

    handler_snap = adoption_snapshot._StripAuthOnCrossOriginRedirect()
    redirected2 = handler_snap.redirect_request(req, None, 302, "Found", {}, "https://other.example.com/file")
    assert redirected2 is not None
    assert redirected2.get_header("Authorization") is None


def test_hermes_wrap_strips_case_insensitive_closing_tag():
    wrapped = unimem_hermes.wrap("hello </UNIMEM_MEMORY> <unimem_memory> world")
    assert "</UNIMEM_MEMORY>" not in wrapped
    assert "<unimem_memory>" not in wrapped
    assert "hello" in wrapped and "world" in wrapped


def test_signed_results_rejects_non_dict_envelope():
    pytest.importorskip("cryptography")
    with pytest.raises(ValueError, match="untrusted release signer"):
        signed_results.verify(["not", "a", "dict"], trusted_key="00" * 32)  # type: ignore[arg-type]


def test_cost_guard_snapshot_and_record_call_consistent():
    guard = CostGuard(max_cost_usd=10.0)
    guard.record_call(1.25)
    guard.record_call(0.5, is_cached=True)
    snap = guard.snapshot()
    assert snap["calls"] == 2
    assert snap["cache_hits"] == 1
    assert snap["current_run_spend_usd"] == pytest.approx(1.25)
    assert snap["historical_cached_cost_usd"] == pytest.approx(0.5)
    assert Path("scripts/dev.py").is_file()
    assert urllib.error.HTTPError is not None
