# Editions, Licensing & Proprietary Boundary

UniMem is **not Apache 2.0**. The core runtime (`unimem/`), multi-tenant server (`hub/`), and compiled distributions ship under the **UniMem Commercial License** (`LicenseRef-UniMem-Commercial`, see [`LICENSE`](../LICENSE)). Only the thin client SDKs, wire protocol schemas, and editor/agent plugins are permissively licensed so developers can adopt and integrate UniMem with zero lock-in.

We sell **simple API-based usage pricing tailored to enterprise**—not confusing per-seat licensing sales. Individual developers get a full local engine free forever; organizations pay for metered API recalls in managed cloud or private VPC deployments, plus enterprise security, compliance retention, and SLAs.

---

## 30-second boundary: what is free vs. commercial / proprietary

| Layer | License & Delivery | What is included |
|---|---|---|
| **Open Client SDKs, Protocol & Plugins** (`sdk/*`, `protocol/`, `distribution/*`) | `Apache-2.0` (`distribution/n8n/` is `MIT`) | Python, TypeScript, Go, Rust, and JVM thin clients; wire schemas; MCP registry manifest; OpenClaw, Hermes, VS Code, Zapier, and n8n integrations. Zero core engine logic. |
| **Free Local Core / Developer Tier** (`developer` / Community Edition) | Free compiled builds under `LICENSE` §1A (no key required) | Offline SQLite + JSONL store, CLI, MCP server, local HTTP gateway, randomized holdout testing, automatic harm withdrawal, safety shield, privacy (`forget`, `redact`), and full data export. **50,000 free monthly API recalls** on hosted Developer tier; writes and outcome reporting free within fair-use limits. |
| **Growth Tier** (`growth` / self-serve API) | Metered API (`hub/plans.py`, Stripe) | **\$29/month** including **100,000 tested monthly API recalls** + transparent per-1K overage. Includes shared team memory, randomized holdouts, automatic harm withdrawal, change streams, and managed cloud Hub access. |
| **Enterprise VPC / Cloud** (`enterprise`, `pilot_12w`) | Commercial agreement & sealed private builds (`.github/workflows/private-release.yml`) | **\$30,000/year** including **60,000,000 annual recalls (\$0.50 per 1K all-in**, bundling storage, writes, and holdout tests), private VPC or self-hosted sealed Hub, SSO/OIDC/SCIM, customer-held KMS envelope encryption, long-term signed audit retention & SIEM/CEF exports, incident holds, certified erasure, managed connectors (Zendesk, Intercom, GitHub, Greenhouse), and SLA support. Start with a **12-week live pilot (`pilot_12w`) for \$7,500**, credited to Year 1. |

*Legacy license-key mapping:* existing Ed25519 offline license keys continue to work unchanged: `free` maps to `developer`, `team` and `scale` map to `growth`, and `enterprise` / `sovereign` (plus `pilot_12w`) map to `enterprise` (`unimem/entitlements.py`, `hub/licensing.py`).

### Why `LICENSES/Apache-2.0.txt` exists in this repo

`LICENSES/Apache-2.0.txt` applies **strictly** to:
1. The thin client SDKs (`sdk/`), protocol schemas (`protocol/`), and Apache-licensed plugins (`distribution/openclaw`, `distribution/hermes`, `distribution/vscode`, `distribution/zapier`).
2. Adapted third-party Apache-2.0 snippets attributed in [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).

Core UniMem (`unimem/`, `hub/`, compiled wheels, native binaries, and sealed container images) is governed exclusively by `LicenseRef-UniMem-Commercial`.

---

## Why permissive client distribution does not erode the moat

1. **Proprietary core & anti-hosting terms:** `LICENSE` §1A explicitly prohibits third parties from offering UniMem—or a substantially similar hosted memory service—as a competing managed service, and prohibits stripping or bypassing license/feature gates.
2. **Sealed commercial artifacts:** Production Hub and Enterprise VPC images are built via [`.github/workflows/private-release.yml`](../.github/workflows/private-release.yml) as Cython-compiled wheels, Nuitka native binaries, and Wolfi/Chainguard containers audited to contain no Python source (`scripts/compile_extensions.py check-no-source`).
3. **Server-side control plane & pinned authority:** Compiled builds trust only the build-pinned Ed25519 license-authority public key (`unimem/_vendor_key.py`). Multi-tenant quotas, SSO/SCIM, KMS key rotation, webhook outcome connectors, and metered billing execute server-side inside `hub/`.
4. **Accumulated causal audit history:** A hyperscaler or SaaS clone can copy a vector table, but it cannot copy a customer's months of randomized holdout logs, verified `HELPS`/`HURTS` receipts, signed transparency-log heads, withdrawn-rule incident packs, and context-specific outcome priors built inside UniMem.

---

## What is never paywalled

Safety features (the safety shield, hazard protection, prompt-injection defense), individual privacy (`forget`, `redact`), correctness, randomized holdout measurement, and full data export stay free in Community / Developer. You can always take your memory out. `tests/test_entitlements.py` enforces this rule in CI.

---

## Edition feature matrix

Source of truth: [`unimem/entitlements.py`](../unimem/entitlements.py) and [`hub/licensing.py`](../hub/licensing.py).

| Capability | Developer (`free`) | Growth (`team`/`scale`) | Enterprise (`enterprise`/`sovereign`) |
|---|:---:|:---:|:---:|
| Offline SQLite store, retrieval, graph, conversations | ✓ | ✓ | ✓ |
| MCP server, CLI, local HTTP gateway, SDKs, plugins | ✓ | ✓ | ✓ |
| Randomized holdout testing, harm withdrawal, safety shield | ✓ | ✓ | ✓ |
| Forget, redact, and full data export | ✓ | ✓ | ✓ |
| Shared team memory, fleet experiments, change streams, pooled evidence | | ✓ | ✓ |
| Managed Hub, adaptive allocation, outcome valuation | | ✓ | ✓ |
| Private VPC / air-gapped sealed Hub, SSO/OIDC/SCIM, KMS encryption | | | ✓ |
| Long-term audit exports (JSONL/CEF), legal holds, certified erasure, lineage audit | | | ✓ |
| Managed outcome connectors (Zendesk, Intercom, GitHub, Greenhouse) | | | ✓ |
| Attested key release & zero-knowledge effect proofs (`sovereign` add-on) | | | ✓ |

---

## Activating an offline license key (self-hosted / VPC / air-gapped)

```bash
unimem license activate --file ./unimem.key   # verifies Ed25519 signature, saves to ~/.config/unimem/license.key
unimem license status                         # prints active edition, commercial tier, expiry, and features
unimem license deactivate                     # returns to Community; stored data is untouched
```

Containerized and CI deployments can pass `UNIMEM_LICENSE_KEY` or `UNIMEM_LICENSE_FILE`. Keys verify offline with zero phone-home traffic. A compiled Hub container requires `HUB_LICENSE_KEY` (or `HUB_LICENSE_FILE`) matching `HUB_DEPLOYMENT_MODE` (`onprem`, `saas`, or `sovereign-airgapped`) and enabled features (`hub`, plus `sso` or `connectors`).

A locked CLI command fails with an upgrade prompt:

```text
$ unimem fleet check plan.json
[unimem] 'fleet-learning' is part of UniMem Team. Activate a license with `unimem license activate <KEY>` or see https://unimem.dev/pricing
```

MCP tools return `{"ok": false, "code": "upgrade_required", "feature": ..., "plan": ...}` so agents handle the limit cleanly.

Source checkouts are internal development builds with all features unlocked unless `UNIMEM_ENFORCE_ENTITLEMENTS=1` is set.
