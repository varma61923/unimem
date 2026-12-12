# Go-to-market plan (internal)

The goal is to become the default memory layer for AI agents, LLM applications and robot fleets. Developers adopt for free, and organizations pay once memory becomes shared, audited or business-critical.

## Thesis

Models are frozen at training time, agents forget between runs, and robots do not learn as a fleet. Every memory product on the market stores and retrieves; none of them can show that a memory improved an outcome (see [Competitive landscape](#competitive-landscape-december-2026)). UniMem's randomized holdout, integrity audit and harm withdrawal are the differentiator. Lead every pitch with this line: **"the only memory that proves it works, and removes what doesn't."**

## Open-core boundary (buyer-based)

Gate by who buys, not by what is useful. An individual developer gets everything a single agent needs; a manager pays for shared and fleet features; a director, CISO or regulator pays for evidence and control. The table in [editions.md](editions.md) implements this split.

| Rule | Why |
|---|---|
| Measurement is free | It is the hook. Developers who see `HURTS` on their own memory become the internal champion. |
| Fleet and team sharing is paid | Value scales with the number of agents, so price scales with it. |
| Compliance evidence is paid | Audit, legal hold, erasure certificates and SSO are standard enterprise line items. |
| Safety, privacy and export are never paid | Gating them would cost trust that is worth more than the revenue. |

## Pricing (proposal, to validate with design partners)

Plain store-and-retrieve is being commoditized: hyperscalers charge $0.25 to $0.75 per 1,000 memories per month and $0.50 per 1,000 retrievals. Charge for measurement at scale, sharing and governance, never for storage.

| Edition | Price anchor | Meter |
|---|---|---|
| Community | Free, self-hosted, local-first, including the randomized measurement | none |
| Team | $99 to $399 per month, the band where Cognee, Supermemory and Zep sit | active agents (`hub/plans.py` counts agents active in the last 30 days); robots $25 per device per month (NeuraFrame's anchor) |
| Scale | volume per-agent pricing plus an outcome-linked fee | agents plus a share of measured, established value (`VALUE_CAPTURE_SHARE` = 20% already exists) |
| Enterprise | annual contract, typically six figures | org-wide; SSO/SCIM, audit, SLA, BYOC or air-gapped |
| Sovereign | custom, seven figures for national or defense programs | per deployment |

Mem0 removed its $19 and $249 self-serve tiers in October 2026, leaving a gap between free and "talk to sales". A self-serve Team checkout fills it.

Outcome-linked pricing is the strategic edge. UniMem can invoice a share of the improvement it has proven (`unimem bill`), which no retrieval vendor can credibly offer.

## Competitive landscape (December 2026)

Every competitor measures memory with offline benchmarks (LoCoMo, LongMemEval, BEAM) or LLM judges, and those benchmarks are disputed: an audit found errors in 6.4% of LoCoMo's answer key, and a plain filesystem scores 74% on it. None runs randomized holdouts on production outcomes, and none withdraws a harmful memory automatically.

| Vendor | License | Model | Measures real outcomes? | Robots |
|---|---|---|---|---|
| Mem0 | Apache-2.0 SDK; platform closed | Free, then custom (self-serve tiers removed Oct 2026) | No: benchmarks only | No |
| Letta | Apache-2.0; Letta Cloud closed | Free (3 agents), Pro $20/month, Enterprise | No: offline evals, LLM judge | No |
| Zep / Graphiti | Apache-2.0 Graphiti; Zep Cloud closed | Free, $125, $375/month, Enterprise | Partial: success/failure trust score for skills, manual rollback, no counterfactual | No |
| Supermemory | MIT SDKs; server closed (local binary capped at 10k docs) | $19 to $399/month, Enterprise | No | No |
| Cognee | Apache-2.0 engine; runtime closed | Free, $99/month, BYOC | No | Edge engine planned |
| MemOS | Apache-2.0 | Free cloud promotion; local plugins for OpenClaw and Hermes | Offline with/without ablation only | No |
| AWS AgentCore, Vertex Memory Bank | Proprietary, cloud-only | Per memory and per retrieval | No: LLM-judged "reflections" | No |
| OpenAI, Anthropic | SDK memory / client-side memory tool | Platform | No | No |
| NeuraFrame (robots) | Proprietary | $25 per device per month | No: a human approves what spreads | Yes |

The five gaps to own:

1. **Causal proof.** "Benchmarks tell you recall; UniMem tells you ROI." Per-memory randomized holdouts with confidence intervals on production outcomes, which no vendor offers.
2. **Automatic harm withdrawal.** A memory that measurably hurts is withdrawn with an audit trail. This is also the answer to memory poisoning.
3. **Evidence-grade governance.** Competitors gate access control; regulated buyers need to know why a memory exists, what evidence supports it and who approved it.
4. **Measured robot fleet learning.** Robot companies learn by retraining weights; memory vendors ignore robots. UniMem rolls a learned memory out to a randomized subset of the fleet, measures transfer and rolls back automatically.
5. **Truly local-first.** Competitors' self-hosted versions are capped, legacy or missing features. UniMem's Community edition is the full engine, offline.

The most credible local-first rival in the OpenClaw and Hermes plugin slots is MemOS. Win there on measurement: an OpenClaw demo that withdraws a harmful memory on its own is something MemOS cannot show.

## Licensing (decision pending)

The repository is public, so the engine source is already readable. The current terms (proprietary, with a free Community grant for the compiled builds) keep every option open. Precedents for opening the engine:

- **Apache-2.0 core with a closed measurement or governance layer:** the incumbent pattern (Mem0, Letta, Cognee). Maximum adoption, but hosted clones are allowed.
- **FSL-1.1, converting to Apache-2.0 after two years:** Sentry, Codecov, GitButler, Liquibase. Blocks competing hosted services; some developers object that it is not OSI open source.
- **AGPL-3.0 core plus a commercial license:** Honcho, Redis 8, Elastic. OSI-approved; enterprises that ban AGPL buy the commercial license.

BSL and SSPL fit poorly: developers can simply choose an Apache-licensed competitor, and relicensing after growth invites forks (OpenTofu, Valkey). Choose once, before launch. Whichever is chosen, move the paid modules (Hub, fleet learning, compliance) to a private repository going forward, because git history keeps every public commit.

## Distribution channels, in order of leverage

1. **Agent platforms.** Plugins put UniMem where agents already run:
   - OpenClaw memory-slot plugin: `distribution/openclaw`, published as `@unimem/openclaw-memory`, listed on ClawHub.
   - Claude Code marketplace, VS Code and JetBrains extensions, and the MCP Registry, which already exist.
   - Hermes Agent memory provider: `distribution/hermes`, published as `unimem-hermes` (pip entry point `hermes_agent.memory_providers`). Hermes's plugin catalog forbids compiled binaries, which is fine: the provider is open and the engine runs separately.
   - Goose and Cline work today through MCP (`unimem serve`). Letta and Mem0 import adapters already exist and are the migration path.
2. **Frameworks.** LangGraph, OpenAI Agents SDK, Pydantic AI, Google ADK and Microsoft Agent Framework middleware already ship. Keep them first-class and documented with copy-paste examples.
3. **Robotics.** The ROS 2 bridge, the offline outcome queue and fleet experiments. Land one fleet operator (warehouse AMRs, agriculture, or inspection drones) as a design partner and publish the lift numbers. Price robots per device, so fleet learning grows with the fleet.
4. **Enterprise sales.** Start once three or more design partners show measured lift. Lead with the [safety case](safety-case.md) and [certified erasure](certified-erasure.md) for regulated buyers.

## Funnel metrics

- Activation: `unimem demo` run, then a first recall with an outcome recorded within 24 hours.
- Aha: the first `HURTS` or `HELPS` verdict on the user's own memory.
- Expansion trigger: a second agent or machine on one store. Prompt the Team trial here, inside the product, with no sales call.
- Paid conversion: a fleet, team or Hub feature used during a 14-day trial.

Product analytics for these must be opt-in and documented. Nothing phones home today, and the offline-first promise is part of the brand.

## Protecting the source

- The repository is public, so the source on GitHub is not protected by compilation. Protection comes from the license terms in `LICENSE` and the enterprise agreement, from keeping paid modules in a private repository from now on, and from the hosted Hub.
- Ship only compiled artifacts: the Cython wheels, Nuitka binary and sealed OCI images, each with a zero-source audit.
- Pin the license authority in compiled builds, so licenses cannot be self-signed. A compiled Hub refuses to start without a valid license.
- Keep the clients and plugins open (Apache-2.0). They drive adoption and contain no engine logic.
- Treat the hosted Hub as the strongest moat: its plan enforcement runs server-side, and the Knowledge Base commons is a data network effect no fork can copy.

## Next 90 days

1. Publish the compiled Community wheels (the release workflow now builds manylinux wheels for CPython 3.10 to 3.14) to PyPI, then add macOS and Windows. Until then only the thin client is public, so there is no free engine anyone can install.
2. Publish `@unimem/openclaw-memory` to npm and ClawHub and `unimem-hermes` to PyPI. Write a launch post showing an agent withdrawing a harmful memory on its own.
3. Stand up unimem.dev/pricing with self-serve Team checkout. Stripe billing already exists in `hub/billing.py`.
4. Recruit three design partners, one each for coding agents, a customer-support LLM app and a robot fleet. Publish their measured lift.
5. Run a SOC 2 Type I readiness review before the first enterprise contract; Zep, Supermemory and Mem0 already sell SOC 2 and HIPAA BAAs at the top tier.
6. Decide the engine license (see [Licensing](#licensing-decision-pending)) and move the paid modules to a private repository.
