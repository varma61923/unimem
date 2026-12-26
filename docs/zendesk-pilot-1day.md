# Zendesk Support Pilot — 1-Day Partner Setup Guide

Run a real support-ticket pilot through UniMem in a single workday, with automatic reopen/escalation outcome tracking and a dated, signed proof report.

## What You Need (15 min)
- A Zendesk admin account (sandbox or Tier-1 production queue).
- UniMem Hub running in your VPC or cloud (`unimem-hub`), or a local pilot store (`./mem`).
- One webhook signing secret (`ZENDESK_WEBHOOK_SECRET`, generated with `openssl rand -hex 32`).

## Step 1 — Configure Recall + Randomized Holdout (1 hour)
Enable a randomized holdout on the queue so every eligible ticket randomly receives or withholds candidate lessons:

```bash
unimem init --dest ./mem
unimem experiment --configure --rate 0.5 --dest ./mem
unimem retrieval --on-harm withdraw --dest ./mem
```

Each ticket handled by your support agent logs its ticket ID as the `occasion_id` (`holdout_assign(occasion_id=ticket_id)` before answering).

## Step 2 — Connect Zendesk Outcome Webhooks (2 hours)
Create a Zendesk webhook (`Admin Center → Apps and integrations → Webhooks`) subscribed to:
- `zen:event-type:ticket.status_changed` (`SOLVED`/`CLOSED` starts the observation window; reopening inside the window records a failure)
- `zen:event-type:ticket.tags_changed` (adding any configured escalation tag inside the window records a failure)
- `zen:event-type:ticket.priority_changed` (optional: upgrading priority to `URGENT` inside the window records a failure)
- `zen:event-type:ticket.csat_received` (`BAD` CSAT records an immediate failure)

Register the connector in dry-run mode first with a configurable observation window (7 days recommended for Tier-1 support):

```json
{
  "window_days": 7,
  "escalation_tags": ["escalated", "tier2", "tier3", "supervisor"],
  "escalate_on_urgent": true
}
```

Verify a real signed delivery before flipping live:

```bash
unimem pilot verify-connector \
  --connector zendesk \
  --payload event.json \
  --headers headers.json \
  --secret-env ZENDESK_WEBHOOK_SECRET
```

## Step 3 — Dry-Run Validation (1 hour)
Send 5–10 test ticket status changes from Zendesk while the connector is in `dry_run=True` mode and confirm deliveries return HTTP `200` (`status: "dry-run"`). Confirm the ticket ID matches your agent's `occasion_id` (set `occasion_prefix` if you prefix IDs, e.g. `zd-`).

For offline replay or historical sandbox exports (JSONL of Zendesk event objects):

```bash
unimem pilot zendesk-ingest \
  --dest ./mem \
  --events zendesk_events.jsonl \
  --window-days 7 \
  --escalation-tags escalated,tier2,tier3,supervisor \
  --escalate-on-urgent
```

## Step 4 — Flip Live & Schedule Maturity Sweep (30 min)
1. Enable live outcome recording on the connector (`dry_run=False`).
2. Ensure Hub's background sweep (`finalize_matured()`) runs hourly so tickets that stay solved past `window_days` with no reopen, escalation, or bad CSAT resolve cleanly as `succeeded=True`.

## Step 5 — Export the Dated Proof Report (15 min)
Generate the same signed Markdown + JSON report used across coding and support workflows:

```bash
unimem pilot report \
  --dest ./mem \
  --workflow zendesk-tier1 \
  --source-mode live \
  --out-json reports/zendesk_proof.json \
  --out-md reports/zendesk_proof.md
```

The report includes per-memory exposures, control count, lift %, 95% confidence interval, verdict (`HELPS`, `HURTS`, `NO_MEASURABLE_EFFECT`, or `not enough data`), integrity audit status (`SOUND` or warnings), and the 4 business KPIs (**Time**, **Cost**, **Risk**, and **CX**).
