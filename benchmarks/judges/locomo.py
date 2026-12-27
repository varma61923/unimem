# Backward-compatible downstream binary judge used in Mem0/EverOS comparisons.
# Dataset: LoCoMo, arXiv 2402.17753. Judge profile: arXiv 2504.19413,
# EverOS benchmarks/adapters/locomo.py (fc49c88243ccccc6950495edfc5cd30af4b72107).
# This is not primary LoCoMo scoring: its task_eval/evaluation.py uses stemmed
# token F1 for categories 1-4 and evaluates adversarial category 5 as abstention.
# Primary: https://github.com/snap-research/locomo/blob/main/task_eval/evaluation.py
from __future__ import annotations

import json
import re
from typing import Any, Callable

DEFAULT_MODEL = "gpt-4o"
PROFILE = "locomo-downstream-binary-v1"
PRIMARY_SCORING_URL = "https://github.com/snap-research/locomo/blob/main/task_eval/evaluation.py"

LOCOMO_CATEGORIES: dict[int, str] = {
    1: "multi-hop",
    2: "temporal",
    3: "open-domain",
    4: "single-hop",
}

EXCLUDED_CATEGORIES: set[int] = {5}

CATEGORY_NAMES: dict[str, int] = {v: k for k, v in LOCOMO_CATEGORIES.items()}

JUDGE_SYSTEM_PROMPT = "You are an expert grader that determines if answers to questions match a gold standard answer"

JUDGE_USER_PROMPT = """Your task is to label an answer to a question as 'CORRECT' or 'WRONG'. You will be given the following data:
    (1) a question (posed by one user to another user),
    (2) a 'gold' (ground truth) answer,
    (3) a generated answer
which you will score as CORRECT/WRONG.

The point of the question is to ask about something one user should know about the other user based on their prior conversations.
The gold answer will usually be a concise and short answer that includes the referenced topic, for example:
Question: Do you remember what I got the last time I went to Hawaii?
Gold answer: A shell necklace
The generated answer might be much longer, but you should be generous with your grading - as long as it touches on the same topic as the gold answer, it should be counted as CORRECT.

For time related questions, the gold answer will be a specific date, month, year, etc. The generated answer might be much longer or use relative time references (like "last Tuesday" or "next month"), but you should be generous with your grading - as long as it refers to the same date or time period as the gold answer, it should be counted as CORRECT. Even if the format differs (e.g., "May 7th" vs "7 May"), consider it CORRECT if it's the same date.

Now it's time for the real question:
Question: {question}
Gold answer: {golden_answer}
Generated answer: {generated_answer}

First, provide a short (one sentence) explanation of your reasoning, then finish with CORRECT or WRONG.
Do NOT include both CORRECT and WRONG in your response, or it will break the evaluation script.

Just return the label CORRECT or WRONG in a json format with the key as "label".
"""


def is_scorable_category(category: int | str) -> bool:
    """Return True for categories included by this downstream binary profile."""
    if isinstance(category, int):
        return category in LOCOMO_CATEGORIES and category not in EXCLUDED_CATEGORIES
    if isinstance(category, str):
        cat_str = category.strip().lower()
        if cat_str.isdigit():
            val = int(cat_str)
            return val in LOCOMO_CATEGORIES and val not in EXCLUDED_CATEGORIES
        if "5" in cat_str or "adversarial" in cat_str:
            return False
        return cat_str in CATEGORY_NAMES or cat_str in LOCOMO_CATEGORIES.values()
    return False


def format_user_prompt(question: str, golden_answer: str, generated_answer: str) -> str:
    """Format the legacy binary user prompt with question, gold and candidate."""
    return JUDGE_USER_PROMPT.format(
        question=question,
        golden_answer=golden_answer,
        generated_answer=generated_answer.strip(),
    )


def format_messages(question: str, golden_answer: str, generated_answer: str) -> list[dict[str, str]]:
    """Format messages array for chat completion models (system prompt + user prompt)."""
    return [
        {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
        {"role": "user", "content": format_user_prompt(question, golden_answer, generated_answer)},
    ]


def format_prompt(question: str, golden_answer: str, generated_answer: str) -> str:
    """Single prompt combining system instructions and user prompt for text completion models."""
    return f"{JUDGE_SYSTEM_PROMPT}\n\n{format_user_prompt(question, golden_answer, generated_answer)}"


def parse_response(raw: str) -> dict[str, Any]:
    """Parse JSON response containing {"label": "CORRECT"|"WRONG"} and optional explanation."""
    if not raw or not raw.strip():
        return {"label": "WRONG", "correct": False, "explanation": "", "raw": raw}

    text = raw.strip()

    # Strip code block fences if present
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1).strip()

    parsed_json: dict[str, Any] | None = None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            parsed_json = parsed
    except json.JSONDecodeError:
        obj_match = re.search(r"\{[^{}]*\}", text, re.DOTALL)
        if obj_match:
            try:
                parsed = json.loads(obj_match.group())
                if isinstance(parsed, dict):
                    parsed_json = parsed
            except json.JSONDecodeError:
                pass

    if parsed_json is not None:
        raw_label = str(parsed_json.get("label", "")).strip().upper()
        explanation = str(
            parsed_json.get("explanation", parsed_json.get("reason", parsed_json.get("reasoning", "")))
        ).strip()
        if not raw_label and len(parsed_json) == 1:
            only_key, only_val = next(iter(parsed_json.items()))
            candidate = str(only_val).strip().upper()
            if candidate in ("CORRECT", "WRONG"):
                raw_label = candidate
                explanation = explanation or str(only_key).strip()
        correct = raw_label == "CORRECT"
        return {
            "label": "CORRECT" if correct else ("WRONG" if raw_label == "WRONG" else raw_label),
            "correct": correct,
            "explanation": explanation,
            "raw": raw,
        }

    # Fallback regex search for "label": "CORRECT"|"WRONG"
    match = re.search(r'"label"\s*:\s*"([A-Za-z]+)"', text, re.IGNORECASE)
    if match:
        val = match.group(1).upper()
        correct = val == "CORRECT"
        return {"label": val, "correct": correct, "explanation": "", "raw": raw}

    # Final fallback: fail closed on ambiguous prose (never match "not correct").
    stripped = text.upper().rstrip(".! \n\t")
    if (
        stripped.startswith("WRONG")
        or stripped.endswith("WRONG")
        or "LABEL: WRONG" in stripped
        or '"WRONG"' in stripped
        or "NOT CORRECT" in stripped
        or "NOT_CORRECT" in stripped
        or re.search(r"\b(?:INCORRECT|UNCORRECT)\b", stripped)
    ):
        return {"label": "WRONG", "correct": False, "explanation": "", "raw": raw}
    if (
        re.match(r"^CORRECT\b", stripped)
        or re.search(r"\bCORRECT$", stripped)
        or "LABEL: CORRECT" in stripped
        or '"CORRECT"' in stripped
    ):
        return {"label": "CORRECT", "correct": True, "explanation": "", "raw": raw}

    return {"label": "WRONG", "correct": False, "explanation": "", "raw": raw}


def score(response: str) -> float:
    """Return numeric score 1.0 (CORRECT) or 0.0 (WRONG)."""
    return 1.0 if parse_response(response)["correct"] else 0.0


_DATE_SUFFIX = re.compile(r"-\d{4}-\d{2}-\d{2}$")


def _canonical_model_id(name: str | None) -> str:
    clean = str(name or "").strip().lower()
    if "/" in clean:
        clean = clean.rsplit("/", 1)[-1]
    return _DATE_SUFFIX.sub("", clean)


def _models_match(answer_model: str | None, judge_model: str | None) -> bool:
    a, j = _canonical_model_id(answer_model), _canonical_model_id(judge_model)
    return bool(a and j and a == j)


class LoCoMoJudge:
    """Legacy downstream LoCoMo binary judge; scores and names stay compatible."""

    name: str = "locomo"
    profile: str = PROFILE
    default_model: str = DEFAULT_MODEL
    system_prompt: str = JUDGE_SYSTEM_PROMPT
    user_prompt_template: str = JUDGE_USER_PROMPT

    def __init__(self, model: str | None = None):
        self.model = model or self.default_model

    def format_user_prompt(self, question: str, golden_answer: str, generated_answer: str) -> str:
        return format_user_prompt(question, golden_answer, generated_answer)

    def format_messages(self, question: str, golden_answer: str, generated_answer: str) -> list[dict[str, str]]:
        return format_messages(question, golden_answer, generated_answer)

    def format_prompt(self, question: str, golden_answer: str, generated_answer: str) -> str:
        return format_prompt(question, golden_answer, generated_answer)

    def parse_response(self, response: str) -> dict[str, Any]:
        return parse_response(response)

    def score(self, response: str) -> float:
        return score(response)

    def is_scorable(self, category: int | str) -> bool:
        return is_scorable_category(category)

    def grade(
        self,
        question: dict[str, Any] | str,
        answer: str,
        *,
        category: int | str | None = None,
        complete_fn: Callable[[str], tuple[str, dict]] | None = None,
        model: str | None = None,
        answer_model: str | None = None,
        strict_independent_judge: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Grade a candidate answer against LoCoMo reference data."""
        import sys

        from benchmarks.judges.exact import normalize, token_f1

        if isinstance(question, dict):
            q_text = question.get("question", "")
            gold_text = str(question.get("answer", ""))
            cat = category if category is not None else question.get("category", question.get("type"))
        else:
            q_text = str(question)
            gold_text = str(kwargs.get("gold", kwargs.get("golden_answer", "")))
            cat = category if category is not None else kwargs.get("category")

        judge_model = model or self.model
        self_graded = _models_match(answer_model, judge_model)
        if self_graded:
            if strict_independent_judge:
                raise ValueError(
                    f"self-grading rejected: judge_model ({judge_model!r}) matches answer_model ({answer_model!r}). "
                    "Specify a different --judge-model from an independent provider."
                )
            print(
                f"[benchmark] warning: self_graded=true (judge_model {judge_model!r} == answer_model {answer_model!r})",
                file=sys.stderr,
            )

        det_f1 = round(token_f1(answer, gold_text), 4)
        det_em = normalize(answer) == normalize(gold_text)

        # Exclude category 5 if specified
        if cat is not None and not is_scorable_category(cat):
            return {
                "answer": answer.strip(),
                "correct": None,
                "score": None,
                "token_f1": det_f1,
                "exact_match": det_em,
                "self_graded": self_graded,
                "excluded": True,
                "category": cat,
                "model": judge_model,
            }

        prompt = self.format_prompt(
            question=q_text,
            golden_answer=gold_text,
            generated_answer=answer,
        )

        if complete_fn is None:
            from unimem import llm

            if model:
                import dataclasses

                base_cfg = llm.load_config() if hasattr(llm, "load_config") else None
                cfg = (
                    dataclasses.replace(base_cfg, model=judge_model)
                    if dataclasses.is_dataclass(base_cfg)
                    else llm.Config(
                        provider="openai-compatible",
                        model=judge_model,
                        api_key=getattr(base_cfg, "api_key", ""),
                    )
                )
            else:
                cfg = None
            raw_response, usage = llm.complete(prompt, config=cfg)
        else:
            raw_response, usage = complete_fn(prompt)

        parsed = self.parse_response(raw_response)
        numeric_score = 1.0 if parsed["correct"] else 0.0

        return {
            "answer": answer.strip(),
            "correct": parsed["correct"],
            "score": numeric_score,
            "token_f1": det_f1,
            "exact_match": det_em,
            "self_graded": self_graded,
            "label": parsed["label"],
            "explanation": parsed.get("explanation", ""),
            "raw_response": raw_response.strip(),
            "category": cat,
            "excluded": False,
            "model": judge_model,
            "usage": usage,
        }
