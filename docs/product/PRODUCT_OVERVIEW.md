# Product overview

## What ARGUS is

ARGUS is a desktop security tool for small teams that run AWS and Terraform. It reads infrastructure code or
live AWS configuration, works out which misconfigurations an attacker could chain together, proposes the
smallest set of fixes that cuts the most modeled exposure, drafts each fix as a reviewed patch, and keeps the
evidence a reviewer needs for India's DPDP Rules. Analysis runs on the customer's own machine; nothing is sent
to the ARGUS team.

ARGUS is a **decision and evidence tool, not an auto-remediation service**. It never changes infrastructure
itself: a person approves each fix and applies it through their normal process, and a re-scan confirms it.

## Business objectives

| Objective | How the product supports it | Measure |
|---|---|---|
| Cut time from scan to the first meaningful fix | Ranked fix plan with a budget slider instead of a flat alert list | Time from install to first exported patch |
| Make fixes safe to apply | Every draft passes a verification gate and a human review; patches are validated with `git apply --check` | Share of exported patches that apply cleanly and clear on re-scan |
| Give compliance officers evidence they can hand over | DPDP rule status, privacy receipts, self-verifying audit export | Audit exports produced per customer |
| Keep customer data on customer hardware | Local agent, read-only scanner role, privacy airlock, remote tier off by default | No customer data held by ARGUS |

Pricing, packaging and go-to-market are not defined in this repository and are not assumed here.

## Target users

| Persona | Context | Primary goals | Main screens |
|---|---|---|---|
| **Founder-engineer** at a 2–20 person startup | Owns AWS and Terraform part-time; no security team | Fix what matters first without breaking production | Overview, Plan, Approvals |
| **Security analyst / DevOps engineer** | Responsible for cloud posture across a few accounts | Understand attack paths; verify fixes landed | Attack Map, Inventory, Approvals |
| **Compliance officer / DPO** | Must show DPDP technical safeguards | Readiness status and evidence for reviewers | Compliance, Privacy Proof, audit ZIP |
| **Evaluator** (prospective customer) | Wants to see the product before installing | Understand value with no setup | Hosted preview (fictional data) |

## Functionality

| Area | Capabilities |
|---|---|
| Sources | Terraform folder; Git repository (https/ssh); `terraform show -json` plan; live AWS through an SSO/CLI profile or `ArgusScannerRole` (several accounts and regions) |
| Analysis | Coverage per account/region/control; attack graph; Personalized PageRank; interdiction fix plan with modeled exposure and leave-one-out attribution; crown-jewel and entry-point marks |
| Fix drafting | T0 templates; T1 local model (optional); T2 remote model (opt-in); T3 escalation; privacy airlock and receipts before any model |
| Checks | OPA/Rego (CIS and DPDP mappings), modeled graph exposure, intent, no new principals |
| Review | Approve (stays open), export `.patch`, open a pull request, copy an AWS CLI fix, re-scan to verify |
| Evidence | DPDP rule status, privacy receipts, audit log with checkpoint, audit ZIP with verifier |
| Operations | Setup and health checks, scan history, scanner-role templates, Windows tray app |

## User journeys

### J1. First run (no AWS needed)

1. Install the Windows app (or run from source). The tray icon opens the dashboard on `127.0.0.1`.
2. Overview says **No scan yet**. **Setup** shows engine, OPA and optional model status.
3. **New scan → GitHub / Local Terraform**: pick a folder or paste a repository URL. Progress shows each stage.
4. Overview shows the headline, waiting findings and the fix plan; Compliance shows DPDP rule status.

### J2. Fix and confirm

1. **Approvals**: open a finding, read the diff, gate checks and privacy receipt; click **Approve fix**. The finding reads *Approved, awaiting verification* and still counts as open.
2. **Export .patch** (or **Open PR**, or **Copy AWS CLI fix** for console-made resources) and apply it through the normal process.
3. **Re-scan to verify**. Fixes the re-scan covered and no longer sees become **Verified**; anything it could not check stays open as *not re-checked*.

### J3. Connect live AWS

1. **Setup → Scanner role** shows the CloudFormation commands with an ExternalId, or the policy JSON for an SSO permission set.
2. **New scan → Live AWS (Read-Only)**: choose a profile (or role ARN + ExternalId), extra accounts and regions.
3. The IAM guard screens the identity; the scan records coverage; the Inventory lists every resource read.

### J4. Hand evidence to a reviewer

1. **Compliance** shows rule status with the scan time and coverage.
2. **DPDP Audit ZIP** contains findings, compliance, receipts, coverage, the audit log, a checkpoint and `verify_audit_chain.py`.
3. The reviewer runs the verifier; the officer stores the checkpoint outside ARGUS.

### J5. Evaluate without installing

The hosted preview shows the same dashboard with a fictional company. It cannot scan, and anything typed into
its connect dialog is not stored.

## What ARGUS does not do

- Apply changes to infrastructure, or approve its own fixes (M2 is not certified).
- Certify DPDP compliance; it produces technical evidence for an assessment.
- Read data-plane content (S3 objects, secrets, database rows).
- Provide multi-user accounts, billing or a hosted SaaS backend.
