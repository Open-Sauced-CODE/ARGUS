"""
ARGUS Phase 7 - what "auto-apply" does.

    export_change(outcome, exports_dir) -> {"applied": True, "mode": "export", "plan": path, "rollback": path}

ARGUS holds read-only cloud credentials by design (privacy/iam_guard.py refuses to run with write access), so the
agent itself never calls a write API. An auto-applied change is therefore delivered as two files written atomically
to the exports folder, ready for the customer's own deployment path (CI, Terraform, or an operator with write access):

    <finding>-<patch_sha>.apply.json     the compiled plan: Terraform attribute changes and boto3 calls, in order
    <finding>-<patch_sha>.rollback.json  the inverse plan and inverse Patch-IR, kept for the rollback path

Both carry the TrustRecord id, so every applied change traces back to the decision that allowed it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict


def _safe(text: Any) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(text or "finding"))[:80]


def _write(path: Path, payload: Dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str), encoding="utf-8")
    tmp.replace(path)


def export_change(outcome: Dict[str, Any], exports_dir: Path) -> Dict[str, Any]:
    compiled = outcome.get("compiled") or {}
    exports_dir = Path(exports_dir)
    exports_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{_safe(outcome.get('finding_id'))}-{_safe(compiled.get('patch_sha'))}"
    plan, rollback = exports_dir / f"{stem}.apply.json", exports_dir / f"{stem}.rollback.json"
    common = {"finding_id": outcome.get("finding_id"), "rule_id": outcome.get("rule_id"),
              "trust_record_id": outcome.get("trust_record_id"), "resource_id": compiled.get("resource_id")}
    _write(plan, {**common, "terraform": compiled.get("terraform"), "boto3": compiled.get("boto3"),
                  "notes": compiled.get("notes")})
    _write(rollback, {**common, "boto3": compiled.get("rollback_boto3"), "inverse_patch": compiled.get("inverse_patch"),
                      "inverse_exact": compiled.get("inverse_exact")})
    return {"applied": True, "mode": "export", "plan": str(plan), "rollback": str(rollback)}
