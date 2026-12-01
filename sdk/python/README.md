# unimem-client

Thin, zero-dependency Python HTTP client for connecting agents, LLMs, and robot fleets to a hosted **UniMem Hub** or compiled local **UniMem Gateway** over HTTP/HTTPS.

Licensed under `Apache-2.0`. Contains no local runtime or proprietary engine code.

```python
from unimem_client import RemoteMemoryClient

client = RemoteMemoryClient(
    "http://127.0.0.1:8787", token="your-gateway-token", agent_id="robot-7", context={"site": "plant-3"}
)  # or context=["site:plant-3"]
ctx = client.reflect("How do we safely recover from actuator fault E42?")  # local gateway
# ... act on ctx["context"] ...
client.outcome(ctx["occasion_id"], True)  # or {"reward": 0.8} or {"metrics": {"cycle_s": 41.0}}

hub = RemoteMemoryClient("https://hub.example.com", token="unimem_live_...", agent_id="robot-7")
hub.turn("session-1", "Gripper slips on wet boxes")  # hosted Hub: turn, profile, records, learning
```
