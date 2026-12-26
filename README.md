# UniMem

**Shared memory for AI agents that proves which lessons help and automatically withdraws what hurts.**

Most agent memory tools only store and retrieve. When a saved rule goes stale or misleads an agent, retrieval similarity scores keep serving it. UniMem stores lessons, time-aware facts, conversations, and graphs—then tests each memory with a randomized holdout against real task outcomes (CI pass/fail, ticket reopens, escalations). Lessons that measurably hurt are withdrawn automatically with an audit receipt.

## 3-command quickstart

```bash
pip install -e .                                   # 1. Install locally (Python 3.10+, PyYAML only)
unimem demo                                        # 2. Run the offline holdout + auto-withdrawal demo (no API key)
unimem install --target claude-code                # 3. Connect Claude Code (or: cursor, codex, windsurf, generic-mcp)
```

For support and engineering workflows, verify live webhook outcome events from **Zendesk**, **Intercom**, or **GitHub** and generate a dated, signed proof report covering **Time, Cost, Risk, and Customer Experience (CX)**:

```bash
unimem pilot verify-connector --connector zendesk --payload event.json --headers headers.json --secret-env ZENDESK_WEBHOOK_SECRET
unimem pilot report --dest ./mem --workflow zendesk-tier1 --source-mode live --out-json proof.json --out-md proof.md
```

---

## Proof at a glance

UniMem separates **finding past context** from **proving a memory improves outcomes**:

| What is measured | How | Headline result |
|---|---|---|
| **Retrieval accuracy & speed** | Official LoCoMo (1,540 queries), LongMemEval-S, and BEAM 100K run through `unimem gateway` on CPU | **95.8%** supporting facts delivered on LoCoMo at **152 ms p50** / 283 ms p95 (4 concurrent clients, CPU ONNX `bge-small-en-v1.5`) — [details](docs/memory-benchmarks.md) |
| **Causal outcome verification** | Per-memory randomized holdouts with integrity audits (`SOUND` / warnings) and automatic harm withdrawal | Run `unimem demo` offline or `python -m benchmarks.poison_compare --seeds 3 --occasions 2000` to watch UniMem catch and withdraw harmful rules where storage-only retrieval keeps serving them |
| **Memory-poisoning defense** | `PoisonBench` (9 attack classes including tool echo, summary laundering, and receipt tampering) | Run `python -m benchmarks.poisonbench --variants 5` — [methodology](docs/memory-benchmarks.md) |

### What `unimem demo` prints (offline, simulated ground truth)

```text
1/4 REMEMBER  facts that know when they were true
    Q: How are refunds issued?
    today            → Refunds are issued through the v2 payments API.
    as of 2026-01-02 → Refunds are issued through the v1 refunds endpoint.

2/4 MEASURE   1,000 simulated support tickets; every memory randomly withheld on half
    integrity audit: SOUND
    memory                planted  measured   95% interval     verdict
    verify-owner             +20%      +20%   [+4%, +35%]      HELPS
    retry-429                 +0%       +1%   [-15%, +17%]     NO_MEASURABLE_EFFECT
    legacy-refund-api        -20%      -23%   [-38%, -7%]      HURTS

3/4 GOVERN    the evidence changes what the agent sees next
    withdrawn  (proven harmful, never delivered)  legacy-refund-api
    graduated  (proven helpful, always delivered) verify-owner
    under test (still randomized)                 retry-429
```

<sub>`unimem demo` simulates ticket outcomes with planted effects so you can verify the math against known ground truth. The store, randomization, integrity audit, analysis, and withdrawal are the real product. Pass `--keep DIR` to inspect the resulting store.</sub>

---

## Why not just OpenAI, Anthropic, AWS AgentCore, or Mem0?

| Capability | OpenAI / Anthropic native | AWS AgentCore / Vertex | Mem0 / Zep / Letta | **UniMem** |
|---|:---:|:---:|:---:|:---:|
| Works across Claude, GPT, Gemini & local models | No (single vendor) | Cloud-locked | Partial | **Yes** |
| Full local offline SQLite mode (zero API keys) | No | No | Capped or partial | **Yes** |
| Per-memory randomized holdouts on real outcomes | No | No (LLM reflections) | No | **Yes** |
| Automatic harm withdrawal + signed audit receipt | No | No | No (manual rollback) | **Yes** |
| Simple recall-only pricing (writes & outcomes free) | Model-bundled | Separate write/storage/compute fees | Custom / tiered | **Yes** |

See the full source-dated breakdown in [docs/memory-benchmarks.md](docs/memory-benchmarks.md#why-unimem-vs-openai-anthropic-aws-agentcore-mem0-zep-and-letta-december-2026).

---

## Open local core vs. managed Enterprise VPC

UniMem is **not Apache 2.0**. The core engine (`unimem/`) and multi-tenant Hub (`hub/`) are licensed under the **UniMem Commercial License** (`LicenseRef-UniMem-Commercial`, see [LICENSE](LICENSE)). Only thin client SDKs, protocol schemas, and plugins are permissive (`Apache-2.0`; `distribution/n8n/` is `MIT`).

| Tier | Price | Included tested API recalls | Scope |
|---|---|---|---|
| **Developer** (Local Core / Cloud Free) | **\$0 / mo** | 50,000 / month | Free offline SQLite store, CLI, MCP, SDKs, randomized holdouts, auto-withdrawal, forget/redact/export. Writes & outcomes free (fair-use). |
| **Growth** (Self-Serve Cloud API) | **\$29 / mo** | 100,000 / month + \$0.50/1K overage | Managed Hub, shared team memory, change streams, randomized holdouts & auto-withdrawal. |
| **Enterprise VPC / Cloud** | **\$30,000 / yr** | 60,000,000 / year (**\$0.50 / 1K all-in**) | Bundles storage, writes, and holdout tests. Private VPC or air-gapped sealed Hub, SSO/OIDC/SCIM, customer-held KMS, signed audit exports, managed connectors, and SLA. |
| **12-Week Live Pilot** (`pilot_12w`) | **\$7,500** (one-time) | 15,000,000 / 12 weeks | 100% creditable to Year 1 Enterprise. Connects one real queue (Zendesk, Intercom, or GitHub) with signed executive proof report — [runbook](docs/enterprise-deployment-12w.md). |

Read the 30-second licensing and defensibility boundary in [docs/editions.md](docs/editions.md).

---

## Connect your agents & workflows

- **Local HTTP gateway & console:** `unimem up --dest /path/to/project` (default port `8787`, OpenAPI contract in `openapi/gateway.json`).
- **MCP server (stdio / SSE / streamable HTTP):** `unimem serve --transport stdio --dest ./mem` (60+ local tools; 34 scope-checked Hub tools).
- **Coding agents:** `unimem install --target claude-code` (also `cursor`, `windsurf`, `codex`, `copilot`, `gemini`, `devin`, `opencode`, `generic-mcp`).
- **Automation & agent ecosystems:**
  - OpenClaw: `openclaw plugins install @unimem/openclaw-memory` ([docs](distribution/openclaw/README.md))
  - Hermes Agent: `pip install unimem-hermes && hermes memory setup` ([docs](distribution/hermes/README.md))
  - n8n community node (`n8n-nodes-unimem`, [docs](distribution/n8n/README.md)) and Zapier (`zapier-unimem`, [docs](distribution/zapier/README.md))
  - VS Code & JetBrains extensions (`distribution/vscode`, `distribution/jetbrains`) and MCP Registry (`distribution/mcp-registry/server.json`)
- **Python frameworks:** Native middleware for LangGraph, OpenAI Agents SDK, Pydantic AI, Google ADK, and Microsoft Agent Framework; tool factories for LangChain, CrewAI, LlamaIndex, AutoGen/AG2, and Strands; completion wrappers for OpenAI, Anthropic, and LiteLLM.
- **SDKs:** Thin Apache-2.0 clients for Python (`sdk/python`), TypeScript (`sdk/typescript`), Go (`sdk/go`), Rust (`sdk/rust`), and JVM (`sdk/jvm`).
- **Outcome webhook connectors (`hub/connectors/`):** **Zendesk** (solved, reopened, escalation tags/priority, CSAT BAD; configurable `window_days` — [1-day pilot guide](docs/zendesk-pilot-1day.md)), **Intercom**, **GitHub** (PRs/reverts/CI), and **Greenhouse**.
- **Read-only knowledge connectors (`unimem/connectors/knowledge.py`):** **OneDrive**, **SharePoint** site libraries (read-only with permission metadata preserved; see [docs/sharepoint-connector.md](docs/sharepoint-connector.md)), **Google Drive**, **Gmail**, **Confluence**, **Jira**, **Notion**, **Slack**, **Linear**, **ServiceNow**, **Salesforce**, **GitHub**, **Zendesk** Help Center, **Intercom**, and **Greenhouse**.

---

## How it works

```mermaid
flowchart LR
    Agent["Agent / Coding Tool / Support Queue"] -->|"MCP · HTTP · Python"| Recall
    subgraph UNIMEM["UniMem"]
        Recall["Hybrid Retrieval<br/>BM25 + dense + temporal graph"] --> Holdout["Randomized Holdout<br/>per memory, per task"]
        Holdout --> Deliver["Delivered context"]
        Outcomes["Live Outcomes<br/>CI · Zendesk · Intercom · GitHub"] --> Evidence["Causal Audit<br/>integrity checks · CI · e-values"]
        Evidence --> Withdraw["Auto-withdraw harmful rules<br/>+ signed audit receipt"]
        Evidence --> Gate["Adaptive Allocation<br/>per-context Thompson gate"]
        Gate -->|"hash-chained schedule"| Holdout
    end
    Deliver --> Agent
    Agent -->|"outcome / webhook"| Outcomes
```

### Core capabilities

- **Memory model:** Reusable lessons (admission-reviewed and revocable), bitemporal facts (`as_of` / `known_at`), typed knowledge graph with code-structure support (Python/TypeScript), per-space conversations, editable core-memory blocks, procedural workflows, knowledge pages, and forgetting/erasure.
- **Retrieval:** Hybrid lexical (BM25) + optional local CPU dense embeddings (`pip install -e '.[fastembed]'` using pinned quantized ONNX `bge-small-en-v1.5` / `bge-base-en-v1.5`), rerankers (local cross-encoders or hosted Cohere/Voyage/Jina), and multi-hop graph walks with strict scope/time enforcement.
- **Causal measurement:** Deterministic per-task holdouts, anytime-valid confidence sequences, integrity checks (attrition, sample-ratio mismatch, reshuffled randomization, mid-run edits), automatic harm withdrawal, interference detection, and per-context Thompson allocation ([docs/learning.md](docs/learning.md), [docs/effect-field.md](docs/effect-field.md)).
- **Security & Enterprise Hub (`hub/`):** Multi-tenant PostgreSQL + Alembic, OIDC SSO, SCIM 2.0, RBAC, customer-held KMS envelope encryption, signed JSONL/CEF audit exports, legal holds, certified erasure, transparency logs, and Helm/Terraform/Docker deployment manifests.

---

## Wrap any existing retrieval in 10 lines of Python

```python
from unimem.measure import CausalMemory

memories = [
    {"id": "retry-429", "text": "On HTTP 429, back off exponentially and retry."},
    {"id": "verify-owner", "text": "Verify the account owner before any password reset."},
]
memory = CausalMemory(lambda task, **_: memories, root="./mem", key=lambda m: m["id"], text=lambda m: m["text"])

shown = memory.recall("customer cannot log in", occasion_id="ticket-1042", context="support")
# ... run your agent with `shown` in its context ...
memory.record_outcome("ticket-1042", succeeded=True)  # or reward=0.8
```

```bash
unimem experiment --configure --rate 0.5 --dest ./mem
unimem retrieval --on-harm withdraw --dest ./mem
unimem experiment --dest ./mem
```

---

## Horizon: Physical AI expansion

UniMem's core focus today is **software coding agents and enterprise support operations**. In parallel, the same causal holdout and rollback engine supports a separate future expansion track for embodied fleets (ROS 2 bridge, durable offline edge outcome queue, safety shield, and fleet transfer trials). See [docs/physical-ai.md](docs/physical-ai.md) for details.

---

## Development & verification

```bash
python -m pip install -e ".[dev]"
make lint          # ruff
make test          # pytest (tests/ and e2e_tests/)
make coverage      # 80% coverage gate
python scripts/first_recall_smoke.py
```

Hub & OpenAPI checks (requires Hub dependencies and disposable PostgreSQL 16 via `HUB_TEST_DATABASE_URL`):

```bash
python -m pip install -r hub/requirements.txt
python scripts/dev.py test --hub -q
python scripts/export_openapi.py --check
python scripts/export_hub_openapi.py --check
```

For production rollout, backups, and security gates, see [docs/production-readiness.md](docs/production-readiness.md), [docs/go-to-market.md](docs/go-to-market.md), and [docs/consistency-audit.md](docs/consistency-audit.md). Telemetry is strictly opt-in and off by default ([docs/usage-telemetry.md](docs/usage-telemetry.md)); for dated public adoption snapshots, maintainers run `python scripts/adoption_snapshot.py`.

---

## License

- **Core engine (`unimem/`), multi-tenant server (`hub/`), and compiled distributions:** UniMem Commercial License (`LicenseRef-UniMem-Commercial`, see [LICENSE](LICENSE)). Free for local and single-agent production use under the Community grant in `LICENSE` §1A. **Not Apache 2.0.**
- **Thin client SDKs (`sdk/`), protocol schemas (`protocol/`), and plugins (`distribution/`):** `Apache-2.0` (`LICENSES/Apache-2.0.txt`), except `distribution/n8n/`, which is `MIT`.
- **Adapted third-party code:** See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- **Benchmark datasets:** Never bundled. `scripts/fetch_memory_benchmarks.py` downloads datasets from upstream publishers at pinned revisions (LoCoMo is CC BY-NC 4.0).
