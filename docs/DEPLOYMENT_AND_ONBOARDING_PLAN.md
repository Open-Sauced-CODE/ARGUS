# ARGUS Deployment and Customer Onboarding Plan

> **Status:** proposed and open for team review. Last updated 2 Dec 2026.
> **Target milestone:** Techfest × AWS Campus to Cloud Demo Day, 17 Dec 2026 (code freeze 15 Dec).
> **Scope:** how a real startup installs ARGUS, connects its AWS accounts and repos **safely**, gets **real** findings, and sees them on the dashboard. It also covers how we deploy the public portal and ship the product.
> **Out of scope here:** Phase 6 M2 work (still in progress) and the dashboard visual redesign. The redesign has its own backlog in [§12](#12-deferred-dashboard-backlog).

Every claim about the current code cites a file and line so it can be checked. If you find something missing or wrong, see [§15](#15-how-to-contribute-to-this-plan).

---

## Table of contents
1. [Summary](#1-summary)
2. [Where we are today](#2-where-we-are-today-verified-in-code)
3. [How startups actually run AWS and code](#3-how-startups-actually-run-aws-and-code)
4. [Design principles](#4-design-principles)
5. [How ARGUS attaches safely: connection modes](#5-how-argus-attaches-safely-connection-modes)
6. [The ArgusScannerRole and permission set](#6-the-argusscannerrole-and-permission-set)
7. [Real data end to end](#7-real-data-end-to-end)
8. [Making every dashboard page real](#8-making-every-dashboard-page-real)
9. [Deployment architecture (hybrid)](#9-deployment-architecture-hybrid)
10. [Install paths and the setup checklist](#10-install-paths-and-the-setup-checklist)
11. [The startup's journey (demo script)](#11-the-startups-journey-demo-script)
12. [Deferred dashboard backlog](#12-deferred-dashboard-backlog)
13. [Schedule, owners and testbed](#13-schedule-owners-and-testbed)
14. [Verification checklist](#14-verification-checklist)
15. [How to contribute to this plan](#15-how-to-contribute-to-this-plan)
16. [Open questions](#16-open-questions)
17. [Sources](#17-sources)

---

## 1. Summary

- **Deployment model: hybrid.**
  - A **public portal on AWS** (CloudFront + S3 + a small EC2 API) that holds **no customer data**. It hosts the showcase, the docs and the downloads.
  - A **local agent** that runs on the customer's own machine, or later inside their own AWS account. It scans, builds the attack graph, plans fixes, runs the local model and verifies patches. Nothing goes to the ARGUS team.
- **How customers connect:**
  - **A.** Terraform repo or `terraform plan` JSON. No cloud access needed.
  - **B.** Their existing **AWS SSO profile** with a read-only permission set.
  - **C.** A per-account **ArgusScannerRole** (one-click CloudFormation, or a StackSet for an organization) assumed with a per-install **ExternalId**.
  - **D. (After Demo Day)** A **GitHub Action** in their own CI.
- **Install paths:** Windows installer (exists), Docker Compose (new), and pip/CLI (new). All three end at the same local dashboard and a `/setup` checklist.
- **To do now** (in parallel with Phase 6, not touching `ml/`):
  1. Lock down the local agent. Any website can currently drive it.
  2. Stop the showcase over-claiming (fake 0.98 auto-apply, silent mock data, stale metrics).
  3. Unblock non-Windows dashboard builds.

---

## 2. Where we are today (verified in code)

| Area | Current state | Evidence |
|---|---|---|
| Local agent | Windows tray app serving the backend and dashboard on `127.0.0.1:8742` (`local_agent` mode) | `local_engine/desktop_main.py`, `backend/api_server.py:33` |
| Public portal | `cloud_showcase` mode on one EC2 t3.micro, **plain HTTP**, IP `13.201.224.53`, deployed with scp | `packaging/deploy_ec2.ps1`, `docs/hackathon/Build_Summary.md` |
| Terraform scan | Recursive `.tf`/`.tfvars`/`.tf.json` via `python-hcl2`, then OPA (or a Python mirror if OPA is missing) | `local_engine/scanners/terraform_scanner.py` |
| GitHub scan | Shallow `git clone` of a URL; `file://` currently allowed | `local_engine/repo_manager.py` |
| Live AWS scan | boto3, **single account, single region**. Supports `profile`, `role_arn` and `external_id` (AssumeRole). Runs `iam_guard` first. | `local_engine/scanners/aws_scanner.py:36-104` |
| Identity guard | Reads the scanning identity's policies and blocks if any Allow grants a data-plane read. Handles `:assumed-role/` identities, which includes SSO roles. Ignores Deny, conditions, permission boundaries and SCPs. | `privacy/iam_guard.py:18-49, 107-140` |
| Graph | In-memory `LocalCartographySession` answers the frozen Cypher in `risk/attack_graph.py`. **Neo4j and Cartography are not used at runtime** (dev/research only). | `local_engine/graph/inmemory_session.py` |
| Pipeline | scan → graph → PPR → MILP (budgets 0..10) → Airlock → T0 → T1 (Ollama) → OPA gate → status | `local_engine/pipeline_orchestrator.py` |
| State | SQLite `argus_state.db` in `%LOCALAPPDATA%\ARGUS` or `~/.argus` | `local_engine/state_store.py`, `local_engine/paths.py` |
| Dashboard data | `safeFetch` **silently** falls back to bundled mock JSON whenever a call fails | `dashboard/src/api/index.ts:48-78` |
| Remediation output | "Approve" only flips status. The `.patch` file is templated HCL without hunk headers, with hardcoded values (`10.0.0.0/16`, `central-dpdp-audit-logs`). | `backend/api_server.py` (`approve_finding`), `local_engine/hcl_writer.py` |
| M2 / autonomy | Not wired at runtime. `tau_star.json` is not certified. Autonomy is OFF. | `docs/PHASE6_RESULTS.md`, `docs/PHASE7_HANDOFF.md` |
| Model weights | Not distributed: `model_packs[].download_url: null` | `releases/manifest.json` |
| Containers / pip | Compose runs only Neo4j. No agent Dockerfile, no `pyproject.toml`, no CLI. | `docker-compose.yml` |

### 2.1 Known problems that matter for real customers

1. **The local agent can be driven by any website.**
   - `_cors_origin()` returns `*` for unknown origins and always sends `Access-Control-Allow-Private-Network: true` (`backend/api_server.py:2162-2178`).
   - There is no token and no Host-header check.
   - So a malicious page open in the user's browser could POST `/api/scan/aws` with a profile name and read back the findings and account ID, clone `file://` paths, or trigger model pulls.
2. **The showcase contradicts our own claims.**
   - In non-local mode, findings are marked `APPLIED` with a hardcoded confidence of `0.98` (`backend/api_server.py:1712-1722`), while the README says autonomy is OFF.
   - `/api/tenant/connect` invents `48 nodes / 112 edges` (`backend/api_server.py:1334-1371`).
3. **The portal uses one shared global state.** One visitor's approve or reset changes what everyone sees (`STATE = StateManager()`, `backend/api_server.py:1487`).
4. **Fake compliance inputs.**
   - `account_mfa_enabled: True` is hardcoded (`aws_scanner.py:432`).
   - CloudTrail counts as "enabled" if any trail exists; `IsLogging` is not checked.
   - There are no GuardDuty or S3 lifecycle checks.
5. **Scanner coverage.**
   - No pagination on IAM/EC2/RDS list calls, so large accounts are silently truncated.
   - No EC2 instances, instance profiles or Lambda roles, so real lateral paths are missing.
   - Every bucket is treated as a crown jewel (`pipeline_orchestrator.py:88-117`).
6. **The airlock fails open.** On an airlock exception, raw attributes still go to T0/T1 (`pipeline_orchestrator.py:398-433`). The model is local, but the privacy receipt is then misleading.
7. **The build only works on Windows.** `@rollup/rollup-win32-x64-msvc` is a hard devDependency (`dashboard/package.json:23`).

---

## 3. How startups actually run AWS and code

Target customer: an Indian startup, university IT team or public portal team with roughly 2–20 engineers and **no dedicated SecOps**, who must show DPDP Rules 2025 safeguards.

### 3.1 Accounts
- **Early stage:** a single AWS account, often with the root user and a few IAM users holding access keys.
- **Growing:** **AWS Organizations**, often set up through **Control Tower**, with a few accounts. A typical small layout:

  ```
  Management (billing, Organizations, Identity Center)
  ├── Security / Log Archive   (CloudTrail org trail, GuardDuty, Config aggregator)
  ├── Prod
  ├── Staging
  └── Dev / Sandbox
  ```
- **What this means for ARGUS:** we must scan **several accounts and regions**, and accounts can belong to an Organization. The scanner is single-account and single-region today.

### 3.2 Human access
- **IAM Identity Center (SSO)** with **permission sets** and mandatory MFA. Engineers run `aws sso login --profile prod-readonly`, and the CLI caches short-lived credentials.
- Older or smaller setups still use IAM users with long-lived keys in `~/.aws/credentials`.
- **What this means for ARGUS:** the lowest-friction live scan reuses the engineer's existing SSO profile, scoped to a read-only permission set. No new credentials are created.

### 3.3 Machine and CI access
- Terraform lives in a **GitHub repo** and is deployed by **GitHub Actions** using **OIDC** to assume an IAM role, with no stored keys.
- Some changes still happen by hand in the console ("ClickOps"), so live state drifts from the code.
- **What this means for ARGUS:**
  - Scanning only infrastructure-as-code misses ClickOps; scanning only live state misses problems before deploy. **We need both.**
  - ARGUS can later run **inside the customer's own CI** and still never send anything to us.

### 3.4 Security tools they may already know
- **Prowler** (open source): runs locally with `prowler aws -p <profile>` and asks for the AWS-managed **SecurityAudit + ViewOnlyAccess** policies.
- **Commercial CSPMs** (Wiz, Prisma Cloud, Elastic, Sysdig, Qualys and others) onboard by having the customer create a **cross-account IAM role** that trusts the vendor's AWS principal, with an **`sts:ExternalId`** condition. The role is usually deployed with a **CloudFormation** "Launch Stack" link, or a **StackSet** across an Organization.
- **AWS Config** with an **organization aggregator** gives a SQL-like inventory across accounts and regions, but only for resource types the recorder is configured to record.
- **What this means for ARGUS:** reuse the onboarding flow people already know (Launch Stack, StackSet). Our difference is that **the role trusts the customer's own account, never an ARGUS-owned account.** There is no third party in the trust chain.

---

## 4. Design principles

1. **Zero egress to us.** Scanning, graph, model inference, patches and receipts run on hardware the customer controls. The public portal never receives customer data.
2. **Read-only and metadata only.** Use `SecurityAudit` and `ViewOnlyAccess`, plus an explicit Deny on data-plane reads. `iam_guard` checks the identity before any read and fails closed.
3. **Temporary credentials only.** Use SSO sessions or AssumeRole (1-hour sessions). Never ask for or store long-lived keys.
4. **ExternalId per install.** Generate a fresh random ID for each install and store it locally. Well-Architected lists reusing external IDs as an anti-pattern.
5. **Be honest in the UI.** Every page says whether it shows **live** or **demo** data, which account and region, and when it was scanned. Skipped checks (no OPA, no model, airlock failure) are shown, not hidden.
6. **Humans apply changes.** ARGUS proposes verified patches (PR or patch export, or a CLI command for ClickOps findings). It does **not** apply changes while M2 is uncertified.
7. **One agent, many wrappers.** Windows, Docker and pip all run the same `backend/api_server.py` in `local_agent` mode with the same `/setup` checks.

---

## 5. How ARGUS attaches safely: connection modes

| # | Mode | What the user does | Who holds credentials | What ARGUS reads | Best for | Status |
|---|---|---|---|---|---|---|
| **A** | Terraform repo (local folder or `git clone`) | Picks a folder or pastes a GitHub URL | Their own git credentials (ssh-agent / credential manager) | `.tf` / `.tfvars` / `.tf.json` | First scan with zero cloud access; pre-deploy checks | **Exists.** Needs `file://` rejected. |
| **A′** | Terraform **plan JSON** | `terraform plan -out tf.plan && terraform show -json tf.plan > plan.json`, then drops the file in | None for ARGUS. Terraform used their creds, and we never see state or creds. | `resource_changes[].change.after`, with modules and variables resolved | Repos with heavy modules or variables, which raw HCL parsing misses | **New:** `scanners/tfplan_scanner.py` |
| **B** | AWS SSO / CLI profile | `aws sso login --profile X`, then chooses X in ARGUS | Short-lived SSO credentials on the laptop | Control-plane metadata via `List*`/`Describe*`/`Get*` | Single account, fastest live scan | **Exists** (`profile=`). Needs a permission-set template and docs. |
| **C** | ArgusScannerRole per account | Clicks "Launch Stack" (or deploys a StackSet), then pastes the role ARN(s) | Base identity (B) assumes the role with ExternalId | Same as B, across N accounts | Organizations and a repeatable, auditable identity | **Partial.** AssumeRole and ExternalId exist (`aws_scanner.py:36-66`). Needs the template, account loop and UI. |
| **D** | ARGUS GitHub Action | Adds `.github/workflows/argus.yml` | GitHub OIDC → their own read-only role | Repo, plan JSON, optionally live state | PR gating and nightly scans; output to SARIF, PR comments and an artifact the dashboard imports | **After Demo Day** (stretch) |

### 5.1 Trust model (what can go wrong, and what stops it)

| Threat | Control |
|---|---|
| Malicious website drives the local agent (CSRF / DNS rebinding) | Per-launch token, Host allowlist, strict CORS (§12.0, item 1) |
| Scanner identity can read customer data | `iam_guard` blocks before scanning. Role's inline Deny on data-plane actions. Only managed read-only policies. |
| Confused deputy (someone else triggers our role use) | Trust is the customer's own account or a specific SSO role ARN, plus a unique ExternalId. There is no ARGUS principal. |
| Long-lived key leakage | Only SSO and AssumeRole sessions. The UI refuses to store keys. |
| Secrets or PII reaching the model | Airlock projection, tokenization and scrubbing, then leak-check, which must **fail closed** (§8). |
| A wrong patch gets applied | OPA gate, then human approval (PR review). No auto-apply while M2 is uncertified. |
| Tampered installer | HTTPS (CloudFront) + published `SHA256SUMS` (+ Authenticode signing after Demo Day) |

---

## 6. The ArgusScannerRole and permission set

### 6.1 CloudFormation template: `deploy/aws/argus-scanner-role.yaml` (new)

**Parameters**
- `ExternalId`: required, generated by ARGUS per install and pre-filled in the Launch Stack link.
- `TrustedPrincipalArn`: defaults to `arn:aws:iam::${AWS::AccountId}:root`. It can be narrowed to a specific SSO role, for example `arn:aws:iam::<acct>:role/aws-reserved/sso.amazonaws.com/<region>/AWSReservedSSO_ArgusReadOnly_*`.

**Resources**
- `AWS::IAM::Role` named `ArgusScannerRole`:
  - **Trust:** `sts:AssumeRole` by `TrustedPrincipalArn`, with `Condition: StringEquals: sts:ExternalId: !Ref ExternalId`.
  - **Managed policies:** `arn:aws:iam::aws:policy/SecurityAudit`, `arn:aws:iam::aws:policy/job-function/ViewOnlyAccess`.
  - **Inline policy `ArgusDenyDataPlane`:** `Effect: Deny` on the same actions as `privacy/iam_guard.py:FORBIDDEN_ACTIONS`:
    ```
    s3:GetObject, s3:GetObjectVersion,
    secretsmanager:GetSecretValue, secretsmanager:BatchGetSecretValue,
    ssm:GetParameter, ssm:GetParameters, ssm:GetParametersByPath,
    kms:Decrypt,
    dynamodb:GetItem, dynamodb:BatchGetItem, dynamodb:Query, dynamodb:Scan,
    rds-data:ExecuteStatement, rds-data:BatchExecuteStatement, rds-db:connect,
    athena:StartQueryExecution, redshift-data:ExecuteStatement,
    sqs:ReceiveMessage, kinesis:GetRecords
    ```
  - `MaxSessionDuration: 3600`. Tags `argus:managed=true`, `argus:purpose=read-only-posture-scan`.

**Outputs:** `RoleArn`.

**Notes**
- `iam_guard` ignores Deny statements (§2). If a managed policy ever adds a forbidden Allow, `iam_guard` still **blocks** the scan. That is the intended fail-closed behaviour, and the Deny is defence in depth.
- `s3:ListBucket` (in SecurityAudit) is on the `iam_guard` **watchlist**. It is reported as a warning because object **keys** can contain personal data. Document this honestly in the UI.
- Before Demo Day, run `iam_guard` against the deployed role and paste the output into this doc (§14).

### 6.2 Organizations: `deploy/aws/argus-scanner-stackset.yaml` (new)
- The same role, deployed with **service-managed StackSets** to an OU, so every current and future account gets it.
- Document the command:
  ```bash
  aws cloudformation create-stack-set --stack-set-name ArgusScanner \
    --template-url https://<portal>/downloads/aws/argus-scanner-role.yaml \
    --permission-model SERVICE_MANAGED --auto-deployment Enabled=true,RetainStacksOnAccountRemoval=false \
    --capabilities CAPABILITY_NAMED_IAM --parameters ParameterKey=ExternalId,ParameterValue=<uuid>
  aws cloudformation create-stack-instances --stack-set-name ArgusScanner \
    --deployment-targets OrganizationalUnitIds=<ou-id> --regions ap-south-1
  ```

### 6.3 SSO permission set (mode B): `deploy/aws/argus-readonly-permission-set.md` (new)
- Steps for an Identity Center admin:
  1. Create the permission set `ArgusReadOnly` with SecurityAudit + ViewOnlyAccess and the same inline Deny.
  2. Assign it to the engineers who will run ARGUS, on the target accounts.
  3. Engineers run `aws configure sso` once and `aws sso login` before each scan.

### 6.4 Launch Stack link (built by the dashboard)
```
https://console.aws.amazon.com/cloudformation/home?region=ap-south-1#/stacks/quickcreate
  ?templateURL=https://<portal>/downloads/aws/argus-scanner-role.yaml
  &stackName=ArgusScanner
  &param_ExternalId=<per-install uuid>
```
- The ExternalId is generated by a new helper in `local_engine/paths.py` (`get_or_create_external_id()`) and saved to `<data_dir>/external_id`.

---

## 7. Real data end to end

### 7.1 Target flow
```
 SOURCES                          NORMALISE                         ANALYSE (exists)                     SERVE               DASHBOARD
 ───────                          ─────────                         ───────────────                      ─────               ─────────
 A  .tf / git clone ──┐
 A′ plan.json (new) ──┤      Resource rows                   LocalCartographySession                SQLite state        Overview · Map · Plan
 B  SSO profile ──────┼──▶  {account, region, type, id,  ──▶  → build_attack_graph → PPR     ──▶   (state_store)  ──▶  Approvals · Compliance
 C  role × N accounts ┘      attrs, tags, source=iac|live,     → Rego findings → MILP                /api/*              Proof · Inventory (new)
                             data_class}                       → Airlock → T0/T1 → OPA gate                              Drift IaC vs live (later)
```

### 7.2 Scan lifecycle API (new; replaces the fake connect progress)
- `POST /api/scan/{terraform|tfplan|github|aws}` returns `{ scan_id }` immediately and runs in a background thread.
- `GET /api/scan/{scan_id}/status` returns:
  ```json
  { "scan_id": "…", "state": "running|done|failed",
    "stage": "auth_check|enumerate|graph|risk|plan|remediate|gate|done",
    "progress": 0.0-1.0,
    "counts": { "accounts": 2, "regions": 3, "resources": 412, "nodes": 380, "edges": 911, "findings": 37 },
    "warnings": ["s3:ListBucket granted (watchlist)", "OPA missing: gate skipped"],
    "error": null }
  ```
- The Connect modal polls this endpoint. It replaces the fixed timers and hardcoded counts (`StartupConnectModal.tsx:399-437`).

### 7.3 AWS scanner work (`local_engine/scanners/aws_scanner.py`)
| # | Work item | Detail |
|---|---|---|
| S1 | Pagination | Use paginators for `list_users`, `list_roles`, `list_policies`, `list_access_keys`, `describe_security_groups`, `describe_db_instances`, etc. Reuse the pattern in `iam_guard._paged`. |
| S2 | Multiple regions | Scan `approved_regions`, or all enabled regions from `ec2.describe_regions(AllRegions=False)`. IAM and S3 listing are global; do them once. |
| S3 | Multiple accounts | Accept `targets: [{profile? , role_arn?, external_id?, label?}]`. Scan each target, tag rows with `account_id`, and merge. ARNs keep nodes unique across accounts. |
| S4 | Real control signals | `iam.get_account_summary()["SummaryMap"]["AccountMFAEnabled"]` replaces the hardcoded `True`. `cloudtrail.get_trail_status(Name).IsLogging`. `guardduty.list_detectors` + `get_detector` (Rule 7). `s3.get_bucket_lifecycle_configuration` (Rule 8). |
| S5 | Attack-path resources | EC2 instances (public IP, attached SG, instance profile → role), Lambda functions (execution role, function URL auth type), KMS key policies (metadata only). |
| S6 | Data classification | Read resource tags. `DataClassification` ∈ {personal, sensitive, confidential} or `argus:crown-jewel=true` marks crown jewels instead of "every bucket". |
| S7 | Throttling and resilience | `botocore.config.Config(retries={"mode": "adaptive", "max_attempts": 10})`. A failure in one service or region becomes a warning, not a failed scan. |
| S8 | Tests | `botocore.stub.Stubber` unit tests for S1–S4 in a new `local_engine/tests/test_aws_scanner.py`. |

### 7.4 Terraform plan scanner (`local_engine/scanners/tfplan_scanner.py`, new)
- Input: the output of `terraform show -json`.
- Map `resource_changes[]` (`type`, `address`, `change.after`) to the same resource rows the HCL scanner produces, then reuse the same Rego evaluation path (`ml/real_data/rego_runner.py`).
- Advantage: modules, variables and `count`/`for_each` are already resolved by Terraform. We never touch state files or cloud credentials.

### 7.5 Pipeline fixes (`local_engine/pipeline_orchestrator.py`)
- **Crown jewels and entry points:** use the S6 tags, plus user marks stored in SQLite, instead of treating every bucket as a jewel and every user as an entry (lines 88-117). Internet-facing SGs, public Lambda URLs and IAM users with active keys are entry points.
- **Airlock fails closed:** on exception, skip T1 and mark the finding `ESCALATED` with reason `airlock_error` (lines 398-433).
- **Gate skipped is visible:** when OPA is missing, set `gate_status: "SKIPPED_NO_OPA"` rather than treating the gate as passed (line ~475).

---

## 8. Making every dashboard page real

| Page | Today | What makes it real | Files |
|---|---|---|---|
| **Header (all pages)** | No indication of mock vs live; always-green status dot (`NavRail.tsx:137-147`) | `safeFetch` returns `{data, source, fetchedAt}`. A **source pill** shows "Live · acct 1234…5678 · ap-south-1 · scanned 3 min ago" or "Demo data". The status dot reflects `/api/health`. | `dashboard/src/api/index.ts`, `components/layout/HeaderBar.tsx`, `NavRail.tsx` |
| **Connect / Setup** | Simulated progress, hardcoded counts | §7.2 scan lifecycle. New `/setup` checklist (§10.2). Launch Stack link (§6.4). Multi-target form (profiles / role ARNs). | `components/startup/StartupConnectModal.tsx`, new `pages/SetupPage.tsx`, `backend/api_server.py` |
| **Overview** | Live after a scan, but the graph ignores budget K | Pass interdiction into `AttackGraphCanvas` (the prop exists but is unused). Headline computed by one shared helper. | `pages/OverviewPage.tsx`, `components/graph/AttackGraphCanvas.tsx` |
| **Attack Map** | Live graph; crown jewels = all buckets | Tag-based jewels (S6), a "mark as sensitive / entry point" toggle in `NodeDetailPanel` (new `POST /api/graph/nodes/{id}/marks`), and an account/region filter | `pages/MapPage.tsx`, `components/map/*` |
| **Plan (MILP)** | Live | Account/region filter; budget per account (later) | `pages/PlanPage.tsx` |
| **Approvals** | "Approve" flips status only | **IaC findings:** "Export patch" (valid unified diff that `git apply` accepts) and "Open PR" (local `git` + `gh` with the user's credentials). **Live/ClickOps findings:** "Copy AWS CLI fix" for a human to run. Status flow: `NEEDS_APPROVAL → PATCH_EXPORTED / PR_OPENED → VERIFIED` (after re-scan). | `pages/ApprovalsPage.tsx`, `local_engine/hcl_writer.py`, `backend/api_server.py` |
| **Compliance (DPDP)** | Rego results live, but some inputs fake; % never recomputes | Real S4 signals; recompute % after each scan or approval | `pages/CompliancePage.tsx`, `dashboard/src/api/index.ts:99-103` |
| **Privacy Proof** | Real receipts in local mode | Airlock fails closed (§7.5); receipt messages are computed, not static | `pages/ProofPage.tsx` |
| **Inventory** (new) | — | Table: account · region · resource type · count · source (IaC/live) · last scanned · warnings | new `pages/InventoryPage.tsx`, new `GET /api/inventory` |
| **Drift** (later) | — | For resources present in both IaC and live: attributes that differ, which is how ClickOps shows up | later |
| **Results / Architecture / Docs / Downloads** | Static content | Fix stale metrics (94.5% → 95.21%, from `/api/benchmarks`); otherwise fine for now | `NavRail.tsx:47`, `OverviewPage.tsx:214`, etc. |

**Showcase (public portal) behaviour**
- It stays a demo, but is **labelled** as one.
- Mutating calls (approve, run, reset, connect) become **stateless**. The server computes and returns the result, and the browser keeps per-visitor state, so visitors no longer overwrite each other.
- Outcomes follow `decide()` semantics: uncertified means `human_review`. **Remove the 0.98 auto-apply branch.**

---

## 9. Deployment architecture (hybrid)

```
 ┌─────────────────────────── PUBLIC — AWS ap-south-1 (no customer data) ───────────────────────────┐
 │  Route 53 (optional custom domain) + ACM cert                                                     │
 │  CloudFront (HTTPS, caching, WAF optional)                                                        │
 │    ├─ /*            → S3  argus-portal     dashboard dist built for cloud_showcase (OAC, private) │
 │    ├─ /downloads/*  → S3  argus-releases   installer, portable zip, docker-compose.yml,           │
 │    │                                        SHA256SUMS, manifest.json, CFN templates (OAC)         │
 │    └─ /api/*        → EC2 t3.micro         backend/api_server.py cloud_showcase (stateless demo)  │
 │                         SG: CloudFront managed prefix list only · SSM agent · no SSH key           │
 │  Hugging Face  → argus-m1-sft Q4_K_M GGUF  (ollama pull hf.co/<org>/<repo>:Q4_K_M) · S3 mirror    │
 │  GHCR          → ghcr.io/open-sauced-code/argus-agent:<version>                                   │
 └───────────────────────────────────────────────────────────────────────────────────────────────────┘
                         │  downloads only (installer / image / wheel / model)
                         ▼
 ┌─────────────────────────── CUSTOMER SIDE (all sensitive work) ────────────────────────────────────┐
 │  ARGUS Local Agent  127.0.0.1:8742   token + Host check + strict CORS                             │
 │    backend/api_server.py (local_agent) · dashboard dist · OPA (bundled) · SQLite + Fernet vault   │
 │    optional: Ollama :11434 + argus-m1 model                                                       │
 │    ├─ repos: user's own git credentials                                                          │
 │    └─ AWS: SSO profile (B) / ArgusScannerRole + ExternalId (C) — read-only, temporary creds       │
 └───────────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 9.1 Portal infrastructure as code: `deploy/aws/portal/` (new Terraform)
- Two S3 buckets: `argus-portal` and `argus-releases`, with Block Public Access on, SSE-S3, versioning on, and access logs.
- CloudFront distribution with Origin Access Control and three cache behaviours. The `/api/*` behaviour uses caching disabled and the AllViewer origin request policy.
- EC2 t3.micro (Ubuntu 24.04):
  - Elastic IP; IAM instance profile with `AmazonSSMManagedInstanceCore`.
  - Security group allows port 8000 only from the CloudFront origin-facing managed prefix list.
  - User data installs Python and the `argus.service` unit.
- `deploy/aws/argus.service` (systemd):
  - Runs `python deploy_dashboard.py --port 8000` as a non-root `argus` user.
  - `Restart=always`, `Environment=ARGUS_RUNTIME_MODE=cloud_showcase`, and `ARGUS_PORTAL_ORIGIN=https://<domain>`.
  - This unit is missing from the repo today.
- **Demo bonus (dogfooding):** run ARGUS's own Terraform scanner on `deploy/aws/portal/` and show it is clean.
- **Rollback:** keep the current EC2 at `13.201.224.53` running until the CloudFront URL has been verified for 48 hours.

### 9.2 Release pipeline: `.github/workflows/release.yml` (new; triggered on tag `v*`)
| Job | Runner | Steps |
|---|---|---|
| `dashboard` | ubuntu | `npm ci`, typecheck, build (`VITE_RUNTIME=cloud`, and a second `local` build), upload as artifacts |
| `windows` | windows-latest | Download pinned `opa.exe` (checksum verified), PyInstaller via `packaging/argus.spec`, `ARGUS.exe --smoke-test`, Inno Setup, portable zip |
| `wheel` | ubuntu | `python -m build`, with the dashboard dist as package data |
| `docker` | ubuntu | Build `deploy/docker/Dockerfile.agent`, push to GHCR (`linux/amd64` + `linux/arm64`) |
| `publish` | ubuntu | `SHA256SUMS`, GitHub Release, OIDC assume-role, `aws s3 sync` to `argus-releases` and `argus-portal`, CloudFront invalidation, SSM `send-command` to pull and restart the API |

- This replaces `packaging/deploy_ec2.ps1`, which uses scp with `StrictHostKeyChecking=no` and a `.pem` at the repo root.
- `.github/workflows/tests.yml` additions:
  - a dashboard job (typecheck + build on Linux)
  - `opa test policy/`
  - `prioritize/tests`
  - the new `local_engine/tests`

### 9.3 Later: "ARGUS in your account" (after Demo Day)
- The same `argus-agent` container runs as a **scheduled ECS Fargate task** (or a small EC2 instance) in the customer's **own** security account.
- **Triggers:** nightly via EventBridge Scheduler, plus EventBridge rules on CloudTrail management events (security group, bucket policy or IAM changes) for near-real-time re-scans of changed resources.
- **Output:** scan bundles go to the customer's own S3 bucket, and the local dashboard (or an internal-only dashboard behind their SSO) imports them.
- This gives continuous monitoring and drift alerts **without** breaking zero egress to us.

---

## 10. Install paths and the setup checklist

### 10.1 Three install paths, one agent
| Step | Windows installer | Docker Compose | pip / CLI |
|---|---|---|---|
| **Get** | Portal → Downloads → `ARGUS-Setup-vX-win64.exe` (check SHA-256) | `curl -O https://<portal>/downloads/docker-compose.yml` | `pipx install <argus-package>` |
| **Run** | Tray app starts the agent and opens `http://127.0.0.1:8742/#t=<token>` | `docker compose up -d`; `docker compose logs agent` prints the tokenised URL | `argus serve` (opens the browser) |
| **Check** | `/setup` | `/setup` or `docker compose exec agent argus doctor` | `argus doctor` and `/setup` |
| **AWS credentials** | Native `~/.aws` and SSO cache | Mount `~/.aws:/home/argus/.aws:ro`. SSO profiles inside containers can break on cache paths, so the documented fallback is `aws configure export-credentials --profile X --format env > .argus.env` and `env_file: .argus.env`. Short-lived; delete after use. | Native |
| **Repos** | Folder picker | Mount `./infra:/workspace:ro`; the UI shows a path field (no native picker in headless mode) | `argus scan terraform ./infra` |
| **Model (optional)** | `/setup` → Pull model (needs Ollama for Windows) | `docker compose --profile model up -d` (`ollama/ollama` service) | `argus model pull` |
| **Uninstall** | Windows Apps & Features; data in `%LOCALAPPDATA%\ARGUS` | `docker compose down -v` | `pipx uninstall`; data in `~/.argus` |

### 10.2 `/setup` checklist (new page; backed by `GET /api/local/doctor`)
| # | Check | Source of truth (existing code) | States |
|---|---|---|---|
| 1 | Engine running and token valid | `/api/health` | ok |
| 2 | OPA policy engine | `local_engine/paths.find_opa_binary` | bundled / found on PATH / **missing → gate will be skipped** |
| 3 | Local model (T1) | `local_engine/ollama_manager.check_ollama_status` + tags | T0-only / Ollama missing / model missing → Pull or Import GGUF / ready |
| 4 | M2 trust model | `local_engine/paths.get_m2_status` | "Awaiting certification: every fix needs human approval" |
| 5 | Source connected | scan history in `state_store` | none / IaC / live (accounts × regions) |
| 6 | AWS identity safe | `privacy/iam_guard` result of the last live scan | pass / watchlist warnings / blocked |
| 7 | Disk space | `shutil.disk_usage(data_dir)` | ok / low |

In the public portal the same route renders **"Get ARGUS on your machine"**: the three install tabs with copy-paste commands.

### 10.3 New packaging files
- `requirements-runtime.txt`: minimal, pinned runtime dependencies (networkx, scipy, pulp, highspy, cryptography, boto3, python-hcl2, jsonschema; plus pystray and Pillow on Windows). Keep `requirements.txt` for dev/research. Today it is a pip-freeze dump that misses `python-hcl2`, `highspy`, `pystray` and `Pillow`.
- `pyproject.toml` (hatchling): packages `backend`, `local_engine`, `risk`, `prioritize`, `privacy`, `remediate`, `ml/mutation_engine/qa` (gate), with `policy/` and the dashboard dist as package data. Console script `argus = local_engine.cli:main`.
- `local_engine/cli.py`: `serve`, `doctor [--install-opa]`, `scan {terraform,tfplan,github,aws}`, `model {pull,import,status}`, `report --out audit.zip`. It reuses `deploy_dashboard.py`, `run_local_scan_pipeline`, `ollama_manager` and `hcl_writer`.
- `deploy/docker/Dockerfile.agent`, multi-stage:
  1. `node:20` builds the dashboard.
  2. `python:3.12-slim` installs `requirements-runtime.txt` and a pinned static OPA binary (checksum verified).
  3. Runs as non-root user `argus` with `ARGUS_DATA_DIR=/data` and `ARGUS_HEADLESS=1`. It binds `0.0.0.0` inside the container via a new `ARGUS_BIND_HOST`. Compose publishes **only** `127.0.0.1:8742:8742`.
- `docker-compose.yml` rewrite: `agent` (default), `ollama` (profile `model`), `neo4j` + `cartography` (profile `research`). Also align the `seed_neo4j.py` default password with compose.
- Windows build: `packaging/build_win.ps1` and `argus.spec` download a pinned `opa.exe` instead of the hardcoded `D:\opa\opa.exe`.
- Model pack:
  - Publish `argus-m1-sft` Q4_K_M plus its Modelfile to Hugging Face (S3 mirror), after the licence check in §16.
  - Fill `model_packs[].ollama_pull_ref` and `download_url` in `releases/manifest.json` and in `packaging/update_manifest.py`.
  - Fix the committed Modelfiles that point at a personal `C:\Users\…\Downloads` path.

---

## 11. The startup's journey (demo script)

The persona is a founder-engineer at a fictional Mumbai health-tech startup. They have two AWS accounts (prod, staging), SSO, and Terraform in GitHub deployed via GitHub Actions OIDC.

1. **Discover.** Open the portal (HTTPS), read the "zero egress" explanation, then go to **Get ARGUS** and choose Windows, Docker or pip.
2. **Install and launch.** The browser opens the local dashboard with its token. `/setup` shows: engine ✓, OPA ✓, model (optional), source ✗.
3. **First scan with no cloud access.** Point ARGUS at the Terraform repo, or `plan.json`.
   - Findings, attack paths, the K-fix plan and the DPDP score appear in about 10 s.
   - The header pill reads **Live · IaC · scanned just now**.
4. **Connect live AWS.**
   - *Single account:* run `aws sso login --profile prod-readonly`, then choose the profile.
   - *Organization:* click **Launch Stack** (ExternalId pre-filled), paste both role ARNs, and press Scan.
   - The progress panel streams `auth_check → enumerate → graph → plan → remediate → gate`.
   - The `iam_guard` result is shown, including the honest watchlist warning for `s3:ListBucket`.
5. **Understand.**
   - Overview: "N fixes remove most of your exposure."
   - Attack Map: path from the internet-facing SG (the ClickOps change that IaC missed) to the `DataClassification=personal` bucket.
   - Plan slider: K = 1 → 3 → 5.
6. **Fix.**
   - Approvals → an IaC finding → **Open PR**. A real PR appears in their repo; the diff has passed the OPA gate.
   - The ClickOps finding → **Copy AWS CLI fix**.
   - M2 badge: "Awaiting certification: human approval required."
7. **Prove.** Compliance shows DPDP Rules 6/7/8 status and the Rule 15 residency flag. Privacy Proof shows the receipt for every model call. **Export audit ZIP** for the compliance officer.
8. **Verify.** Merge the PR, run CI apply, then **Re-scan**. The finding moves to `VERIFIED` and the DPDP % rises.

---

## 12. Deferred dashboard backlog

This was found in the code audit. Not scheduled until Phase 6 closes, **except §12.0**.

### 12.0 Do now (small, high-impact, no `ml/` changes): **implemented 2 Dec 2026, pending review**

1. ✅ **Local-agent lockdown** (`backend/api_server.py`):
   - **Session token.** A per-launch token (`ARGUS_SESSION_TOKEN` overrides it) is required on every `/api/*` route except `/api/health` and `/api/local/status`.
     - The local agent embeds the token as `<meta name="argus-token">` in the `index.html` it serves. Other origins cannot read that page.
     - The SPA sends it as `X-Argus-Token`. The audit ZIP download link passes it as `?argus_token=`.
   - **Host allowlist.** Only loopback Host values are accepted, which blocks DNS rebinding. Extra hosts can be added with `ARGUS_ALLOWED_HOSTS`.
   - **Strict CORS.**
     - No `*`.
     - Loopback dev origins are allowed, but still need the token.
     - Portal origins (exact match, plus `ARGUS_PORTAL_ORIGINS`) may reach only the two probes.
     - `Allow-Private-Network` is sent only on those probes.
   - **Redacted status.** Without a token, `/api/local/status` returns a redacted payload: no AWS profiles, paths or scan history.
   - **Framing blocked.** The local `index.html` is served with `X-Frame-Options: DENY`, `frame-ancestors 'none'` and `no-store`.
   - **Local repo URLs rejected.** `/api/scan/github` rejects `file://` and `http://` repo URLs. Local folders go through the Terraform folder option.
   - **Portal → local switch.** "Switch to local engine" on the public portal now **navigates to** `http://127.0.0.1:8742/` instead of calling it cross-origin (`dashboard/src/store/workspaceStore.ts`).
   - **Tests.** New tests are in `tests/test_hybrid_engine.py` (token, Host, CORS, index token, git URL rejection).
2. ✅ **Showcase honesty:**
   - **0.98 auto-apply branch removed.** Every gate-passing candidate is `NEEDS_APPROVAL` in both modes until M2 `decide()` is wired.
   - **New `DataSourcePill` in the header** shows one of:
     - "Offline demo data": an API call failed and bundled mock JSON is shown; it names the endpoints.
     - "Sample data · local engine".
     - "Live scan · local engine".
     - "Showcase · sample data".
   - **Stale metrics fixed.** The stale 94.5% / 94.48% / "4-Fold" / "Folds 0–3" copy now reads from the benchmark data (`dashboard/src/lib/metrics.ts`).
3. ✅ **Build:** `@rollup/rollup-win32-x64-msvc` moved to `optionalDependencies` (package.json + lockfile). `npm ci && npm run typecheck && npm run build` verified.

**Follow-ups from 12.0 (status as of 2 Dec 2026):**
- ✅ Seed findings (`F-auto-01..03` and the rest) in `backend/api_server.py` and `dashboard/src/mock/mockFindings.json` no longer claim auto-apply or carry M2 scores: `confidence: "n/a"`, `m2_confidence: null`, `certified: false`. The three "auto" ones are now "approved and applied by a human reviewer".
- ✅ Approving a finding records `APPROVED` (a human decision), not `APPLIED`; ARGUS never deploys a change itself. A showcase approval made while the server is unreachable is returned with `demo: true`.
- ✅ `test_cloud_showcase_endpoints_and_local_blocks` now compares against `releases/benchmarks.json` instead of hardcoded 94.48 / 150.
- ⏳ `releases/manifest.json` and `mockReleases.json` model-pack notes still say "94.48% (4-Fold)". The Downloads page now labels that as the release note at publish time and shows the current figure next to it. Fix it in `packaging/update_manifest.py` at the next public release.
- ⏳ `test_desktop_main_smoke_test_function` needs OPA on PATH or `OPA_BIN` (the packaged `ARGUS.exe` bundles it).

### 12.0b Dashboard and desktop functional pass (2 Dec 2026, local only, not deployed)
The "Pro SecOps dark" redesign was built and then **reverted at the team's request**: the dashboard keeps the original light UI (Newsreader + Hanken Grotesk). The redesign is kept in `git stash` ("dashboard redesign (Pro SecOps dark) - backup before revert to old UI"), so §12.1 is open again. Everything below was added **inside the existing UI**. The EC2 showcase was **not** updated.

**Connect and scan (§3.2 Connect/Setup, §3.4, §7.2)**
- ✅ Async scans: `POST /api/scan/{terraform|tfplan|github|aws}` with `async: true` returns `202 {scan_id}`. `GET /api/scan/{id}/status` reports the real stages (parse → graph → plan → gate → done), counts and warnings. A second scan while one runs gets `409 SCAN_IN_PROGRESS`. Also `GET /api/scans` and `POST /api/scan/rescan`.
- ✅ The Connect modal shows real progress (no more fake "48 nodes / 112 edges"), and accepts a `plan.json` file, several regions and extra role/profile targets.
- ✅ `scanners/tfplan_scanner.py` reads `terraform show -json` output. Sample: `testbeds/sample_tfplan/`.
- ✅ AWS scanner: several accounts (profile or role + ExternalId per target), several regions, EC2 instances, instance profiles, Lambda roles and S3 lifecycle. Each scan is preceded by the `iam_guard` identity check.

**Real data on every page (§3.2)**
- ✅ Crown jewels come from tags (`DataClassification`, `argus:pii`, …) or from manual marks (Auto/Yes/No in the map's node panel, stored in SQLite, applied by a re-scan). Without either, every bucket is treated as sensitive and a warning says so.
- ✅ Entry points come from real exposure: internet-facing security groups, EC2 instances with a public IP, Lambda function URLs without auth.
- ✅ The Privacy Airlock fails closed. The OPA gate result is shown as PASSED / REJECTED / SKIPPED_NO_OPA / NOT_RUN instead of being assumed.
- ✅ Header pill shows "Live scan · <source>" vs demo data. The Overview banner shows the real last-scan source, time, accounts and regions (no demo tenant text in local mode).
- ✅ The Plan and Overview headlines are honest when no fix lowers the modelled likelihood. If an attack path runs through an **AWS-managed policy** (for example `AdministratorAccess` on a Lambda role), the MILP cannot cut it, because `prioritize/` treats managed statements as non-actionable. The plan now names the policy and the principal to detach it from, and adds a scan warning.
- ✅ New **Inventory** page (`/inventory`): resources by account, region, type and source (IaC/live), with entry/crown flags and findings count.
- ✅ New **Setup & Health** page (`/setup`, `GET /api/local/doctor`): engine, OPA, Ollama/model, M2 autonomy, connected source, AWS identity safety and disk space, plus the scanner-role helper.
- ✅ Compliance % is recomputed after fixes; a re-scan moves fixed findings to a **Verified** tab.

**Fixes (§3.2 Approvals, Part 5 step 6)**
- ✅ `local_engine/remediation.py` builds a **real unified diff** against the user's `.tf` files, checked with `git apply --check`.
  - **Export patch:** writes the `.patch` file.
  - **Open PR:** creates branch `argus/fix-<id>` with git plumbing (the user's working tree and branch are never touched), pushes with the user's own git credentials, and opens a PR with `gh` if it is installed and logged in.
  - **AWS CLI fix:** for live-only (ClickOps) findings, shows the equivalent command for a human to run.
  - Nothing is ever auto-applied.
- ⏳ `cis.iam_no_full_admin` (wildcard IAM statements) has no automatic patch by design: a human must scope the policy.

**Scanner role (§2, Part 6)**
- ✅ `deploy/aws/argus-scanner-role.yaml` (SecurityAudit + ViewOnlyAccess + explicit data-plane Deny, ExternalId, 1 h sessions), `argus-scanner-stackset.yaml` for Organizations, and `argus-readonly-permission-set.md` for IAM Identity Center. The ExternalId is generated per install (`local_engine/paths.py`). The files are bundled in the desktop app; `GET /api/local/scanner-role` returns the deploy commands.
- ⏳ No one-click "Launch Stack" URL yet. That needs the template in a public bucket (§9).

**Desktop build**
- ✅ `packaging/build_win.ps1` and `argus.spec`: no hardcoded `D:\opa`. OPA comes from `-OpaBin`, `OPA_BIN`, PATH, or a pinned, SHA-256-checked download. Default builds go to `dist\local-release\` and never touch `releases\`. `deploy/aws` is bundled.

**Verified (2 Dec 2026)**
- ✅ pytest (`tests`, `risk/tests`, `privacy/tests`, `prioritize/tests`, contracts): all pass except `prioritize/tests/test_hygiene.py::test_allowed_paths_only_changed`, which fails whenever there are uncommitted changes outside `prioritize/`. `tools/check_frozen.py` OK. Dashboard typecheck and build are clean.
- ✅ The packaged `ARGUS.exe`:
  - `--smoke-test` passes 6/6 with the bundled OPA.
  - A 34-check end-to-end run passes: lockdown, async scan, 409, stages, inventory, export patch + `git apply`, PR branch push to a bare remote, approve, re-scan verify, compliance recompute, marks, `plan.json`, bad AWS profile.
  - A headless browser pass over all 13 routes shows 0 console errors and 0 failed API calls.

**Still open**
- ⏳ A real AWS scan against the multi-account testbed (§10) has not been run. The AWS path is covered by botocore Stubber tests only.
- ⏳ The `gh` PR path is untested here: `gh` is not installed. The git branch push is tested.
- ⏳ EC2 and Lambda appear in Inventory, and their roles become entry points. They are **not** graph nodes, because the frozen Cypher graph has no node types for them.
- ⏳ The scan job registry is in memory: a restart forgets running jobs (finished scans are in SQLite).
- ⏳ From 12.2: ESLint + Vitest, splitting the `api/index.ts` fallbacks, `Placeholders.tsx`. Also `Dockerfile.agent`, `pyproject` + CLI, portal Terraform and `release.yml` (Part 4).

### 12.1 Later: visual system ("Pro SecOps dark")
- CSS-variable tokens with dark as default and light as an option. Starting palette:
  - background `#0B0F14`, surface `#111821`, border `#253041`
  - text `#E6EBF2`, muted `#9AA6B5`
  - one teal accent `#2BB3A3`
  - severity: critical `#F04438`, high `#F79009`, medium `#EAB308`, low `#2E90FA`, pass `#12B76A`
  - Severity always has text or an icon alongside the color.
- Inter + IBM Plex Mono, **self-hosted** via `@fontsource` instead of Google Fonts (which also completes zero egress). Body text at least 12–14 px.
- UI kit in `src/components/ui/`: Button, Card, StatTile, SeverityBadge, Tabs (ARIA), Dialog (focus trap, Esc), Menu, DataTable, Skeleton, EmptyState, ErrorState, CopyButton. Use the already-installed `clsx` + `tailwind-merge`.
- Charts and the attack-graph canvas read token colors. This removes about 80 hardcoded hex values, including the off-palette `#52B2A0`.
- Navigation in three groups:
  - **Workspace:** Overview, Attack Map, Fix Plan, Approvals, Compliance, Privacy Receipts, Inventory
  - **Engine:** Setup, Live Pipeline
  - **About:** Results, Architecture, Docs, Downloads
- Responsive shell: the rail becomes icons-only below 1280 px and a drawer below 768 px. The runtime switch is visible at all widths.

### 12.2 Later: quality
- **Single source for metrics:** `src/lib/metrics.ts`, plus one `headlineFor()` (today `NUMBER_WORDS` is defined three times). Remove the literals 94.48, 31.0%, "14 findings", 189/189, 84 ms and "100% Certified".
- **Approvals:** a failed approve call shows an error, not success. ESCALATED findings explain why. Handle the `APPROVED` status.
- **States:** loading, empty and error states on every page, plus a root ErrorBoundary.
- **Accessibility:**
  - dialog roles; `htmlFor` on labels; no placeholder-only inputs
  - `focus-visible` rings; keyboard rows as `<button>`
  - Lucide icons instead of emoji or glyphs
  - canvas touch/wheel/pointerleave handling
  - contrast: `ink-faint` is 2.5:1 today
- **Large files to split:** `StartupConnectModal.tsx` (1,468 lines), `PipelinePage.tsx` (1,093), and about 240 lines of fallback content in `api/index.ts`. Share scenario data between Pipeline and Architecture.
- **Tooling:** ESLint + Vitest/RTL smoke tests; lazy-loaded routes; delete `Placeholders.tsx` and the unused API functions.

---

## 13. Schedule, owners and testbed

| Window | Work | Suggested owner |
|---|---|---|
| **Now → Phase 6 closes** (parallel; no `ml/` files) | §12.0 do-now fixes · `argus-scanner-role.yaml` + permission-set doc (§6) · scanner S1, S2, S4, S7, S8 (§7.3) · build the startup testbed (below) | backend + infra |
| **After Phase 6** | S3 multi-account · S5 and S6 · scan lifecycle API (§7.2) and real Connect progress · `tfplan_scanner` (§7.4) · valid patch / Open PR (§8) · Inventory page · airlock fail-closed and gate-skip visibility (§7.5) | backend + dashboard |
| **Final week (→ 15 Dec freeze)** | `Dockerfile.agent` + compose · `pyproject` + `argus` CLI · HF model pack · portal Terraform (§9.1) · `release.yml` (§9.2) · `/setup` page · clean-machine install tests ×3 · tag `v2.1.0` · demo video | all |
| **After Demo Day** | GitHub Action (mode D) · ARGUS in your account (§9.3) · AWS Config aggregator source · drift page · M2 `decide()` wiring per `docs/PHASE7_HANDOFF.md` · §12.1/§12.2 dashboard backlog · Authenticode signing · macOS/Linux desktop builds | — |

### 13.1 Realistic startup testbed (to be built; tear down after the demo)
- **AWS Organization** with 2 member accounts (`argus-tb-prod`, `argus-tb-staging`) and **IAM Identity Center** with an `ArgusReadOnly` permission set.
- **GitHub repo** `argus-testbed-infra` containing Terraform derived from `testbeds/sample_dpdp_infra/main.tf`, deployed by **GitHub Actions via OIDC**.
- **Planted issues:**
  - a public-ish S3 bucket tagged `DataClassification=personal`
  - an over-broad IAM role
  - unencrypted RDS (use the smallest instance class or snapshot-only to control cost)
  - CloudTrail created but logging stopped
  - one **ClickOps** change: an SG opened to `0.0.0.0/0` in the console, absent from the Terraform
- **ArgusScannerRole** deployed via StackSet to both accounts.
- **Cost guard:** an AWS Budgets alert at a small monthly limit, everything tagged `argus:testbed=true`, and a teardown script.

---

## 14. Verification checklist

**Safety**
- [ ] From a page on another origin, `fetch('http://127.0.0.1:8742/api/scan/aws', {method:'POST'})` fails: no CORS grant and a missing token.
- [ ] `curl -H "Host: evil.example" http://127.0.0.1:8742/api/findings` returns 403.
- [ ] Requests without a token return 401; `/api/health` still works.
- [ ] A `file:///` clone URL is rejected.
- [ ] `python -m privacy.iam_guard` against `ArgusScannerRole` passes with watchlist warnings only. Attaching a policy that allows `s3:GetObject` makes it block.
- [ ] Testbed CloudTrail shows only `List*`/`Describe*`/`Get*` (metadata) calls from the ARGUS session, and no data-plane calls.

**Real data**
- [ ] SSO-profile scan of prod finds every planted issue, including the ClickOps SG.
- [ ] Role-based scan across 2 accounts merges both, with account labels on nodes.
- [ ] A synthetic account with more than 100 IAM roles (Stubber test) is fully listed, so pagination works.
- [ ] Map shows a path from the internet-facing SG to the `DataClassification=personal` bucket.
- [ ] Plan slider changes the cut-set; Overview graph follows K.
- [ ] Open PR creates a PR whose diff applies cleanly; after merge and apply, re-scan clears the finding and the DPDP % rises.
- [ ] With the agent stopped, the dashboard pill says **Demo data**. With it running, every workspace page says **Live** with account, region and scan time.

**Install**
- [ ] Clean Windows VM, Ubuntu VM and macOS: all three install paths reach `/setup` all green (or T0-only without a model) and complete journey steps 3–7 (§11).
- [ ] Downloaded files match `SHA256SUMS`, served over HTTPS.

**Tests and CI**
- [ ] `pytest risk/tests privacy/tests ml/tests/test_contracts_doc.py` (existing) passes.
- [ ] New `local_engine/tests` (scanner Stubber tests, token/CORS tests) pass.
- [ ] `opa test policy/` passes.
- [ ] Dashboard `npm ci && npm run typecheck && npm run build` passes on Ubuntu CI.

**Portal**
- [ ] `https://<cloudfront>/` loads; `/api/health` reports `cloud_showcase`.
- [ ] Two separate browser sessions approving findings do not see each other's state.
- [ ] No finding shows `APPLIED` with confidence 0.98.

---

## 15. How to contribute to this plan

- **Add missing points** with a PR that edits this file. Put new items in the relevant section and tag them `**[proposed by <name>]**` until discussed.
- **Disagree with something?** Add a short "Alternative" bullet under the item with your reasoning. Don't delete the original until the team agrees, then record the decision in `docs/decisions-log.md`.
- **Claiming work:** put your name next to an item in §13, or open a GitHub issue named after the item ID (for example "S3 multi-account scanner") and link it here.
- **Keep it verifiable:** when you state what the code does today, cite `path:line`. When you state an AWS fact, add a source to §17.
- Known gaps the authors would especially like help on:
  - [ ] Exact least-privilege action list to **replace** SecurityAudit + ViewOnlyAccess (smaller blast radius than the managed policies).
  - [ ] How to present `s3:ListBucket` (object key names can contain personal data) as an opt-out in the role.
  - [ ] Azure/GCP: explicitly out of scope, but note what would be needed.
  - [ ] Pricing and cost estimate for the portal and the testbed.
  - [ ] Whether `terraform show -json` output can contain sensitive values (`sensitive = true` attributes are redacted by Terraform, but confirm and document).

---

## 16. Open questions

1. **Licence.** The repo `LICENSE` is "All Rights Reserved" and explicitly forbids downloading or running the software. Distributing an installer, Docker image or pip package to real users (and to judges) needs at least an evaluation licence or EULA from the copyright holders.
2. **Model licence.** `docs/PHASE6_RESULTS.md` §7 marks the base and fine-tuned model licence UNVERIFIED. Confirm before publishing the GGUF on Hugging Face.
3. **AWS Organization for the testbed.** Can the team create one (separate from personal accounts), and who pays?
4. **Domain.** A custom domain plus ACM certificate, or `*.cloudfront.net`?
5. **PyPI package name.** `argus` is very likely taken.
6. **Public-portal API.** Keep the EC2 `/api/*` showcase at all, or make the portal fully static (precomputed demo JSON in S3)? Fully static is cheaper and has no shared-state problem, but loses the "Run live on backend" button.

---

## 17. Sources

- AWS IAM, the confused deputy problem: <https://docs.aws.amazon.com/IAM/latest/UserGuide/confused-deputy.html>
- AWS IAM, access to AWS accounts owned by third parties (ExternalId): <https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_common-scenarios_third-party.html>
- AWS Security Blog, how to use external ID: <https://aws.amazon.com/blogs/security/how-to-use-external-id-when-granting-access-to-your-aws-resources>
- Well-Architected SEC03-BP09, share resources securely with a third party: <https://docs.aws.amazon.com/wellarchitected/latest/security-pillar/sec_permissions_share_securely_third_party.html>
- NCC Group, Demystifying AWS AssumeRole and sts:ExternalId: <https://www.nccgroup.com/research/demystifying-aws-assumerole-and-stsexternalid/>
- Elastic, Get started with CSPM for AWS (SecurityAudit, role-based onboarding): <https://www.elastic.co/docs/solutions/security/cloud/get-started-with-cspm-for-aws>
- Sysdig, connect AWS (CloudFormation / StackSets for organizations): <https://docs.sysdig.com/en/sysdig-secure/connect-aws/>
- Prisma Cloud, AWS organization onboarding: <https://pan.dev/prisma-cloud/docs/cspm/aws-cloud-organization-onboarding/>
- Qualys, create a role for cross-account access: <https://docs.qualys.com/en/etm/latest/mergedProjects/etm_connectors/aws/create_role.htm>
- AWS, multi-account strategy for small and medium businesses: <https://aws.amazon.com/blogs/mt/multi-account-strategy-for-small-and-medium-businesses>
- AWS Prescriptive Guidance, Control Tower landing zone authentication (Identity Center): <https://docs.aws.amazon.com/prescriptive-guidance/latest/designing-control-tower-landing-zone/authentication.html>
- Prowler, AWS authentication (SecurityAudit + ViewOnlyAccess, profiles): <https://docs.prowler.com/user-guide/providers/aws/authentication.md>
- AWS Config, querying the current configuration state (advanced query, aggregators): <https://docs.aws.amazon.com/config/latest/developerguide/querying-AWS-resources.html>
- AWS Prescriptive Guidance, centralized custom Checkov scanning (PR gating pattern): <https://docs.aws.amazon.com/prescriptive-guidance/latest/patterns/centralized-custom-checkov-scanning.html>
