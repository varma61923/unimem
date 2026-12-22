# UniMem memory for Hermes Agent

A Hermes `MemoryProvider` backed by UniMem. Before each turn it recalls the lessons, facts and past experience relevant to the prompt, and after each turn it captures what the user asked. UniMem randomly withholds a small share of memories and compares outcomes, so it learns which memories help. Ones that hurt are withdrawn.

## Install

```bash
pip install unimem                                   # Community edition, free
export UNIMEM_GATEWAY_TOKEN="$(openssl rand -hex 32)"
unimem gateway --token "$UNIMEM_GATEWAY_TOKEN"       # http://127.0.0.1:8787

pip install unimem-hermes
python -m unimem_hermes install                      # link the provider into $HERMES_HOME/plugins/unimem/
hermes memory setup                                  # pick "unimem", paste the token
```

Hermes discovers memory providers by scanning `$HERMES_HOME/plugins/` — pip
alone cannot place files there, so `python -m unimem_hermes install` copies the
provider into the location Hermes scans (`uninstall` and `status` subcommands
do what their names say). Copying `unimem_hermes/` to
`$HERMES_HOME/plugins/unimem/` by hand works exactly the same.

Running the gateway anywhere but the same host — Docker, a VM, a LAN box —
means Hermes reaches it by a non-loopback name, and the gateway's DNS-rebinding
protection refuses unknown Host headers. List them when you start the gateway:
`unimem gateway --allow-host gateway.lan ...` or
`UNIMEM_GATEWAY_ALLOW_HOSTS=gateway.lan,host.docker.internal`.

`hermes memory setup` writes `memory.provider: unimem` to `config.yaml` and stores `UNIMEM_GATEWAY_TOKEN` (and optionally `UNIMEM_GATEWAY_URL`) in `.env`.

## What it does

| Hook | Behavior |
|---|---|
| `prefetch` | Recalls memory for the prompt under a measured occasion. Hermes appends it to the user message; UniMem also wraps it in `<unimem_memory>` and marks it as data. Pauses for 30 seconds if the gateway is unreachable. |
| `sync_turn` | Captures the user's turn as raw experience. Skipped for cron, flush and subagent contexts. |
| `unimem-recall` | On-demand recall; returns an `occasion_id`. |
| `unimem-store` | Stores a durable fact, preference or procedure. |
| `unimem-feedback` | Reports `succeeded` or a `reward` from 0 to 1, for a given occasion or for the memory recalled automatically this turn. This is how UniMem learns which memories help. |

Hermes does not report whether a turn succeeded, so outcomes come from `unimem-feedback` (the system prompt asks the agent to use it). Memory is scoped to the agent identity Hermes provides.

Team, fleet and compliance features are part of UniMem's paid editions; see https://unimem.dev/pricing. This provider is Apache-2.0 and contains no engine code.
