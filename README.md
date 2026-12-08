<div align="center">

# ARGUS

**Graph-driven risk prioritisation, reviewed fixes and DPDP evidence for AWS and Terraform**

*Find what an attacker would actually exploit. Fix it with a reviewed patch. Keep the evidence. Keep your cloud data on your own machine.*

[![Python](https://img.shields.io/badge/python-3.13-blue.svg)](https://www.python.org/)
[![OPA](https://img.shields.io/badge/policy-OPA%20%2F%20Rego-7D9199.svg)](https://www.openpolicyagent.org/)
[![Status](https://img.shields.io/badge/status-beta-orange.svg)](#status)
[![DPDP](https://img.shields.io/badge/maps%20to-India%20DPDP%20Rules%202025-green.svg)](#what-argus-does)
[![Licence](https://img.shields.io/badge/licence-proprietary-lightgrey.svg)](LICENSE)

<br/>

<img src="docs/assets/social_preview.png" alt="ARGUS" width="850" />

</div>

| Resource | Link |
| :--- | :--- |
| Hosted preview (fictional sample data, no scanning) | [http://13.201.224.53/](http://13.201.224.53/) |
| Documentation index | [docs/README.md](docs/README.md) |
| Product and technical documentation (Word) | [docs/Product_and_Technical_Documentation.docx](docs/Product_and_Technical_Documentation.docx) |
| Production readiness report | [docs/release/PRODUCTION_READINESS_REPORT.md](docs/release/PRODUCTION_READINESS_REPORT.md) |
| Code repository | [https://github.com/Open-Sauced-CODE/ARGUS](https://github.com/Open-Sauced-CODE/ARGUS) |

---

## The problem

Cloud breaches usually start with ordinary misconfigurations: public S3 buckets, wildcard IAM policies, unencrypted databases, logging switched off. Conventional scanners rank each finding on its own and leave small teams with hundreds of "critical" alerts, while attackers chain identity, network and storage weaknesses into multi-step paths. Pasting infrastructure configuration into a hosted AI service to get help exposes the topology and metadata you are trying to protect.

### Why it matters in India

India's Digital Personal Data Protection (DPDP) Rules, 2025 were notified on 13 November 2025, with most obligations taking effect in May 2027 ([DPDP mapping table](docs/dpdp-mapping-table.md)). Small engineering teams rarely have dedicated security staff, yet must show technical safeguards under **Rule 6** (encryption, access control, logging), **Rule 7** (breach detection readiness), **Rule 8** (retention and erasure) and **Rule 15** (cross-border transfer visibility). ARGUS produces technical evidence for those rules. It is not a certification and does not by itself establish compliance.

---

## Who it helps

| Persona | Need | Where in ARGUS |
| :--- | :--- | :--- |
| **Founder-engineer** | Fix the few misconfigurations that matter most without breaking production | Fix plan (`/plan`), reviewed patches and pull requests (`/approvals`) |
| **Security analyst** | Follow multi-step IAM and network paths instead of a flat alert list | Attack map (`/map`), inventory and scan coverage (`/inventory`) |
| **Compliance officer** | Track DPDP readiness and see exactly what any model was shown | DPDP view (`/compliance`), privacy receipts (`/proof`), audit export |

---

## What ARGUS does

| Stage | What happens | Code |
| :--- | :--- | :--- |
| **Scan** | Reads a Terraform folder, a Git repository, a `terraform show -json` plan, or live AWS control-plane metadata through a read-only identity. Records what was and was not covered. | `local_engine/scanners/` |
| **Model** | Builds an in-memory attack graph, scores assets with Personalized PageRank and picks a budget-limited set of fixes with a MILP interdiction model. Reductions are *modeled exposure*, not measured risk. | `risk/`, `prioritize/`, `local_engine/pipeline_orchestrator.py` |
| **Protect** | Before any model sees a finding, the Privacy Airlock keeps only the fields the rule needs, replaces identifiers with tokens, scrubs secrets and writes a privacy receipt. | `privacy/` |
| **Draft** | Deterministic templates first (T0); a local fine-tuned model through Ollama if installed (T1); an optional remote model only if you switch it on (T2); otherwise escalate to a person (T3). | `remediate/` |
| **Check** | Every draft passes a verification gate: OPA/Rego policy, modeled graph exposure, intent and no-new-principal checks. | `verify/`, `policy/` |
| **Review** | A person approves each fix. Approval does not deploy anything: you export a patch, open a pull request or copy an AWS CLI command, apply it yourself, and re-scan. Only a re-scan that covers the resource marks the fix verified. | `backend/`, `dashboard/` |
| **Evidence** | DPDP rule status, privacy receipts, and an audit log with a hash chain and checkpoint you can verify outside ARGUS. | `local_engine/state_store.py`, `local_engine/hcl_writer.py` |

> *Core idea: don't require the AI to be right. Require the checks to be strong, keep a person in the loop, and keep the AI blind to sensitive data.*

The confidence model (M2) that would allow automatic application is **not certified** ([docs/PHASE6_RESULTS.md](docs/PHASE6_RESULTS.md)), so automatic application is off and every fix goes to human review.

---

## Architecture

<div align="center">
  <img src="docs/assets/architecture.png" alt="ARGUS architecture" width="950" />
</div>

```mermaid
flowchart LR
    subgraph Sources["1. Sources (read-only)"]
        TF["Terraform folder / Git repo / plan JSON"]
        AWS[("AWS account(s)\nSSO profile or ArgusScannerRole")]
    end

    subgraph Agent["ARGUS local agent (127.0.0.1)"]
        Scan["Scanners + coverage"] --> Graph["In-memory attack graph\nPersonalized PageRank"]
        Graph --> Plan["Interdiction MILP\n(modeled exposure)"]
        Plan --> Airlock["Privacy Airlock\nprojection, tokens, scrubbing, receipt"]
        Airlock --> Tiers{"Fix drafting"}
        Tiers -->|T0| T0["Templates"]
        Tiers -->|T1| T1["Local model via Ollama\n(optional)"]
        Tiers -->|T2| T2["Remote model\n(off unless enabled)"]
        Tiers -->|T3| Human["Escalate to a person"]
        T0 & T1 & T2 --> Gate["Verification gate\nOPA/Rego + graph + intent + principal"]
        Gate --> Review["Human approval\n(M2 not certified: autonomy off)"]
        State[("SQLite state\naudit hash chain")]
    end

    TF & AWS --> Scan
    Review --> Out["Patch / pull request / AWS CLI command\n(you apply it)"]
    Out -->|re-scan| Scan
```

The dashboard is served by the agent on the same origin. The hosted preview runs the same dashboard against fictional sample data and cannot scan. Neo4j and Cartography are used only by research scripts (`risk/`, `seed_neo4j.py`), not by the agent.

---

## Status

| Capability | Status | Evidence |
| :--- | :--- | :--- |
| Terraform folder, Git repository and plan-JSON scans | Works | `tests/test_scan_jobs_api.py`, `tests/test_readme_walkthrough.py` |
| Live AWS scan (multi-account, multi-region, read-only, coverage recorded) | Works against stubbed AWS in tests; needs your own account to try for real | `tests/test_scan_jobs_api.py`, `local_engine/scanners/aws_scanner.py` |
| Scanner role (CloudFormation, StackSet, explicit metadata-only allowlist) | Works; cfn-lint and cfn-guard in CI | `deploy/aws/`, `tests/test_scanner_role_templates.py` |
| Attack graph, PageRank, interdiction plan | Works | `risk/tests`, `prioritize/tests` |
| Privacy Airlock, vault, receipts | Works | `privacy/tests` |
| T0 templates and verification gate | Works | `tests/`, `opa test policy/` |
| T1 local model | Works when Ollama and a model are installed; otherwise findings escalate | `remediate/local_model/`; real-model tests are manual |
| T2 remote model | Implemented, off by default | `remediate/remote_opt/` |
| Approval keeps findings open; re-scan verifies with coverage | Works | `tests/test_readme_walkthrough.py`, `tests/e2e/` |
| Patch export, pull request, AWS CLI fix | Works | `tests/test_scan_jobs_api.py` |
| Audit log hash chain, checkpoint, self-verifying export | Works | `tests/test_audit_chain.py` |
| M2 confidence model and automatic application | **Not certified; off** | [docs/PHASE6_RESULTS.md](docs/PHASE6_RESULTS.md) |
| Windows desktop installer | Builds; **not code-signed** | `packaging/` |
| macOS / Linux packages, Docker image | Not yet | [docs/release/PRODUCTION_READINESS_REPORT.md](docs/release/PRODUCTION_READINESS_REPORT.md) |

Known problems and open decisions: [docs/engineering/KNOWN_ISSUES.md](docs/engineering/KNOWN_ISSUES.md).

---

## Walkthrough

Every step below is automated in [`tests/test_readme_walkthrough.py`](tests/test_readme_walkthrough.py), so the numbers stay true. It needs no AWS account, no model and no GPU.

### 1. Install

Prerequisites: Python 3.13 (what CI uses), Node.js 20, Git, and [OPA v1.4.2](https://github.com/open-policy-agent/opa/releases/tag/v1.4.2) (on `PATH`, or set `OPA_BIN` to its path).

```bash
git clone https://github.com/Open-Sauced-CODE/ARGUS.git
cd ARGUS
python -m venv .venv
source .venv/bin/activate              # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements-ci.txt

cd dashboard && npm ci && npx vite build && cd ..
```

Check the install:

```bash
opa test policy/                       # PASS: 39/39
pytest tests -q                        # all pass; tests/e2e is skipped unless ARGUS_E2E=1
```

### 2. Start the local agent

Use a separate data folder so this run does not share state with an installed ARGUS app:

```bash
export ARGUS_DATA_DIR="$PWD/.argus-walkthrough"     # PowerShell: $env:ARGUS_DATA_DIR = "$PWD\.argus-walkthrough"
python deploy_dashboard.py --local --port 8743
```

Open `http://127.0.0.1:8743/`. The agent puts a session token into the page it serves, so open it from that address. The Overview says **No scan yet**: a fresh agent shows no sample data.

### 3. Scan the sample Terraform

Copy the sample so you can change it later: `cp -r testbeds/sample_dpdp_infra /tmp/argus-infra` (PowerShell: `Copy-Item -Recurse testbeds\sample_dpdp_infra $env:TEMP\argus-infra`).

In the dashboard click **New scan**, open **GitHub / Local Terraform**, choose the copy under **Scan Local Terraform Folder** and start the scan. Without a local model you should see:

- **12 findings**. 7 have a template fix that passed the verification gate; 5 (open security groups, a full-admin IAM policy, RDS encryption, detection) are escalated for a person to fix.
- **DPDP view**: Rule 6 encryption, Rule 6 public exposure and Rule 7 logging **failing**, Rule 8 retention **warning**, Rule 15 residency **passing**.
- **Attack map and fix plan** for the modeled paths to the personal-data bucket.

### 4. Approve a fix

Open **Approvals**, select *Turn on default encryption* (`cis.s3_default_encryption`) and click **Approve fix**. The finding reads **Approved, awaiting verification**. It still counts as open in the DPDP view, because nothing has changed in your infrastructure yet.

### 5. Apply it and re-scan

Click **Export .patch**. ARGUS writes `F-TF-001.patch` (or the ID shown) under `$ARGUS_DATA_DIR/exports/`. Apply it to the copy:

```bash
cd /tmp/argus-infra && git apply "$ARGUS_DATA_DIR/exports/F-TF-001.patch"
```

Click **Re-scan to verify**. The finding count drops from **12 to 10** (the same change also clears the related DPDP Rule 6a encryption finding) and the approved finding moves to **Verified**: confirmed by a re-scan that covered the bucket. The other findings stay open. Finding IDs are numbered per scan, so after a re-scan the same ID can name a different finding; follow the rule and resource names.

### 6. Keep the evidence

Click **DPDP Audit ZIP** in Approvals. Inside, `README.txt` explains the files; check the log with:

```bash
python verify_audit_chain.py audit_log.jsonl                          # exit 0: chain intact
python verify_audit_chain.py audit_log.jsonl --seq N --hash H         # also compare with a checkpoint you stored
```

A hash chain alone shows the log is internally consistent. To detect a rewritten log, record the checkpoint from `GET /api/audit-log/checkpoint` somewhere ARGUS cannot write (a ticket, an email to yourself) and compare later.

### Live AWS (optional)

Deploy the read-only scanner role from [`deploy/aws/`](deploy/aws/argus-readonly-permission-set.md) (or use an SSO permission set with the same policy), then click **New scan**, open **Live AWS (Read-Only)** and choose your profile, or a role ARN with its ExternalId, and the regions to scan. The IAM guard screens the identity before any read; the role's explicit allowlist is the actual control.

---

## Remediation tiers

| Tier | Engine | Data exposure | Status |
| :--- | :--- | :--- | :--- |
| **T0** | Deterministic templates for single-attribute S3 rules (`remediate/templates/`) | None (local code) | Implemented |
| **T1** | Fine-tuned `unsloth/Qwen3.5-4B` (M1) through Ollama on this machine (`remediate/local_model/`) | Airlock output, on this machine | Implemented; needs Ollama and a model |
| **T2** | Any OpenAI-compatible endpoint (`remediate/remote_opt/`) | Airlock output leaves the machine | Implemented; **off** unless `ARGUS_T2_ENABLED=true` |
| **T3** | Escalate to a person in `/approvals` | None | Implemented |

How models are chosen, installed and updated is under review: see [docs/ai/MODEL_MANAGEMENT_PROPOSAL.md](docs/ai/MODEL_MANAGEMENT_PROPOSAL.md).

---

## Results

Figures measured on inputs seen during model training are **in-sample** and are not estimates of performance on new infrastructure.

<details>
<summary>Metrics from committed reports (click to expand)</summary>

| Area | Metric and source | Caveat |
| :--- | :--- | :--- |
| **Network interdiction** | Beat naive and Stackelberg baselines in **43/50** (budget 2), **49/50** (budget 4) and **49/50** (budget 6) random graphs; mean solve time **35.3 ms** ([prioritize/benchmark_results.json](prioritize/benchmark_results.json)). | 50 synthetic random graphs, not production AWS accounts. |
| **M1 patch drafting (in-sample)** | On **181** common model-input keys, greedy gate pass rates were **99.4% (180/181)** for SFT and **98.3% (178/181)** for RFT vs **11.0% (20/181)** zero-shot ([report](ml/train_m2/out/reports/harvest_vs_phase5.md)). | Keys overlap training inputs (in-sample). |
| **M1 cross-fit OOF (partial)** | Across folds 0, 1 and 3, **105/105** unseen clusters passed the gate and **103/105** were minimal-correct ([oof_greedy_labels.md](ml/train_m2/out/reports/oof_greedy_labels.md), [near_dup_oof.md](ml/train_m2/out/reports/near_dup_oof.md)). | Folds 2 and 4 invalid; 22/105 near-duplicates flagged; M2 not certified. |
| **Counterfactual oracle** | **2,868 / 2,868** agreement across 14 rule families ([cf_validation_summary.md](ml/train_m2/out/reports/cf_validation_summary.md)). | Search is permissive on compound S3 rules. |
| **M2 label leak audit** | **18,607** label rows, **0** violations ([leak_audit.md](ml/train_m2/out/reports/leak_audit.md)). | Audits training-label partitioning, not runtime egress. |

</details>

---

## Limitations

- **No automatic fixes.** M2 is not certified, so every fix needs a person; ARGUS never changes your infrastructure itself.
- **Modeled, not measured, exposure.** Graph edge weights are heuristic; plan figures compare configurations, they do not predict breaches.
- **Coverage limits.** A finding is only as good as what the scanner could read. Unreadable settings are reported as unknown, not as failures, and the scan coverage table says what was not checked. CloudTrail and GuardDuty checks are recorded per region and account.
- **Evidence labels.** S3 shows configured controls and effective exposure separately. A Lambda function URL with `AuthType=NONE` is an entry point only when its resource policy lets anyone invoke it (or, conservatively, when that policy cannot be read). Network exposure is labelled by how much evidence supports it (configuration only, potential, or confirmed by an external reachability analysis). RDS encryption changes stay in human review because they need a migration.
- **DPDP scope.** Rules 6, 7 and 8 are checked through technical proxies; Rule 15 is a visibility flag. The output is evidence for an assessment, not a certification.
- **Platform.** The packaged app is Windows-only and not code-signed; other platforms run from source.

---

<details>
<summary>Repository layout (click to expand)</summary>

```text
ARGUS/
├── backend/              # HTTP API (local agent and hosted preview modes)
├── dashboard/            # React + TypeScript dashboard
├── deploy/aws/           # Scanner role CloudFormation, StackSet, policy JSON, cfn-guard rules
├── docs/                 # Product, architecture, API, guides, security, testing, release docs
├── local_engine/         # Desktop agent, scanners, pipeline, SQLite state, Ollama and OPA helpers
├── ml/                   # M1 training, M2 confidence model, mutation engine (research)
├── packaging/            # Windows installer build
├── policy/               # OPA Rego policies: CIS (generic/) and DPDP (dpdp/)
├── prioritize/           # Interdiction MILP
├── privacy/              # Airlock, vault, scrubbers, IAM guard
├── remediate/            # Patch-IR schema, templates (T0), local model (T1), remote tier (T2), compiler
├── risk/                 # Attack graph loader and Personalized PageRank
├── testbeds/             # Sample Terraform used in tests and the walkthrough
├── tests/                # API, scanner, pipeline, audit, walkthrough and browser (e2e) tests
├── tools/                # Ownership and frozen-contract checks
└── verify/               # Verification gate
```

</details>

---

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) for the workflow and checks, and [SECURITY.md](SECURITY.md) to report a vulnerability. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Team

Built by engineering students at **R. V. College of Engineering (RVCE)**:

* **Prabhav Tiwari** ([@prabhavtiwari](https://github.com/prabhavtiwari))
* **Shaurya Khanna** ([@khannashaurya0108-ux](https://github.com/khannashaurya0108-ux))
* **Yashraj**

ARGUS is proprietary software; see [LICENSE](LICENSE).
