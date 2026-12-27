#!/usr/bin/env python3
"""Fullscale production-deployment verification: CLI, MCP, console UI, hardening.

Complement to scripts/integrations_live.py (which covers the four distribution
integrations). This script verifies the production-shaped deployment — the root
docker-compose.yml with the licensed, RLS-enforced hub, the local gateway, and
the MCP server — end to end:

  1. readiness of hub/gateway/mcp exactly as the healthchecks define it
  2. signup provisioning of an organization + API key against the licensed hub
  3. the operator console UI at /app: signin, every page renders, CSRF and
     session enforcement, security headers, signout invalidation
  4. the real CLI against the real hub: init, capture, curate, recall, sync
     push/pull round-trip, export, doctor, memory browse
  5. the MCP streamable-http transport with the real python SDK client:
     initialize, tools/list, a real tool call, and unauthenticated rejection
  6. production hardening: wrong credentials rejected, hub restart preserves
     data, gateway token authentication actually enforced

Usage:
    python scripts/fullscale_verify.py [--hub-url http://127.0.0.1:8420]

Exit code 0 means every check passed. Any failure exits non-zero with the
failing step named on stderr.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

HUB_URL = os.environ.get("UNIMEM_FULLSCALE_HUB_URL", "http://127.0.0.1:8420")
GATEWAY_URL = os.environ.get("UNIMEM_FULLSCALE_GATEWAY_URL", "http://127.0.0.1:8787")
MCP_URL = os.environ.get("UNIMEM_FULLSCALE_MCP_URL", "http://127.0.0.1:8421")

PASS = "[ok]"
FAIL = "[FAIL]"

failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> bool:
    if condition:
        print(f"{PASS} {label}")
        return True
    failures.append(f"{label}: {detail}")
    print(f"{FAIL} {label} — {detail}")
    return False


def http(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict | None = None,
    opener: urllib.request.OpenerDirector | None = None,
    timeout: float = 15,
) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    openfn = opener.open if opener is not None else urllib.request.urlopen
    try:
        with openfn(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read()


def wait_for(label: str, url: str, expect: int = 200, timeout_s: float = 90) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            status, _, _ = http(url, timeout=5)
            if status == expect:
                print(f"{PASS} {label} ready")
                return True
        except Exception:
            pass
        time.sleep(2)
    check(f"{label} readiness", False, f"no {expect} from {url} within {timeout_s}s")
    return False


def run_cli(args: list[str], *, dest: str, env_extra: dict | None = None, timeout: float = 120) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["UNIMEM_ROOT"] = dest
    env.update(env_extra or {})
    proc = subprocess.run(
        [sys.executable, "-m", "unimem", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )
    return proc.returncode, proc.stdout, proc.stderr


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hub-url", default=HUB_URL)
    parser.add_argument("--gateway-url", default=GATEWAY_URL)
    parser.add_argument("--mcp-url", default=MCP_URL)
    parser.add_argument("--skip-restart", action="store_true", help="skip the hub-restart persistence check")
    args = parser.parse_args()
    hub_url = args.hub_url.rstrip("/")
    gateway_url = args.gateway_url.rstrip("/")

    print("== readiness: production hub, gateway, MCP ==")
    if not wait_for("hub /readyz", f"{hub_url}/readyz"):
        return 1
    if not wait_for("gateway /v1/health/ready", f"{gateway_url}/v1/health/ready"):
        return 1
    # MCP healthiness is defined as rejecting unauthenticated requests at its boundary.
    status, _, _ = http(f"{args.mcp_url}/mcp", method="POST", data=b"{}", headers={"Content-Type": "application/json"})
    check("MCP rejects unauthenticated requests (401)", status == 401, f"got {status}")

    print("== provisioning: signup against the licensed hub ==")
    stamp = f"fullscale-{int(time.time())}"
    body = json.dumps({"display_name": stamp, "email": f"{stamp}@example.com"}).encode()
    status, _, payload = http(
        f"{hub_url}/api/v1/keys", method="POST", data=body, headers={"Content-Type": "application/json"}
    )
    if not check("signup provisions an api key", status in (200, 201), f"got {status}: {payload[:200]}"):
        return 1
    key_record = json.loads(payload)
    api_key = key_record.get("api_key") or key_record.get("key") or ""
    check("provisioned key material present", bool(api_key), "no api_key field in response")

    print("== authentication boundaries ==")
    probe_body = json.dumps({"q": "x"}).encode()
    status, _, _ = http(
        f"{hub_url}/api/v1/traces/search",
        method="POST",
        data=probe_body,
        headers={"Authorization": "Bearer wrong-key", "Content-Type": "application/json"},
    )
    check("wrong api key is rejected", status in (401, 403), f"got {status}")
    status, _, _ = http(
        f"{hub_url}/api/v1/traces/search", method="POST", data=probe_body, headers={"Content-Type": "application/json"}
    )
    check("missing api key is rejected", status in (401, 403), f"got {status}")

    print("== console UI: signin, pages, enforcement ==")
    # Unauthenticated console access must redirect to signin, never render.
    fresh = urllib.request.build_opener()
    status, _, body = http(f"{hub_url}/app/memory", opener=fresh)
    check(
        "unauthenticated /app access redirects to signin",
        status in (200, 302, 303) and b"api_key" in body,
        f"got {status}",
    )
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    # The signin page must render before we can post to it.
    status, headers, body = http(f"{hub_url}/app/signin", opener=opener)
    check("console signin page renders", status == 200 and b"api_key" in body, f"got {status}")
    check(
        "console sets security headers",
        any(h.lower() == "x-frame-options" or h.lower() == "content-security-policy" for h in headers),
        f"headers: {sorted(headers)[:6]}",
    )
    form = f"api_key={urllib.parse.quote(api_key)}".encode()
    origin = {"Origin": hub_url, "Content-Type": "application/x-www-form-urlencoded"}
    status, _, _ = http(f"{hub_url}/app/signin", method="POST", data=form, headers=origin, opener=opener)
    check("console signin with the api key succeeds", status in (200, 303), f"got {status}")
    pages = ["", "/memory", "/kb", "/learning", "/proof", "/alerts", "/webhooks"]
    for page in pages:
        status, _, body = http(f"{hub_url}/app{page}", opener=opener)
        check(f"console page /app{page or ''} renders", status == 200 and b"<html" in body.lower(), f"got {status}")
    # Memory search through the console must be reachable for operators.
    status, _, body = http(f"{hub_url}/app/memory?q=fullscale", opener=opener)
    check("console memory search renders", status == 200, f"got {status}")
    # Signout is CSRF-protected: scrape the token the page embeds for the
    # signout action, then post exactly as the browser would.
    status, _, page = http(f"{hub_url}/app", opener=opener)
    # Tokens are action-bound: the input immediately follows the signout form tag.
    csrf_match = re.search(
        rb'action="[^"]*/app/signout"[^>]*>\s*<input type="hidden" name="csrf" value=.([A-Za-z0-9._-]+).', page
    )
    if not check("console embeds a CSRF token for session actions", bool(csrf_match), ""):
        csrf = ""
    else:
        csrf = csrf_match.group(1).decode()
    signout_form = urllib.parse.urlencode({"csrf": csrf}).encode()
    status_so, _, _ = http(f"{hub_url}/app/signout", method="POST", data=signout_form, headers=origin, opener=opener)
    check("console signout accepted with CSRF + origin", status_so in (200, 303), f"got {status_so}")
    status_after, _, body_after = http(f"{hub_url}/app/memory", opener=opener)
    # urllib follows the redirect to /app/signin: proof of invalidation is that
    # the response IS the signin page (the api_key form), not memory content.
    check(
        "signout invalidates the console session",
        status_after in (302, 303, 401, 403) or (b"/app/signin" in body_after and b"api_key" in body_after),
        f"post-signout /app/memory gave {status_after} with {len(body_after)}B",
    )

    print("== CLI against the real deployment ==")
    with tempfile.TemporaryDirectory(prefix="unimem-fullscale-cli-") as dest:
        rc, out, err = run_cli(["init", "--git"], dest=dest)
        check("cli: init", rc == 0, err.strip()[:200])
        rc, out, err = run_cli(
            [
                "capture",
                "--title",
                f"fullscale verification {stamp}",
                "--context",
                "fullscale deployment verification context",
                "--solution",
                "verification solution body",
                "--tags",
                "fullscale-verify",
            ],
            dest=dest,
        )
        if not check("cli: capture a trace", rc == 0, (err or out).strip()[:200]):
            print(f"   capture stderr: {err.strip()[:300]}")
        rc, out, err = run_cli(["fact", "add", f"fullscale fact {stamp}"], dest=dest)
        check("cli: fact add", rc == 0, (err or out).strip()[:200])
        rc, out, err = run_cli(["recall", "fullscale"], dest=dest)
        check("cli: recall queries the local store", rc == 0, (err or out).strip()[:200])
        # The full curation lifecycle: draft a lesson, approve it, then push.
        slug = f"lesson_fullscale_{int(time.time())}"
        rc, out, err = run_cli(
            [
                "lesson",
                "new",
                "--slug",
                slug,
                "--description",
                f"fullscale verification lesson {stamp}",
                "--domain",
                "verification",
            ],
            dest=dest,
        )
        check("cli: lesson new", rc == 0, (err or out).strip()[:200])
        # Approval refuses untouched scaffolding by design: the operator edits
        # the lesson file first. Do exactly that before approving.
        lesson_path = os.path.join(dest, "memory", "lessons", f"{slug}.md")
        try:
            with open(lesson_path, encoding="utf-8") as fh:
                body = fh.read()
            body = body.replace(
                "applies_when: 'TODO: precise activation condition'", "applies_when: verifying the fullscale deployment"
            )
            body = body.replace(
                "do_not_apply_when: 'TODO: explicit counter-condition'",
                "do_not_apply_when: the deployment is already verified",
            )
            sections = (
                (
                    "## Rule" + chr(10) + "[1 actionable sentence]",
                    "## Rule" + chr(10) + "Always verify the fullscale deployment before sign-off.",
                ),
                (
                    "## Why" + chr(10) + "[Factual observation or source incident, grounded in reality]",
                    "## Why" + chr(10) + "Production regressions ship when verification is shallow.",
                ),
                (
                    "## How to apply" + chr(10) + "[When to invoke it, how to use it concretely]",
                    "## How to apply" + chr(10) + "Run the verification suites against the live deployment.",
                ),
                (
                    "## Counter-examples" + chr(10) + "[Cases where the rule does NOT apply]",
                    "## Counter-examples" + chr(10) + "Unit-only green never proves deployment health.",
                ),
            )
            for section, text in sections:
                body = body.replace(section, text)
            with open(lesson_path, "w", encoding="utf-8", newline=chr(10)) as fh:
                fh.write(body)
        except OSError as exc:
            check("cli: lesson file editable", False, str(exc))
        rc, out, err = run_cli(["lesson", "approve", slug], dest=dest)
        if rc != 0:
            # Inspect what the validator still considers scaffolding and report verbatim.
            rc2, out2, err2 = run_cli(["lesson", "validate", slug], dest=dest)
            check("cli: lesson approve", False, (err + " | validate: " + out2 + err2).strip()[:280])
        else:
            check("cli: lesson approve", True)
        rc, out, err = run_cli(["lesson", "list"], dest=dest)
        check("cli: lesson list shows the approved lesson", rc == 0 and slug in out, (err or out).strip()[:200])
        rc, out, err = run_cli(["sync", "--push", "--hub-url", hub_url + "/mcp", "--hub-api-key", api_key], dest=dest)
        push_ok = rc == 0 and "0 lesson(s) pushed" not in out
        check("cli: sync --push moves the approved lesson to the production hub", push_ok, (err or out).strip()[:300])
        rc, out, err = run_cli(
            ["sync", "--push-traces", "--hub-url", hub_url + "/mcp", "--hub-api-key", api_key], dest=dest
        )
        check("cli: sync --push-traces to the production hub", rc == 0, (err or out).strip()[:300])
        rc, out, err = run_cli(
            ["sync", "--pull", "--hub-url", hub_url + "/mcp", "--hub-api-key", api_key, "--query", "fullscale"],
            dest=dest,
        )
        check("cli: sync --pull from the production hub", rc == 0, (err or out).strip()[:300])
        rc, out, err = run_cli(["export", "--format", "native"], dest=dest)
        check("cli: export", rc == 0, (err or out).strip()[:200])
        rc, out, err = run_cli(["doctor"], dest=dest)
        check("cli: doctor", rc == 0, (err or out).strip()[:200])
        rc, out, err = run_cli(["memory", "status"], dest=dest)
        check("cli: memory status", rc == 0, (err or out).strip()[:200])

    print("== pushed data is visible through the hub API ==")
    search_body = json.dumps({"q": "fullscale"}).encode()
    status, _, payload = http(
        f"{hub_url}/api/v1/traces/search",
        method="POST",
        data=search_body,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    visible = status == 200 and b"fullscale" in payload
    check("cli-pushed traces searchable through the hub API", visible, f"got {status}: {payload[:200]}")

    print("== MCP streamable-http with the real SDK ==")
    token = os.environ.get("UNIMEM_FULLSCALE_GATEWAY_TOKEN", "")
    if not token:
        try:
            proc = subprocess.run(
                [
                    "docker",
                    "compose",
                    "exec",
                    "-T",
                    "gateway",
                    "python",
                    "-c",
                    "print(open('/data/memory/gateway.token').read(), end='')",
                ],
                capture_output=True,
                text=True,
                timeout=20,
                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            )
            raw = proc.stdout.strip()
            token = json.loads(raw).get("token", "") if raw.startswith("{") else raw
        except Exception as exc:
            print(f"   gateway token extraction failed: {exc}")
    if not check("gateway bearer token retrievable from the store volume", bool(token), ""):
        print("   (set UNIMEM_FULLSCALE_GATEWAY_TOKEN to skip extraction)")
    else:
        mcp_ok = asyncio.run(_mcp_roundtrip(args.mcp_url, token))
        check("MCP initialize + tools/list + real tool call", mcp_ok, "see detail above")
        status, _, _ = http(
            f"{args.mcp_url}/mcp",
            method="POST",
            data=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "probe", "version": "0"},
                    },
                }
            ).encode(),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer wrong-token",
            },
        )
        check("MCP rejects a wrong bearer token", status in (401, 403), f"got {status}")

    if not args.skip_restart:
        print("== production hardening: restart persistence ==")
        compose = ["docker", "compose"]
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        before_status, _, before = http(
            f"{hub_url}/api/v1/traces/search",
            method="POST",
            data=search_body,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )
        restart = subprocess.run([*compose, "restart", "hub"], capture_output=True, text=True, timeout=180, cwd=repo)
        if restart.returncode != 0:
            check("hub container restart", False, restart.stderr.strip()[:200])
        else:
            if wait_for("hub /readyz after restart", f"{hub_url}/readyz", timeout_s=120):
                after_status, _, after = http(
                    f"{hub_url}/api/v1/traces/search",
                    method="POST",
                    data=search_body,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                )
                # Semantic persistence proof: the same pushed content is still
                # searchable — byte-equality is wrong (envelopes embed ordering
                # and metadata that may legitimately shift across a restart).
                persisted = after_status == 200 and before_status == 200 and b"fullscale" in after
                check(
                    "data survives a hub restart",
                    persisted,
                    f"before {before_status}/{len(before)}B after {after_status}/{len(after)}B",
                )
                # The console session must survive or fail closed — never confuse identities.
                status, _, _ = http(
                    f"{hub_url}/api/v1/traces/search",
                    method="POST",
                    data=probe_body,
                    headers={"Authorization": "Bearer wrong-key", "Content-Type": "application/json"},
                )
                check("auth still enforced after restart", status in (401, 403), f"got {status}")

    print()
    if failures:
        print(f"FULLSCALE VERIFICATION FAILED — {len(failures)} check(s):")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("FULLSCALE VERIFICATION PASSED: CLI, MCP, console UI, auth boundaries, restart persistence")
    return 0


async def _mcp_roundtrip(base_url: str, token: str) -> bool:
    try:
        import importlib

        sdk = importlib.import_module("mcp.client.streamable_http")
        connect = getattr(sdk, "streamable_http_client", None) or sdk.streamablehttp_client
        from mcp import ClientSession
    except Exception as exc:
        print(f"   mcp SDK unavailable: {exc}")
        return False
    headers = {"Authorization": f"Bearer {token}"}
    try:
        import inspect

        if "http_client" in inspect.signature(connect).parameters:
            import httpx

            async with httpx.AsyncClient(headers=headers) as http_client:
                async with connect(f"{base_url}/mcp", http_client=http_client) as streams:
                    async with ClientSession(*streams[:2]) as session:
                        return await _mcp_exercise(session)
        async with connect(f"{base_url}/mcp", headers=headers) as streams:
            async with ClientSession(*streams[:2]) as session:
                return await _mcp_exercise(session)
    except Exception as exc:
        print(f"   MCP roundtrip error: {type(exc).__name__}: {str(exc)[:200]}")
        return False


async def _mcp_exercise(session) -> bool:
    await session.initialize()
    tools = await session.list_tools()
    names = [t.name for t in tools.tools]
    print(f"   MCP tools advertised: {len(names)}")
    if not names:
        return False
    # Call the safest read-only tool we can find.
    pick = next((n for n in names if "recall" in n or "search" in n or "memory" in n), names[0])
    args = (
        {"query": "fullscale"}
        if "query" in json.dumps(getattr(next(t for t in tools.tools if t.name == pick), "inputSchema", {}))
        else {}
    )
    result = await session.call_tool(pick, args)
    print(f"   MCP tool call {pick} -> {'ok' if result is not None else 'empty'}")
    return result is not None


if __name__ == "__main__":
    sys.exit(main())
