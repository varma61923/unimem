"""Live integration verification: real deployment, real tests, no mocks.

Brings up (or reuses) the docker-compose integrations deployment
(deploy/docker-compose.integrations.yml), provisions a Hub API key, then runs
each integration's live suite against the real services:

    openclaw  - distribution/openclaw  (node --test, UNIMEM_LIVE=1)
    zapier    - distribution/zapier    (jest, UNIMEM_LIVE=1)
    n8n       - distribution/n8n       (vitest, UNIMEM_LIVE=1)
    hermes    - distribution/hermes    (pytest, UNIMEM_LIVE=1)

and finally verifies the n8n container itself loaded the UniMem nodes.

Usage:
    python scripts/integrations_live.py [--no-up] [--keep]

Exit code is nonzero if anything fails.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "deploy" / "docker-compose.integrations.yml"
HUB_URL = os.environ.get("UNIMEM_LIVE_HUB_URL", "http://127.0.0.1:8420")
GATEWAY_URL = os.environ.get("UNIMEM_LIVE_GATEWAY_URL", "http://127.0.0.1:8787")
GATEWAY_TOKEN = os.environ.get("UNIMEM_LIVE_GATEWAY_TOKEN", "unimem-integrations-gateway-token-123456")
N8N_URL = os.environ.get("UNIMEM_LIVE_N8N_URL", "http://127.0.0.1:5678")


def run(cmd, *, env=None, cwd=None, timeout=600, capture=True):
    print(f"+ {' '.join(str(c) for c in cmd)}", flush=True)
    return subprocess.run(
        [str(c) for c in cmd],
        env=env,
        cwd=cwd,
        timeout=timeout,
        capture_output=capture,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def http_json(url, *, method="GET", token=None, body=None, timeout=15):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode() or "{}")


def wait_ready(name, url, timeout_s=180):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                if resp.status == 200:
                    print(f"  {name} ready", flush=True)
                    return True
        except Exception:
            time.sleep(2)
    print(f"  {name} NOT ready after {timeout_s}s", flush=True)
    return False


def compose(args, **kw):
    extra: list[str] = []
    override = os.environ.get("UNIMEM_LIVE_COMPOSE_OVERRIDE", "").strip()
    if override:
        extra = ["-f", override]
    return run(["docker", "compose", "-f", str(COMPOSE), *extra, *args], cwd=ROOT / "deploy", **kw)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-up", action="store_true", help="assume the stack is already running")
    parser.add_argument("--keep", action="store_true", help="keep the stack running afterwards")
    args = parser.parse_args()

    failures: list[str] = []

    # 0. The n8n container volume-mounts distribution/n8n/dist — build it first
    #    or a fresh checkout mounts nothing and the nodes never load.
    n8n_dist = ROOT / "distribution" / "n8n" / "dist" / "nodes" / "UniMem" / "UniMem.node.js"
    if not n8n_dist.exists():
        print("== building the n8n community nodes (dist is volume-mounted into the container) ==", flush=True)
        npm = shutil.which("npm") or "npm"
        # Lockfile-exact when available (it is committed) — the CI regression net
        # must test what the lockfile pins, not whatever resolves today.
        lockfile = (ROOT / "distribution" / "n8n" / "package-lock.json").exists()
        install = run(
            [npm, "ci" if lockfile else "install"], cwd=ROOT / "distribution" / "n8n", timeout=600, capture=False
        )
        if install.returncode != 0:
            print("FATAL: npm install failed in distribution/n8n")
            return 1
        built_nodes = run([npm, "run", "build"], cwd=ROOT / "distribution" / "n8n", timeout=600, capture=False)
        if built_nodes.returncode != 0:
            print("FATAL: n8n node build failed")
            return 1

    # 1. Deployment ------------------------------------------------------------
    if not args.no_up:
        print("== building and starting the integrations deployment ==", flush=True)
        build_services = os.environ.get("UNIMEM_LIVE_BUILD_SERVICES", "").split()
        built = compose(["build", *build_services], timeout=1800)
        if built.returncode != 0:
            print(built.stdout[-3000:] if built.stdout else "", built.stderr[-3000:] if built.stderr else "")
            print("FATAL: compose build failed")
            return 1
        up = compose(["up", "-d"], timeout=900)
        if up.returncode != 0:
            print("FATAL: compose up failed")
            return 1

    print("== waiting for services ==", flush=True)
    ready = all(
        [
            wait_ready("hub", f"{HUB_URL}/readyz"),
            wait_ready("gateway", f"{GATEWAY_URL}/v1/health/ready"),
            wait_ready("n8n", f"{N8N_URL}/healthz", timeout_s=240),
        ]
    )
    if not ready:
        print("FATAL: services did not become ready")
        compose(["logs", "--tail", "60"], capture=False)
        return 1

    # 2. Provision a hub API key ------------------------------------------------
    print("== provisioning hub api key ==", flush=True)
    api_key = os.environ.get("UNIMEM_LIVE_API_KEY", "")
    if not api_key:
        try:
            status, body = http_json(
                f"{HUB_URL}/api/v1/keys",
                method="POST",
                body={"display_name": "integration-live-tests", "email": "live@unimem.test"},
            )
            if status in (200, 201):
                api_key = body["api_key"]
                print(f"  provisioned org {body.get('org_id', '')[:8]}...", flush=True)
            else:
                print(f"FATAL: key provisioning returned {status}: {body}")
                return 1
        except Exception as exc:
            print(f"FATAL: key provisioning failed: {exc}")
            return 1

    live_env = dict(os.environ)
    live_env.update(
        {
            "UNIMEM_LIVE": "1",
            "UNIMEM_LIVE_HUB_URL": HUB_URL,
            "UNIMEM_LIVE_API_KEY": api_key,
            "UNIMEM_LIVE_GATEWAY_URL": GATEWAY_URL,
            "UNIMEM_LIVE_GATEWAY_TOKEN": GATEWAY_TOKEN,
            "UNIMEM_LIVE_N8N_URL": N8N_URL,
        }
    )

    # 2b. Community-edition smoke: reflect must not 403 on the unlicensed
    # gateway — regression probe for the entitlement defect fixed in this branch.
    print("== community-edition reflect smoke probe ==", flush=True)
    try:
        status, body = http_json(
            f"{GATEWAY_URL}/v1/memory/reflect",
            method="POST",
            token=GATEWAY_TOKEN,
            body={"query": "integration verification probe", "budget": 600},
        )
        if status == 200:
            print("  community reflect OK", flush=True)
        else:
            failures.append("gateway-entitlement")
            print(f"  community reflect FAILED: {status} {str(body)[:200]}", flush=True)
    except Exception as exc:
        failures.append("gateway-entitlement")
        print(f"  community reflect probe error: {exc}", flush=True)

    # 3. Per-integration live suites --------------------------------------------
    # Windows resolves npm/npx only via their .cmd shims for subprocess.
    npm = shutil.which("npm") or "npm"
    npx = shutil.which("npx") or "npx"
    # The jest/vitest harnesses resolve their runners and the platform SDKs from
    # each integration's own node_modules; a fresh checkout has none.
    for integration in ("zapier", "openclaw"):
        install_dir = ROOT / "distribution" / integration
        lockfile = (install_dir / "package-lock.json").exists()
        installed = run([npm, "ci" if lockfile else "install"], cwd=install_dir, timeout=600, capture=False)
        if installed.returncode != 0:
            print(f"FATAL: npm install failed in distribution/{integration}")
            return 1
    suites = [
        ("openclaw", [npm, "test"], ROOT / "distribution" / "openclaw"),
        ("zapier", [npx, "jest", "test/live.test.js", "--testTimeout=90000"], ROOT / "distribution" / "zapier"),
        ("n8n", [npx, "vitest", "run", "test/live.test.ts"], ROOT / "distribution" / "n8n"),
        ("hermes", [sys.executable, "-m", "pytest", "tests/test_hermes_live.py", "-q", "-x"], ROOT),
    ]
    for name, cmd, cwd in suites:
        print(f"== live suite: {name} ==", flush=True)
        result = run(cmd, env=live_env, cwd=cwd, timeout=900)
        output = (result.stdout or "") + (result.stderr or "")
        print(output[-4000:], flush=True)
        if result.returncode != 0:
            failures.append(name)
            print(f"  {name}: FAILED", flush=True)
        else:
            print(f"  {name}: PASSED", flush=True)

    # 4. In-container n8n verification -------------------------------------------
    print("== verifying n8n container loaded the UniMem nodes ==", flush=True)
    logs = compose(["logs", "n8n", "--tail", "400"])
    log_text = (logs.stdout or "") + (logs.stderr or "")
    if "unimem" in log_text.lower() and "error" not in log_text.lower().replace("error handling", ""):
        print("  n8n log mentions unimem without errors", flush=True)
    problems = [
        line
        for line in log_text.splitlines()
        if "unimem" in line.lower() and ("error" in line.lower() or "failed" in line.lower())
    ]
    if problems:
        failures.append("n8n-container")
        print("  n8n node-loading problems:", flush=True)
        for line in problems[:5]:
            print(f"    {line}", flush=True)
    else:
        print("  no node-loading errors in n8n container log", flush=True)

    # 5. Teardown -----------------------------------------------------------------
    if not args.keep:
        print("== stopping the deployment ==", flush=True)
        compose(["down"], timeout=120)

    print("", flush=True)
    if failures:
        print(f"LIVE INTEGRATION VERIFICATION FAILED: {', '.join(failures)}", flush=True)
        return 1
    print(
        "LIVE INTEGRATION VERIFICATION PASSED: openclaw, zapier, n8n, hermes all green against the real deployment",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
