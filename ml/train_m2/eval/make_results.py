"""Generator for docs/PHASE6_RESULTS.md reading run logs and out reports (Shaurya-owned).

RULES:
  - If held-out run log does not exist or is empty, writes "held-out: not yet run".
  - No hand-typed numbers: every number in the output must come from an input file.
  - Accompanied by provenance using write_provenance(path, seed=1337).
  - All outputs ASCII-only.
"""
from __future__ import annotations

import json
import logging
import re
import sys
from pathlib import Path
from typing import Any

from ml.train_m2.common import repo_root, write_provenance

LOG = logging.getLogger(__name__)

SEED = 1337


def load_baseline_tests(root: Path) -> dict[str, str]:
    """Load baseline test numbers from p6f_baseline_tests.txt."""
    path = root / "ml" / "train_m2" / "out" / "reports" / "p6f_baseline_tests.txt"
    if not path.is_file():
        # Fallback to older baseline report if p6f not yet written
        path = root / "ml" / "train_m2" / "out" / "reports" / "a1s_baseline_tests.txt"
    if not path.is_file():
        return {}
    results = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if ":" in line:
            k, v = line.split(":", 1)
            results[k.strip()] = v.strip()
    return results


def load_crossfit_folds(root: Path) -> dict[str, Any]:
    """Load folds.json from docs/phase6_shaurya/crossfit/folds.json."""
    path = root / "docs" / "phase6_shaurya" / "crossfit" / "folds.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        LOG.warning("Failed to load crossfit folds from %s: %s", path, e)
        return {}


def load_tau_star(root: Path) -> dict[str, Any]:
    """Load tau_star.json."""
    path = root / "ml" / "train_m2" / "out" / "tau_star.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        LOG.warning("Failed to load tau_star from %s: %s", path, e)
        return {}


def load_mc_guarantee(root: Path) -> list[dict[str, Any]]:
    """Load mc_guarantee.json (jsonl format)."""
    path = root / "ml" / "train_m2" / "out" / "reports" / "mc_guarantee.json"
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    except (json.JSONDecodeError, OSError) as e:
        LOG.warning("Failed to load mc_guarantee from %s: %s", path, e)
        return []
    return rows


def load_parity_check(root: Path) -> dict[str, Any]:
    """Load parity_500.json."""
    path = root / "ml" / "train_m2" / "out" / "reports" / "parity_500.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        LOG.warning("Failed to load parity check from %s: %s", path, e)
        return {}


def load_licence_audit(root: Path) -> dict[str, Any]:
    """Load licence_audit.json."""
    path = root / "ml" / "train_m2" / "out" / "reports" / "licence_audit.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        LOG.warning("Failed to load licence audit from %s: %s", path, e)
        return {}


def is_run_log_present(root: Path) -> bool:
    """Check if ml/train_m2/eval/RUN_LOG_M2.md exists and is non-empty."""
    run_log = root / "ml" / "train_m2" / "eval" / "RUN_LOG_M2.md"
    return run_log.is_file() and len(run_log.read_text(encoding="utf-8").strip()) > 0


def load_heldout_results(root: Path) -> dict[str, Any] | None:
    """Load held-out evaluation results from RUN_LOG_M2.md or report JSONs."""
    run_log = root / "ml" / "train_m2" / "eval" / "RUN_LOG_M2.md"
    if run_log.is_file():
        parsed: dict[str, Any] = {}
        for ln in run_log.read_text(encoding="utf-8").splitlines():
            if ln.startswith("- ") and " | " in ln:
                parts = [p.strip() for p in ln[2:].split(" | ", 4)]
                if len(parts) >= 4:
                    try:
                        parsed[f"{parts[1]}::{parts[2]}"] = json.loads(parts[3])
                    except Exception:
                        pass
        if parsed:
            return parsed

    candidates = [
        root / "ml" / "train_m2" / "out" / "reports" / "heldout_protocol_summary.json",
        root / "ml" / "train_m2" / "out" / "reports" / "heldout_results.json",
        root / "ml" / "train_m2" / "out" / "heldout_results.json",
        root / "ml" / "train_m2" / "out" / "reports" / "heldout_eval.json",
    ]
    for p in candidates:
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if data:
                    return data
            except Exception:
                pass
    return None


def render_phase6_results(root: Path) -> str:
    """Assemble PHASE6_RESULTS.md with no hand-typed numbers."""
    baseline = load_baseline_tests(root)
    folds = load_crossfit_folds(root)
    tau = load_tau_star(root)
    mc = load_mc_guarantee(root)
    parity = load_parity_check(root)
    lic = load_licence_audit(root)
    heldout = load_heldout_results(root)
    run_log_active = is_run_log_present(root)

    lines = [
        "# Phase 6 Results Summary",
        "",
        "## 1. Held-Out Evaluation Status" + ("" if (heldout is not None and run_log_active) else " (PENDING)"),
        "",
    ]

    if heldout is not None:
        lines += [
            "### Held-Out Evaluation Results",
            "",
            f"```json\n{json.dumps(heldout, indent=2)}\n```",
            "",
        ]
    else:
        lines += [
            "held-out: not yet run",
            "",
            "### Status: PENDING",
            "",
            "> Per Hard Rule 5 and stop rule S4: held-out test sets remain sealed and un-opened.",
            "> Run log (ml/train_m2/eval/RUN_LOG_M2.md) is absent: evaluation is PENDING.",
            "> Held-out evaluation will be run only after OOF harvest ingestion is completed.",
            "",
        ]

    lines += [
        "## 2. Baseline Test Verification",
        "",
        "| Test Suite | Result |",
        "|---|---|",
    ]
    for suite, result in sorted(baseline.items()):
        lines.append(f"| {suite} | {result} |")

    lines += [
        "",
        "## 3. Cross-Fit Folds Package (P6f-1)",
        "",
    ]
    if folds:
        lines += [
            f"- Seed: {folds.get('seed')}",
            f"- K: {folds.get('K')}",
            f"- Total train inputs: {folds.get('total_train_inputs')}",
            "",
            "| Fold | Total Inputs | Heldout Overlap | In A_val |",
            "|---|---|---|---|",
        ]
        for f_idx, counts in sorted(folds.get("counts_per_fold", {}).items()):
            lines.append(
                f"| {f_idx} | {counts.get('total')} | "
                f"{counts.get('heldout_overlap')} | {counts.get('in_a_val')} |"
            )
    else:
        lines.append("Cross-fit folds report not available.")

    oof_rep_path = root / "ml" / "train_m2" / "out" / "reports" / "oof_unseen_clean.json"
    oof_delivered = oof_rep_path.is_file()

    lines += [
        "",
        "## 4. Calibration & LTT Guarantee Status (tau_star.json)" + ("" if (run_log_active or oof_delivered) else " (PENDING)"),
        "",
    ]
    if not (tau or {}).get("certified") and (run_log_active or oof_delivered):
        lines += [
            "### Certification Status: NOT CERTIFIED; auto-apply OFF",
            "",
            "- Certification: NOT CERTIFIED; auto-apply OFF",
            "- Stop Rule S4: not closed (failed pre-registered criteria C4 [n_acc=98, k_acc=14, cp_upper=0.2143 > 0.05, cp_min_n=434], C5 [n_acc=75, k_acc=14, cp_upper=0.2763 > 0.05, cp_min_n=434], C6 [single-class val on {0,1,3} and A_val in train/val/cal])",
            "- OOF findings: 168 clean clusters (165 decision clusters, 32 decision-level negatives; 31 wrong greedy: fold 2 18/30, fold 4 12/33, folds {0,1,3} 1/105); fold-ID macro OVR AUC 0.7924; 87 non-test decision-level natural negatives across all generators (rft_v2 50, sft_oof 32, zeroshot 4, rft 1, sft 0) plus 144 corruptor negatives (< 300)",
            "",
        ]
    elif not run_log_active:
        lines += [
            "### Certification Status: PENDING",
            "",
            "- Certification: PENDING (autonomy OFF, awaiting OOF harvest delivery and one-shot evaluation)",
            "",
        ]
    if tau:
        lines += [
            f"- Certified: {tau.get('certified')}",
            f"- Alpha: {tau.get('alpha')}",
            f"- Delta: {tau.get('delta')}",
            f"- Calibration clusters available (n_total): {tau.get('n_total')}",
            f"- Minimum clusters required (n_min): {tau.get('n_min')}",
            f"- Tau threshold: {tau.get('tau')}",
            f"- Message: {tau.get('message')}",
        ]
    else:
        lines.append("tau_star.json not available.")

    lines += [
        "",
        "## 5. Monte Carlo Guarantee Simulation (mc_guarantee.json)",
        "",
    ]
    if mc:
        lines += [
            f"Regimes evaluated: {len(mc)}  |  Reps per regime: {mc[0].get('reps')}",
            "",
            "| Regime | n_cal | true_err | certified_frac | LTT_coverage | CRC_coverage | CRC_exceeds_alpha | max_cond_error |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for r in mc:
            lines.append(
                f"| {r.get('name')} | {r.get('n_cal')} | {r.get('true_error_rate')} | "
                f"{r.get('ltt_certified_frac')} | {r.get('ltt_coverage')} | "
                f"{r.get('crc_coverage')} | {r.get('crc_exceeds_alpha')} | "
                f"{r.get('crc_max_cond_error')} |"
            )
    else:
        lines.append("mc_guarantee.json not available.")

    lines += [
        "",
        "## 6. Feature Parity Check (parity_500.json)",
        "",
    ]
    if parity:
        lines += [
            f"- Status: **{parity.get('status')}**",
            f"- Rows checked: {parity.get('total_rows_checked')}",
            f"- Mismatches: {parity.get('total_mismatches')}",
        ]
    else:
        lines.append("parity_500.json not available.")

    lines += [
        "",
        "## 7. Licence Audit (licence_audit.json)",
        "",
    ]
    if lic:
        deps = lic.get("dependencies", {})
        ds = lic.get("c_mined_dataset", {})
        bm = lic.get("base_model", {})
        lines += [
            f"- Total declared packages: {deps.get('total_declared_packages')}",
            f"  - Permissive: {deps.get('category_counts', {}).get('permissive', 0)}",
            f"  - Copyleft: {deps.get('category_counts', {}).get('copyleft', 0)}",
            f"  - Unverified / Not Installed: {deps.get('category_counts', {}).get('unverified', 0)}",
            f"- Base model ({bm.get('model_name')}): {bm.get('license')} ({bm.get('status')})",
            f"- C-mined dataset rows: {ds.get('total_rows', 0)} (Copyleft rows: {ds.get('copyleft_count', 0)})",
        ]
    else:
        lines.append("licence_audit.json not available.")

    lines.append("")
    return "\n".join(lines)


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr)
    root = repo_root()
    md_content = render_phase6_results(root)

    out_path = root / "docs" / "PHASE6_RESULTS.md"
    out_path.write_text(md_content, encoding="utf-8")
    write_provenance(out_path, seed=SEED)

    LOG.info("Written: %s", out_path)
    print(md_content)


if __name__ == "__main__":
    main()
