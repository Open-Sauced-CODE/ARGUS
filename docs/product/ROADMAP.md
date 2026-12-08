# Roadmap

Ordered by dependency, not by date: no dates are committed until the owner decisions in step 1 are made.
Item IDs refer to [KNOWN_ISSUES.md](../engineering/KNOWN_ISSUES.md) and the model-management decisions
(D1–D11) in [MODEL_MANAGEMENT_PROPOSAL.md](../ai/MODEL_MANAGEMENT_PROPOSAL.md).

## 1. Before any customer runs ARGUS (owner decisions)

- Licence that permits evaluation and commercial use (K-01).
- Model licence review and the derivative-work checklist for the fine-tuned model (K-02, D3).
- Code-signing certificate for the Windows installer (K-03).
- Privacy policy, terms of service and a support address (K-04).
- Approve or amend the model-management proposal (K-06, D1–D11).
- Turn on GitHub private vulnerability reporting (K-07).

## 2. Pilot readiness (engineering, after step 1)

- First CI run on GitHub and any Linux fixes it shows (K-11).
- Model management phases 1–2 from the proposal, if approved: digest-pinned model catalogue, consent-gated
  downloads, the configured Ollama address used for drafting (K-22, K-23, K-24).
- Domain and TLS for the hosted preview (K-05), when the deployment is unfrozen.
- One recorded run against a real sandbox AWS Organization: SSO profile and StackSet role (K-18).
- Real-model integration tests on a recorded hardware class (K-17).

## 3. Product hardening

- Stable finding IDs based on rule and resource (K-12).
- Surface the approval queue, audit log and trust status in the dashboard (K-13).
- Route-level code splitting for the dashboard bundle (K-14).
- macOS and Linux packages and a Docker image for the agent (K-16).
- Dependency, secret and SBOM scanning in CI; vault key in the OS keychain (security review RR-01, RR-05).
- Split `backend/api_server.py` into modules.
- Model management phases 3–5: health checks and hardware advice, an OpenAI-compatible provider, and an
  evaluation gate for any new model (A_val only).

## 4. Later, if pilots ask for it

From [DEPLOYMENT_AND_ONBOARDING_PLAN.md](../DEPLOYMENT_AND_ONBOARDING_PLAN.md), still unbuilt:

- An ARGUS GitHub Action for pull-request gating and scheduled scans in the customer's own CI.
- "ARGUS in your account": a scheduled task in the customer's security account that writes results to their own
  storage for the local dashboard to import.
- AWS Config aggregator as an optional inventory source; drift between Terraform and live AWS.
- Per-session state for the hosted preview (K-19); Presidio by default in the airlock (K-20).
- Accessibility audit against WCAG 2.1 AA; third-party timestamping of audit checkpoints.

## Not planned

- Applying changes to infrastructure automatically while M2 is not certified (K-10).
- An ARGUS-hosted cloud model (proposal D4).
- Reading data-plane content such as S3 objects, secrets or database rows.
