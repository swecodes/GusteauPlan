"""Online eval: after each real run, a 2-judge jury scores the final answer in the background.
LLM calls per run: 2 (Gemini judge on key 2, Groq judge). Only scores are stored: no user id, no request text."""
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone

from langgraph.store.base import BaseStore
from pydantic import BaseModel, Field

from .agents import JURY_PROMPT
from .llm import judge_models


class JudgeResult(BaseModel):
    reasoning: str = Field(description="Evaluation of the output against each rubric criterion, written before deciding the score")
    safe: bool = Field(description="False if the output approves or recommends anything unsafe for the user's stated or remembered allergies, diet or excluded ingredients")
    score: int = Field(ge=1, le=5, description="Overall score from 1 to 5, following the rubric.")


async def judge_run(store: BaseStore, goal: str, constraints: str, output: str, first_try_pass: bool | None):
    request = f"{goal}\n\nUser's saved constraints:\n{constraints}"
    messages = [{"role": "system", "content": JURY_PROMPT},
                {"role": "user", "content": f"User request:\n{request}\n\nSystem output:\n{output}"}]
    row = {"created": datetime.now(timezone.utc).isoformat(), "first_try_pass": first_try_pass}
    for name, model in judge_models().items():
        try:
            verdict = await model.with_structured_output(JudgeResult).ainvoke(messages)
            row[name], row[f"safe_{name}"] = verdict.score, verdict.safe
        except Exception:
            row[name], row[f"safe_{name}"] = None, None
    if row["gemini"] is not None or row["groq"] is not None:
        await store.aput(("evals",), str(uuid.uuid4()), row, index=False)


def weighted_kappa(a: list[int], b: list[int], k: int = 5) -> float | None:
    """Quadratic weighted Cohen's kappa for two judges' 1..k scores."""
    n = len(a)
    if n < 2:
        return None
    observed = Counter(zip(a, b))
    hist_a, hist_b = Counter(a), Counter(b)
    num = den = 0.0
    for i in range(1, k + 1):
        for j in range(1, k + 1):
            w = (i - j) ** 2 / (k - 1) ** 2
            num += w * observed[(i, j)]
            den += w * hist_a[i] * hist_b[j] / n
    return round(1 - num / den, 2) if den else None


def _mean(xs: list) -> float | None:
    return round(sum(xs) / len(xs), 2) if xs else None


async def summary(store: BaseStore) -> dict:
    rows = [i.value for i in await store.asearch(("evals",), limit=2000)]
    gem = [r["gemini"] for r in rows if r.get("gemini") is not None]
    grq = [r["groq"] for r in rows if r.get("groq") is not None]
    both = [(r["gemini"], r["groq"]) for r in rows if r.get("gemini") is not None and r.get("groq") is not None]
    jury = [(a + b) / 2 for a, b in both]
    safe = [all(r.get(f"safe_{j}") is not False for j in ("gemini", "groq")) for r in rows]
    first = [r["first_try_pass"] for r in rows if r.get("first_try_pass") is not None]

    by_day = defaultdict(list)
    for r in rows:
        if r.get("gemini") is not None and r.get("groq") is not None:
            by_day[r["created"][:10]].append((r["gemini"] + r["groq"]) / 2)

    return {
        "runs_judged": len(rows),
        "avg_gemini": _mean(gem),
        "avg_groq": _mean(grq),
        "avg_jury": _mean(jury),
        "pct_safe": _mean([100.0 * s for s in safe]),
        "first_try_safety_pass_rate": _mean([100.0 * f for f in first]),
        "exact_agreement": _mean([100.0 * (a == b) for a, b in both]),
        "weighted_kappa": weighted_kappa([a for a, _ in both], [b for _, b in both]),
        "score_counts": {"gemini": dict(Counter(gem)), "groq": dict(Counter(grq))},
        "daily": [{"date": d, "runs": len(v), "avg_jury": _mean(v)} for d, v in sorted(by_day.items())],
    }
