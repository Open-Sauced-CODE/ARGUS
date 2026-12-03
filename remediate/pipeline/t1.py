"""
ARGUS Phase 7 - T1 sampling under the Phase 5/6 harvest contract (profile A), so M2's features mean what they meant
at training time.

    sample_profile_a(sanitized_record, model, *, n=8, host=None, chat=None) -> list[row]

row = {"sample_idx", "generator", "content", "tokens", "error", "patch"}   (patch = parsed, schema-valid Patch-IR or None)

Contract (handoff section 6, CONTRACT_HARVEST.md): sample 0 greedy (temperature 0, seed 0); samples 1-7 temperature
0.7 with seed = sample index; top_p not sent; logprobs with top-5 alternatives; num_predict 1024; the Patch-IR JSON
schema as the output format; the same system prompt and user message as Phase 5. The Modelfile of argus-m1-sft carries
presence_penalty 1.5, top_k 20, top_p 0.95. Any change here invalidates the M2 calibration.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

N_SAMPLES = 8
TOP_LOGPROBS = 5
NUM_PREDICT = 1024
GENERATOR_BY_MODEL = {"argus-m1-sft": "sft", "argus-m1-rft": "rft", "argus-m1-rft-v2": "rft_v2"}


def generator_for(model: Optional[str]) -> str:
    base = str(model or "").split(":", 1)[0]
    return GENERATOR_BY_MODEL.get(base, "sft" if "sft" in base else ("rft" if "rft" in base else "unknown"))


def parse_patch(content: Optional[str]) -> Optional[Dict[str, Any]]:
    from ml.mutation_engine.labeler import schema_errors
    try:
        data = json.loads(content or "")
    except (TypeError, ValueError):
        return None
    return None if schema_errors(data) else data


def sample_profile_a(sanitized_record: Dict[str, Any], model: str, *, n: int = N_SAMPLES, host: Optional[str] = None,
                     chat: Optional[Callable[..., Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    from ml.train_m2.harvest.profiles import sample_params

    if chat is None:
        from ml.train_m2.harvest.client import DEFAULT_HOST, LogprobsUnavailable, chat_once_v2
    else:
        chat_once_v2, DEFAULT_HOST = chat, "http://127.0.0.1:11434"

        class LogprobsUnavailable(Exception):  # type: ignore[no-redef]
            pass

    gen = generator_for(model)
    rows: List[Dict[str, Any]] = []
    for i in range(max(1, min(int(n), N_SAMPLES))):
        sp = sample_params("A", i)
        try:
            reply = chat_once_v2(model, sanitized_record, temperature=sp.temperature, top_p=sp.top_p, seed=sp.seed,
                                 host=host or DEFAULT_HOST, num_predict=NUM_PREDICT, top_logprobs=TOP_LOGPROBS)
        except LogprobsUnavailable as exc:
            reply = {"content": "", "tokens": [], "error": f"logprobs_unavailable: {str(exc)[:120]}"}
        content = reply.get("content") or ""
        rows.append({"sample_idx": i, "generator": gen, "content": content, "tokens": reply.get("tokens") or None,
                     "error": reply.get("error"), "patch": parse_patch(content) if content else None})
    return rows
