"""Held-out evaluation protocol runner for ARGUS M2 (Shaurya-owned, plan section 11).

Executes the pre-registered held-out pairs strictly through run_once.py:
  - ("sft_gate_only", "heldout_unseen92")   [PRIMARY E-SFT]
  - ("sft_gate_only", "heldout_all132")     [SECONDARY E-SFT, in-sample]
  - ("rft_v2_m2_per_generator", "heldout_unseen92")  [E-v2, or NOT RUN if artifact absent]
  - ("pooled_p6a_baseline", "heldout_unseen92")      [E-pooled, confounded baseline]

Rules:
  - Never opens held-out files when target held-out key set is empty.
  - Refuses any (model, set) pair outside the fixed list unless allow_dry_run_pair=True.
  - Never prints held-out content (inputs, drafts, patches); metrics and counts only.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

_repo_root = str(Path(__file__).resolve().parents[3])
if _repo_root not in sys.path:
    sys.path.insert(0, _repo_root)

import joblib
import numpy as np
import pandas as pd

from ml.train_m2.common import jsonl_iter, repo_root, write_provenance
from ml.train_m2.eval import run_once as RO
from ml.train_m2.models import dataset as DS
from ml.train_m2.models import metrics as M
from ml.train_m2.models import train_m2 as T
from ml.train_m2.risk import ltt
from ml.train_m2.risk.decisions import select_decisions

LOG = logging.getLogger("run_protocol_m2")
SEED = 1337
RULE_OF_N_MIN = 59

ALLOWED_PAIRS: tuple[tuple[str, str], ...] = (
    ("sft_gate_only", "heldout_unseen92"),
    ("sft_gate_only", "heldout_all132"),
    ("rft_v2_m2_per_generator", "heldout_unseen92"),
    ("pooled_p6a_baseline", "heldout_unseen92"),
)

STRICT_POS = "minimal_correct"
STRICT_NEG = {"wrong", "valid_not_minimal"}
HARMFUL_NEG = {"wrong", "fixed_should_escalate"}


def load_info_by_key(root: Path, *, include_heldout: bool) -> dict[str, dict[str, str]]:
    """Load {input_key: {route, rule_id}} without opening held-out files unless include_heldout=True."""
    if include_heldout:
        return DS.load_routes_and_rules(root)
    from ml.mutation_engine.dataset_io import input_key

    out: dict[str, dict[str, str]] = {}
    for name in ("train.jsonl", "val.jsonl"):
        p = root / "ml" / "mutation_engine" / "dataset" / name
        if p.is_file():
            for ex in jsonl_iter(p):
                out.setdefault(
                    input_key(ex),
                    {
                        "route": (ex.get("meta") or {}).get("route"),
                        "rule_id": ex.get("rule_id") or ex["input"]["rule_id"],
                    },
                )
    return out


def load_rule_priors(
    label_rows: Iterable[Mapping[str, Any]],
    non_test_keys: set[str],
    info_by_key: Mapping[str, Mapping[str, str]],
) -> tuple[dict[str, float], float]:
    """Build (generator, rule_id) -> P(y=1) base-rate predictor from NON-TEST fix decisions only."""
    filtered = [
        r
        for r in label_rows
        if r.get("input_key") in non_test_keys
        and r.get("source") != "corruptor"
        and r.get("gate_pass") is True
        and r.get("outcome") == "fixed"
        and r.get("oracle_class") in ({STRICT_POS} | STRICT_NEG)
        and (info_by_key.get(r["input_key"], {}).get("route") == "fix")
    ]
    if not filtered:
        return {}, 0.5
    df = pd.DataFrame(
        [
            {
                "input_key": r["input_key"],
                "sample_idx": int(r["sample_idx"]),
                "rule_id": info_by_key[r["input_key"]]["rule_id"],
                "y": int(r["oracle_class"] == STRICT_POS),
            }
            for r in filtered
        ]
    )
    dec = select_decisions(df)
    global_rate = float(dec["y"].mean()) if len(dec) else 0.5
    by_rule = {str(rid): float(grp["y"].mean()) for rid, grp in dec.groupby("rule_id")}
    return by_rule, global_rate


def evaluate_sft_gate_only(
    label_rows: Iterable[Mapping[str, Any]],
    target_keys: set[str],
    info_by_key: Mapping[str, Mapping[str, str]] | None = None,
    *,
    in_sample: bool = False,
    alpha: float = 0.05,
    delta: float = 0.05,
) -> dict[str, Any]:
    """Evaluate gate-only SFT at decision level on target_keys."""
    candidates: list[dict[str, Any]] = []
    for r in label_rows:
        ik = r.get("input_key")
        if ik not in target_keys:
            continue
        if r.get("source") == "corruptor" or r.get("gate_pass") is not True or r.get("outcome") != "fixed":
            continue
        if info_by_key is not None:
            info = info_by_key.get(ik)
            if info is not None and info.get("route") != "fix":
                continue
        oc = r.get("oracle_class")
        if oc != STRICT_POS and oc not in STRICT_NEG and oc not in HARMFUL_NEG:
            continue
        candidates.append(
            {
                "input_key": ik,
                "sample_idx": int(r["sample_idx"]),
                "oracle_class": oc,
                "strict_err": int(oc != STRICT_POS),
                "harmful_err": int(oc in HARMFUL_NEG),
            }
        )

    dec = select_decisions(pd.DataFrame(candidates)) if candidates else pd.DataFrame()
    n_dec = int(len(dec))
    strict_err = int(dec["strict_err"].sum()) if n_dec else 0
    harmful_err = int(dec["harmful_err"].sum()) if n_dec else 0
    n_accepted = n_dec  # gate-only: every gate-passing fix decision is auto-applied

    realized_err = float(strict_err / n_dec) if n_dec else None
    realized_harmful = float(harmful_err / n_dec) if n_dec else None
    ucb_strict = float(ltt.cp_upper(strict_err, n_dec, delta)) if n_dec else 1.0
    ucb_harmful = float(ltt.cp_upper(harmful_err, n_dec, delta)) if n_dec else 1.0
    auto_apply_rate = float(n_accepted / n_dec) if n_dec else 0.0

    if n_accepted < RULE_OF_N_MIN:
        b4_verdict = "uninformative"
    elif realized_err is not None and realized_err <= alpha and ucb_strict <= alpha:
        b4_verdict = "PASS"
    else:
        b4_verdict = "FAIL"

    if b4_verdict == "PASS" and auto_apply_rate >= 0.50:
        b5_verdict = "PASS"
        b5_blocker = None
    else:
        b5_verdict = "FAIL"
        b5_blocker = f"B4={b4_verdict} (n_accepted={n_accepted}, ucb_strict={ucb_strict:.4f})"

    out: dict[str, Any] = {
        "n_target_clusters": int(len(target_keys)),
        "n_decisions": n_dec,
        "n_accepted": n_accepted,
        "strict_errors": strict_err,
        "harmful_errors": harmful_err,
        "realized_error_rate": realized_err,
        "realized_harmful_error_rate": realized_harmful,
        "ucb_strict": ucb_strict,
        "ucb_harmful": ucb_harmful,
        "auto_apply_rate": auto_apply_rate,
        "b4_verdict": b4_verdict,
        "b5_verdict": b5_verdict,
        "b5_blocker": b5_blocker,
        "in_sample": bool(in_sample),
    }
    if in_sample:
        out["in_sample_note"] = "includes seen clusters (in-sample; error rate understated)"
    return out


def evaluate_v2_per_generator(
    art: dict[str, Any] | None,
    X: pd.DataFrame | None,
    meta: pd.DataFrame | None,
    prior_by_rule: Mapping[str, float],
    global_prior: float,
    target_keys: set[str],
    *,
    tau: float | None = None,
    reps: int = 1000,
    seed: int = SEED,
) -> dict[str, Any]:
    """Evaluate saved per-generator rft_v2 M2 artifact on unseen target_keys."""
    if art is None or X is None or meta is None:
        return {
            "status": "NOT RUN: artifact absent",
            "b2_verdict": "NOT RUN",
            "b3_verdict": "NOT RUN",
            "autonomy": "OFF (no certified threshold)",
        }

    mask = meta["input_key"].isin(target_keys).to_numpy()
    if not mask.any():
        return {
            "n_clusters": 0,
            "n_negative_clusters": 0,
            "b2_verdict": "insufficient evidence",
            "b3_verdict": "insufficient evidence",
            "autonomy": "OFF (no certified threshold)" if tau is None else "ON",
        }

    X_sub = X.loc[mask].reset_index(drop=True)
    meta_sub = meta.loc[mask].reset_index(drop=True)
    scores_all = T.predict(art, X_sub)
    dec = select_decisions(meta_sub.assign(score=scores_all))

    scores = dec["score"].to_numpy(dtype=float)
    y = dec["y"].to_numpy(dtype=int)
    clusters = dec["input_key"].to_numpy()
    prior_scores = np.array([prior_by_rule.get(str(rid), global_prior) for rid in dec["rule_id"]], dtype=float)

    n_clusters = int(len(dec))
    n_neg = int((y == 0).sum())

    auc_pt, auc_lo, auc_hi = M.cluster_bootstrap(M.auroc, clusters, scores, y, reps=reps, seed=seed)
    ece_pt, ece_lo, ece_hi = M.cluster_bootstrap(M.ece, clusters, scores, y, reps=reps, seed=seed)
    bri_pt, bri_lo, bri_hi = M.cluster_bootstrap(M.brier, clusters, scores, y, reps=reps, seed=seed)
    prior_auc = float(M.auroc(prior_scores, y))
    diff_pt, diff_lo, diff_hi = M.cluster_bootstrap(
        lambda s, p, yy: M.auroc(s, yy) - M.auroc(p, yy),
        clusters,
        scores,
        prior_scores,
        y,
        reps=reps,
        seed=seed,
    )

    if n_neg < 5:
        b2_verdict = "insufficient evidence"
        b3_verdict = "insufficient evidence"
    else:
        b2_verdict = "PASS" if (not np.isnan(auc_lo) and auc_lo > 0.5 and not np.isnan(diff_lo) and diff_lo > 0.0) else "FAIL"
        b3_verdict = "PASS" if (not np.isnan(ece_hi) and ece_hi <= 0.05) else "FAIL"

    out: dict[str, Any] = {
        "n_clusters": n_clusters,
        "n_negative_clusters": n_neg,
        "auroc": float(auc_pt),
        "auroc_ci95": [float(auc_lo), float(auc_hi)],
        "ece": float(ece_pt),
        "ece_ci95": [float(ece_lo), float(ece_hi)],
        "brier": float(bri_pt),
        "brier_ci95": [float(bri_lo), float(bri_hi)],
        "prior_auroc": prior_auc,
        "auroc_diff_vs_prior": float(diff_pt),
        "auroc_diff_ci95": [float(diff_lo), float(diff_hi)],
        "b2_verdict": b2_verdict,
        "b3_verdict": b3_verdict,
        "tau": tau,
    }
    if tau is None:
        out["autonomy"] = "OFF (no certified threshold)"
    else:
        sel_risk = RO.evaluate_selected(scores, y, clusters, tau=tau, reps=reps)
        out["selective_risk"] = sel_risk
    return out


def evaluate_pooled_baseline(
    art: dict[str, Any],
    X: pd.DataFrame,
    meta: pd.DataFrame,
    target_keys: set[str],
    *,
    tau: float | None = None,
    reps: int = 1000,
    row_level: bool = False,
) -> dict[str, Any]:
    """Evaluate saved pooled P6a artifact on target_keys (confounded baseline, no claim)."""
    mask = meta["input_key"].isin(target_keys).to_numpy()
    if not mask.any():
        out_empty: dict[str, Any] = {
            "n_clusters": 0,
            "n_decisions": 0,
            "base_error_rate": None,
            "auroc": float("nan"),
            "ece": float("nan"),
            "brier": float("nan"),
            "tau": tau,
            "note": "confounded baseline, no claim",
            "detail": "0 reference-labeled unseen decisions",
        }
        if tau is None:
            out_empty["autonomy"] = "OFF (no certified threshold)"
        return out_empty
    X_sub = X.loc[mask].reset_index(drop=True)
    meta_sub = meta.loc[mask].reset_index(drop=True)
    scores_all = T.predict(art, X_sub)
    if row_level:
        y = meta_sub["y"].to_numpy(dtype=int)
        return {
            "n_rows": int(len(y)),
            "n_clusters": int(meta_sub["input_key"].nunique()),
            "auroc": float(M.auroc(scores_all, y)),
            "ece": float(M.ece(scores_all, y)),
            "brier": float(M.brier(scores_all, y)),
            "note": "confounded baseline, no claim",
        }
    dec = select_decisions(meta_sub.assign(score=scores_all))
    res = RO.evaluate_selected(
        dec["score"].to_numpy(dtype=float),
        dec["y"].to_numpy(dtype=int),
        dec["input_key"].to_numpy(),
        tau=tau,
        reps=reps,
    )
    res["note"] = "confounded baseline, no claim"
    return res


def _assert_allowed_pair(model_name: str, set_name: str, *, allow_dry_run_pair: bool = False) -> None:
    if not allow_dry_run_pair and (model_name, set_name) not in ALLOWED_PAIRS:
        raise ValueError(f"Refusing unregistered protocol pair ({model_name!r}, {set_name!r})")


def run_protocol(
    *,
    root: Path | None = None,
    pairs: Sequence[tuple[str, str]] = ALLOWED_PAIRS,
    log_path: Path | None = None,
    prereg_path: Path | None = None,
    require_preflight: bool | None = None,
    skip_test_suites_in_preflight: bool = False,
    allow_dry_run_pair: bool = False,
    v2_artifact_path: Path | None = None,
    heldout_keys_override: set[str] | None = None,
    resume_unlogged: bool = False,
    reps: int = 1000,
    seed: int = SEED,
) -> dict[tuple[str, str], dict[str, Any]]:
    """Run the fixed held-out protocol pairs through run_once.py."""
    root = Path(root) if root else repo_root()
    for m_name, s_name in pairs:
        _assert_allowed_pair(m_name, s_name, allow_dry_run_pair=allow_dry_run_pair)

    if heldout_keys_override is not None:
        heldout_all = set(heldout_keys_override)
    else:
        from ml.train_m2.labels.leakguard import load_key_sets
        ks = load_key_sets(root, strict=False)
        heldout_all = set(ks.held_out_union)

    include_heldout_files = bool(heldout_all)
    info_by_key = load_info_by_key(root, include_heldout=include_heldout_files)

    tau_path = root / "ml" / "train_m2" / "out" / "tau_star.json"
    tau_obj = json.loads(tau_path.read_text(encoding="utf-8")) if tau_path.is_file() else {}
    certified_tau = float(tau_obj["tau"]) if tau_obj.get("certified") and tau_obj.get("tau") is not None else None

    sft_labels = [
        r for r in jsonl_iter(root / "ml" / "train_m2" / "out" / "labels" / "harvest" / "sft.jsonl")
        if r.get("source") != "corruptor"
    ]
    sft_unseen = {r["input_key"] for r in sft_labels if r.get("generator_seen") is False} & heldout_all

    rft_v2_labels = [
        r for r in jsonl_iter(root / "ml" / "train_m2" / "out" / "labels" / "harvest" / "rft_v2.jsonl")
        if r.get("source") != "corruptor"
    ]
    rft_v2_unseen = {r["input_key"] for r in rft_v2_labels if r.get("generator_seen") is False} & heldout_all
    non_test_keys = set(info_by_key.keys()) - heldout_all

    v2_path = v2_artifact_path or (root / "ml" / "train_m2" / "out" / "rft_v2" / "m2.joblib")
    pooled_path = root / "ml" / "train_m2" / "out" / "m2" / "m2.joblib"

    effective_log = log_path or RO.LOG
    effective_prereg = prereg_path or RO.PREREG
    should_check_preflight = (
        require_preflight
        if require_preflight is not None
        else (effective_log == RO.LOG and effective_prereg == RO.PREREG)
    )
    if should_check_preflight and not resume_unlogged:
        from ml.train_m2.eval.preflight_heldout import PreflightError, require_preflight_pass
        try:
            require_preflight_pass(
                root=root,
                pairs=list(pairs),
                skip_test_suites=skip_test_suites_in_preflight,
            )
        except PreflightError as exc:
            raise RO.RunOnceError(f"Preflight held-out checks failed: {exc}") from exc

    ro_kwargs: dict[str, Any] = {
        "require_preflight": False,
        "root": root,
        "skip_test_suites_in_preflight": skip_test_suites_in_preflight,
    }
    if log_path is not None:
        ro_kwargs["log"] = log_path
    if prereg_path is not None:
        ro_kwargs["prereg"] = prereg_path

    results: dict[tuple[str, str], dict[str, Any]] = {}
    for m_name, s_name in pairs:
        if resume_unlogged and RO._previous(effective_log, m_name, s_name) > 0:
            LOG.info("Skipping already-logged pair (%s, %s)", m_name, s_name)
            continue
        if m_name == "sft_gate_only":
            t_keys = sft_unseen if s_name == "heldout_unseen92" else heldout_all
            is_in_sample = s_name == "heldout_all132"
            res = RO.run_once(
                m_name,
                s_name,
                lambda tk=t_keys, ins=is_in_sample: evaluate_sft_gate_only(
                    sft_labels, tk, info_by_key, in_sample=ins
                ),
                **ro_kwargs,
            )
        elif m_name == "rft_v2_m2_per_generator":
            def _eval_v2() -> dict[str, Any]:
                if not v2_path.is_file():
                    return evaluate_v2_per_generator(None, None, None, {}, 0.5, rft_v2_unseen, tau=certified_tau)
                art_v2 = joblib.load(v2_path)
                hv_v2 = {"rft_v2": DS.load_harvest(root, "rft_v2")}
                X_v2, meta_v2 = DS.build_frame(rft_v2_labels, hv_v2, info_by_key)
                prior_map, g_prior = load_rule_priors(rft_v2_labels, non_test_keys, info_by_key)
                return evaluate_v2_per_generator(
                    art_v2, X_v2, meta_v2, prior_map, g_prior, rft_v2_unseen,
                    tau=certified_tau, reps=reps, seed=seed,
                )

            res = RO.run_once(m_name, s_name, _eval_v2, **ro_kwargs)
        elif m_name == "pooled_p6a_baseline":
            def _eval_pooled() -> dict[str, Any]:
                art_p = joblib.load(pooled_path)
                hv_sft = {"sft": DS.load_harvest(root, "sft")}
                X_p, meta_p = DS.build_frame(sft_labels, hv_sft, info_by_key)
                return evaluate_pooled_baseline(
                    art_p, X_p, meta_p, sft_unseen, tau=certified_tau, reps=reps
                )

            res = RO.run_once(m_name, s_name, _eval_pooled, **ro_kwargs)
        else:
            raise ValueError(f"Unsupported pair ({m_name!r}, {s_name!r})")
        results[(m_name, s_name)] = res
    return results


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    p = argparse.ArgumentParser(description="Run ARGUS M2 held-out protocol (plan section 11)")
    p.add_argument("--skip-test-suites-in-preflight", action="store_true", default=False)
    p.add_argument("--resume-unlogged", action="store_true", default=False)
    p.add_argument("--reps", type=int, default=1000)
    p.add_argument("--seed", type=int, default=SEED)
    args = p.parse_args(argv)

    root = repo_root()
    res = run_protocol(
        root=root,
        pairs=ALLOWED_PAIRS,
        skip_test_suites_in_preflight=args.skip_test_suites_in_preflight,
        resume_unlogged=args.resume_unlogged,
        reps=args.reps,
        seed=args.seed,
    )
    out_summary = root / "ml" / "train_m2" / "out" / "reports" / "heldout_protocol_summary.json"
    out_summary.parent.mkdir(parents=True, exist_ok=True)
    serializable = {f"{k[0]}::{k[1]}": v for k, v in res.items()}
    out_summary.write_text(json.dumps(serializable, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_provenance(
        out_summary,
        inputs=[
            root / "ml" / "train_m2" / "out" / "tau_star.json",
            root / "ml" / "train_m2" / "out" / "m2" / "splits.json",
        ],
        seed=args.seed,
        argv=list(sys.argv),
    )
    print(json.dumps(serializable, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
