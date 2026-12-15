# n8n-nodes-unimem

Official community node package integrating **UniMem** (UniMem Hub and UniMem Local Gateway) with **n8n**.

> **Zero runtime dependencies.** All HTTP calls go through n8n's built-in `httpRequestWithAuthentication` helper, the main `UniMem` node supports `usableAsTool: true` for n8n AI Agents, `UniMemMemory` implements `@n8n/ai-node-sdk` (`supplyMemory`), and `UniMemTrigger` verifies `X-UniMem-Signature` webhooks via `node:crypto`.

## Nodes Included

| Node | Role | Capabilities |
|---|---|---|
| **UniMem** (`uniMem`) | Action & AI Agent Tool (`usableAsTool: true`) | Full UniMem Hub & Local Gateway REST API across 9 resources: Memory, Trace, Learning, Outcome & Value, Collaboration, Marketplace & Commons, Governance & Compliance, Gateway Conversation/Palace/Ledger, and Webhooks |
| **UniMem Trigger** (`uniMemTrigger`) | Webhook Trigger | Registers/verifies/removes UniMem Hub outbound webhooks (`trace.created`, `trace.quarantined`, `trace.deleted`, `experiment.verdict`, `alert.triggered`, etc.), verifies `X-UniMem-Signature` HMAC-SHA256 headers, and optionally hydrates full trace details |
| **UniMem Memory** (`uniMemMemory`) | AI Agent Memory (`AiMemory` output) | Implements `@n8n/ai-node-sdk` `BaseChatHistory` + `WindowedChatMemory` + `supplyMemory` for persistent cross-session conversation history and governed dynamic/static profile recall |

## Credentials

Create a **UniMem API** (`uniMemApi`) credential:

- **Deployment Mode**: `UniMem Hub (Cloud / Self-Hosted)` or `UniMem Local Gateway`
- **Base URL**: e.g. `https://hub.unimem.dev`, `http://localhost:8420`, or `http://127.0.0.1:8787`
- **API Key / Bearer Token**: Your UniMem Hub API key (`unimem_...`), OIDC JWT (required for person-attributed Collaboration actions), or Local Gateway bearer token.

## Resources & Operations

- **Memory**: `Turn`, `Get Profile`, `Put Record`, `Search Records`, `Forget Record`, `Reap Due Records`, plus Local Gateway operations (`Add Fact`, `Reflect`, `Search Facts`, `Record Outcome`, `Batch Add`, `Propose`, `Check Action`, `Team Read`)
- **Trace**: `Contribute`, `Search`, `List`, `Get`, `Amend`, `Vote`, `Delete`, `Batch Contribute`, `Content Search`, `List Tags`
- **Learning**: `Capabilities`, `Status`, `Configure`, `Assign`, `Delivery`, `Outcome`, `Run`, `Rollback`
- **Outcome & Value**: `Holdout Assign`, `Record Occasion Outcome`, `Fleet Outcomes`, `Working Set`, `Value Delivered`
- **Collaboration**: `Add Comment`, `List Comments`, `Assign Trace`, `Unassign Trace`, `List Notifications`, `Mark Notification Read`
- **Marketplace & Commons**: `Search Listings`, `Get Listing`, `Upload Listing`, `Register Publisher`, `Get Publisher`, `Withdraw Listing`, `Commons Search`, `Commons Overlap`, `Commons Export`, `Submit KB Entry`, `List KB Submissions`
- **Governance & Compliance**: `Account Usage`, `Who Am I`, `Tag Trace Subjects`, `Find Traces by Subject`, `Export Subject Data`, `Purge Subject Traces`, `Policy Operation`, `Incident Freeze`, `Incident Timeline`, `Incident Pack`, `Transparency Head`, `Transparency Proof`, `Transparency Consistency`, `OTLP Ingest`
- **Gateway**: `Conversation Add`, `Conversation Recall`, `Conversation Sessions`, `Conversation Summarize`, `Working Memory`, `Recall`, `Episode`, `Palace`, `Ledger Executive`, `Ledger Digest`, `Status`
- **Webhook**: `List Event Types`, `List`, `Create`, `Delete`, `Rotate Secret`

## Verification & Publishing

1. Zero runtime `dependencies` (only `peerDependencies`: `n8n-workflow` and `@n8n/ai-node-sdk`).
2. Passes `npm run lint` (`@n8n/node-cli` strict verification rules) and `npm run build`.
3. Published from GitHub Actions (`.github/workflows/publish-n8n.yml`) with `--provenance` OIDC attestation for submission in the [n8n Creator Portal](https://docs.n8n.io/connect/create-nodes/deploy-your-node/submit-community-nodes).

## Development

```bash
npm ci
npm run lint
npm run build
npm test
```

## License

MIT
