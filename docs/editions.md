# Editions

UniMem ships as one engine in five editions. Community needs no key and covers a complete memory for one agent, app or robot. The paid editions add what organizations buy: learning shared across a fleet, compliance evidence, and sovereign deployment.

| | Community | Team | Scale | Enterprise | Sovereign |
|---|---|---|---|---|---|
| Who it's for | Developers, researchers, hobby robots | Product teams and small fleets | Large fleets and AI platforms | Regulated organizations | Government, defense, air-gapped |
| Memory model, retrieval, graph, lessons, conversations | ✓ | ✓ | ✓ | ✓ | ✓ |
| MCP server, gateway, hooks, framework and OpenClaw plugins | ✓ | ✓ | ✓ | ✓ | ✓ |
| Randomized holdout, harm withdrawal, promotion, safety shield | ✓ | ✓ | ✓ | ✓ | ✓ |
| Forget, redact, export (never gated) | ✓ | ✓ | ✓ | ✓ | ✓ |
| Fleet experiments, team memory, change streams, pooled evidence, self-hosted Hub | | ✓ | ✓ | ✓ | ✓ |
| Adaptive allocation, valuation and physical-AI workflows, residency tiers, value billing | | | ✓ | ✓ | ✓ |
| Assurance audit, incident and legal holds, certified erasure, lineage audit, transfer quarantine, SSO/SCIM, managed connectors | | | | ✓ | ✓ |
| Attested key release, zero-knowledge effect proofs | | | | | ✓ |

The source of truth is `unimem/entitlements.py`. `unimem license status` prints the same table for your machine.

## What is never paywalled

Safety features (the robot shield, hazard protection, the injection defense), individual privacy (`forget`, `redact`), correctness, and data export stay in Community. You can always take your memory out. `tests/test_entitlements.py` enforces this.

## Activating a license

```bash
unimem license activate <KEY>     # verifies the key, then saves it to ~/.config/unimem/license.key
unimem license status             # edition, expiry and unlocked features
unimem license deactivate         # back to Community; your data is untouched
```

You can also supply the key through `UNIMEM_LICENSE_KEY` or `UNIMEM_LICENSE_FILE`, which is convenient for containers and CI. Keys are Ed25519-signed and verified offline, so air-gapped sites never phone home. If a key expires, paid commands stop with an upgrade message. Community features and all stored memory keep working.

The self-hosted Hub is a paid edition. A compiled Hub image refuses to start without `HUB_LICENSE_KEY` (or `HUB_LICENSE_FILE`). The license must allow the deployment mode in `HUB_DEPLOYMENT_MODE` (default `onprem`; the hosted service uses `saas`) and cover the features you enable (`hub`, plus `sso` or `connectors`).

A paid command run without a license fails like this:

```
$ unimem fleet check plan.json
[unimem] 'fleet-learning' is part of UniMem Team. Activate a license with `unimem license activate <KEY>` or see https://unimem.dev/pricing
```

MCP tools return `{"ok": false, "code": "upgrade_required", "feature": ..., "plan": ...}` instead, so an agent can explain the limit rather than crash.

## How the engine is distributed

| Artifact | License | Contents |
|---|---|---|
| `unimem` wheels, native binary, OCI images | UniMem Commercial License, with a Community grant (see `LICENSE` §1A) | Cython/Nuitka-compiled engine. No Python source, audited by `scripts/compile_extensions.py check-no-source`. |
| `sdk/*`, `protocol/`, `distribution/*` (including the OpenClaw plugin) | Apache-2.0 | Thin clients, wire schemas, plugins |

Compiled builds trust only the license-authority public key pinned at build time (`unimem/_vendor_key.py`, written by `scripts/license_admin.py embed-key`). `UNIMEM_LICENSE_PUBLIC_KEY` is honored only in source checkouts, which are internal development builds with every feature unlocked unless `UNIMEM_ENFORCE_ENTITLEMENTS=1` is set.

Client-side checks raise the cost of misuse; they cannot make it impossible. The license terms, signed keys tied to an organization, and the hosted Hub's server-side plan enforcement (`hub/plans.py`) are what actually protect revenue.
