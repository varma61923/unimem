# UniMem memory for OpenClaw

Gives an OpenClaw agent memory that learns from outcomes. Before each prompt it recalls the lessons, facts and past experience relevant to the turn. After each run it captures what happened and whether it succeeded. UniMem randomly withholds a small share of memories and compares outcomes, so it can tell which memories help. Ones that hurt are withdrawn; proven ones are prioritized.

## Install

```bash
pip install unimem                                  # Community edition, free
export UNIMEM_GATEWAY_TOKEN="$(openssl rand -hex 32)"
unimem gateway --token "$UNIMEM_GATEWAY_TOKEN"      # serves http://127.0.0.1:8787
openclaw plugins install @unimem/openclaw-memory
```

Then select it as the memory slot in `~/.openclaw/openclaw.json`:

```json5
{
  plugins: {
    slots: { memory: "unimem" },
    entries: {
      unimem: {
        enabled: true,
        config: { url: "http://127.0.0.1:8787", token: "<the UNIMEM_GATEWAY_TOKEN value>" }
      }
    }
  }
}
```

## What it registers

| Piece | Behavior |
|---|---|
| `before_prompt_build` | Auto-recall. Records the user turn, then prepends governed lessons and relevant facts wrapped in `<unimem_memory>` and marked as data. Recall runs as a measured occasion. Skips incognito sessions, respects tool authority, and pauses for 30 seconds if the gateway is unreachable. |
| `agent_end` | Auto-capture. Stores the final answer, and reports the run's `success` flag as the outcome of that turn's recall occasion. This is how UniMem learns which recalled memories help. |
| `memory_recall` | On-demand recall. Returns an `occasion_id`. |
| `memory_store` | Stores a durable fact, preference, procedure or lesson. |
| `memory_feedback` | Reports `succeeded` or a `reward` from 0 to 1 for an occasion. |
| `unimem-memory` skill | Tells the agent how to use the three tools. |

Every call is scoped to `agent:<agentId>`, so agents sharing one gateway keep separate memories. Add more scope labels with `config.context`.

## Configuration

| Key | Default | Purpose |
|---|---|---|
| `url` | `http://127.0.0.1:8787` | Gateway URL. Must be HTTPS unless it targets a loopback or private-network host (single-label service names, `.internal` names such as `host.docker.internal`, or private IP literals — plaintext HTTP is the intended transport inside container networks). |
| `token` | none | Gateway bearer token. |
| `autoRecall` / `autoCapture` | `true` | Turn the hooks off. The tools stay available. |
| `budget` | `600` | Token budget for recalled context. |
| `recallTimeoutMs` | `1500` | Maximum time a turn waits for recall. |
| `context` | `[]` | Extra scope labels. |

## Fleets and teams

Point many OpenClaw agents at one UniMem Hub, or at a shared gateway, and lessons proven on one agent reach the others. Pooled evidence across agents, team memory and fleet experiments are part of UniMem Team and higher; see https://unimem.dev/pricing. This plugin and the protocol it speaks are Apache-2.0.

## Development

```bash
npm install && npm test
```
