# ARGUS documentation

Start with the [README](../README.md) for the overview and a walkthrough you can run in a few minutes.
The complete product and technical documentation is also available as a Word document,
[Product_and_Technical_Documentation.docx](Product_and_Technical_Documentation.docx), generated from these files
by [`tools/docs/build_product_docx.py`](../tools/docs/build_product_docx.py).

## Product

| Document | For |
|---|---|
| [product/EXECUTIVE_SUMMARY.md](product/EXECUTIVE_SUMMARY.md) | One-page summary: what ARGUS is, where it stands, what blocks a launch |
| [product/PRODUCT_OVERVIEW.md](product/PRODUCT_OVERVIEW.md) | What ARGUS is, objectives, users, functionality, user journeys |
| [product/ROADMAP.md](product/ROADMAP.md) | What comes next, ordered by dependency |
| [guides/USER_GUIDE.md](guides/USER_GUIDE.md) | Using the dashboard, finding states, scanning AWS safely, troubleshooting |
| [dpdp-mapping-table.md](dpdp-mapping-table.md) | How checks map to DPDP Rules 6, 7, 8 and 15 |
| [privacy-receipt-schema.md](privacy-receipt-schema.md) | What a privacy receipt contains |
| [GLOSSARY.md](GLOSSARY.md) | Terms |

## Architecture and API

| Document | For |
|---|---|
| [architecture/SYSTEM_ARCHITECTURE.md](architecture/SYSTEM_ARCHITECTURE.md) | Components, request flow, data model, finding lifecycle, stack |
| [api/API_REFERENCE.md](api/API_REFERENCE.md) | Every HTTP route, access rules, statuses |
| [api/INTEGRATION_MATRIX.md](api/INTEGRATION_MATRIX.md) | Which dashboard action calls which route and what it writes |

## Deployment, security and testing

| Document | For |
|---|---|
| [deployment/DEPLOYMENT.md](deployment/DEPLOYMENT.md) | Runtime modes, building the desktop app, running from source, connecting AWS, hosted preview |
| [../deploy/aws/argus-readonly-permission-set.md](../deploy/aws/argus-readonly-permission-set.md) | Scanner role and permission set |
| [security/SECURITY_REVIEW.md](security/SECURITY_REVIEW.md) | Threat model, controls, findings fixed, residual risks |
| [../SECURITY.md](../SECURITY.md) | Reporting a vulnerability |
| [testing/TESTING.md](testing/TESTING.md) | Test suites, CI, what is manual |

## AI

| Document | For |
|---|---|
| [ai/MODEL_MANAGEMENT_PROPOSAL.md](ai/MODEL_MANAGEMENT_PROPOSAL.md) | Proposal for model selection and management (awaiting approval) |
| [PHASE6_RESULTS.md](PHASE6_RESULTS.md), [PHASE7_RESULTS.md](PHASE7_RESULTS.md) | M1/M2 evaluation and Phase 7 integration results |

## Engineering and release

| Document | For |
|---|---|
| [release/PRODUCTION_READINESS_REPORT.md](release/PRODUCTION_READINESS_REPORT.md) | Launch readiness, P0–P3 items, evidence |
| [engineering/EXECUTION_TRACKER.md](engineering/EXECUTION_TRACKER.md) | Task status for the production-readiness work |
| [engineering/PROJECT_AUDIT.md](engineering/PROJECT_AUDIT.md) | Audit of the code base and what changed |
| [engineering/FEATURE_MATRIX.md](engineering/FEATURE_MATRIX.md) | Feature status by runtime mode, with tests |
| [engineering/KNOWN_ISSUES.md](engineering/KNOWN_ISSUES.md) | Open problems and decisions waiting on owners |
| [engineering/TECHNICAL_DECISIONS.md](engineering/TECHNICAL_DECISIONS.md) | Decisions and their reasons |
| [DEPLOYMENT_AND_ONBOARDING_PLAN.md](DEPLOYMENT_AND_ONBOARDING_PLAN.md) | Longer-term deployment and onboarding plan |
| [../CHANGELOG.md](../CHANGELOG.md), [../CONTRIBUTING.md](../CONTRIBUTING.md) | Changes; how to contribute |

## Archive (historical, not product documentation)

Research design documents, phase plans, reports and decision logs are kept for the record. They describe the
system at the time they were written and may not match the current product:
`ARCHITECTURE.md`, `ARGUS_v3_Tiered_Privacy_First_Remediation.md`, `ARGUS_Phase3_Prioritization_Engine.md`,
`ARGUS_Phase5_Execution_Plan.md`, `ARGUS_TEAM_DASHBOARD_AND_SYSTEM_CONTEXT.md`, `PHASE*_*.md`, `phase*/`,
`phase2_*.md` … `phase4_*.md`, `decisions-log.md`, `proposals/`, `api-contract.md`, `hackathon/`, `paper/`, `poster/`.
