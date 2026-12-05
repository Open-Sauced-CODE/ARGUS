"""Unit tests for ml/train_m2/eval/run_protocol_m2.py (P6-FINISH Stage 2)."""
from __future__ import annotations

import builtins
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from ml.train_m2.common import repo_root
from ml.train_m2.eval import run_protocol_m2 as RP
from ml.train_m2.risk import ltt


def test_evaluate_sft_gate_only_uninformative_pass_and_fail():
    # 1. Uninformative: n_accepted = 15 < 59, 0 errors
    keys_15 = {f"k_{i}" for i in range(15)}
    rows_15 = [
        {"input_key": f"k_{i}", "sample_idx": 0, "gate_pass": True, "outcome": "fixed", "oracle_class": "minimal_correct"}
        for i in range(15)
    ]
    res_15 = RP.evaluate_sft_gate_only(rows_15, keys_15)
    assert res_15["n_decisions"] == 15
    assert res_15["strict_errors"] == 0
    assert res_15["harmful_errors"] == 0
    assert res_15["auto_apply_rate"] == 1.0
    assert res_15["ucb_strict"] == pytest.approx(ltt.cp_upper(0, 15, 0.05))
    assert res_15["b4_verdict"] == "uninformative"
    assert res_15["b5_verdict"] == "FAIL"

    # 2. PASS: n_accepted = 60 >= 59, 0 errors -> ucb_strict <= 0.05
    keys_60 = {f"k_{i}" for i in range(60)}
    rows_60 = [
        {"input_key": f"k_{i}", "sample_idx": 0, "gate_pass": True, "outcome": "fixed", "oracle_class": "minimal_correct"}
        for i in range(60)
    ]
    res_pass = RP.evaluate_sft_gate_only(rows_60, keys_60, in_sample=True)
    assert res_pass["b4_verdict"] == "PASS"
    assert res_pass["b5_verdict"] == "PASS"
    assert res_pass["in_sample"] is True
    assert "in-sample" in res_pass["in_sample_note"]

    # 3. FAIL: 2 errors in 60 (1 valid_not_minimal = strict only, 1 wrong = strict + harmful)
    rows_fail = list(rows_60)
    rows_fail[0] = {"input_key": "k_0", "sample_idx": 0, "gate_pass": True, "outcome": "fixed", "oracle_class": "valid_not_minimal"}
    rows_fail[1] = {"input_key": "k_1", "sample_idx": 0, "gate_pass": True, "outcome": "fixed", "oracle_class": "wrong"}
    res_fail = RP.evaluate_sft_gate_only(rows_fail, keys_60)
    assert res_fail["strict_errors"] == 2
    assert res_fail["harmful_errors"] == 1
    assert res_fail["realized_error_rate"] == pytest.approx(2 / 60)
    assert res_fail["ucb_strict"] == pytest.approx(ltt.cp_upper(2, 60, 0.05))
    assert res_fail["ucb_harmful"] == pytest.approx(ltt.cp_upper(1, 60, 0.05))
    assert res_fail["b4_verdict"] == "FAIL"
    assert res_fail["b5_verdict"] == "FAIL"


def test_evaluate_v2_absent_insufficient_evidence_and_perfect_discrimination(monkeypatch):
    # 1. Artifact absent
    res_abs = RP.evaluate_v2_per_generator(None, None, None, {}, 0.5, {"k1"})
    assert res_abs["status"] == "NOT RUN: artifact absent"
    assert res_abs["b2_verdict"] == "NOT RUN"

    # Mock T.predict to return X["p"] directly
    monkeypatch.setattr(RP.T, "predict", lambda art, X: X["p"].to_numpy(dtype=float))

    # 2. Insufficient evidence (< 5 negative clusters)
    keys_ins = {f"k_{i}" for i in range(10)}
    X_ins = pd.DataFrame({"p": [0.95] * 7 + [0.10] * 3})
    meta_ins = pd.DataFrame(
        [
            {"input_key": f"k_{i}", "sample_idx": 0, "rule_id": "r1", "y": 1 if i < 7 else 0}
            for i in range(10)
        ]
    )
    res_ins = RP.evaluate_v2_per_generator({"dummy": True}, X_ins, meta_ins, {"r1": 0.5}, 0.5, keys_ins, reps=50)
    assert res_ins["n_negative_clusters"] == 3
    assert res_ins["b2_verdict"] == "insufficient evidence"
    assert res_ins["b3_verdict"] == "insufficient evidence"
    assert res_ins["autonomy"] == "OFF (no certified threshold)"

    # 3. >= 5 negative clusters, perfect ranking, well-calibrated (AUROC=1.0, ECE=0.0)
    keys_20 = {f"k_{i}" for i in range(20)}
    X_ok = pd.DataFrame({"p": [0.99] * 14 + [0.01] * 6})
    meta_ok = pd.DataFrame(
        [
            {"input_key": f"k_{i}", "sample_idx": 0, "rule_id": "r1", "y": 1 if i < 14 else 0}
            for i in range(20)
        ]
    )
    res_ok = RP.evaluate_v2_per_generator({"dummy": True}, X_ok, meta_ok, {"r1": 0.7}, 0.7, keys_20, reps=100)
    assert res_ok["n_negative_clusters"] == 6
    assert res_ok["auroc"] == pytest.approx(1.0)
    assert res_ok["ece"] == pytest.approx(0.01)
    assert res_ok["b2_verdict"] == "PASS"
    assert res_ok["b3_verdict"] == "PASS"


def test_evaluate_pooled_baseline_labels_confounded_and_autonomy_off(monkeypatch):
    monkeypatch.setattr(RP.T, "predict", lambda art, X: X["p"].to_numpy(dtype=float))
    X = pd.DataFrame({"p": [0.9, 0.2, 0.8, 0.3]})
    meta = pd.DataFrame(
        [
            {"input_key": "k1", "sample_idx": 0, "y": 1},
            {"input_key": "k2", "sample_idx": 0, "y": 0},
            {"input_key": "k3", "sample_idx": 0, "y": 1},
            {"input_key": "k4", "sample_idx": 0, "y": 0},
        ]
    )
    res = RP.evaluate_pooled_baseline({"dummy": True}, X, meta, {"k1", "k2", "k3", "k4"}, tau=None, reps=50)
    assert res["note"] == "confounded baseline, no claim"
    assert res["autonomy"] == "OFF (no certified threshold)"
    assert res["auroc"] == pytest.approx(1.0)

    res_empty = RP.evaluate_pooled_baseline({"dummy": True}, X, meta, set(), tau=None, reps=50)
    assert res_empty["n_decisions"] == 0
    assert res_empty["note"] == "confounded baseline, no claim"
    assert res_empty["autonomy"] == "OFF (no certified threshold)"


def test_run_protocol_refuses_unregistered_pair(tmp_path: Path):
    with pytest.raises(ValueError, match="Refusing unregistered protocol pair"):
        RP.run_protocol(
            root=repo_root(),
            pairs=[("unknown_model", "heldout_unseen92")],
            log_path=tmp_path / "log.md",
            prereg_path=repo_root() / "ml" / "train_m2" / "PREREG_M2.md",
            require_preflight=False,
        )


def test_run_protocol_never_opens_heldout_files_when_keys_empty(tmp_path: Path, monkeypatch):
    """When heldout_keys_override is empty, run_protocol must never open any held_out file."""
    root = repo_root()
    if not (root / "ml" / "train_m2" / "out" / "labels" / "harvest" / "sft.jsonl").is_file():
        pytest.skip("gitignored harvest labels not present in checkout")

    real_open = builtins.open
    opened: list[str] = []

    def tracking_open(file: Any, *args: Any, **kwargs: Any):
        s = str(file).replace("\\", "/")
        opened.append(s)
        if "/held_out/" in s:
            raise AssertionError(f"Attempted to open held-out file: {s}")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", tracking_open)
    prereg = tmp_path / "PREREG.md"
    prereg.write_text("# prereg\n", encoding="utf-8")
    res = RP.run_protocol(
        root=root,
        pairs=[("sft_gate_only", "heldout_unseen92")],
        log_path=tmp_path / "log.md",
        prereg_path=prereg,
        require_preflight=False,
        heldout_keys_override=set(),
    )
    assert ("sft_gate_only", "heldout_unseen92") in res
    assert res[("sft_gate_only", "heldout_unseen92")]["n_decisions"] == 0
    assert not any("/held_out/" in p for p in opened)


def test_run_protocol_multi_pair_and_resume_unlogged(tmp_path: Path):
    """Multi-pair run_protocol logs each pair once, and resume_unlogged skips logged pairs."""
    root = repo_root()
    if not (root / "ml" / "train_m2" / "out" / "labels" / "harvest" / "sft.jsonl").is_file():
        pytest.skip("gitignored harvest labels not present in checkout")

    log_path = tmp_path / "RUN_LOG.md"
    prereg = tmp_path / "PREREG.md"
    prereg.write_text("# prereg\n", encoding="utf-8")

    # First run logs pair 1
    res1 = RP.run_protocol(
        root=root,
        pairs=[("sft_gate_only", "heldout_unseen92")],
        log_path=log_path,
        prereg_path=prereg,
        require_preflight=False,
        heldout_keys_override=set(),
    )
    assert len(res1) == 1

    # Second run with resume_unlogged=True skips pair 1 and logs pair 2
    res2 = RP.run_protocol(
        root=root,
        pairs=[("sft_gate_only", "heldout_unseen92"), ("sft_gate_only", "heldout_all132")],
        log_path=log_path,
        prereg_path=prereg,
        require_preflight=False,
        resume_unlogged=True,
        heldout_keys_override=set(),
    )
    assert ("sft_gate_only", "heldout_unseen92") not in res2
    assert ("sft_gate_only", "heldout_all132") in res2
    lines = [ln for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.startswith("- ")]
    assert len(lines) == 2

