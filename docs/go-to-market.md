# Go-to-market strategy

UniMem is the shared memory layer for AI agents that **proves which lessons help and automatically withdraws what hurts**. Developers start free on a local engine with zero lock-in; teams pay simple API-based recall pricing in the cloud; enterprises deploy in a private VPC with SSO, audit trails, and a 12-week live pilot.

## Positioning

Models are frozen at training time and forget between sessions. Storage-only memory products index and retrieve, yet none runs per-memory randomized holdouts against real task outcomes or automatically withdraws harmful rules. Lead every message with: **"Shared memory for AI agents that proves which lessons help and automatically withdraws what hurts."**

---

## Pricing & packaging (API-based metered usage)

UniMem uses straightforward **per-recall API pricing** designed to undercut hyperscaler all-in stacks (where storage, writes, and LLM extraction fees stack on top of retrieval charges) while keeping memory writes and outcome reporting **free within fair-use limits**.

| Tier | Price | Included tested API recalls | What's included |
|---|---|---|---|
| **Developer** (`developer`) | **\$0 / mo** | 50,000 / month | Free local SQLite core, CLI, MCP server, SDKs, randomized holdout testing, automatic harm withdrawal, writes & outcome reporting free (fair-use limits). |
| **Growth** (`growth`) | **\$29 / mo** | 100,000 / month + \$0.60 / 1K overage | Managed cloud Hub, shared team memory, randomized holdouts, automatic harm withdrawal, change streams, and usage dashboard. |
| **Enterprise VPC / Cloud** (`enterprise`) | **\$30,000 / yr** | 60,000,000 / year (**\$0.50 / 1K all-in**) | Bundles storage, writes, and holdout tests with zero surprise line items. Private VPC or air-gapped sealed Hub, SSO/OIDC/SCIM, customer-held KMS encryption, long-term signed audit exports, managed connectors (Zendesk, Intercom, GitHub, Greenhouse), and SLA. |
| **12-Week Live Pilot** (`pilot_12w`) | **\$7,500** (one-time) | 15,000,000 over 12 weeks | 100% creditable toward Year 1 Enterprise. Connects one live queue (Zendesk, Intercom, or GitHub) and delivers a signed holdout proof report across Time, Cost, Risk, and CX. |

*Source of truth:* [`hub/plans.py`](../hub/plans.py) and [`hub/billing.py`](../hub/billing.py).

**Why this beats AWS AgentCore and storage-plus-compute pricing:** Hyperscalers commonly bill separately for stored memories, write/ingestion events, retrieval calls, and reflection compute. UniMem bills **only on API recalls**—writes and outcome feedback are unbilled within fair-use rate limits—so teams are never penalized for reporting whether a memory helped or hurt.

---

## Bottom-up market sizing (modeled TAM)

Rather than citing broad top-down AI market estimates, UniMem sizes its reachable market bottom up from teams already running production AI agents on measurable task queues:

| Segment | Modeled buyer base | Price anchor | Modeled annual opportunity |
|---|---:|---:|---:|
| **Beachhead: AI Support Ops** (teams running Zendesk AI, Intercom Fin, or similar ticket automation with measurable reopens, CSAT, and escalations) | ~15,000 mid-market & enterprise support orgs | \$30,000 / yr Enterprise ACV | **\$450M beachhead** |
| **Expansion: Coding-Agent & DevOps Fleets** (engineering orgs with CI pass/fail, PR merge/revert, and shared runbooks) | ~20,000+ engineering orgs | \$30,000 / yr Enterprise ACV (from Growth PLG) | **+\$600M** |
| **Expansion: Regulated FinServ & Insurance Workflows** (claims, underwriting, compliance queues needing audit trails & rollback) | ~15,000+ regulated teams | \$30,000+ / yr VPC ACV | **+\$450M+** |
| **Total modeled serviceable market (support + coding + regulated)** | ~50,000+ orgs | \$30K/yr blended enterprise ACV | **\$1.5B+ expanding market** |

*Note:* Figures above are modeled bottom-up capacity estimates (addressable organizations × list ACV in `hub/plans.py`), not current ARR or customer counts.

---

## PLG-to-Enterprise bridge

Developers adopt first; operations and security buyers expand later on the exact same measurement loop:

1. **Developer PLG (coding agents with CI pass/fail):**
   - A developer installs UniMem locally (`pip install unimem && unimem demo`), connects Claude Code, Cursor, Codex, or MCP (`unimem install --target claude-code`), and measures lessons against **CI pass/fail and PR merge/revert** (`hub/connectors/github.py`).
   - Seeing the first `HURTS` verdict catch and withdraw a stale rule creates immediate internal trust with zero sales call.
2. **Team Expansion (`growth`, \$29/mo):**
   - When a second engineer or agent shares one memory store, teams upgrade to the managed Hub with self-serve Stripe checkout to pool lessons across agents while keeping API usage predictable.
3. **Enterprise Support Ops (`pilot_12w` → `enterprise`, \$30K/yr):**
   - The engineering champion brings the same causal holdout loop to customer-support and regulated workflows (Zendesk AI, Intercom Fin, insurance/FinServ queues) where outcomes map cleanly to **ticket reopens, CSAT, escalations, and SLA penalties**.
   - Procurement buys a fixed-scope **12-week live pilot (\$7,500, creditable to Year 1)**—see [`docs/enterprise-deployment-12w.md`](enterprise-deployment-12w.md).

---

## Competitive landscape (December 2026)

| Platform | License / model | Pricing model | Cross-model per-memory holdout? | Auto-withdrawal + audit receipt? |
|---|---|---|:---:|:---:|
| **UniMem** | Proprietary core (`LicenseRef-UniMem-Commercial`), Apache-2.0 SDKs/protocol (`distribution/n8n` MIT) | Free Developer (50K recalls/mo), \$29 Growth, \$30K/yr Enterprise (\$0.50/1K all-in) | **Yes** | **Yes** |
| **Mem0** | Apache-2.0 SDK; platform closed | Free, then custom enterprise (self-serve tiers changed Oct 2026) | No (retrieval benchmarks) | No |
| **Letta** | Apache-2.0; Letta Cloud closed | Free (3 agents), Pro \$20/mo, Enterprise | No (offline evals / LLM judge) | No |
| **Zep / Graphiti** | Apache-2.0 Graphiti; Zep Cloud closed | Free, \$125, \$375/mo, Enterprise | No (manual rollback, no counterfactual) | No |
| **Cognee** | Apache-2.0 engine; runtime closed | Free, \$99/mo, BYOC | No | No |
| **Supermemory** | MIT SDKs; server closed | \$19–\$399/mo, Enterprise | No | No |
| **AWS AgentCore / Vertex Memory Bank** | Proprietary, cloud-locked | Separate storage, write, retrieval & compute charges | No (LLM-judged reflections) | No |
| **OpenAI / Anthropic native memory** | Proprietary, vendor-locked | Bundled in model platform | No (locked to one vendor's model) | No |

### Why hyperscalers and model vendors do not replace UniMem

1. **Cross-model independence:** Enterprises mix Claude, GPT, Gemini, and open-weight models. Vendor-native memory locks history to one provider.
2. **Causal proof vs. storage:** Every competitor optimizes recall similarity scores. UniMem runs per-memory randomized holdouts on real business outcomes (CI pass/fail, ticket reopens, escalations) and catches stale or harmful rules automatically.
3. **Audit-grade governance:** Signed provenance, origin authority checks, legal holds, and one-click rollback are built into the runtime—not bolted on as dashboards.

---

## Distribution channels

1. **Coding-agent ecosystems:** MCP Registry (`distribution/mcp-registry/server.json`), Claude Code marketplace, VS Code and JetBrains extensions, `unimem install --target ...`.
2. **Agent-automation platforms:** OpenClaw (`@unimem/openclaw-memory`), Hermes Agent (`unimem-hermes`), n8n (`n8n-nodes-unimem`), and Zapier (`zapier-unimem`).
3. **Framework middleware:** Native wrappers for LangGraph, OpenAI Agents SDK, Pydantic AI, Google ADK, Microsoft Agent Framework, LangChain, CrewAI, LlamaIndex, AutoGen/AG2, and Strands.
4. **Live outcome connectors (implemented in `hub/connectors/`):** Zendesk, Intercom, GitHub (PRs/reverts), and Greenhouse. *(OneDrive, Google Drive, Confluence, and SharePoint are planned roadmap items—not shipped today.)*
5. **Horizon expansion (Physical AI):** ROS 2 bridge and edge fleet learning are isolated in [`docs/physical-ai.md`](physical-ai.md) and pursue a separate expansion track after software support & coding-agent adoption.

---

## Open-core protection & commercial durability

- Core engine (`unimem/`) and multi-tenant server (`hub/`) stay under **`LicenseRef-UniMem-Commercial`**—not Apache-2.0. See [`docs/editions.md`](editions.md).
- Production Hub and Enterprise VPC deployments ship as compiled, zero-source artifacts built in [`.github/workflows/private-release.yml`](../.github/workflows/private-release.yml) with pinned Ed25519 license verification.
- Thin SDKs, protocol schemas, and agent plugins stay permissive (`Apache-2.0`, `distribution/n8n` `MIT`) to maximize adoption with zero lock-in.
- Runtime telemetry is strictly **off by default**; public adoption snapshots are pulled on demand by maintainers via [`scripts/adoption_snapshot.py`](../scripts/adoption_snapshot.py).

---

## Operating priorities

1. Tag and publish compiled Community wheels and thin SDKs (`unimem`, `unimem-client`, `@unimem/sdk`) via [`.github/workflows/release.yml`](../.github/workflows/release.yml), plus `@unimem/openclaw-memory`, `n8n-nodes-unimem`, and `unimem-hermes`.
2. Launch Stripe self-serve checkout for `growth` (\$29/mo) and `pilot_12w` (\$7,500) using `hub/billing.py`.
3. Execute 12-week live pilots on real Zendesk, Intercom, and GitHub queues and publish dated, signed holdout proof reports (with customer permission).
4. Complete SOC 2 Type I readiness ahead of multi-year regulated Enterprise VPC contracts.
