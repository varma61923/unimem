"""Edge Lesson-Transfer Experiment (<=8B model, with vs. without large-model lessons).

Runs a paired 2x2 experiment on the exact same task set:
  - condition: `without_lessons` vs `with_lessons` (lessons recorded by a larger teacher model)
  - context budget: ~1,500 tokens vs ~6,700 tokens

Reports accuracy, Wilson 95% confidence intervals, paired delta, exact prompt/completion
tokens, token cost per task, and cost per correct answer. Refuses to fabricate model outputs.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def wilson_ci(successes: int, n: int, z: float = 1.959963984540054) -> list[float] | None:
    """Two-sided Wilson score 95% confidence interval for a proportion."""
    if n <= 0:
        return None
    p = successes / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def paired_delta_ci(pairs: list[tuple[bool, bool]], z: float = 1.959963984540054) -> list[float] | None:
    """Wald/matched-pair 95% CI for accuracy difference (with_lessons - without_lessons)."""
    n = len(pairs)
    if n < 2:
        return None
    diffs = [float(with_ok) - float(without_ok) for with_ok, without_ok in pairs]
    mean = sum(diffs) / n
    var = sum((d - mean) ** 2 for d in diffs) / (n - 1)
    half = z * math.sqrt(var / n)
    return [round(mean - half, 4), round(mean + half, 4)]


def _truncate_to_budget(text: str, budget_tokens: int) -> str:
    # Conservative 4 chars/token approximation when tokenizer is external.
    char_limit = max(0, int(budget_tokens) * 4)
    return text if len(text) <= char_limit else text[:char_limit]


def _default_openai_compat_call(
    *,
    base_url: str,
    api_key: str,
    model: str,
    prompt: str,
    timeout: int = 120,
) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/chat/completions"
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").rstrip(".").lower()
    if parsed.scheme != "https" and not (parsed.scheme == "http" and host in ("127.0.0.1", "localhost", "::1")):
        raise ValueError("runner endpoint must be https:// or loopback http://")
    if not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("runner endpoint must include a valid host without embedded credentials")

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            raise urllib.error.HTTPError(newurl, code, "redirects disallowed for runner endpoint", headers, fp)

    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.0,
        }
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_NoRedirect())
    with opener.open(req, timeout=timeout) as resp:  # noqa: S310 - validated scheme/host above
        data = json.loads(resp.read(4 * 1024 * 1024).decode("utf-8"))
    choice = (data.get("choices") or [{}])[0]
    usage = data.get("usage") or {}
    return {
        "answer": str((choice.get("message") or {}).get("content") or ""),
        "prompt_tokens": int(usage.get("prompt_tokens") or max(1, len(prompt) // 4)),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
    }


def _subprocess_runner(command: list[str], payload: dict[str, Any], timeout: int = 120) -> dict[str, Any]:
    proc = subprocess.run(
        command,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=True,
    )
    return json.loads(proc.stdout)


def evaluate(
    *,
    tasks: list[dict[str, Any]],
    lessons_text: str,
    small_model: str,
    small_model_params_b: float,
    teacher_model: str,
    budgets: list[int],
    call_fn,
    price_per_1m_input: float = 0.0,
    price_per_1m_output: float = 0.0,
    source_mode: str = "live",
) -> dict[str, Any]:
    if not (0 < small_model_params_b <= 8.0):
        raise ValueError(f"small model must be <= 8B parameters, got {small_model_params_b}B")
    if not tasks:
        raise ValueError("at least one task is required")

    arms: dict[str, dict[str, Any]] = {}
    paired_deltas: dict[str, dict[str, Any]] = {}

    for budget in budgets:
        outcomes_by_cond: dict[str, list[bool]] = {"without_lessons": [], "with_lessons": []}
        for cond in ("without_lessons", "with_lessons"):
            prompt_tokens_total = 0
            completion_tokens_total = 0
            correct = 0
            rows: list[dict[str, Any]] = []
            for task in tasks:
                base_ctx = str(task.get("context") or "")
                lesson_block = f"LESSONS FROM {teacher_model}:\n{lessons_text}\n\n" if cond == "with_lessons" else ""
                context_used = _truncate_to_budget(lesson_block + base_ctx, budget)
                prompt = f"{context_used}\n\nTASK:\n{task['question']}\nReturn the concise answer only."
                resp = call_fn(
                    {
                        "model": small_model,
                        "condition": cond,
                        "budget_tokens": budget,
                        "task_id": task.get("id"),
                        "prompt": prompt,
                    }
                )
                ans = str(resp.get("answer") or "").strip().lower()
                expected = str(task.get("expected") or "").strip().lower()
                ok = bool(expected) and (expected in ans or ans == expected)
                pt = max(0, int(resp.get("prompt_tokens") or 0))
                ct = max(0, int(resp.get("completion_tokens") or 0))
                prompt_tokens_total += pt
                completion_tokens_total += ct
                correct += int(ok)
                outcomes_by_cond[cond].append(ok)
                rows.append({"id": task.get("id"), "correct": ok, "prompt_tokens": pt, "completion_tokens": ct})

            n = len(tasks)
            total_cost = (prompt_tokens_total / 1_000_000.0) * price_per_1m_input + (
                completion_tokens_total / 1_000_000.0
            ) * price_per_1m_output
            arm_key = f"{cond}@{budget}"
            arms[arm_key] = {
                "condition": cond,
                "budget_tokens": budget,
                "n": n,
                "correct": correct,
                "accuracy": round(correct / n, 4),
                "ci_95": wilson_ci(correct, n),
                "avg_prompt_tokens": round(prompt_tokens_total / n, 1),
                "avg_completion_tokens": round(completion_tokens_total / n, 1),
                "total_cost_usd": round(total_cost, 6),
                "cost_per_task_usd": round(total_cost / n, 6),
                "cost_per_correct_usd": round(total_cost / correct, 6) if correct else None,
            }

        pairs = list(zip(outcomes_by_cond["with_lessons"], outcomes_by_cond["without_lessons"]))
        delta = arms[f"with_lessons@{budget}"]["accuracy"] - arms[f"without_lessons@{budget}"]["accuracy"]
        paired_deltas[str(budget)] = {
            "delta_accuracy": round(delta, 4),
            "ci_95": paired_delta_ci(pairs),
            "n_pairs": len(pairs),
        }

    return {
        "schema": "unimem.edge_lesson_transfer.v1",
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "source_mode": source_mode,
        "small_model": small_model,
        "small_model_params_b": small_model_params_b,
        "teacher_model": teacher_model,
        "budgets": budgets,
        "price_per_1m_input_usd": price_per_1m_input,
        "price_per_1m_output_usd": price_per_1m_output,
        "arms": arms,
        "paired_deltas": paired_deltas,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Edge Lesson-Transfer Experiment",
        "",
        f"- **Generated:** {report['generated_at']}",
        f"- **Source mode:** `{report['source_mode']}`",
        f"- **Small model:** `{report['small_model']}` ({report['small_model_params_b']}B parameters)",
        f"- **Teacher model (recorded lessons):** `{report['teacher_model']}`",
        "",
        "| Arm | n | Accuracy | 95% CI | Avg Prompt Tokens | Cost / Task | Cost / Correct |",
        "|---|---:|---:|---|---:|---:|---:|",
    ]
    for key, arm in report["arms"].items():
        ci = f"[{arm['ci_95'][0]:.3f}, {arm['ci_95'][1]:.3f}]" if arm["ci_95"] else "N/A"
        cpc = f"${arm['cost_per_correct_usd']:.5f}" if arm["cost_per_correct_usd"] is not None else "N/A"
        lines.append(
            f"| `{key}` | {arm['n']} | {arm['accuracy']:.1%} | {ci} | "
            f"{arm['avg_prompt_tokens']} | ${arm['cost_per_task_usd']:.5f} | {cpc} |"
        )
    lines += ["", "## Paired Deltas (`with_lessons - without_lessons`)", ""]
    for budget, delta in report["paired_deltas"].items():
        ci = f"[{delta['ci_95'][0]:+.3f}, {delta['ci_95'][1]:+.3f}]" if delta["ci_95"] else "N/A"
        lines.append(
            f"- **Budget ~{budget} tokens:** {delta['delta_accuracy']:+.1%} (95% CI {ci}, n={delta['n_pairs']})"
        )
    return "\n".join(lines) + "\n"


def _load_jsonl(path: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", default=None, help="JSONL file of {id, context, question, expected}.")
    parser.add_argument("--lessons", default=None, help="Text/Markdown file of lessons recorded by a large model.")
    parser.add_argument("--small-model", default="qwen2.5:7b-instruct")
    parser.add_argument("--small-model-params-b", type=float, default=7.0)
    parser.add_argument("--teacher-model", default="teacher-large")
    parser.add_argument("--budgets", default="1500,6700")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--api-key-env", default="")
    parser.add_argument("--runner-cmd", default="", help="Optional subprocess JSON runner argv.")
    parser.add_argument("--price-per-1m-input", type=float, default=0.0)
    parser.add_argument("--price-per-1m-output", type=float, default=0.0)
    parser.add_argument("--check-env", action="store_true", help="Report available model runtime status and exit.")
    parser.add_argument("--out-json", default=None)
    parser.add_argument("--out-md", default=None)
    args = parser.parse_args(argv)

    if args.check_env:
        import shutil

        status = {
            "ollama": shutil.which("ollama") is not None,
            "llama_cli": shutil.which("llama-cli") is not None,
            "vllm": shutil.which("vllm") is not None,
            "api_key_present": bool(args.api_key_env and os.environ.get(args.api_key_env)),
            "ready_to_run": bool(
                args.runner_cmd or shutil.which("ollama") or (args.api_key_env and os.environ.get(args.api_key_env))
            ),
        }
        print(json.dumps(status, indent=2))
        return 0 if status["ready_to_run"] else 2

    if not args.tasks or not args.lessons:
        print("ERROR: --tasks and --lessons are required unless --check-env is passed.", file=sys.stderr)
        return 2
    budgets = [int(b.strip()) for b in args.budgets.split(",") if b.strip()]
    tasks = _load_jsonl(args.tasks)
    lessons_text = Path(args.lessons).read_text(encoding="utf-8")
    if args.runner_cmd:
        import shlex

        cmd = shlex.split(args.runner_cmd)
        call_fn = lambda payload: _subprocess_runner(cmd, payload)  # noqa: E731
    else:
        api_key = os.environ.get(args.api_key_env, "") if args.api_key_env else ""
        call_fn = lambda payload: _default_openai_compat_call(  # noqa: E731
            base_url=args.base_url,
            api_key=api_key,
            model=payload["model"],
            prompt=payload["prompt"],
        )

    report = evaluate(
        tasks=tasks,
        lessons_text=lessons_text,
        small_model=args.small_model,
        small_model_params_b=args.small_model_params_b,
        teacher_model=args.teacher_model,
        budgets=budgets,
        call_fn=call_fn,
        price_per_1m_input=args.price_per_1m_input,
        price_per_1m_output=args.price_per_1m_output,
    )
    md = render_markdown(report)
    if args.out_json:
        Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.out_md:
        Path(args.out_md).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_md).write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
