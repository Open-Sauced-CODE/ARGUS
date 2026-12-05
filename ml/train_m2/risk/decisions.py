"""One decision per cluster (Shaurya-owned): the candidate the PIPELINE WOULD APPLY = first gate-passing fix draft in
sample order (v3 section 9.4). Calibration uses exactly this row per cluster; clusters with no passing draft are
counted separately and never as accepted."""
from __future__ import annotations

import pandas as pd


def select_decisions(
    frame: pd.DataFrame,
    *,
    prefer_source: str | None = None,
) -> pd.DataFrame:
    """Select one decision per cluster: first gate-passing fix draft in sample_idx order.

    Raises ValueError if any input_key has rows from both 'sft' and 'sft_oof' unless
    prefer_source is explicitly set to 'sft' or 'sft_oof'.
    """
    if frame.empty:
        return frame.copy()
    work = frame
    src_col = "source_generator" if "source_generator" in work.columns else (
        "generator" if "generator" in work.columns else None
    )
    if src_col is not None and "input_key" in work.columns:
        srcs_per_key = work.groupby("input_key", sort=False)[src_col].agg(set)
        colliding = {ik for ik, s in srcs_per_key.items() if {"sft", "sft_oof"}.issubset(s)}
        if colliding:
            if prefer_source not in ("sft", "sft_oof"):
                raise ValueError(
                    f"Collision on {len(colliding)} input_key(s) having both 'sft' and 'sft_oof'; "
                    "pass prefer_source='sft' or 'sft_oof' explicitly"
                )
            keep_mask = (~work["input_key"].isin(colliding)) | (work[src_col] == prefer_source)
            work = work[keep_mask]
    return work.sort_values(["input_key", "sample_idx"], kind="stable").groupby("input_key", sort=True).head(1).reset_index(drop=True)
