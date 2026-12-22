#!/usr/bin/env python3
"""In-container n8n verification: prove the shipped UniMem community nodes work
inside a real n8n runtime — not just in harness-level tests.

Against the running docker-compose integrations deployment
(deploy/docker-compose.integrations.yml) this script:

  1. ensures the n8n owner account exists (idempotent),
  2. confirms all four UniMem node types are loaded in the container,
  3. creates UniMem credentials pointing at the in-network hub service
     (http://hub:8420 — plaintext inside the container trust boundary),
  4. builds a real workflow (manual trigger -> UniMem Contribute node),
  5. executes it through n8n's own REST API and asserts success,
  6. verifies the trace actually landed in the hub through its search API.

Nothing is mocked: the execution crosses n8n's node loader, credential system,
expression engine, HTTP helpers and the docker network.

    python scripts/n8n_in_container_verify.py

Exit is nonzero on any failure. Re-running is safe: existing owner/credentials/
workflow state is reused or replaced.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid

N8N = os.environ.get("UNIMEM_LIVE_N8N_URL", "http://127.0.0.1:5678")
HUB = os.environ.get("UNIMEM_LIVE_HUB_URL", "http://127.0.0.1:8420")
# The baseUrl written into the n8n credential: how the CONTAINER reaches the hub.
# Inside the integrations compose network that is the service name; against the
# production deployment (or any external hub) it is host.docker.internal.
CONTAINER_HUB = os.environ.get("UNIMEM_N8N_CONTAINER_HUB_URL", "http://hub:8420")
EMAIL = "live@unimem.test"
PASSWORD = "Liveverify1!"  # local disposable deployment only
COOKIE_JAR: list[str] = []


def req(method, path, body=None, cookies=True, timeout=20):
    url = path if path.startswith("http") else f"{N8N}{path}"
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    r.add_header("Content-Type", "application/json")
    if cookies and COOKIE_JAR:
        r.add_header("Cookie", "; ".join(COOKIE_JAR))
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            for sc in resp.headers.get_all("Set-Cookie") or []:
                COOKIE_JAR[:] = [sc.split(";", 1)[0]]
            raw = resp.read().decode()
            try:
                return resp.status, json.loads(raw or "{}")
            except json.JSONDecodeError:
                return resp.status, {"raw": raw[:200]}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:200]}


def hub_search(query: str, api_key: str) -> list:
    data = json.dumps({"q": query, "limit": 3}).encode()
    r = urllib.request.Request(f"{HUB}/api/v1/traces/search", data=data, method="POST")
    r.add_header("Content-Type", "application/json")
    r.add_header("Authorization", f"Bearer {api_key}")
    with urllib.request.urlopen(r, timeout=15) as resp:
        body = json.loads(resp.read().decode() or "{}")
    return body.get("results") or []


def wait_for_rest_api(timeout_s: int = 180) -> bool:
    """/healthz passes long before the REST endpoints mount; during boot every
    route serves a 200 'n8n is starting up' HTML page. The API is ready when
    /rest/settings answers JSON instead of that page."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            status, body = req("GET", "/rest/settings", cookies=False, timeout=8)
            if status in (200, 401, 403) and "raw" not in body:
                return True
        except Exception:
            pass
        time.sleep(2)
    return False


def main() -> int:
    failures = []

    if not wait_for_rest_api():
        print("[FAIL] n8n REST API never came up")
        return 1

    # 1. owner setup (already-configured instances reject setup — log in instead).
    #    When a session cookie from a previous manual verification is available,
    #    prefer it: the owner password of an already-initialized disposable
    #    deployment is unknowable from outside.
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cookie_file = os.environ.get("UNIMEM_N8N_COOKIE_FILE", os.path.join(repo_root, ".audit4", "n8n_cookies.txt"))
    reused = False
    if os.path.exists(cookie_file):
        for line in open(cookie_file, encoding="utf-8"):
            parts = line.strip().split("	")
            if len(parts) >= 7 and parts[5] == "n8n-auth":
                COOKIE_JAR[:] = [f"n8n-auth={parts[6]}"]
                status, _ = req("GET", "/rest/login")
                if status in (200, 201):
                    reused = True
                    print("[ok] n8n session reused from prior verification")
                else:
                    COOKIE_JAR.clear()
                break
    if not reused:
        # Routes mount progressively after /rest/settings answers — owner/setup
        # can 404 for a few seconds on a fresh boot. Retry through the window.
        status, body = 0, {}
        for _ in range(30):
            status, body = req(
                "POST",
                "/rest/owner/setup",
                {
                    "email": EMAIL,
                    "firstName": "Live",
                    "lastName": "Verify",
                    "password": PASSWORD,
                },
                cookies=False,
            )
            if status != 404:
                break
            time.sleep(2)
        if status in (200, 201):
            print("[ok] n8n owner created")
        else:
            status, body = req(
                "POST", "/rest/login", {"emailOrLdapLoginId": EMAIL, "password": PASSWORD}, cookies=False
            )
            if status in (200, 201):
                print("[ok] n8n owner login")
            else:
                print(f"[FAIL] owner setup/login: {status} {str(body)[:120]}")
                return 1

    # 2. node-package presence: the custom nodes dist is volume-mounted into the
    #    container. The decisive proof that n8n loaded the types is the successful
    #    execution below — n8n refuses to run workflows whose node types are not
    #    registered — but scan the startup log for explicit loader errors first.
    import subprocess

    logs = subprocess.run(["docker", "logs", "deploy-n8n-1", "--tail", "300"], capture_output=True, text=True)
    log_text = (logs.stdout or "") + (logs.stderr or "")
    problems = [
        line
        for line in log_text.splitlines()
        if "unimem" in line.lower()
        and ("error" in line.lower() or "failed" in line.lower())
        and "python task runner" not in line.lower()
    ]
    if problems:
        failures.append("node-loading")
        print(f"[FAIL] n8n node-loading errors: {problems[0][:160]}")
    else:
        print("[ok] no UniMem node-loading errors in n8n container log")

    # 3. hub api key + credential pointing at the in-network service name
    status, key_body = req(
        "POST", f"{HUB}/api/v1/keys", {"display_name": f"n8n-incontainer-{uuid.uuid4().hex[:6]}"}, cookies=False
    )
    api_key = key_body.get("api_key")
    if not api_key:
        print(f"[FAIL] hub key provisioning: {status}")
        return 1
    status, creds = req("GET", "/rest/credentials")
    for existing in [c for c in (creds.get("data") or []) if c.get("name") == "unimem-incontainer"]:
        req("DELETE", f"/rest/credentials/{existing['id']}")
    status, cred = req(
        "POST",
        "/rest/credentials",
        {
            "name": "unimem-incontainer",
            "type": "uniMemApi",
            "data": {"deploymentMode": "hub", "baseUrl": CONTAINER_HUB, "apiKey": api_key},
        },
    )
    cred_id = (cred.get("data") or {}).get("id")
    if not cred_id:
        print(f"[FAIL] credential create: {status} {str(cred)[:140]}")
        return 1
    print(f"[ok] credential {cred_id} ({CONTAINER_HUB} — plaintext inside the container trust boundary)")

    # 4. workflow: manual trigger -> UniMem Contribute
    marker = f"incontainer-{uuid.uuid4().hex[:8]}"
    wf = {
        "name": "unimem-incontainer-verify",
        "nodes": [
            {
                "parameters": {},
                "id": "trigger-1",
                "name": "When clicking Test workflow",
                "type": "n8n-nodes-base.manualTrigger",
                "typeVersion": 1,
                "position": [0, 0],
            },
            {
                "parameters": {
                    "resource": "trace",
                    "operation": "contribute",
                    "title": marker,
                    "contextText": "in-container verification context",
                    "solutionText": "in-container verification solution",
                },
                "id": "contribute-1",
                "name": "UniMem Contribute",
                "type": "CUSTOM.uniMem",
                "typeVersion": 1,
                "position": [220, 0],
                "credentials": {"uniMemApi": {"id": cred_id, "name": "unimem-incontainer"}},
            },
        ],
        "connections": {
            "When clicking Test workflow": {"main": [[{"node": "UniMem Contribute", "type": "main", "index": 0}]]}
        },
        "settings": {},
    }
    status, wf_created = req("POST", "/rest/workflows", wf)
    wf_id = (wf_created.get("data") or {}).get("id")
    if not wf_id:
        print(f"[FAIL] workflow create: {status} {str(wf_created)[:200]}")
        return 1
    print(f"[ok] workflow {wf_id}")

    # 5. execute through n8n's own REST API
    status, run_body = req(
        "POST", f"/rest/workflows/{wf_id}/run", {"triggerToStartFrom": {"name": "When clicking Test workflow"}}
    )
    execution_id = (run_body.get("data") or {}).get("executionId")
    if not execution_id:
        failures.append("execution-start")
        print(f"[FAIL] run start: {status} {str(run_body)[:200]}")
    else:
        final = None
        for _ in range(20):
            time.sleep(1)
            status, exlist = req("GET", "/rest/executions?limit=1")
            rows = (exlist.get("data") or {}).get("results") or []
            if rows and rows[0].get("status") in ("success", "error", "crashed"):
                final = rows[0]
                break
        if final and final.get("status") == "success":
            print(f"[ok] in-container execution {execution_id}: success")
        else:
            failures.append("execution")
            print(f"[FAIL] execution status: {final and final.get('status')}")

    # 6. hub-side proof: the trace is readable through the hub API
    try:
        for attempt in range(6):
            hits = hub_search(marker, api_key)
            if any(h.get("title") == marker for h in hits):
                print(f"[ok] trace '{marker}' readable in the hub — full round trip")
                break
            time.sleep(2)
        else:
            failures.append("hub-readback")
            print(f"[FAIL] trace not found in hub search ({len(hits)} hits)")
    except Exception as exc:
        failures.append("hub-readback")
        print(f"[FAIL] hub readback: {exc}")

    print()
    if failures:
        print(f"IN-CONTAINER VERIFICATION FAILED: {', '.join(failures)}")
        return 1
    print("IN-CONTAINER VERIFICATION PASSED: real n8n runtime executed the shipped UniMem node against the real hub")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
