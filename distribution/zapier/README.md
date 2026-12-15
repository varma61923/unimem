# zapier-unimem

Official Zapier Platform CLI integration for **UniMem** (UniMem Hub and UniMem Local Gateway).

## Features

- **Authentication**: Custom API Key / Bearer Token auth supporting both UniMem Hub (`https://hub.unimem.dev` or self-hosted) and UniMem Local Gateway (`http://127.0.0.1:8787`), plus OIDC user tokens.
- **REST Hook & Polling Triggers**:
  - `new_trace` — instant webhook trigger on `trace.created` with automatic trace hydration and polling fallback (`GET /api/v1/traces`)
  - `experiment_verdict` — instant webhook trigger when a randomized holdout reaches a `HELPS` / `HURTS` verdict
  - `hub_event` — subscribe to any of the 13 UniMem Hub event types (`trace.quarantined`, `alert.triggered`, `legal_hold.placed`, `usage.limit_reached`, etc.)
  - `new_memory_record` — polling trigger for versioned memory records
- **16 Searches**: `search_traces`, `get_trace`, `search_memory_records`, `get_profile`, `recall_memory`, `search_facts`, `gateway_recall`, `search_marketplace`, `search_commons`, `get_learning_status`, `get_fleet_outcomes`, `get_account_usage`, `get_working_set`, `get_value_delivered`, `find_subject_traces`, `conversation_recall`.
- **24 Actions (Creates)**: `contribute_trace`, `amend_trace`, `vote_trace`, `delete_trace`, `memory_turn`, `put_memory_record`, `forget_memory_record`, `add_memory`, `record_outcome`, `holdout_assign`, `learning_assign`, `learning_delivery`, `learning_outcome`, `learning_configure`, `learning_run`, `learning_rollback`, `add_comment`, `assign_trace`, `tag_trace_subjects`, `purge_subject_traces`, `submit_kb_entry`, `conversation_add`, `working_memory`, `freeze_incident`.

## Development & Validation

```bash
npm install
npm test
npx zapier-platform validate
```

## Deployment

```bash
npx zapier-platform login
npx zapier-platform register "UniMem"
npx zapier-platform push
```
