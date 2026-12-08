# ARGUS Visual Assets

This directory contains visual assets used in repository documentation, presentations, and the GitHub project landing page.

All assets are generated with a fixed seed (`1337`) using [`scripts/make_assets.py`](../../scripts/make_assets.py) with the ARGUS dark palette (`#0d1117` background, `#2dd4bf` teal accent, `#f59e0b` amber warning/risk accent).

---

## Asset Inventory

| File | Resolution | Type | Description |
| :--- | :--- | :--- | :--- |
| [`social_preview.png`](social_preview.png) | 1280 × 640 px | **Decorative** | GitHub repository social preview card featuring project title, core value proposition, key capability badges, and an illustrative attack graph topology. |
| [`architecture.png`](architecture.png) | 1600 × 700 px | **System Diagram** | The local agent's 6-stage pipeline: Terraform / read-only AWS ingestion into an in-memory attack graph, Personalized PageRank risk scoring, budgeted interdiction, privacy airlock, tiered fix drafting (T0–T3), and the verification gate followed by human review (M2 not certified, autonomy off). Components that are not built yet would be drawn with dashed borders. |
| `attack_graph_scores.png` | — | **Data-Derived** | *Skipped (Honest Reporting)*: Standalone node-level PageRank scores dump is not committed to the repository; fabricated or synthetic graphs are explicitly omitted. |

---

## Regeneration

To regenerate all visual assets in this directory, run:

```bash
python scripts/make_assets.py
```
