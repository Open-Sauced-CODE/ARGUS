"""Unit tests for ml/train_m2/eval/preflight_heldout.py (P6h).

Verifies:
  - Each individual failing condition makes preflight exit non-zero / report failure
  - All-pass case succeeds (exit 0)
  - Preflight NEVER opens or reads any held-out file (verified via monkeypatched open)
  - run_once integration requires preflight pass
"""
from __future__ import annotations

import builtins
import hashlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from ml.train_m2.common import repo_root
from ml.train_m2.eval import draft_changelog_entry as DCE
from ml.train_m2.eval import preflight_heldout as PH
from ml.train_m2.eval import refresh_preflight_hashes as RPH
from ml.train_m2.eval import run_once as RO
from ml.train_m2.splits import splits_hash


def _make_splits(parts: dict[str, list[str]], seed: int = 1337) -> dict[str, Any]:
    fam = {k: "fam" for keys in parts.values() for k in keys}
    obj: dict[str, Any] = {
        "parts": parts,
        "family": fam,
        "seed": seed,
        "fracs": [0.6, 0.2, 0.2],
    }
    obj["sha256"] = splits_hash(obj)
    return obj


def _compute_artifact_map(root: Path) -> dict[str, dict[str, str]]:
    relpaths = {
        "m2.joblib": "ml/train_m2/out/m2/m2.joblib",
        "model_card.json": "ml/train_m2/out/m2/model_card.json",
        "splits.json": "ml/train_m2/out/m2/splits.json",
        "tau_star.json": "ml/train_m2/out/tau_star.json",
        "val_metrics.json": "ml/train_m2/out/m2/val_metrics.json",
    }
    return {
        key: {
            "path": rel,
            "sha256": hashlib.sha256((root / rel).read_bytes()).hexdigest().upper(),
        }
        for key, rel in relpaths.items()
    }


def _make_chain_payload(
    artifacts: dict[str, dict[str, str]],
    splits_sha: str,
    generation: int = 1,
    created_utc: str = "2026-11-23T09:59:35Z",
) -> dict[str, Any]:
    return {
        "artifacts": artifacts,
        "generation": generation,
        "history": [
            {
                "artifacts": artifacts,
                "created_utc": created_utc,
                "generation": generation,
                "splits_sha256": splits_sha,
            }
        ],
        "splits_sha256": splits_sha,
    }


@pytest.fixture
def clean_preflight_env(tmp_path: Path) -> dict[str, Any]:
    """Sets up a minimal valid synthetic repository tree for preflight testing."""
    root = tmp_path / "repo"
    root.mkdir()

    # 1. RUN_LOG_M2 absent by default
    eval_dir = root / "ml" / "train_m2" / "eval"
    eval_dir.mkdir(parents=True)

    # 2. Artifacts and PREFLIGHT_HASHES
    m2_out = root / "ml" / "train_m2" / "out" / "m2"
    m2_out.mkdir(parents=True)
    out_dir = root / "ml" / "train_m2" / "out"

    (m2_out / "m2.joblib").write_bytes(b"dummy_m2_binary_content")
    (m2_out / "model_card.json").write_text('{"model": "card"}', encoding="utf-8")
    (m2_out / "val_metrics.json").write_text('{"auroc": 0.9}', encoding="utf-8")
    (out_dir / "tau_star.json").write_text('{"certified": false}', encoding="utf-8")

    # Minimal valid splits with matching hash
    valid_splits = _make_splits({"train": ["k1"], "val": ["k2"], "cal": ["k3"], "test": ["k4"]})
    s_hash = valid_splits["sha256"]
    (m2_out / "splits.json").write_text(json.dumps(valid_splits), encoding="utf-8")

    # PREFLIGHT_HASHES.json (generation 1 chain schema)
    docs_dir = root / "docs" / "phase6_shaurya"
    docs_dir.mkdir(parents=True)
    artifacts = _compute_artifact_map(root)
    hashes = _make_chain_payload(artifacts, s_hash, generation=1)
    (docs_dir / "PREFLIGHT_HASHES.json").write_text(json.dumps(hashes, indent=2), encoding="utf-8")

    # HELDOUT_DECISION.md (human-authored in production; synthetic fixture here)
    decision_text = (
        "# Held-Out Decision\n"
        "Decided by: Shaurya (human)\n"
        "Decision: PATH B (S4 not certified)\n"
        "Date: 2026-11-23\n"
        "Clean Cluster Count: 15\n"
    )
    (docs_dir / "HELDOUT_DECISION.md").write_text(decision_text, encoding="utf-8")

    # EXPERIMENT_PLAN_M2.md (Section 2 default hash + Section 12 table without SPLITS_SHA256 entries)
    plan_text = (
        "# Experiment Plan\n"
        "## 2. Fixed parameters\n"
        f"| splits | `ml/train_m2/out/m2/splits.json`, sha256 `{s_hash}`: train 1, val 1, cal 1, test 1 |\n"
        "## 12. Change log\n"
        "| 2026-11-11 | Plan written | initial | no |\n"
        "## 13. Appendix A\n"
    )
    plan_path = root / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md"
    plan_path.write_text(plan_text, encoding="utf-8")

    return {
        "root": root,
        "valid_splits": valid_splits,
        "expected_splits_hash": s_hash,
    }


def test_preflight_all_pass_synthetic(clean_preflight_env: dict[str, Any]):
    """Synthetic environment with all valid conditions passes preflight."""
    root = clean_preflight_env["root"]

    passed, results = PH.run_preflight(
        root=root,
        skip_test_suites=True,
        skip_git_checks=True,
    )
    assert passed, f"Preflight failed unexpectedly: {[r for r in results if not r.passed]}"
    assert all(r.passed for r in results)
    hash_res = next(r for r in results if r.name == "Artifact hashes")
    assert "generation 1" in hash_res.detail


def test_preflight_fails_if_run_log_exists(clean_preflight_env: dict[str, Any]):
    """Preflight fails if RUN_LOG_M2.md exists."""
    root = clean_preflight_env["root"]
    (root / "ml" / "train_m2" / "eval" / "RUN_LOG_M2.md").write_text("entry", encoding="utf-8")

    res = PH.check_run_log_absent(root)
    assert not res.passed
    assert "RUN_LOG_M2.md exists" in res.detail


def test_preflight_fails_if_unallowed_dirty_file(tmp_path: Path):
    """Preflight fails if working tree contains unallowed dirty files."""
    fake_proc = MagicMock()
    fake_proc.stdout = " M ml/train_m2/some_file.py\n"

    with patch("subprocess.run", return_value=fake_proc):
        res = PH.check_working_tree_clean(tmp_path)
        assert not res.passed
        assert "Unallowed dirty files" in res.detail


def test_preflight_allows_crossfit_notebook_in_working_tree(tmp_path: Path):
    """Preflight ignores the permitted crossfit notebook."""
    fake_proc = MagicMock()
    fake_proc.stdout = " M ml/train_m1/notebooks/01_sft_crossfit.ipynb\n"

    with patch("subprocess.run", return_value=fake_proc):
        res = PH.check_working_tree_clean(tmp_path)
        assert res.passed


def test_preflight_fails_if_artifact_hash_mismatches(clean_preflight_env: dict[str, Any]):
    """Preflight fails if an artifact hash on disk does not match PREFLIGHT_HASHES.json."""
    root = clean_preflight_env["root"]
    (root / "ml" / "train_m2" / "out" / "m2" / "m2.joblib").write_bytes(b"tampered_binary")

    res = PH.check_artifact_hashes(root)
    assert not res.passed
    assert "Hash mismatch" in res.detail


def test_preflight_fails_if_splits_hash_corrupted(clean_preflight_env: dict[str, Any]):
    """Preflight fails if splits.json internal hash is mismatched."""
    root = clean_preflight_env["root"]
    splits_file = root / "ml" / "train_m2" / "out" / "m2" / "splits.json"
    splits = json.loads(splits_file.read_text(encoding="utf-8"))
    splits["sha256"] = "wrong_sha256"
    splits_file.write_text(json.dumps(splits), encoding="utf-8")

    res = PH.check_splits_hash(root)
    assert not res.passed
    assert "Splits internal hash mismatch" in res.detail


def test_preflight_fails_if_heldout_decision_missing(clean_preflight_env: dict[str, Any]):
    """Preflight fails if HELDOUT_DECISION.md is missing."""
    root = clean_preflight_env["root"]
    (root / "docs" / "phase6_shaurya" / "HELDOUT_DECISION.md").unlink()

    res = PH.check_heldout_decision(root)
    assert not res.passed
    assert "HELDOUT_DECISION.md not found" in res.detail


def test_preflight_fails_if_heldout_decision_ambiguous(clean_preflight_env: dict[str, Any]):
    """Preflight fails if HELDOUT_DECISION.md contains both PATH A and PATH B."""
    root = clean_preflight_env["root"]
    (root / "docs" / "phase6_shaurya" / "HELDOUT_DECISION.md").write_text(
        "Decided by: Shaurya (human)\nPATH A (OOF ingested)\nPATH B (S4 not certified)\nDate: 2026-11-23\nCount: 15\n",
        encoding="utf-8",
    )

    res = PH.check_heldout_decision(root)
    assert not res.passed
    assert "Must state exactly one" in res.detail


def test_preflight_fails_without_decided_by_line(clean_preflight_env: dict[str, Any]):
    """Preflight fails if HELDOUT_DECISION.md lacks 'Decided by: Shaurya (human)'."""
    root = clean_preflight_env["root"]
    (root / "docs" / "phase6_shaurya" / "HELDOUT_DECISION.md").write_text(
        "PATH B (S4 not certified)\nDate: 2026-11-23\nClean Cluster Count: 15\n",
        encoding="utf-8",
    )

    res = PH.check_heldout_decision(root)
    assert not res.passed
    assert "Decided by: Shaurya (human)" in res.detail


def test_preflight_fails_with_path_b_alone(clean_preflight_env: dict[str, Any]):
    """Preflight fails if HELDOUT_DECISION.md contains PATH B alone."""
    root = clean_preflight_env["root"]
    (root / "docs" / "phase6_shaurya" / "HELDOUT_DECISION.md").write_text(
        "PATH B (S4 not certified)\n",
        encoding="utf-8",
    )

    res = PH.check_heldout_decision(root)
    assert not res.passed


def test_preflight_fails_without_date_line(clean_preflight_env: dict[str, Any]):
    """Preflight fails if HELDOUT_DECISION.md lacks a Date: YYYY-MM-DD line."""
    root = clean_preflight_env["root"]
    (root / "docs" / "phase6_shaurya" / "HELDOUT_DECISION.md").write_text(
        "Decided by: Shaurya (human)\nPATH B (S4 not certified)\nClean Cluster Count: 15\n",
        encoding="utf-8",
    )

    res = PH.check_heldout_decision(root)
    assert not res.passed
    assert "Date:" in res.detail


def test_preflight_fails_if_path_a_missing_report(clean_preflight_env: dict[str, Any]):
    """Preflight fails if PATH A is selected but no ingest_oof report exists."""
    root = clean_preflight_env["root"]
    (root / "docs" / "phase6_shaurya" / "HELDOUT_DECISION.md").write_text(
        "Decided by: Shaurya (human)\n**Decision:** PATH A (OOF ingested)\nDate: 2026-11-23\n**Clean Cluster Count:** 72\n",
        encoding="utf-8",
    )

    res = PH.check_heldout_decision(root)
    assert not res.passed
    assert "no ingest_oof report found" in res.detail


def test_preflight_fails_if_path_a_clean_clusters_below_claimed(clean_preflight_env: dict[str, Any]):
    """Preflight fails if PATH A report has fewer clean clusters than claimed."""
    root = clean_preflight_env["root"]
    (root / "docs" / "phase6_shaurya" / "HELDOUT_DECISION.md").write_text(
        "Decided by: Shaurya (human)\n**Decision:** PATH A (OOF ingested)\nDate: 2026-11-23\n**Clean Cluster Count:** 72\n",
        encoding="utf-8",
    )
    rep_dir = root / "ml" / "train_m2" / "out" / "reports"
    rep_dir.mkdir(parents=True, exist_ok=True)
    (rep_dir / "oof_unseen_clean.json").write_text(
        json.dumps({"unseen_clean_count": 50}), encoding="utf-8"
    )

    res = PH.check_heldout_decision(root)
    assert not res.passed
    assert "clean clusters 50 < claimed 72" in res.detail


def test_preflight_fails_if_target_pair_already_in_ledger(clean_preflight_env: dict[str, Any]):
    """Preflight fails if target (model, set) pair is already in RUN_LOG_M2.md."""
    root = clean_preflight_env["root"]
    log = root / "ml" / "train_m2" / "eval" / "RUN_LOG_M2.md"
    log.write_text("- 2026-11-23T00:00:00Z | sft | B1 | {}\n", encoding="utf-8")

    res = PH.check_ledger_pairs(root, pairs=[("sft", "B1")])
    assert not res.passed
    assert "already contains entry" in res.detail


def test_preflight_fails_if_diff_outside_section12(clean_preflight_env: dict[str, Any]):
    """Preflight fails if EXPERIMENT_PLAN_M2.md diff touches lines before or after Section 12."""
    root = clean_preflight_env["root"]

    # 1. Diff before Section 12 fails
    diff_before = "@@ -1,1 +1,1 @@\n- old line\n+ new line\n"
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(stdout=diff_before, returncode=0)
        res = PH.check_plan_diff_section12(root)
        assert not res.passed
        assert "before Section 12" in res.detail

    # 2. Diff after Section 12 (in Section 13) fails
    diff_after = "@@ -6,1 +6,1 @@\n- old line\n+ new line\n"
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(stdout=diff_after, returncode=0)
        res = PH.check_plan_diff_section12(root)
        assert not res.passed
        assert "beyond Section 12" in res.detail

    # 3. Diff strictly inside Section 12 passes
    diff_inside = "@@ -5,1 +5,1 @@\n- Log entry\n+ Log entry 2\n"
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(stdout=diff_inside, returncode=0)
        res = PH.check_plan_diff_section12(root)
        assert res.passed
        assert "contained within Section 12" in res.detail


def test_preflight_never_opens_any_heldout_file(clean_preflight_env: dict[str, Any]):
    """Preflight MUST NEVER open or read any held-out data file."""
    root = clean_preflight_env["root"]

    orig_open = builtins.open
    heldout_tokens = ["held_out", "tierb", "tierc", "c_verifier", "gold", "c-human"]

    def guarded_open(file, *args, **kwargs):
        path_str = str(file).lower().replace("\\", "/")
        for token in heldout_tokens:
            if token in path_str and not path_str.endswith("heldout_decision.md"):
                raise AssertionError(f"Preflight attempted to open forbidden held-out path: {file}")
        return orig_open(file, *args, **kwargs)

    with patch("builtins.open", side_effect=guarded_open):
        passed, results = PH.run_preflight(
            root=root,
            skip_test_suites=True,
            skip_git_checks=True,
        )
        assert passed, f"Unexpected failure: {[r for r in results if not r.passed]}"


def test_run_once_calls_preflight_and_blocks_scoring(clean_preflight_env: dict[str, Any]):
    """run_once calls require_preflight_pass and aborts before executing evaluator if checks fail."""
    root = clean_preflight_env["root"]
    eval_called = False

    def dummy_evaluator():
        nonlocal eval_called
        eval_called = True
        return {"metric": 1.0}

    # Preflight fails because RUN_LOG_M2.md exists
    (root / "ml" / "train_m2" / "eval" / "RUN_LOG_M2.md").write_text("existing log", encoding="utf-8")

    with patch("ml.train_m2.eval.run_once.LOG", root / "ml" / "train_m2" / "eval" / "RUN_LOG_M2.md"), \
         patch("ml.train_m2.eval.run_once.PREREG", root / "ml" / "train_m2" / "PREREG_M2.md"), \
         pytest.raises(RO.RunOnceError, match="Preflight held-out checks failed"):
        RO.run_once(
            "sft",
            "B1",
            dummy_evaluator,
            root=root,
            require_preflight=True,
            skip_test_suites_in_preflight=True,
        )

    assert not eval_called, "Evaluator was called despite preflight failure!"


# ---------------------------------------------------------------------------
# P6L: Section 12 Change-Log Splits Hash, Hash Chain, Refresh & Draft Entry
# ---------------------------------------------------------------------------


def test_check_splits_old_hash_accepted_when_no_changelog_entry(clean_preflight_env: dict[str, Any]):
    """With no SPLITS_SHA256 entry in Section 12, Check 6 falls back to Section 2 default."""
    root = clean_preflight_env["root"]
    res = PH.check_splits_hash(root)
    assert res.passed, res.detail
    assert "Section 2" in res.detail


def test_check_splits_new_hash_accepted_only_when_changelog_records_it(clean_preflight_env: dict[str, Any]):
    """New splits.json hash fails without Section 12 entry, passes when logged, and uses latest entry."""
    root = clean_preflight_env["root"]
    old_hash = clean_preflight_env["expected_splits_hash"]
    new_splits = _make_splits({"train": ["k1", "k2"], "val": ["k3"], "cal": ["k4"], "test": ["k5"]})
    new_hash = new_splits["sha256"]
    assert new_hash != old_hash

    splits_file = root / "ml" / "train_m2" / "out" / "m2" / "splits.json"
    splits_file.write_text(json.dumps(new_splits), encoding="utf-8")

    # 1. Without Section 12 entry -> still expects old Section 2 hash -> FAILS
    res_unlogged = PH.check_splits_hash(root)
    assert not res_unlogged.passed
    assert old_hash in res_unlogged.detail

    # 2. With Section 12 entry recording new_hash -> PASSES
    plan_file = root / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md"
    plan_file.write_text(
        "# Experiment Plan\n"
        "## 2. Fixed parameters\n"
        f"| splits | `ml/train_m2/out/m2/splits.json`, sha256 `{old_hash}` |\n"
        "## 12. Change log\n"
        "| 2026-11-11 | Plan written | initial | no |\n"
        f"SPLITS_SHA256: {new_hash} | 2026-12-02 | post-OOF re-split\n"
        "## 13. Appendix A\n",
        encoding="utf-8",
    )
    res_logged = PH.check_splits_hash(root)
    assert res_logged.passed, res_logged.detail
    assert "Section 12" in res_logged.detail

    # 3. Multi-entry chronological log: older entry on earlier date, newer entry on later date -> picks latest
    newer_splits = _make_splits({"train": ["k1"], "val": ["k2", "k3"], "cal": ["k4"], "test": ["k5"]})
    newer_hash = newer_splits["sha256"]
    assert newer_hash != new_hash
    plan_file.write_text(
        "# Experiment Plan\n"
        "## 2. Fixed parameters\n"
        f"| splits | `ml/train_m2/out/m2/splits.json`, sha256 `{old_hash}` |\n"
        "## 12. Change log\n"
        f"SPLITS_SHA256: {new_hash} | 2026-12-01 | first re-split\n"
        f"SPLITS_SHA256: {newer_hash} | 2026-12-02 | second re-split\n"
        "## 13. Appendix A\n",
        encoding="utf-8",
    )
    # Current splits.json still has new_hash (older entry) -> must FAIL against latest (newer_hash)
    res_stale = PH.check_splits_hash(root)
    assert not res_stale.passed
    assert newer_hash in res_stale.detail

    # Update splits.json to newer_splits -> PASSES
    splits_file.write_text(json.dumps(newer_splits), encoding="utf-8")
    res_latest = PH.check_splits_hash(root)
    assert res_latest.passed, res_latest.detail


def test_check_splits_wrong_hash_rejected(clean_preflight_env: dict[str, Any]):
    """Check 6 rejects when Section 12 records a different hash than valid splits.json."""
    root = clean_preflight_env["root"]
    other_hash = "a" * 64
    plan_file = root / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md"
    plan_file.write_text(
        "# Experiment Plan\n"
        "## 12. Change log\n"
        f"SPLITS_SHA256: {other_hash} | 2026-12-02 | wrong hash test\n"
        "## 13. Appendix A\n",
        encoding="utf-8",
    )
    res = PH.check_splits_hash(root)
    assert not res.passed
    assert other_hash in res.detail


@pytest.mark.parametrize(
    "bad_line",
    [
        "SPLITS_SHA256: not_a_hex_hash | 2026-12-02 | reason",
        f"SPLITS_SHA256: {'a' * 63} | 2026-12-02 | 63 hex chars",
        f"SPLITS_SHA256: {'a' * 65} | 2026-12-02 | 65 hex chars",
        f"SPLITS_SHA256: {'g' * 64} | 2026-12-02 | non-hex g",
        f"SPLITS_SHA256: {'a' * 64} | 2026-13-99 | invalid date",
        f"SPLITS_SHA256: {'a' * 64} | 2026-12-02",
        f"SPLITS_SHA256: {'a' * 64} | 2026-12-02 |   ",
        f"SPLITS_SHA256: {'a' * 64} | 2026-12-02 | extra | pipe",
        f"SPLITS_SHA256 {'a' * 64} | 2026-12-02 | missing colon",
    ],
)
def test_check_splits_malformed_entry_rejected(clean_preflight_env: dict[str, Any], bad_line: str):
    """Malformed SPLITS_SHA256 lines in Section 12 fail Check 6 explicitly."""
    root = clean_preflight_env["root"]
    plan_file = root / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md"
    plan_file.write_text(
        "# Experiment Plan\n"
        "## 12. Change log\n"
        f"{bad_line}\n"
        "## 13. Appendix A\n",
        encoding="utf-8",
    )
    res = PH.check_splits_hash(root)
    assert not res.passed


def test_check_splits_duplicate_date_conflict_rejected(clean_preflight_env: dict[str, Any]):
    """Two entries sharing the same date with different hashes fail Check 6."""
    root = clean_preflight_env["root"]
    h1 = clean_preflight_env["expected_splits_hash"]
    h2 = "b" * 64
    plan_file = root / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md"
    plan_file.write_text(
        "# Experiment Plan\n"
        "## 12. Change log\n"
        f"SPLITS_SHA256: {h1} | 2026-12-02 | first\n"
        f"SPLITS_SHA256: {h2} | 2026-12-02 | conflicting second\n"
        "## 13. Appendix A\n",
        encoding="utf-8",
    )
    res = PH.check_splits_hash(root)
    assert not res.passed
    assert "Duplicate-date conflict" in res.detail


def test_check_artifact_hashes_verifies_latest_generation_and_prints_gen(clean_preflight_env: dict[str, Any]):
    """Check 5 verifies against the latest generation in history and reports the generation number."""
    root = clean_preflight_env["root"]
    old_artifacts = _compute_artifact_map(root)

    # Modify an artifact on disk for generation 2
    (root / "ml" / "train_m2" / "out" / "m2" / "m2.joblib").write_bytes(b"retrained_m2_v2")
    new_artifacts = _compute_artifact_map(root)
    s_hash = clean_preflight_env["expected_splits_hash"]

    chain = {
        "artifacts": new_artifacts,
        "generation": 2,
        "history": [
            {
                "artifacts": old_artifacts,
                "created_utc": "2026-11-23T09:59:35Z",
                "generation": 1,
                "splits_sha256": s_hash,
            },
            {
                "artifacts": new_artifacts,
                "created_utc": "2026-12-02T10:00:00Z",
                "generation": 2,
                "splits_sha256": s_hash,
            },
        ],
        "splits_sha256": s_hash,
    }
    hashes_file = root / "docs" / "phase6_shaurya" / "PREFLIGHT_HASHES.json"
    hashes_file.write_text(json.dumps(chain, indent=2), encoding="utf-8")

    res = PH.check_artifact_hashes(root)
    assert res.passed, res.detail
    assert "generation 2" in res.detail


def test_check_artifact_hashes_fails_if_matches_old_gen_not_latest(clean_preflight_env: dict[str, Any]):
    """Check 5 fails if files on disk match generation 1 instead of latest generation 2."""
    root = clean_preflight_env["root"]
    gen1_artifacts = _compute_artifact_map(root)
    s_hash = clean_preflight_env["expected_splits_hash"]

    # Create gen 2 expectation with a different m2.joblib hash while disk still has gen 1 bytes
    gen2_artifacts = {k: dict(v) for k, v in gen1_artifacts.items()}
    gen2_artifacts["m2.joblib"]["sha256"] = "F" * 64

    chain = {
        "artifacts": gen2_artifacts,
        "generation": 2,
        "history": [
            {
                "artifacts": gen1_artifacts,
                "created_utc": "2026-11-23T09:59:35Z",
                "generation": 1,
                "splits_sha256": s_hash,
            },
            {
                "artifacts": gen2_artifacts,
                "created_utc": "2026-12-02T10:00:00Z",
                "generation": 2,
                "splits_sha256": s_hash,
            },
        ],
        "splits_sha256": s_hash,
    }
    hashes_file = root / "docs" / "phase6_shaurya" / "PREFLIGHT_HASHES.json"
    hashes_file.write_text(json.dumps(chain, indent=2), encoding="utf-8")

    res = PH.check_artifact_hashes(root)
    assert not res.passed
    assert "Hash mismatch" in res.detail
    assert "generation 2" in res.detail


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d.pop("generation"),
        lambda d: d.pop("history"),
        lambda d: d.update({"generation": True}),
        lambda d: d.update({"generation": 2}),
        lambda d: d["history"].clear(),
        lambda d: d.update({"artifacts": {}}),
    ],
)
def test_check_artifact_hashes_fails_on_corrupted_chain_metadata(
    clean_preflight_env: dict[str, Any], mutator: Any
):
    """Check 5 rejects corrupted generation-chain metadata."""
    root = clean_preflight_env["root"]
    hashes_file = root / "docs" / "phase6_shaurya" / "PREFLIGHT_HASHES.json"
    data = json.loads(hashes_file.read_text(encoding="utf-8"))
    mutator(data)
    hashes_file.write_text(json.dumps(data), encoding="utf-8")

    res = PH.check_artifact_hashes(root)
    assert not res.passed
    assert "Invalid PREFLIGHT_HASHES.json chain" in res.detail


def test_refresh_refuses_without_i_understand(clean_preflight_env: dict[str, Any]):
    """refresh_preflight_hashes refuses without --i-understand and leaves PREFLIGHT_HASHES.json intact."""
    root = clean_preflight_env["root"]
    s_hash = clean_preflight_env["expected_splits_hash"]
    plan_file = root / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md"
    plan_file.write_text(
        "## 12. Change log\n"
        f"SPLITS_SHA256: {s_hash} | 2026-12-02 | valid entry\n",
        encoding="utf-8",
    )
    hashes_file = root / "docs" / "phase6_shaurya" / "PREFLIGHT_HASHES.json"
    before = hashes_file.read_text(encoding="utf-8")

    rc = RPH.main(["--root", str(root)])
    assert rc != 0
    assert hashes_file.read_text(encoding="utf-8") == before
    assert not Path(str(hashes_file) + ".provenance.json").exists()


def test_refresh_refuses_when_run_log_exists(clean_preflight_env: dict[str, Any]):
    """refresh_preflight_hashes refuses if RUN_LOG_M2.md exists."""
    root = clean_preflight_env["root"]
    s_hash = clean_preflight_env["expected_splits_hash"]
    (root / "ml" / "train_m2" / "eval" / "RUN_LOG_M2.md").write_text("log", encoding="utf-8")
    plan_file = root / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md"
    plan_file.write_text(
        "## 12. Change log\n"
        f"SPLITS_SHA256: {s_hash} | 2026-12-02 | valid entry\n",
        encoding="utf-8",
    )
    hashes_file = root / "docs" / "phase6_shaurya" / "PREFLIGHT_HASHES.json"
    before = hashes_file.read_text(encoding="utf-8")

    rc = RPH.main(["--i-understand", "--root", str(root)])
    assert rc != 0
    assert hashes_file.read_text(encoding="utf-8") == before


def test_refresh_refuses_without_matching_section12_entry(clean_preflight_env: dict[str, Any]):
    """refresh_preflight_hashes refuses if Section 12 lacks a matching SPLITS_SHA256 entry."""
    root = clean_preflight_env["root"]
    hashes_file = root / "docs" / "phase6_shaurya" / "PREFLIGHT_HASHES.json"
    before = hashes_file.read_text(encoding="utf-8")

    # Case 1: No Section 12 entry at all (Section 2 fallback is NOT enough for refresh)
    rc1 = RPH.main(["--i-understand", "--root", str(root)])
    assert rc1 != 0
    assert hashes_file.read_text(encoding="utf-8") == before

    # Case 2: Section 12 entry exists but records a different hash than splits.json
    plan_file = root / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md"
    plan_file.write_text(
        "## 12. Change log\n"
        f"SPLITS_SHA256: {'c' * 64} | 2026-12-02 | mismatched entry\n",
        encoding="utf-8",
    )
    rc2 = RPH.main(["--i-understand", "--root", str(root)])
    assert rc2 != 0
    assert hashes_file.read_text(encoding="utf-8") == before


def test_refresh_writes_generation_n_plus_1_preserves_n_and_provenance(
    clean_preflight_env: dict[str, Any],
):
    """Valid refresh appends generation 2, preserves generation 1 verbatim, emits provenance, and passes preflight."""
    root = clean_preflight_env["root"]
    hashes_file = root / "docs" / "phase6_shaurya" / "PREFLIGHT_HASHES.json"
    gen1_before = json.loads(hashes_file.read_text(encoding="utf-8"))

    # Simulate re-split + retrain in synthetic tmp_path
    new_splits = _make_splits({"train": ["k1", "k2"], "val": ["k3"], "cal": ["k4"], "test": ["k5"]})
    new_sha = new_splits["sha256"]
    (root / "ml" / "train_m2" / "out" / "m2" / "splits.json").write_text(
        json.dumps(new_splits), encoding="utf-8"
    )
    (root / "ml" / "train_m2" / "out" / "m2" / "m2.joblib").write_bytes(b"retrained_m2_v2")
    (root / "ml" / "train_m2" / "out" / "tau_star.json").write_text('{"certified": true}', encoding="utf-8")

    plan_file = root / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md"
    plan_file.write_text(
        "# Experiment Plan\n"
        "## 2. Fixed parameters\n"
        f"| splits | sha256 `{clean_preflight_env['expected_splits_hash']}` |\n"
        "## 12. Change log\n"
        f"SPLITS_SHA256: {new_sha} | 2026-12-02 | post-OOF re-split\n"
        "## 13. Appendix A\n",
        encoding="utf-8",
    )

    rc = RPH.main(["--i-understand", "--root", str(root)])
    assert rc == 0

    updated = json.loads(hashes_file.read_text(encoding="utf-8"))
    assert updated["generation"] == 2
    assert updated["splits_sha256"] == new_sha
    assert len(updated["history"]) == 2
    assert updated["history"][0] == gen1_before["history"][0]
    assert updated["history"][1]["generation"] == 2
    assert updated["history"][1]["splits_sha256"] == new_sha
    assert updated["artifacts"] == updated["history"][1]["artifacts"]
    for info in updated["artifacts"].values():
        assert "\\" not in info["path"]

    prov_path = Path(str(hashes_file) + ".provenance.json")
    assert prov_path.is_file()
    prov = json.loads(prov_path.read_text(encoding="utf-8"))
    assert prov["seed"] == 1337
    assert prov["extra"]["generation"] == 2
    assert prov["extra"]["previous_generation"] == 1

    # Preflight Check 5 & Check 6 (and full synthetic run_preflight) must now pass at generation 2
    passed, results = PH.run_preflight(root=root, skip_test_suites=True, skip_git_checks=True)
    assert passed, f"Preflight failed after refresh: {[r for r in results if not r.passed]}"
    hash_res = next(r for r in results if r.name == "Artifact hashes")
    assert "generation 2" in hash_res.detail


def test_draft_changelog_entry_print_only_oof_unseen_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    """draft_changelog_entry prints valid Section 12 line for oof_unseen_clean.json without writing any files."""
    splits_obj = _make_splits({"train": ["k1"], "val": ["k2"], "cal": ["k3"], "test": ["k4"]})
    splits_path = tmp_path / "splits.json"
    splits_path.write_text(json.dumps(splits_obj), encoding="utf-8")

    # Test S4 CLOSED (>= 59 total) and single-element list [counts] compatibility
    rep_closed = tmp_path / "oof_unseen_clean.json"
    rep_closed.write_text(json.dumps([{"unseen_clean_count": 60}]), encoding="utf-8")

    before_files = sorted(p.name for p in tmp_path.iterdir())
    rc = DCE.main([
        "--splits", str(splits_path),
        "--ingest-report", str(rep_closed),
        "--date", "2026-12-02",
    ])
    assert rc == 0
    after_files = sorted(p.name for p in tmp_path.iterdir())
    assert after_files == before_files
    assert not (tmp_path / "draft.provenance.json").exists()

    line = capsys.readouterr().out.strip()
    assert splits_obj["sha256"] in line
    assert "clean_unseen=60" in line
    assert "total_clean=75" in line
    assert "S4=CLOSED" in line

    # Printed line must parse cleanly under Check 6's strict Section 12 parser
    plan_path = tmp_path / "PLAN.md"
    plan_path.write_text(f"## 12. Change log\n{line}\n## 13. Appendix A\n", encoding="utf-8")
    parsed = PH.parse_section12_splits_entries(plan_path)
    assert len(parsed) == 1
    assert parsed[0].sha256 == splits_obj["sha256"]
    assert parsed[0].date == "2026-12-02"

    # Also test 0 count (ensuring `0` is not skipped by truthiness) -> S4 OPEN
    rep_zero = tmp_path / "oof_zero.json"
    rep_zero.write_text(json.dumps({"unseen_clean_count": 0}), encoding="utf-8")
    rc_zero = DCE.main([
        "--splits", str(splits_path),
        "--ingest-report", str(rep_zero),
        "--date", "2026-12-02",
    ])
    assert rc_zero == 0
    line_zero = capsys.readouterr().out.strip()
    assert "clean_unseen=0" in line_zero
    assert "total_clean=15" in line_zero
    assert "S4=OPEN" in line_zero


def test_draft_changelog_entry_print_only_oof_greedy_labels_and_partial(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    """draft_changelog_entry supports oof_greedy_labels.json and partial_oof_report.json schemas."""
    splits_obj = _make_splits({"train": ["k1"], "val": ["k2"], "cal": ["k3"], "test": ["k4"]})
    splits_path = tmp_path / "splits.json"
    splits_path.write_text(json.dumps(splits_obj), encoding="utf-8")

    greedy_path = tmp_path / "oof_greedy_labels.json"
    greedy_path.write_text(
        json.dumps({
            "totals": {"clean_clusters": 105},
            "total_clean_n": 120,
            "verdict": "NEED 4 MORE CLEAN CLUSTERS",
        }),
        encoding="utf-8",
    )
    rc1 = DCE.main([
        "--splits", str(splits_path),
        "--ingest-report", str(greedy_path),
        "--date", "2026-12-02",
    ])
    assert rc1 == 0
    out1 = capsys.readouterr().out.strip()
    assert "clean_unseen=105" in out1
    assert "total_clean=120" in out1
    assert "S4=OPEN (NEED 4 MORE CLEAN CLUSTERS)" in out1

    partial_path = tmp_path / "partial_oof_report.json"
    partial_path.write_text(
        json.dumps({
            "oof_clean_count": 120,
            "total_clean_clusters": 135,
            "verdict": "SUFFICIENT",
        }),
        encoding="utf-8",
    )
    rc2 = DCE.main([
        "--splits", str(splits_path),
        "--ingest-report", str(partial_path),
        "--date", "2026-12-02",
    ])
    assert rc2 == 0
    out2 = capsys.readouterr().out.strip()
    assert "clean_unseen=120" in out2
    assert "total_clean=135" in out2
    assert "S4=CLOSED (SUFFICIENT)" in out2

    plan_path = tmp_path / "PLAN.md"
    plan_path.write_text(f"## 12. Change log\n{out2}\n", encoding="utf-8")
    parsed = PH.parse_section12_splits_entries(plan_path)
    assert len(parsed) == 1
    assert parsed[0].sha256 == splits_obj["sha256"]


def test_draft_changelog_entry_rejects_corrupted_splits(tmp_path: Path):
    """draft_changelog_entry exits non-zero when splits.json internal hash is corrupted."""
    splits_obj = _make_splits({"train": ["k1"], "val": ["k2"], "cal": ["k3"], "test": ["k4"]})
    splits_obj["sha256"] = "0" * 64
    splits_path = tmp_path / "splits.json"
    splits_path.write_text(json.dumps(splits_obj), encoding="utf-8")

    rep_path = tmp_path / "oof_unseen_clean.json"
    rep_path.write_text(json.dumps({"unseen_clean_count": 60}), encoding="utf-8")

    rc = DCE.main(["--splits", str(splits_path), "--ingest-report", str(rep_path)])
    assert rc != 0


@pytest.mark.parametrize(
    "bad_payload",
    [
        [],
        [{"unseen_clean_count": 60}, {"unseen_clean_count": 10}],
    ],
)
def test_draft_changelog_entry_rejects_empty_or_multi_element_list(
    tmp_path: Path, bad_payload: list[dict[str, Any]]
):
    """draft_changelog_entry rejects empty or multi-element JSON list ingest reports."""
    splits_obj = _make_splits({"train": ["k1"], "val": ["k2"], "cal": ["k3"], "test": ["k4"]})
    splits_path = tmp_path / "splits.json"
    splits_path.write_text(json.dumps(splits_obj), encoding="utf-8")

    rep_path = tmp_path / "multi_report.json"
    rep_path.write_text(json.dumps(bad_payload), encoding="utf-8")

    rc = DCE.main(["--splits", str(splits_path), "--ingest-report", str(rep_path)])
    assert rc != 0


@pytest.mark.parametrize(
    "prefix",
    [
        "- ",
        "* ",
        "+ ",
        "> ",
        "  - ",
        "  ",
    ],
)
def test_check_splits_bullet_quoted_or_indented_entry_rejected(
    clean_preflight_env: dict[str, Any], prefix: str
):
    """Markdown bullet, quoted, or indented SPLITS_SHA256 lines in Section 12 fail Check 6 explicitly."""
    root = clean_preflight_env["root"]
    valid_sha = clean_preflight_env["expected_splits_hash"]
    plan_file = root / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md"

    for candidate_sha, desc in [("badhash", "bad hash"), (valid_sha, "valid hash")]:
        plan_file.write_text(
            "# Experiment Plan\n"
            "## 2. Fixed parameters\n"
            f"| splits | `ml/train_m2/out/m2/splits.json`, sha256 `{valid_sha}` |\n"
            "## 12. Change log\n"
            f"{prefix}SPLITS_SHA256: {candidate_sha} | 2026-12-02 | {desc}\n"
            "## 13. Appendix A\n",
            encoding="utf-8",
        )
        res = PH.check_splits_hash(root)
        assert not res.passed, f"Expected failure for {prefix!r} with {desc}, got: {res}"
        assert "Malformed SPLITS_SHA256 entry" in res.detail


def test_check_artifact_hashes_rejects_hardened_chain_tampering(clean_preflight_env: dict[str, Any]):
    """Check 5 rejects omitted top-level artifacts/splits_sha256, corrupted history[0], and path redirection."""
    root = clean_preflight_env["root"]
    hashes_file = root / "docs" / "phase6_shaurya" / "PREFLIGHT_HASHES.json"
    base_artifacts = _compute_artifact_map(root)
    s_hash = clean_preflight_env["expected_splits_hash"]

    # 1. Omitted top-level "artifacts"
    no_top_artifacts = _make_chain_payload(base_artifacts, s_hash, generation=1)
    no_top_artifacts.pop("artifacts")
    hashes_file.write_text(json.dumps(no_top_artifacts), encoding="utf-8")
    res_no_top_art = PH.check_artifact_hashes(root)
    assert not res_no_top_art.passed
    assert "Invalid PREFLIGHT_HASHES.json chain" in res_no_top_art.detail

    # 2. Tampered top-level "splits_sha256" and omitted top-level "splits_sha256"
    tampered_splits = _make_chain_payload(base_artifacts, s_hash, generation=1)
    tampered_splits["splits_sha256"] = "f" * 64
    hashes_file.write_text(json.dumps(tampered_splits), encoding="utf-8")
    res_tampered_splits = PH.check_artifact_hashes(root)
    assert not res_tampered_splits.passed
    assert "Invalid PREFLIGHT_HASHES.json chain" in res_tampered_splits.detail

    omitted_splits = _make_chain_payload(base_artifacts, s_hash, generation=1)
    omitted_splits.pop("splits_sha256")
    hashes_file.write_text(json.dumps(omitted_splits), encoding="utf-8")
    res_omitted_splits = PH.check_artifact_hashes(root)
    assert not res_omitted_splits.passed
    assert "Invalid PREFLIGHT_HASHES.json chain" in res_omitted_splits.detail

    # 3. Corrupted history[0]["artifacts"] at generation 2 (even when latest gen 2 is valid)
    gen2_chain = {
        "artifacts": base_artifacts,
        "generation": 2,
        "history": [
            {
                "artifacts": {"bad_only": "not_a_dict"},
                "created_utc": "2026-11-23T09:59:35Z",
                "generation": 1,
                "splits_sha256": s_hash,
            },
            {
                "artifacts": base_artifacts,
                "created_utc": "2026-12-02T10:00:00Z",
                "generation": 2,
                "splits_sha256": s_hash,
            },
        ],
        "splits_sha256": s_hash,
    }
    hashes_file.write_text(json.dumps(gen2_chain), encoding="utf-8")
    res_bad_hist0 = PH.check_artifact_hashes(root)
    assert not res_bad_hist0.passed
    assert "Invalid PREFLIGHT_HASHES.json chain" in res_bad_hist0.detail

    # 4. Key-to-path redirection (m2.joblib pointing to tau_star.json with tau_star's sha256)
    redirected_artifacts = {k: dict(v) for k, v in base_artifacts.items()}
    redirected_artifacts["m2.joblib"] = dict(base_artifacts["tau_star.json"])
    redirected_chain = _make_chain_payload(redirected_artifacts, s_hash, generation=1)
    hashes_file.write_text(json.dumps(redirected_chain), encoding="utf-8")
    res_redirect = PH.check_artifact_hashes(root)
    assert not res_redirect.passed
    assert "Unexpected path for artifact m2.joblib" in res_redirect.detail

    # 5. Windows backslashes matching canonical paths still pass
    win_artifacts = {
        k: {"path": v["path"].replace("/", "\\"), "sha256": v["sha256"]}
        for k, v in base_artifacts.items()
    }
    win_chain = _make_chain_payload(win_artifacts, s_hash, generation=1)
    hashes_file.write_text(json.dumps(win_chain), encoding="utf-8")
    res_win = PH.check_artifact_hashes(root)
    assert res_win.passed, res_win.detail


def test_real_preflight_on_committed_tree_fails_only_heldout_decision():
    """On the real repo (skipping git & suite recursion), Check 5 (gen 1) & Check 6 pass; Check 7 fails."""
    root = repo_root()
    if (root / "docs" / "phase6_shaurya" / "HELDOUT_DECISION.md").is_file():
        pytest.skip("HELDOUT_DECISION.md is present (Stage 3 decision committed)")
    missing = [rel for rel in PH.ARTIFACT_RELPATHS.values() if not (root / rel).is_file()]
    if missing:
        pytest.skip(f"gitignored out/ artifacts not present in checkout: {missing[0]}")
    passed, results = PH.run_preflight(
        root=root,
        skip_test_suites=True,
        skip_git_checks=True,
    )
    assert not passed
    failing = [r for r in results if not r.passed]
    assert len(failing) == 1
    assert failing[0].name == "Held-out decision doc"
    assert "HELDOUT_DECISION.md not found" in failing[0].detail

    hash_res = next(r for r in results if r.name == "Artifact hashes")
    assert hash_res.passed, hash_res.detail
    assert "generation 1" in hash_res.detail

    splits_res = next(r for r in results if r.name == "Splits internal hash")
    assert splits_res.passed, splits_res.detail


def test_heldout_decision_accepts_semicolon_details_and_written_by(tmp_path: Path):
    """PATH B with semicolon metadata and Written-by authorship line passes Check 7."""
    dec_dir = tmp_path / "docs" / "phase6_shaurya"
    dec_dir.mkdir(parents=True, exist_ok=True)
    (dec_dir / "HELDOUT_DECISION.md").write_text(
        "Decided by: Shaurya (human)\n"
        "Date: 2026-12-05\n"
        "PATH B (S4 not certified; clean-cluster count: 183; auto-apply OFF; criteria C4, C5, C6 failed in P6N-FINAL)\n"
        "Written-by: AI agent, at the owner's explicit written instruction dated 2026-12-05; the owner did not type this file.\n",
        encoding="utf-8",
    )
    res = PH.check_heldout_decision(tmp_path)
    assert res.passed, res.detail
