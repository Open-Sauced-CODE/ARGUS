"""Refresh PREFLIGHT_HASHES.json to generation N+1 after a logged re-split.

Refuses unless:
  (a) splits.json internal hash is valid, Section 12 of EXPERIMENT_PLAN_M2.md
      has at least one valid SPLITS_SHA256 entry (plan fallback is NOT enough),
      and the latest Section 12 entry equals current splits.json['sha256'];
  (b) RUN_LOG_M2.md is absent (no held-out scoring has begun);
  (c) --i-understand is explicitly passed.

Appends generation N+1 to history while preserving all previous generations,
writes PREFLIGHT_HASHES.json atomically (ASCII, sorted keys, POSIX paths),
and emits PREFLIGHT_HASHES.json.provenance.json via ml.train_m2.common.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

_repo_root = str(Path(__file__).resolve().parents[3])
if _repo_root not in sys.path:
    sys.path.insert(0, _repo_root)

from ml.train_m2.common import DEFAULT_SEED, repo_root, sha256_file, write_provenance
from ml.train_m2.eval.preflight_heldout import (
    ARTIFACT_RELPATHS,
    EXPECTED_PLAN_SPLITS_SHA,
    REQUIRED_ARTIFACT_KEYS,
    parse_section12_splits_entries,
    select_latest_section12_entry,
    validate_preflight_hashes_chain,
)
from ml.train_m2.splits import splits_hash

LOG = logging.getLogger("refresh_preflight_hashes")


class RefreshError(RuntimeError):
    """Raised when preflight hash refresh preconditions are not met."""


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def refresh_preflight_hashes(
    *,
    root: Path | None = None,
    plan_path: Path | None = None,
    hashes_path: Path | None = None,
    splits_path: Path | None = None,
    i_understand: bool = False,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """Validate preconditions and append generation N+1 to PREFLIGHT_HASHES.json."""
    if not i_understand:
        raise RefreshError("Refusing to refresh PREFLIGHT_HASHES.json without --i-understand")

    r = root or repo_root()
    plan = plan_path or (r / "ml" / "train_m2" / "EXPERIMENT_PLAN_M2.md")
    hashes = hashes_path or (r / "docs" / "phase6_shaurya" / "PREFLIGHT_HASHES.json")
    splits = splits_path or (r / "ml" / "train_m2" / "out" / "m2" / "splits.json")

    run_log = r / "ml" / "train_m2" / "eval" / "RUN_LOG_M2.md"
    if run_log.exists():
        raise RefreshError("Refusing to refresh: RUN_LOG_M2.md exists (held-out scoring already started)")

    if not splits.is_file():
        raise RefreshError(f"splits.json not found at {splits}")

    try:
        with splits.open("r", encoding="utf-8", newline="") as fh:
            splits_obj = json.load(fh)
        computed = splits_hash(splits_obj)
        recorded = splits_obj.get("sha256")
    except Exception as exc:
        raise RefreshError(f"Failed to read/hash splits.json: {exc}") from exc

    if not isinstance(recorded, str) or computed.lower() != recorded.lower():
        raise RefreshError(
            f"splits.json internal hash mismatch: computed {computed} != recorded {recorded}"
        )
    splits_sha = recorded.lower()

    try:
        entries = parse_section12_splits_entries(plan)
    except ValueError as exc:
        raise RefreshError(f"Invalid Section 12 change log in plan: {exc}") from exc

    if not entries:
        raise RefreshError(
            "Refusing to refresh: Section 12 has no SPLITS_SHA256 entry "
            "(plan fallback is not sufficient for refresh)"
        )

    latest_entry = select_latest_section12_entry(entries)
    if latest_entry is None or latest_entry.sha256 != splits_sha:
        found = latest_entry.sha256 if latest_entry is not None else None
        raise RefreshError(
            f"Refusing to refresh: latest Section 12 hash ({found}) != current splits.json hash ({splits_sha})"
        )

    new_artifacts: dict[str, dict[str, str]] = {}
    artifact_paths: list[Path] = []
    for key in sorted(ARTIFACT_RELPATHS):
        rel_posix = ARTIFACT_RELPATHS[key].replace("\\", "/")
        artifact_file = r / rel_posix
        if not artifact_file.is_file():
            raise RefreshError(f"Required artifact missing: {rel_posix}")
        artifact_paths.append(artifact_file)
        new_artifacts[key] = {
            "path": rel_posix,
            "sha256": sha256_file(artifact_file).upper(),
        }

    prev_gen = 0
    history: list[dict[str, Any]] = []
    if hashes.is_file():
        try:
            with hashes.open("r", encoding="utf-8", newline="") as fh:
                existing = json.load(fh)
        except Exception as exc:
            raise RefreshError(f"Failed to parse existing PREFLIGHT_HASHES.json: {exc}") from exc

        if isinstance(existing, dict) and ("generation" in existing or "history" in existing):
            try:
                prev_gen, _ = validate_preflight_hashes_chain(existing)
            except ValueError as exc:
                raise RefreshError(f"Existing PREFLIGHT_HASHES.json chain invalid: {exc}") from exc
            history = list(existing["history"])
        elif isinstance(existing, dict) and set(REQUIRED_ARTIFACT_KEYS) <= set(existing.keys()):
            legacy_artifacts: dict[str, dict[str, str]] = {}
            for key, info in sorted(existing.items()):
                if not isinstance(info, dict) or "path" not in info or "sha256" not in info:
                    raise RefreshError(f"Invalid legacy artifact entry for {key}")
                legacy_artifacts[key] = {
                    "path": str(info["path"]).replace("\\", "/"),
                    "sha256": str(info["sha256"]).upper(),
                }
            history = [
                {
                    "artifacts": legacy_artifacts,
                    "created_utc": "1970-01-01T00:00:00Z",
                    "generation": 1,
                    "splits_sha256": EXPECTED_PLAN_SPLITS_SHA,
                }
            ]
            prev_gen = 1
        else:
            raise RefreshError("Existing PREFLIGHT_HASHES.json has unrecognized schema")

    new_gen = prev_gen + 1
    created_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    new_entry = {
        "artifacts": new_artifacts,
        "created_utc": created_utc,
        "generation": new_gen,
        "splits_sha256": splits_sha,
    }
    updated = {
        "artifacts": new_artifacts,
        "generation": new_gen,
        "history": [*history, new_entry],
        "splits_sha256": splits_sha,
    }

    _atomic_write_json(hashes, updated)
    write_provenance(
        hashes,
        inputs=[splits, plan, *artifact_paths],
        seed=seed,
        extra={
            "generation": new_gen,
            "previous_generation": prev_gen,
            "splits_sha256": splits_sha,
        },
    )
    LOG.info(
        "Refreshed PREFLIGHT_HASHES.json from generation %d to %d (splits=%s)",
        prev_gen,
        new_gen,
        splits_sha,
    )
    return updated


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Refresh PREFLIGHT_HASHES.json to generation N+1 after a logged re-split"
    )
    parser.add_argument(
        "--i-understand",
        action="store_true",
        help="Explicit acknowledgement required to update PREFLIGHT_HASHES.json",
    )
    parser.add_argument("--root", type=Path, default=None, help="Repository root path")
    parser.add_argument("--plan", type=Path, default=None, help="Path to EXPERIMENT_PLAN_M2.md")
    parser.add_argument("--hashes", type=Path, default=None, help="Path to PREFLIGHT_HASHES.json")
    parser.add_argument("--splits", type=Path, default=None, help="Path to splits.json")
    args = parser.parse_args(argv)

    try:
        updated = refresh_preflight_hashes(
            root=args.root,
            plan_path=args.plan,
            hashes_path=args.hashes,
            splits_path=args.splits,
            i_understand=args.i_understand,
        )
    except RefreshError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"Updated PREFLIGHT_HASHES.json to generation {updated['generation']} "
        f"(splits_sha256={updated['splits_sha256']})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
