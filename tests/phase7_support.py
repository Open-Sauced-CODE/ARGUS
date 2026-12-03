"""Shared fixtures for the Phase 7 tests: the CloudGoat replay scan, a fake profile-A cohort, and a toy M2.

Nothing here touches the network, AWS or any held-out evaluation set. The toy M2 is a logistic model trained on
synthetic cohorts in the exact artifact format ml/train_m2/decide.py loads; it exists only to drive the certified
code path (the real m2.joblib is not shipped and autonomy stays OFF without it).
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
REPLAY = ROOT / "testbeds" / "cloudgoat" / "replay_iam_privesc_by_rollback.json"
GROUND_TRUTH = ROOT / "testbeds" / "cloudgoat" / "ground_truth_paths.json"

VERSIONING_FIX = {"op": "set_attr", "attr": "versioning_status", "value": "Enabled"}


# ------------------------------------------------------------------------------------------------ CloudGoat replay
def cloudgoat_replay_scan(*, use_opa: bool = False) -> Dict[str, Any]:
    """A scan_result shaped exactly like local_engine.scanners.aws_scanner.scan_aws_account's output.

    The findings come from the scanner's own Rego evaluation of the replayed resources (deterministic mirror by
    default, real OPA with use_opa=True), not from a hand-written list.
    """
    from local_engine.graph.inmemory_session import LocalCartographySession
    from local_engine.scanners.terraform_scanner import evaluate_rego_items

    data = json.loads(REPLAY.read_text(encoding="utf-8"))
    acct, region = data["account_id"], data["region"]
    items = [(dict(it["resource"]), dict(it["meta"])) for it in data["items"]]
    verdicts, opa_used, _opa_bin, _warn = evaluate_rego_items(items, use_opa=use_opa)
    raw: List[Dict[str, Any]] = []
    for (res, meta), (deny, warn) in zip(items, verdicts):
        for rule_id in sorted(deny | warn):
            raw.append({
                "finding_id": f"F-AWS-{len(raw) + 1:03d}", "rule_id": rule_id, "resource_id": meta["id"],
                "resource_name": meta["name"], "resource_type": res["resource_type"],
                "is_warning": rule_id in warn and rule_id not in deny, "source_file": meta["source_file"],
                "hcl_before": json.dumps(res, indent=2), "attributes": dict(res), "source": "live",
                "account_id": acct, "region": region, "resource_address": None,
            })
    resources = [{"node_id": meta["id"], "resource_type": res["resource_type"], "name": meta["name"],
                  "account_id": acct, "region": region, "source": "live"} for res, meta in items]
    return {"source_type": "aws", "target": f"aws://{acct}/{region}", "account_id": acct, "account_ids": [acct],
            "region": region, "regions": [region], "identity": f"arn:aws:sts::{acct}:assumed-role/argus-audit/replay",
            "watchlist_warnings": [], "scan_warnings": [], "opa_used": opa_used, "raw_findings": raw,
            "session": LocalCartographySession(**data["session"]), "resources": resources}


# ------------------------------------------------------------------------------------------------ M1 cohort
def cohort_rows(patch: Dict[str, Any], *, lp: float = -0.01, n: int = 8, generator: str = "sft",
                jitter: Optional[random.Random] = None) -> List[Dict[str, Any]]:
    """Eight profile-A rows for one patch, in the harvest client's token format ({"t","lp","top":[[tok, lp], ...]})."""
    content = json.dumps(patch)
    rows = []
    for i in range(n):
        x = lp + (jitter.uniform(-0.004, 0.004) if jitter else 0.0)
        toks = [{"t": ch, "lp": x, "top": [[ch, x], ["~", x - 3.0]]} for ch in content]
        rows.append({"sample_idx": i, "generator": generator, "content": content, "tokens": toks, "error": None,
                     "patch": json.loads(content)})
    return rows


# ------------------------------------------------------------------------------------------------ toy M2
def build_toy_m2(tmp: Path, *, rule_id: str, patch: Dict[str, Any], certified: bool = True, tau: float = 0.90,
                 splits_mismatch: bool = False) -> Path:
    """Write decision.json, m2.joblib (+ .sha256), splits.json and tau_star.json under `tmp`; return decision.json.

    Positives: confident cohorts (token log-probs near 0). Negatives: unsure cohorts (log-probs near -2).
    """
    import hashlib

    import joblib
    import pandas as pd

    from ml.train_m2.features import registry as R
    from ml.train_m2.features.compute import compute_features
    from ml.train_m2.models import zoo
    from ml.train_m2.splits import splits_hash, write_splits

    rng = random.Random(7)
    names = R.names()
    X, y = [], []
    for label, centre in ((1, -0.01), (0, -2.0)):
        for _ in range(40):
            rows = cohort_rows(patch, lp=centre + rng.uniform(-0.3, 0.3) * (0 if label else 1), jitter=rng)
            f = compute_features(rows[0], rows, {"rule_id": rule_id, "route": "fix"})
            X.append([f.get(n) for n in names])
            y.append(label)
    df = pd.DataFrame(X, columns=names, dtype=float)
    model = zoo.fit_logistic(df, y)
    splits = {"seed": 1, "fracs": {"train": 0.25, "val": 0.25, "cal": 0.25, "test": 0.25},
              "parts": {"train": ["k1"], "val": ["k2"], "cal": ["k3"], "test": ["k4"]},
              "family": {"k1": "f1", "k2": "f2", "k3": "f3", "k4": "f4"}}
    splits["sha256"] = splits_hash(splits)
    out = tmp / "m2"
    out.mkdir(parents=True, exist_ok=True)
    write_splits(out / "splits.json", splits)
    art = {"kind": "logistic", "model": model, "feature_names": names, "spec_hash": R.spec_hash(),
           "train_min": {n: float(df[n].min()) for n in names}, "train_max": {n: float(df[n].max()) for n in names},
           "calibrator": None, "splits_sha256": "0" * 64 if splits_mismatch else splits["sha256"]}
    joblib.dump(art, out / "m2.joblib")
    digest = hashlib.sha256((out / "m2.joblib").read_bytes()).hexdigest()
    (out / "m2.joblib.sha256").write_text(digest + "  m2.joblib\n", encoding="utf-8")
    tau_info = {"certified": certified, "tau": tau if certified else None, "feature_spec_hash": R.spec_hash(),
                "splits_sha256": splits["sha256"], "alpha": 0.05, "delta": 0.05}
    (tmp / "tau_star.json").write_text(json.dumps(tau_info), encoding="utf-8")
    cfg = {"alpha": 0.05, "delta": 0.05, "c_FA": 20.0, "c_esc": 1.0, "ood_missing_frac": 0.30, "ood_range_margin": 0.25,
           "model_path": str(out / "m2.joblib"), "tau_path": str(tmp / "tau_star.json"), "model_version": "m2-toy"}
    (tmp / "decision.json").write_text(json.dumps(cfg), encoding="utf-8")
    return tmp / "decision.json"
