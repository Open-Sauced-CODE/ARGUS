"""Print-only Section 12 change-log entry drafter for EXPERIMENT_PLAN_M2.md.

Reads --splits and --ingest-report, validates splits internal SHA-256,
extracts clean unseen cluster count and S4 outcome, and prints a single
machine-readable SPLITS_SHA256 line ready to paste into Section 12.

NEVER writes any files or provenance metadata.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

_repo_root = str(Path(__file__).resolve().parents[3])
if _repo_root not in sys.path:
    sys.path.insert(0, _repo_root)

from ml.train_m2.splits import splits_hash

_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class DraftChangelogError(RuntimeError):
    """Raised when inputs to draft_changelog_entry are missing or invalid."""


def _is_nonneg_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def _sanitize_field(text: str) -> str:
    cleaned = text.replace("|", "/").replace("\r", " ").replace("\n", " ").strip()
    if not cleaned:
        raise DraftChangelogError("Field must be non-empty after sanitization")
    if not cleaned.isascii():
        raise DraftChangelogError(f"Field must be ASCII-only: {cleaned!r}")
    return cleaned


def _extract_clean_unseen(data: dict[str, Any]) -> int:
    candidates: list[Any] = [
        data.get("unseen_clean_count"),
        data.get("oof_clean_count"),
        data.get("totals", {}).get("clean_clusters") if isinstance(data.get("totals"), dict) else None,
        data.get("counts", {}).get("unseen_clean_count") if isinstance(data.get("counts"), dict) else None,
    ]
    for cand in candidates:
        if cand is not None:
            if not _is_nonneg_int(cand):
                raise DraftChangelogError(f"Invalid clean unseen count in report: {cand!r}")
            return cand

    clusters = data.get("unseen_clean_clusters")
    if isinstance(clusters, list):
        return len(clusters)

    raise DraftChangelogError("Could not find clean unseen cluster count in ingest report")


def _extract_total_clean(data: dict[str, Any], clean_unseen: int, existing_clean: int) -> int:
    for key in ("total_clean_clusters", "total_clean_n"):
        val = data.get(key)
        if val is not None:
            if not _is_nonneg_int(val):
                raise DraftChangelogError(f"Invalid {key} in report: {val!r}")
            return val
    return clean_unseen + existing_clean


def _extract_s4_outcome(data: dict[str, Any], total_clean: int) -> str:
    for key in ("s4_outcome", "s4_status"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return _sanitize_field(val)

    verdict = data.get("verdict")
    if isinstance(verdict, str) and verdict.strip():
        v = verdict.strip()
        if v == "SUFFICIENT":
            return "CLOSED (SUFFICIENT)"
        return _sanitize_field(f"OPEN ({v})")

    if total_clean >= 59:
        return f"CLOSED (total={total_clean}>=59 rule-of-59)"
    return f"OPEN (need {59 - total_clean} more for rule-of-59)"


def build_changelog_entry(
    *,
    splits_path: Path,
    ingest_report_path: Path,
    date_str: str | None = None,
    existing_clean: int = 15,
    reason: str = "post-OOF re-split",
) -> str:
    """Validate splits + ingest report and format a Section 12 SPLITS_SHA256 line."""
    if existing_clean < 0:
        raise DraftChangelogError(f"--existing-clean must be >= 0, got {existing_clean}")

    resolved_date = date_str or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not _DATE_RE.match(resolved_date):
        raise DraftChangelogError(f"Invalid --date format (expected YYYY-MM-DD): {resolved_date!r}")
    try:
        datetime.strptime(resolved_date, "%Y-%m-%d")
    except ValueError as exc:
        raise DraftChangelogError(f"Invalid calendar date: {resolved_date!r}") from exc

    if not splits_path.is_file():
        raise DraftChangelogError(f"Splits file not found: {splits_path}")
    try:
        with splits_path.open("r", encoding="utf-8", newline="") as fh:
            splits_obj = json.load(fh)
    except Exception as exc:
        raise DraftChangelogError(f"Failed to parse splits JSON: {exc}") from exc

    if not isinstance(splits_obj, dict):
        raise DraftChangelogError("Splits JSON must be an object")
    try:
        computed = splits_hash(splits_obj)
    except Exception as exc:
        raise DraftChangelogError(f"Invalid splits structure for hashing: {exc}") from exc

    recorded = splits_obj.get("sha256")
    if not isinstance(recorded, str) or not _HEX64_RE.match(recorded):
        raise DraftChangelogError(f"Invalid sha256 in splits.json: {recorded!r}")
    if computed.lower() != recorded.lower():
        raise DraftChangelogError(
            f"Splits internal hash mismatch: computed {computed} != recorded {recorded}"
        )
    sha = recorded.lower()

    if not ingest_report_path.is_file():
        raise DraftChangelogError(f"Ingest report file not found: {ingest_report_path}")
    try:
        with ingest_report_path.open("r", encoding="utf-8", newline="") as fh:
            raw_report = json.load(fh)
    except Exception as exc:
        raise DraftChangelogError(f"Failed to parse ingest report JSON: {exc}") from exc

    if isinstance(raw_report, list):
        if len(raw_report) != 1 or not isinstance(raw_report[0], dict):
            raise DraftChangelogError(
                "Ingest report JSON must be an object or single-element list of one JSON object"
            )
        report_data = raw_report[0]
    elif isinstance(raw_report, dict):
        report_data = raw_report
    else:
        raise DraftChangelogError("Ingest report JSON must be an object or single-element list")

    clean_unseen = _extract_clean_unseen(report_data)
    total_clean = _extract_total_clean(report_data, clean_unseen, existing_clean)
    s4_outcome = _extract_s4_outcome(report_data, total_clean)
    clean_reason = _sanitize_field(reason)

    return (
        f"SPLITS_SHA256: {sha} | {resolved_date} | "
        f"{clean_reason}; clean_unseen={clean_unseen}; total_clean={total_clean}; S4={s4_outcome}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Draft a Section 12 SPLITS_SHA256 change-log line (print-only)"
    )
    parser.add_argument("--splits", type=Path, required=True, help="Path to splits.json")
    parser.add_argument("--ingest-report", type=Path, required=True, help="Path to OOF ingest report JSON")
    parser.add_argument("--date", type=str, default=None, help="Entry date YYYY-MM-DD (default: today UTC)")
    parser.add_argument("--existing-clean", type=int, default=15, help="Existing clean unseen count (default: 15)")
    parser.add_argument("--reason", type=str, default="post-OOF re-split", help="Change-log reason text")
    args = parser.parse_args(argv)

    try:
        line = build_changelog_entry(
            splits_path=args.splits,
            ingest_report_path=args.ingest_report,
            date_str=args.date,
            existing_clean=args.existing_clean,
            reason=args.reason,
        )
    except DraftChangelogError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
