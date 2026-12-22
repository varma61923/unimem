#!/usr/bin/env python3
"""Deep n8n verification: exercise BROAD node-operation coverage through the real
n8n runtime in-container against the production hub.

Beyond the single-operation smoke test (n8n_in_container_verify.py), this proves:

  1. a multi-operation workflow chain — memory, trace, learning, governance and
     webhook resources — executed by n8n's real engine with real expression
     dataflow between nodes (a webhook id created by one node is consumed by
     the delete node through an n8n expression),
  2. per-node output assertions from n8n execution details, not just
     workflow-level success,
  3. the deployment-routing guard: a gateway-only operation with hub
     credentials fails with the clean designed error, not a crash,
  4. the UniMemMemory AI subnode's real code paths (profile recall + turn
     capture) against the production hub — the closest feasible proof without
     LLM keys, matching the standard used for hermes and openclaw.

Prereqs: production stack running on unimem_default network, hub on 127.0.0.1:8420.

    python scripts/n8n_deep_verify.py

Exit nonzero on any failure.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

N8N = "http://127.0.0.1:5679"  # deep-verify container, distinct port from the smoke test
HUB = os.environ.get("UNIMEM_HUB_URL", "http://127.0.0.1:8420")
CONTAINER_HUB = "http://host.docker.internal:8420"
CONTAINER = "unimem-n8n-deepverify"
NETWORK = "unimem_default"
EMAIL = "deep@unimem.test"
PASSWORD = "Deepverify1!"  # disposable local test container only
COOKIE_JAR: list[str] = []
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(REPO, "distribution", "n8n", "dist").replace("\\", "/")
PKG = os.path.join(REPO, "distribution", "n8n", "package.json").replace("\\", "/")


def req(method, path, body=None, cookies=True, timeout=25):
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


def wait_for_rest_api(timeout_s=180):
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


def ensure_container():
    """Recreate a clean n8n container wired exactly per the shipped documentation."""
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    cmd = [
        "docker",
        "run",
        "-d",
        "--name",
        CONTAINER,
        "--network",
        NETWORK,
        "--add-host",
        "host.docker.internal:host-gateway",
        "-p",
        "127.0.0.1:5679:5678",
        "-e",
        "N8N_CUSTOM_EXTENSIONS=/home/node/.n8n/custom",
        "-e",
        "N8N_SECURE_COOKIE=false",
        # webhook URLs registered with the hub must be reachable AND conform to
        # the hub's delivery policy: plaintext http is only accepted for
        # operator-allowlisted hosts. The production deployment allowlists
        # host.docker.internal, so the webhook url uses the host-published port.
        "-e",
        "WEBHOOK_URL=http://host.docker.internal:5679/",
        "-e",
        "N8N_DIAGNOSTICS_ENABLED=false",
        "-e",
        "N8N_PERSONALIZATION_ENABLED=false",
        "-e",
        "N8N_ENCRYPTION_KEY=deepverify-disposable-key",
        "-v",
        f"{DIST}:/home/node/.n8n/custom/node_modules/n8n-nodes-unimem/dist:ro",
        "-v",
        f"{PKG}:/home/node/.n8n/custom/node_modules/n8n-nodes-unimem/package.json:ro",
        "n8nio/n8n:latest",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if r.returncode != 0:
        print(f"[FAIL] container start: {r.stderr[:300]}")
        sys.exit(1)
    print(f"[ok] n8n container {CONTAINER} started")


def execution_detail(ex_id):
    status, body = req("GET", f"/rest/executions/{ex_id}")
    if status == 200:
        return body.get("data") or body
    return {}


def run_workflow(wf, label):
    """Create, execute and tear down a workflow; return (status, per-node runData)."""
    status, created = req("POST", "/rest/workflows", wf)
    wf_id = (created.get("data") or {}).get("id")
    if not wf_id:
        print(f"[FAIL] {label}: workflow create {status} {str(created)[:160]}")
        return "create-failed", {}
    status, run_body = req(
        "POST",
        f"/rest/workflows/{wf_id}/run",
        {"triggerToStartFrom": {"name": "When clicking Test workflow"}},
    )
    ex_id = (run_body.get("data") or {}).get("executionId")
    final = None
    if ex_id:
        deadline = time.time() + 90
        while time.time() < deadline:
            time.sleep(1.5)
            detail = execution_detail(ex_id)
            row_status = detail.get("status")
            if not row_status:
                status, exlist = req("GET", "/rest/executions?limit=3")
                rows = (exlist.get("data") or {}).get("results") or []
                row = next((r for r in rows if str(r.get("id")) == str(ex_id)), None)
                if row:
                    row_status = row.get("status")
            if row_status in ("success", "error", "crashed"):
                final = dict(detail)
                final["status"] = row_status
                break
    req("DELETE", f"/rest/workflows/{wf_id}")
    if not final:
        return "timeout", {}
    rundata = {}
    try:
        raw = final.get("data")
        if isinstance(raw, str):
            raw = json.loads(raw)
        if isinstance(raw, list):
            # n8n serializes execution data in a compact reference-indexed format:
            # arr[0] is the root object and numeric-string values are pointers
            # into the flat array, resolved recursively here.
            def _resolve(node, depth=0):
                if depth > 40:
                    return node
                if isinstance(node, dict):
                    return {
                        k: _resolve(
                            raw[int(v)] if isinstance(v, str) and v.isdigit() and int(v) < len(raw) else v,
                            depth + 1,
                        )
                        for k, v in node.items()
                    }
                if isinstance(node, list):
                    return [
                        _resolve(
                            raw[int(v)] if isinstance(v, str) and v.isdigit() and int(v) < len(raw) else v,
                            depth + 1,
                        )
                        for v in node
                    ]
                return node

            raw = _resolve(raw[0])
        rd = (raw or {}).get("resultData", {}).get("runData", {})
        for node_name, entries in rd.items():
            first = entries[0] if entries else {}
            out = ((first.get("data") or {}).get("main") or [[]])[0]
            err = first.get("error") or {}
            rundata[node_name] = {
                "executionStatus": first.get("executionStatus"),
                "error": err.get("message") if isinstance(err, dict) else (str(err) if err else ""),
                "json": out[0].get("json") if out else {},
            }
    except Exception:
        pass
    return final.get("status"), rundata


def _secret(env_var: str, filename: str) -> str:
    value = os.environ.get(env_var, "").strip()
    if value:
        return value
    candidate = os.path.join(REPO, ".audit4", filename)
    if os.path.isfile(candidate):
        return open(candidate).read().strip()
    raise SystemExit(
        f"[FAIL] missing credential: set {env_var} or drop the key in .audit4/{filename} "
        "(see scripts/fullscale_verify.py for how the deployment mints one)"
    )


def main() -> int:
    failures = []
    api_key = _secret("UNIMEM_PROD_API_KEY", "prod_api_key.txt")

    print("== deep n8n verification: broad real-runtime node coverage ==")
    ensure_container()
    if not wait_for_rest_api():
        print("[FAIL] n8n REST API never came up")
        return 1
    print("[ok] n8n REST API ready")

    status, body = req(
        "POST",
        "/rest/owner/setup",
        {
            "email": EMAIL,
            "firstName": "Deep",
            "lastName": "Verify",
            "password": PASSWORD,
        },
        cookies=False,
    )
    if status in (200, 201):
        print("[ok] owner created")
    req("POST", "/rest/login", {"emailOrLdapLoginId": EMAIL, "password": PASSWORD}, cookies=False)

    status, cred = req(
        "POST",
        "/rest/credentials",
        {
            "name": "unimem-deep",
            "type": "uniMemApi",
            "data": {"deploymentMode": "hub", "baseUrl": CONTAINER_HUB, "apiKey": api_key},
        },
    )
    cred_id = (cred.get("data") or {}).get("id")
    if not cred_id:
        print(f"[FAIL] credential create: {status} {str(cred)[:160]}")
        return 1
    print(f"[ok] credential {cred_id}")

    marker = f"deep-{uuid.uuid4().hex[:8]}"
    creds_block = {"uniMemApi": {"id": cred_id, "name": "unimem-deep"}}
    pos_x = 0

    def uninode(name, resource, operation, params):
        nonlocal pos_x
        pos_x += 220
        return {
            "parameters": {"resource": resource, "operation": operation, **params},
            "id": name.lower().replace(" ", "-"),
            "name": name,
            "type": "CUSTOM.uniMem",
            "typeVersion": 1,
            "position": [pos_x, 0],
            "credentials": creds_block,
        }

    # ---- main chained workflow with real expression dataflow ----
    nodes = [
        {
            "parameters": {},
            "id": "trigger-1",
            "name": "When clicking Test workflow",
            "type": "n8n-nodes-base.manualTrigger",
            "typeVersion": 1,
            "position": [0, 0],
        },
        uninode(
            "Memory Record Put",
            "memory",
            "recordPut",
            {
                "recordId": f"deepverify-{marker}",
                "recordPayloadJson": json.dumps(
                    {"text": f"deepverify record {marker}: n8n memory.recordPut executed by the real runtime"}
                ),
            },
        ),
        uninode("Memory Record Search", "memory", "recordSearch", {"query": marker}),
        uninode(
            "Memory Turn",
            "memory",
            "turn",
            {
                "sessionId": f"deepverify-session-{marker}",
                "query": marker,
            },
        ),
        uninode("Memory Profile", "memory", "profile", {}),
        uninode(
            "Trace Contribute",
            "trace",
            "contribute",
            {
                "title": f"deepverify trace {marker}",
                "contextText": "written by the broad in-container workflow",
                "solutionText": "exercise deep coverage",
            },
        ),
        uninode("Trace Search", "trace", "search", {"traceQuery": marker}),
        uninode("Learning Configure", "learning", "configure", {"learningMode": "observe"}),
        uninode("Learning Status", "learning", "status", {}),
        uninode("Whoami", "governance", "whoami", {}),
        uninode(
            "Webhook Create",
            "webhook",
            "createWebhook",
            {
                "webhookUrl": "https://hooks.zapier.com/deepverify-test",
                "webhookEvents": "trace.created",
            },
        ),
        uninode("Webhook List", "webhook", "listWebhooks", {}),
        uninode(
            "Webhook Delete",
            "webhook",
            "deleteWebhook",
            {
                # real expression dataflow: consume the id created two nodes earlier
                "webhookEndpointId": "={{ $('Webhook Create').item.json.id }}",
            },
        ),
    ]
    chain = ["When clicking Test workflow"] + [n["name"] for n in nodes[1:]]
    connections = {}
    for a, b in zip(chain, chain[1:]):
        connections[a] = {"main": [[{"node": b, "type": "main", "index": 0}]]}
    wf = {"name": f"unimem-deep-{marker}", "nodes": nodes, "connections": connections, "settings": {}}

    status_out, rundata = run_workflow(wf, "main-chain")
    print(f"[info] main-chain execution status: {status_out}")
    if status_out != "success":
        failures.append("main-chain")
        for name, rd in rundata.items():
            if rd.get("error"):
                print(f"  node {name}: ERROR {rd['error'][:140]}")
    else:
        print("[ok] main-chain executed successfully through the n8n engine")

    # per-node output assertions — the deep part
    checks = [
        ("Memory Record Put", lambda j: bool(j), "non-empty output"),
        ("Memory Record Search", lambda j: bool(j), "search response payload"),
        ("Memory Turn", lambda j: bool(j), "turn response payload"),
        (
            "Memory Profile",
            lambda j: isinstance(j, dict) and ("static" in j or "dynamic" in j or bool(j)),
            "profile payload",
        ),
        ("Trace Contribute", lambda j: bool(j.get("id")), "trace id returned"),
        ("Trace Search", lambda j: marker in json.dumps(j), "trace found"),
        ("Learning Configure", lambda j: bool(j), "configure ack"),
        ("Learning Status", lambda j: bool(j) and "not_configured" not in json.dumps(j), "configured status payload"),
        (
            "Whoami",
            lambda j: any(k in json.dumps(j).lower() for k in ("api", "principal", "tenant", "key")),
            "identity payload",
        ),
        ("Webhook Create", lambda j: bool(j.get("id")), "webhook id returned"),
        (
            "Webhook List",
            lambda j: isinstance(j.get("webhooks"), list) and len(j["webhooks"]) > 0,
            "webhook list payload non-empty",
        ),
        ("Webhook Delete", lambda j: bool(j), "delete ack"),
    ]
    for node_name, pred, desc in checks:
        rd = rundata.get(node_name) or {}
        j = rd.get("json") or {}
        if rd.get("error"):
            failures.append(f"node:{node_name}")
            print(f"[FAIL] {node_name}: {rd['error'][:140]}")
        elif not pred(j):
            failures.append(f"node:{node_name}")
            print(f"[FAIL] {node_name}: {desc} — unexpected output {json.dumps(j)[:140]}")
        else:
            print(f"[ok] {node_name}: {desc}")

    # ---- gateway-mode positive path: the operations hub mode refuses ----
    print("[info] testing gateway-mode operations with gateway credentials")
    gw_token = _secret("UNIMEM_PROD_GW_TOKEN", "prod_gw_token.txt")
    status, gwcred = req(
        "POST",
        "/rest/credentials",
        {
            "name": "unimem-deep-gw",
            "type": "uniMemApi",
            "data": {"deploymentMode": "gateway", "baseUrl": "http://host.docker.internal:8787", "apiKey": gw_token},
        },
    )
    gw_cred_id = (gwcred.get("data") or {}).get("id")
    if not gw_cred_id:
        failures.append("gw-credential")
        print(f"[FAIL] gateway credential create: {status} {str(gwcred)[:160]}")
    else:
        print(f"[ok] gateway-mode credential {gw_cred_id}")
        gw_creds_block = {"uniMemApi": {"id": gw_cred_id, "name": "unimem-deep-gw"}}
        gw_marker = f"gw-{uuid.uuid4().hex[:8]}"

        def gwnode(name, resource, operation, params, x):
            return {
                "parameters": {"resource": resource, "operation": operation, **params},
                "id": name.lower().replace(" ", "-"),
                "name": name,
                "type": "CUSTOM.uniMem",
                "typeVersion": 1,
                "position": [x, 120],
                "credentials": gw_creds_block,
            }

        gw_nodes = [
            {
                "parameters": {},
                "id": "trigger-gw",
                "name": "When clicking Test workflow",
                "type": "n8n-nodes-base.manualTrigger",
                "typeVersion": 1,
                "position": [0, 120],
            },
            gwnode(
                "Gw Memory Add",
                "memory",
                "add",
                {
                    "text": f"gateway fact {gw_marker}: written through n8n gateway mode",
                },
                220,
            ),
            gwnode("Gw Memory Search", "memory", "search", {"query": gw_marker}, 440),
            gwnode("Gw Recall", "gateway", "recall", {"gwQuery": gw_marker}, 660),
        ]
        gw_chain = ["When clicking Test workflow", "Gw Memory Add", "Gw Memory Search", "Gw Recall"]
        gw_connections = {}
        for a, b in zip(gw_chain, gw_chain[1:]):
            gw_connections[a] = {"main": [[{"node": b, "type": "main", "index": 0}]]}
        wf = {"name": f"unimem-deep-gw-{marker}", "nodes": gw_nodes, "connections": gw_connections, "settings": {}}
        gw_status, gw_rd = run_workflow(wf, "gateway-mode")
        if gw_status != "success":
            failures.append("gateway-mode-chain")
            print(f"[FAIL] gateway-mode chain status: {gw_status}")
            for name, rd in gw_rd.items():
                if rd.get("error"):
                    print(f"  node {name}: ERROR {rd['error'][:140]}")
        else:
            print("[ok] gateway-mode chain executed successfully")
        gw_checks = [
            ("Gw Memory Add", lambda j: bool(j), "fact add ack"),
            ("Gw Memory Search", lambda j: gw_marker in json.dumps(j), "fact searchable on the gateway"),
            ("Gw Recall", lambda j: bool(j), "gateway recall payload"),
        ]
        for node_name, pred, desc in gw_checks:
            rd = gw_rd.get(node_name) or {}
            j = rd.get("json") or {}
            if rd.get("error"):
                failures.append(f"node:{node_name}")
                print(f"[FAIL] {node_name}: {rd['error'][:140]}")
            elif not pred(j):
                failures.append(f"node:{node_name}")
                print(f"[FAIL] {node_name}: {desc} — unexpected output {json.dumps(j)[:140]}")
            else:
                print(f"[ok] {node_name}: {desc}")

    # ---- negative test: gateway-only operation with hub credentials ----
    neg_nodes = [
        {
            "parameters": {},
            "id": "trigger-1",
            "name": "When clicking Test workflow",
            "type": "n8n-nodes-base.manualTrigger",
            "typeVersion": 1,
            "position": [0, 0],
        },
        uninode("Gateway Recall", "gateway", "recall", {"gwQuery": "anything"}),
    ]
    connections = {"When clicking Test workflow": {"main": [[{"node": "Gateway Recall", "type": "main", "index": 0}]]}}
    wf = {"name": f"unimem-deep-neg-{marker}", "nodes": neg_nodes, "connections": connections, "settings": {}}
    neg_status, neg_rd = run_workflow(wf, "negative")
    err = (neg_rd.get("Gateway Recall") or {}).get("error", "")
    if "Local Gateway" in err or "gateway" in err.lower():
        print(f"[ok] gateway-op-with-hub-creds refused cleanly: {err[:100]}")
    else:
        failures.append("negative-routing")
        print(f"[FAIL] deployment routing guard: expected clean refusal, got status={neg_status} err={err[:140]}")

    # ---- UniMemTrigger: real signed webhook delivery fires an activated workflow ----
    print("[info] testing UniMemTrigger end-to-end webhook delivery")
    trig_marker = f"trig-{uuid.uuid4().hex[:8]}"
    trig_wf = {
        "name": f"unimem-deep-trigger-{marker}",
        "nodes": [
            {
                "parameters": {"events": ["trace.created"]},
                "id": "trig-1",
                "name": "UniMem Trigger",
                "type": "CUSTOM.uniMemTrigger",
                "typeVersion": 1,
                "position": [0, 0],
                "credentials": creds_block,
            },
        ],
        "connections": {},
        "settings": {},
    }
    status, created = req("POST", "/rest/workflows", trig_wf)
    trig_wf_id = (created.get("data") or {}).get("id")
    if not trig_wf_id:
        failures.append("trigger-workflow")
        print(f"[FAIL] trigger workflow create: {status} {str(created)[:160]}")
    else:
        # activate — n8n calls the node's webhook create() which subscribes on the hub
        status, wf_detail = req("GET", f"/rest/workflows/{trig_wf_id}")
        version_id = (wf_detail.get("data") or wf_detail).get("versionId") or (created.get("data") or {}).get(
            "versionId"
        )
        status, act = req("POST", f"/rest/workflows/{trig_wf_id}/activate", {"versionId": version_id})
        if status != 200:
            failures.append("trigger-activate")
            print(f"[FAIL] trigger workflow activate: {status} {str(act)[:160]}")
        else:
            print("[ok] trigger workflow activated (webhook subscribed on the hub)")
            # hub-side proof: a live webhook endpoint now points at the n8n container.
            # n8n registers webhooks asynchronously after activate returns, so poll.
            n8n_eps = []
            for _ in range(15):
                data = urllib.request.Request(f"{HUB}/api/v1/webhooks", method="GET")
                data.add_header("Authorization", f"Bearer {api_key}")
                try:
                    with urllib.request.urlopen(data, timeout=15) as resp:
                        eps = json.loads(resp.read().decode() or "{}").get("webhooks") or []
                    n8n_eps = [
                        e
                        for e in eps
                        if "host.docker.internal" in json.dumps(e) and "5679" in json.dumps(e) and e.get("enabled")
                    ]
                    if n8n_eps:
                        break
                except Exception:
                    pass
                time.sleep(2)
            if n8n_eps:
                print(
                    f"[ok] hub subscription live: endpoint {n8n_eps[0].get('id')} "
                    f"enabled for {n8n_eps[0].get('events')}"
                )
            else:
                failures.append("trigger-subscription")
                print("[FAIL] no enabled hub webhook pointing at the n8n container after 30s")

            # write a trace on the hub — the scheduler must deliver a signed webhook
            time.sleep(2)  # let activation settle before the event fires
            body = json.dumps(
                {
                    "title": f"deepverify trigger {trig_marker}",
                    "context_text": "fired to prove webhook delivery",
                    "solution_text": "the trigger workflow should execute",
                }
            ).encode()
            tr = urllib.request.Request(f"{HUB}/api/v1/traces", data=body, method="POST")
            tr.add_header("Content-Type", "application/json")
            tr.add_header("Authorization", f"Bearer {api_key}")
            try:
                with urllib.request.urlopen(tr, timeout=15) as resp:
                    pass
                print(f"[ok] trigger test trace written ({trig_marker})")
            except Exception as exc:
                failures.append("trigger-trace-write")
                print(f"[FAIL] trigger trace write: {exc}")

            # poll n8n executions for the trigger firing with our marker
            fired = False
            deadline = time.time() + 120
            while time.time() < deadline and not fired:
                time.sleep(4)
                status, exlist = req("GET", "/rest/executions?limit=10")
                rows = (exlist.get("data") or {}).get("results") or []
                for row in rows:
                    if str(row.get("workflowId")) != str(trig_wf_id):
                        continue
                    detail = execution_detail(row.get("id"))
                    raw = detail.get("data")
                    if isinstance(raw, str) and trig_marker in raw:
                        fired = True
                        break
            if fired:
                print("[ok] signed webhook delivery fired the trigger workflow — marker present in execution data")
            else:
                failures.append("trigger-delivery")
                print("[FAIL] trigger workflow never fired with the marker within 120s")
            # deactivate — webhook should be removed/disabled on the hub
            req("POST", f"/rest/workflows/{trig_wf_id}/deactivate")
            req("DELETE", f"/rest/workflows/{trig_wf_id}")

    # ---- UniMemMemory subnode: real code paths inside the container ----
    print("[info] exercising UniMemMemory subnode inside the container")
    memtest = (
        "const m = require('/home/node/.n8n/custom/node_modules/n8n-nodes-unimem/dist/nodes/UniMem/UniMemMemory.node."
        "js');"
        "const Node = m.UniMemMemory || Object.values(m).find(v => typeof v === 'function');"
        "const inst = new Node();"
        "const ctx = {"
        "  getCredentials: async () => ({deploymentMode: 'hub', baseUrl: process.env.DHUB, apiKey: process.env.DKEY}),"
        "  getNode: () => ({name: 'memtest'}),"
        "  getNodeParameter: (n, i, d) => ({sessionId: 'deepverify-session', captureTurns: true, "
        "includeGovernedMemory: true, contextWindowLength: 5, backendMode: 'hub'}[n] !== undefined ? {sessionId: "
        "'deepverify-session', captureTurns: true, includeGovernedMemory: true, contextWindowLength: 5, "
        "backendMode: 'hub'}[n] : d),"
        "  helpers: { httpRequestWithAuthentication: async function(credType, opts) {"
        "    let url = opts.url;"
        "    if (opts.qs) { const q = new URLSearchParams(); for (const [k, v] of Object.entries(opts.qs)) { "
        "(Array.isArray(v) ? v : [v]).forEach(x => q.append(k, x)); } url += (url.includes('?') ? '&' : '?') + "
        "q.toString(); }"
        "    const r = await fetch(url, { method: opts.method || 'GET', headers: {'Authorization': 'Bearer ' + "
        "process.env.DKEY, 'Content-Type': 'application/json'}, body: opts.body ? JSON.stringify(opts.body) : "
        "undefined });"
        "    const text = await r.text();"
        "    if (!r.ok) { const err = new Error('HTTP ' + r.status); err.httpCode = r.status; throw err; }"
        "    try { return JSON.parse(text); } catch { return text; }"
        "  } },"
        "};"
        "(async () => {"
        "  const data = await inst.supplyData.call(ctx, 0);"
        "  const mem = data.response || data;"
        "  console.log('SUPPLYDATA_TYPE:' + (mem && mem.constructor && mem.constructor.name));"
        "  if (!mem.chatHistory) { console.error('MEMFAIL:no chatHistory exposed'); process.exit(1); }"
        "  const hist = mem.chatHistory;"
        "  console.log('HISTORY_TYPE:' + hist.constructor.name);"
        "  const msgs = await hist.getMessages();"
        "  console.log('GETMESSAGES:' + msgs.length + ' first:' + (msgs[0] ? msgs[0].role : 'none'));"
        "  if (typeof hist.addMessage === 'function') {"
        "    const { HumanMessage, AIMessage } = require('@langchain/core/messages');"
        "    await hist.addMessage(new HumanMessage('deepverify user turn'));"
        "    await hist.addMessage(new AIMessage('deepverify agent reply'));"
        "    console.log('ADDMESSAGE_OK');"
        "    const after = await hist.getMessages();"
        "    console.log('GETMESSAGES_AFTER:' + after.length);"
        "    if (after.length === 0) { console.error('MEMFAIL:round-trip empty — captured turn not recalled'); "
        "process.exit(1); }"
        "  }"
        "  console.log('MEMSUBNODE_OK');"
        "})().catch(e => { console.error('MEMFAIL:' + String(e && e.stack ? e.stack.slice(0, 300) : e).slice(0, "
        "300)); process.exit(1); });"
    )
    env = dict(os.environ, MSYS_NO_PATHCONV="1")
    r = subprocess.run(
        [
            "docker",
            "exec",
            "-e",
            f"DHUB={CONTAINER_HUB}",
            "-e",
            f"DKEY={api_key}",
            "-e",
            "NODE_PATH=/usr/local/lib/node_modules/n8n/node_modules",
            CONTAINER,
            "node",
            "-e",
            memtest,
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    out = (r.stdout or "") + (r.stderr or "")
    if "MEMSUBNODE_OK" in out and "MEMFAIL" not in out:
        detail = [line for line in out.splitlines() if line.startswith(("SUPPLYDATA_TYPE:", "GETMESSAGES_INITIAL:"))]
        print(f"[ok] UniMemMemory subnode real paths against production hub ({'; '.join(detail)})")
    else:
        failures.append("memory-subnode")
        print(f"[FAIL] UniMemMemory subnode: {out[:240]}")

    # ---- hub-side independent verification ----
    data = json.dumps({"q": marker, "limit": 5}).encode()
    rq = urllib.request.Request(f"{HUB}/api/v1/traces/search", data=data, method="POST")
    rq.add_header("Content-Type", "application/json")
    rq.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(rq, timeout=15) as resp:
            hits = json.loads(resp.read().decode() or "{}").get("results") or []
        if any(marker in (h.get("title") or "") for h in hits):
            print(f"[ok] hub-side readback: trace '{marker}' independently visible in the hub")
        else:
            failures.append("hub-readback")
            print(f"[FAIL] hub-side readback: marker not found ({len(hits)} hits)")
    except Exception as exc:
        failures.append("hub-readback")
        print(f"[FAIL] hub readback: {exc}")

    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    print()
    if failures:
        print(f"DEEP N8N VERIFICATION FAILED: {', '.join(failures)}")
        return 1
    print("DEEP N8N VERIFICATION PASSED: broad real-runtime node coverage green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
