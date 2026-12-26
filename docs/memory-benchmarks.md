# Benchmarks: Retrieval Accuracy vs. Causal Outcome Verification

Memory benchmarks answer **two different questions**. Mixing them hides what actually makes an agent reliable in production:

1. **Retrieval benchmarks** (LoCoMo, LongMemEval-S, BEAM 100K) measure whether the right past messages reach the model inside a token budget.
2. **Causal outcome verification** (PoisonBench, CausalMemBench, Live Pilot Proof) measures whether a memory **actually improves real task outcomes**—and stops serving memories that hurt.

---

## Part 1: Retrieval Benchmarks (Finding the Right Past Context)

Every conversation is written through `Store.add` exactly as an agent would write it. Every question is answered solely from what `recall` delivers inside the token budget.

| Benchmark | Dataset (pinned revision) | Categories | Judge protocol |
|---|---|---|---|
| **LoCoMo** | `snap-research/locomo` `data/locomo10.json` @ `cbfbc1d` | single-hop, multi-hop, temporal, open-domain (category 5 excluded as in published Mem0/EverOS comparisons) | Binary LLM judge ([`judges/locomo.py`](../benchmarks/judges/locomo.py)) + deterministic `token_f1` & `exact_match` |
| **LongMemEval-S (cleaned)** | `xiaowu0162/longmemeval-cleaned` @ `98d7416` | single-session user/assistant/preference, multi-session, knowledge-update, temporal reasoning | Official `get_anscheck_prompt` prompts ([`judges/longmemeval.py`](../benchmarks/judges/longmemeval.py)) |
| **BEAM** | `Mohammadta/BEAM` @ `3205395` (100K–1M), `BEAM-10M` @ `9b20961` | contradiction resolution, event ordering, info extraction, instruction following, knowledge update, multi-session, preference, summarization, temporal | Upstream rubric judge ([`judges/beam.py`](../benchmarks/judges/beam.py)) |

### Independent Judging & Deterministic Guardrails

To eliminate self-grading bias in LLM-judged evaluations:
- [`benchmarks/judges/locomo.py`](../benchmarks/judges/locomo.py) and [`benchmarks/conversation_bench.py`](../benchmarks/conversation_bench.py) **always emit deterministic `token_f1` and `exact_match`** alongside the LLM judge label.
- If `--judge-model` matches `--answer-model`, the harness prints a warning to `stderr` and records `"self_graded": true` at both the row level and run summary.
- Pass `--strict-independent-judge` with a judge model from a separate provider to fail fast if self-grading would occur.

### Supporting Facts Delivered (Retrieval Only — No LLM Required)

Baseline is a fixed 1,500-token recall; Improved is an adaptive 6,000-token recall expanding up to 16,000 tokens for summaries, orderings, counts, and lists. Store and CPU ONNX `bge-small-en-v1.5` embeddings are identical between arms.

| Category | n | Baseline | Improved | Avg. Tokens |
|---|---:|---:|---:|---:|
| **LoCoMo (all 1,540)** | | | | |
| single-hop | 841 | 0.904 | 0.980 | 1447 → 6427 |
| multi-hop | 282 | 0.571 | 0.899 | 1444 → 8169 |
| temporal | 321 | 0.915 | 0.966 | 1451 → 5933 |
| open-domain | 96 | 0.531 | 0.779 | 1442 → 6695 |
| **overall** | **1540** | **0.823** | **0.950** | **1447 → 6660** |
| **LongMemEval-S (150, stratified)** | | | | |
| single-session-user | 23 | 0.935 | 1.000 | 1473 → 7231 |
| single-session-assistant | 25 | 1.000 | 1.000 | 1474 → 7942 |
| single-session-preference | 25 | 0.747 | 0.867 | 1473 → 7150 |
| knowledge-update | 22 | 0.818 | 1.000 | 1464 → 8935 |
| temporal-reasoning | 25 | 0.773 | 0.900 | 1467 → 10666 |
| multi-session | 23 | 0.625 | 0.935 | 1461 → 10578 |
| **overall** | **150** | **0.820** | **0.949** | **1468 → 8838** |
| **BEAM 100K (all 400)** | | | | |
| contradiction resolution | 40 | 0.815 | 0.853 | 1476 → 8201 |
| event ordering | 40 | 0.571 | 0.985 | 1452 → 8711 |
| information extraction | 40 | 0.692 | 0.792 | 1475 → 8570 |
| instruction following | 40 | 0.867 | 0.898 | 1471 → 6992 |
| knowledge update | 40 | 0.858 | 0.892 | 1472 → 7966 |
| multi-session reasoning | 40 | 0.641 | 0.867 | 1466 → 9820 |
| preference following | 40 | 0.735 | 0.833 | 1474 → 7539 |
| summarization | 40 | 0.303 | 0.586 | 1458 → 15874 |
| temporal reasoning | 40 | 0.988 | 1.000 | 1471 → 13726 |
| **overall** | **400** | **0.724** | **0.859** | **1469 → 9484** |

### Gateway Serving Latency (1,540 LoCoMo Queries on CPU)

Measured end-to-end through a separate `unimem gateway` process ([`benchmarks/deployed_recall.py`](../benchmarks/deployed_recall.py)), 4 concurrent clients on a shared 16-core CPU host:

| Measure | Result |
|---|---|
| Served contexts byte-identical to in-process `recall` | 1,540 / 1,540 |
| Recall latency p50 / p95 | 152 ms / 283 ms |
| Recall throughput (4 concurrent clients) | 20.0 queries/s |
| Write latency p50 / p95 (≤200 messages, embedded at write) | 780 ms / 1,149 ms |
| Supporting facts delivered | 0.958 (single-hop 0.988, multi-hop 0.901, temporal 0.976, open-domain 0.796) |

### Prior Answer-Accuracy Run (Note on Judge Independence)

A paired 100-question LoCoMo sample run with `gemma-4-31b-it` improved accuracy from **68.0%** (baseline) to **87.0%** (improved, +19.0 pts, 95% CI [+11.0, +27.0]). Because that historical run used the same model as both reader and judge (`self_graded: true`), its relative paired delta is exact while absolute scores should be re-run with an independent judge model (`--strict-independent-judge`) before citing against external leaderboards.

---

## Part 2: Causal Outcome Verification (Does a Memory Help or Hurt?)

Retrieval scores never tell you whether a retrieved memory **made the agent worse**. UniMem includes three runnable suites focused directly on causal outcomes and poisoning defense:

| Suite | What it tests | Command |
|---|---|---|
| **Stale & harmful memory poisoning** | Storage-only (`deliver-all`) vs. correlational heuristics vs. UniMem randomized holdout with auto-withdrawal under confounded, delayed outcomes (plus optional external adapter check). | `python -m benchmarks.poison_compare --seeds 3 --occasions 2000` |
| **Origin-authority poisoning defense (`PoisonBench`)** | Nine attack classes (direct external, tool echo, summary laundering, self-corroboration, salami fragments, injection payload, receipt forgery/stripping) with clean utility measurement. | `python -m benchmarks.poisonbench --variants 5` |
| **Live-workflow pilot proof** | Runs real Zendesk, Intercom, or GitHub webhook events through the randomized holdout loop, outputting a dated, signed report with Time, Cost, Risk, and CX KPIs. | `unimem pilot report --workflow zendesk-tier1 --source-mode live` |

### Reproduce Both Suites

```bash
# 1. Fetch public retrieval datasets (no datasets are bundled in this repo)
python scripts/fetch_memory_benchmarks.py --dest data/benchmarks --merge-beam-10m
pip install -e '.[fastembed]'

# Retrieval only (zero LLM cost):
python benchmarks/conversation_bench.py --dataset locomo --data data/benchmarks/locomo10.json \
  --budget 6000 --adaptive-budget --max-budget 16000

# Independent-judge answer grading (fails fast if judge_model == answer_model):
python benchmarks/conversation_bench.py --dataset locomo --data data/benchmarks/locomo10.json \
  --limit 100 --budget 6000 --adaptive-budget --max-budget 16000 --answer \
  --answer-model gemma-4-31b-it --judge-model gpt-4o --strict-independent-judge
# Tip for Google AI Gemma 4 / free-tier runs: set UNIMEM_GEMINI_THINKING_LEVEL=MINIMAL
# (avoids hidden thinking-token latency) and UNIMEM_BENCH_INPUT_TPM=16000.

# 2. Causal stale/harmful memory poisoning comparison (offline, deterministic):
python -m benchmarks.poison_compare --seeds 3 --occasions 2000 --vendor mem0 --vendor zep
```

---

## Why UniMem vs. OpenAI, Anthropic, AWS AgentCore, Mem0, Zep, and Letta (December 2026)

| Vendor | What they ship | Why they do not solve per-memory causal verification |
|---|---|---|
| **OpenAI / Anthropic native memory** | Vendor-hosted conversation/tool memory tied to one model API | **Single-vendor lock-in.** Enterprises route across Claude, GPT, Gemini, and open weights. Neither runs per-memory randomized holdouts or produces cross-model rollback receipts. |
| **AWS AgentCore / Vertex Memory Bank** | Cloud-managed memory stores billed per memory, write, retrieval, and reflection | **No counterfactual proof.** Reflections are LLM-judged summaries, not randomized holdouts against real business outcomes (ticket reopens, CI failures). Separate write/storage/compute fees stack up. |
| **Mem0** | Popular Apache-2.0 SDK + closed hosted platform | **Retrieval benchmarks only.** Self-serve pricing tiers changed in October 2026; does not run per-memory randomized holdouts or auto-withdraw harmful rules with signed receipts. |
| **Zep / Graphiti** | Temporal knowledge graph (`Apache-2.0` Graphiti; Zep Cloud) | **Manual rollback, no counterfactual.** Tracks trust heuristics without randomized control arms or integrity audits to catch confounding. |
| **Letta** | Stateful agent runtime and memory blocks (`Apache-2.0` + Letta Cloud) | **Offline evals / LLM judges.** Great agent-loop abstraction, but no built-in live randomized holdout loop with automatic harm withdrawal across connected queues. |

*Licensing note:* LoCoMo (`snap-research/locomo`) is licensed CC BY-NC 4.0 and is never bundled in UniMem distributions. All benchmark numbers above are generated from reproducible commands in this repository.
