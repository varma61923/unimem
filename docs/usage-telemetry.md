# Opt-In Usage Telemetry

UniMem product usage telemetry is **strictly off by default** and **content-free**. Nothing is collected or sent unless you explicitly opt in **and** configure an HTTPS collection endpoint.

## How to Control It

```bash
# Inspect status (default: disabled)
unimem doctor --usage-telemetry status

# Preview the exact JSON payload without sending anything
unimem doctor --usage-telemetry preview

# Opt in explicitly (generates a random local UUID4)
unimem doctor --usage-telemetry enable

# Opt out and erase the local random ID
unimem doctor --usage-telemetry disable --reset-id
```

You can also override via environment variables:
- `UNIMEM_USAGE_TELEMETRY=1` (opt in) or `0` (force off, overriding local config)
- `UNIMEM_USAGE_TELEMETRY_ENDPOINT=https://...` (required to transmit; must be `https://` with no embedded credentials)
- `UNIMEM_OFFLINE=1` always blocks transmission regardless of telemetry settings.

## Exactly What Is Sent (`unimem.usage.v1`)

| Field | Example | Source |
|---|---|---|
| `schema` | `"unimem.usage.v1"` | Constant schema version |
| `event` | `"install"` or `"weekly_active"` | Once per install or once per ISO week |
| `instance_id` | `"f47ac10b-..."` | Random UUID4 generated locally on opt-in; resettable anytime |
| `week` | `"2026-W52"` | UTC ISO week only (no exact timestamp) |
| `unimem_version` | `"1.0.0"` | Installed package version |
| `python_minor` | `"3.12"` | Python major.minor version |
| `os_family` | `"linux"` | `"linux"`, `"darwin"`, `"windows"`, or `"other"` |
| `surface` | `"cli"` | `"cli"`, `"mcp"`, `"gateway"`, or `"hub"` |

## What Is Never Sent

- Zero prompts, queries, tool arguments, or model outputs
- Zero stored memories, lessons, facts, or ticket content
- Zero file paths, hostnames, usernames, emails, IP logs, repository names, or API keys

For zero-telemetry public adoption snapshots (GitHub stars/forks, PyPI, and npm downloads), maintainers can also run `python scripts/adoption_snapshot.py`.
