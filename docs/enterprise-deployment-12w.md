# 12-Week Live Enterprise Deployment Runbook

UniMem deploys into a customer VPC as a working production system—not an academic report. By the end of Week 12, one real queue runs daily with verified citations, randomized holdout testing, automatic harm withdrawal, and an audited executive report covering **Time, Cost, Risk, and Customer Experience (CX)**.

**Commercial model:** `pilot_12w` — **\$7,500 fixed for 12 weeks**, 100% creditable toward Year 1 Enterprise (`enterprise`, **\$30,000/year** including 60,000,000 annual recalls at **\$0.50 per 1K all-in**).

---

## Weeks 1–3: Connect (VPC + Live Outcome Queue)

**Goal:** Secure private deployment wired to one real task queue with signed outcome webhooks.

1. **Provision VPC Hub (`docker-compose.yml` or Helm chart):**
   - Deploy the sealed Hub container image built via `.github/workflows/private-release.yml` behind TLS with PostgreSQL, `HUB_LICENSE_KEY`, and customer-held KMS envelope encryption (`HUB_KMS_KEY_ID`).
   - Configure SSO/OIDC and SCIM provisioning (`hub/sso.py`, `hub/scim.py`) for engineering and ops reviewers.
2. **Connect one live system of record (`hub/connectors/`):**
   - **Zendesk** (`zendesk.py`): ticket solved/closed, reopened, and bad CSAT events.
   - **Intercom** (`intercom.py`): conversation closed, reopened, and user-reply reversals.
   - **GitHub** (`github.py`): pull request merge/close without merge, revert commits, and CI check conclusions.
   - *(Note: OneDrive, Google Drive, Confluence, and SharePoint are planned roadmap connectors, not part of this 12-week scope.)*
3. **Verify webhook signatures before going live:**
   ```bash
   unimem pilot verify-connector \
     --connector zendesk \
     --payload ./sample-event.json \
     --headers ./sample-headers.json \
     --secret "$ZENDESK_WEBHOOK_SECRET"
   ```
4. **Exit gate (end of Week 3):** Health checks green, dry-run webhook events decoded cleanly into normalized occasion signals, and baseline telemetry logging enabled (`recall_latency_ms`, `resolution_seconds`, `token_overhead`, `cost_usd`, `reopened_or_escalated`).

---

## Weeks 4–9: Live Work (Citations + Randomized Holdouts)

**Goal:** Run real tasks through the holdout loop with every decision tagged `source_mode: "live"`.

1. **Switch connector from dry-run to live:**
   - Enable automatic outcome recording so every ticket resolution, reopen, escalation, or CI result joins to its exact `occasion_id`.
2. **Run randomized holdouts with safety on:**
   - Configure `unimem experiment --configure --rate 0.5` (or adaptive `thompson` mode after initial power) and `unimem retrieval --on-harm withdraw`.
   - Every recalled lesson carries provenance citations, origin authority checks, and exact content revision hashes.
3. **Review weekly inside the Hub console (`/console/proof`):**
   - Monitor the **Live Holdout Proof & Business Impact** panel: integrity audit badge (`SOUND` or warnings), promoted lessons (`HELPS`), withdrawn lessons (`HURTS`), and the 4 KPIs (Time, Cost, Risk, CX).
   - Use **one-click rollback** (`/console/learning#learning-restore`) anytime an operator wants to revert a delivery policy without losing recorded evidence.
4. **Exit gate (end of Week 9):** Integrity audit reports `SOUND`, sufficient paired outcomes accrued per candidate lesson, and at least one full review cycle completed with support/engineering ops leads.

---

## Weeks 10–12: Handover (Working Daily System + Audited Proof)

**Goal:** Transition to self-sufficient daily operations backed by a signed proof package.

1. **Generate the dated, signed Live Outcome Proof Report:**
   ```bash
   unimem pilot report \
     --dest ./mem \
     --workflow zendesk-tier1-support \
     --source-mode live \
     --telemetry ./telemetry.jsonl \
     --out-json ./proof-report.json \
     --out-md ./proof-report.md \
     --signing-key ./pilot-ed25519.pem
   ```
2. **Verify signature and artifacts offline:**
   - Anyone with the pinned public key can verify `proof-report.json` via `benchmarks/signed_results.py --verify --trusted-key <hex>`.
3. **Executive readout (4 KPIs):**
   - **Time:** Median recall latency (ms) and resolution-time delta (treatment vs. control).
   - **Cost:** Average token overhead and cost per resolved task delta.
   - **Risk:** Harmful rules caught and automatically withdrawn, with verifiable audit receipt IDs.
   - **Customer Experience (CX):** Ticket reopen, CSAT, or escalation rate delta.
4. **Operational handover:**
   - Enable SIEM/CEF audit exports (`hub/audit_export.py`), confirm retention & erasure runbooks, rotate API/webhook secrets, and credit the \$7,500 pilot fee toward the annual Enterprise contract (`\$30,000/yr`).
