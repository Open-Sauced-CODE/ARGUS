"""
ARGUS Phase 7 - T2, the optional remote model tier.   OFF unless a deployer explicitly opts in.

    enabled(env=None)                     -> bool
    generate(sanitized_record, *, n=1, env=None, transport=None) -> list[Patch-IR dict]

T2 runs only after every T1 candidate failed the verification gate, and only when ARGUS_T2_ENABLED is exactly
"true" (case-insensitive). Any other value, including unset, "1" or "yes", keeps it off: opting in to sending data
off the machine must be deliberate. When T2 is off, generate() raises T2Disabled before it builds a request, so no
socket is ever opened (tests assert this).

What leaves the machine: only the airlock output (projected, tokenized, scrubbed record) inside the same prompt the
local model sees. Real identifiers stay in the vault. The caller marks the privacy receipt leaked_to_network=True.

Endpoint: any OpenAI-compatible /chat/completions URL in ARGUS_T2_URL, model in ARGUS_T2_MODEL, bearer token in
ARGUS_T2_API_KEY. Replies are parsed as Patch-IR and schema-checked; anything else is dropped.
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List, Mapping, Optional

FLAG = "ARGUS_T2_ENABLED"
URL = "ARGUS_T2_URL"
MODEL = "ARGUS_T2_MODEL"
KEY = "ARGUS_T2_API_KEY"
TIMEOUT_S = 60

Transport = Callable[[str, Dict[str, str], bytes, int], bytes]


class T2Disabled(RuntimeError):
    """T2 was called while the opt-in flag is off."""


class T2Misconfigured(RuntimeError):
    """T2 is on but has no endpoint or model."""


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return str(env.get(FLAG, "")).strip().lower() == "true"


def _urllib_transport(url: str, headers: Dict[str, str], body: bytes, timeout: int) -> bytes:
    import urllib.request
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - URL is deployer configuration
        return resp.read()


def _parse(content: str) -> Optional[Dict[str, Any]]:
    from ml.mutation_engine.labeler import schema_errors
    try:
        data = json.loads(content)
    except (TypeError, ValueError):
        return None
    return None if schema_errors(data) else data


def generate(sanitized_record: Dict[str, Any], *, n: int = 1, env: Optional[Mapping[str, str]] = None,
             transport: Optional[Transport] = None) -> List[Dict[str, Any]]:
    env = os.environ if env is None else env
    if not enabled(env):
        raise T2Disabled(f"T2 is off: set {FLAG}=true to allow sending the sanitized record to a remote model")
    url, model = env.get(URL), env.get(MODEL)
    if not url or not model:
        raise T2Misconfigured(f"T2 is on but {URL} or {MODEL} is not set")
    from ml.train_m1.prompt import chat_messages, load_schema

    headers = {"Content-Type": "application/json"}
    if env.get(KEY):
        headers["Authorization"] = "Bearer " + str(env[KEY])
    send = transport or _urllib_transport
    out: List[Dict[str, Any]] = []
    for i in range(max(1, int(n))):
        body = json.dumps({"model": model, "messages": chat_messages(sanitized_record), "temperature": 0.0 if i == 0 else 0.7,
                           "response_format": {"type": "json_schema", "json_schema": {"name": "patch_ir", "schema": load_schema()}}})
        try:
            raw = send(url, headers, body.encode("utf-8"), TIMEOUT_S)
            reply = json.loads(raw.decode("utf-8"))
            content = reply["choices"][0]["message"]["content"]
        except Exception:
            continue
        patch = _parse(content)
        if patch is not None:
            out.append(patch)
    return out
