# Security policy

ARGUS reads cloud configuration and infrastructure code, so a flaw in it can expose exactly the
information it is meant to protect. Please report problems privately and give us time to fix them.

## Supported versions

| Version | Supported |
|---|---|
| Latest release on the `main` branch | Yes |
| Older builds | No: update to the latest release |

## Reporting a vulnerability

1. **Preferred:** open a private report from the repository's **Security → Report a vulnerability** page
   (GitHub private vulnerability reporting).
2. **Alternative:** email the maintainers at `shaurya.khanna.0108@gmail.com` or `prabhavtiwari9@gmail.com`
   with the subject `[ARGUS Security]`.

Please include:

- the affected component (for example the local agent API, the Privacy Airlock, the IAM guard, a scanner,
  the verification gate or the dashboard) and the version or commit;
- steps to reproduce, or a minimal proof of concept;
- what an attacker gains.

Do not include real credentials, account IDs or customer data in a report. We aim to acknowledge reports
within 72 hours and will agree a disclosure date with you once a fix is available.

## In scope

- The local agent (`backend/api_server.py`, `local_engine/`): session-token bypass, Host-header or CORS
  bypass, path traversal, command injection through scan inputs, anything that lets a web page drive the agent.
- The Privacy Airlock and vault (`privacy/`): any way a secret or real identifier reaches a model prompt or
  a privacy receipt.
- The IAM guard and scanner role (`privacy/iam_guard.py`, `deploy/aws/`): any way the scanner reads data-plane
  content, or the role allows more than metadata reads.
- The verification gate (`verify/`, `policy/`): a patch that widens access, deletes resources or adds
  principals and still passes.
- The audit log: undetected edits to an exported log that carries a checkpoint.

## Out of scope

- The hosted preview serves fictional sample data only; findings that need it to hold real data do not apply.
- Issues that need an attacker who already controls the user's machine or AWS administrator credentials.
- Missing hardening headers on pages that carry no data.

## How ARGUS protects data (summary)

The full review is in [docs/security/SECURITY_REVIEW.md](docs/security/SECURITY_REVIEW.md).

- The local agent listens on `127.0.0.1` only, requires a per-launch session token on every data route,
  rejects non-loopback `Host` headers, and answers cross-origin requests only from loopback origins (still with
  the token) or from the configured portal origins for the token-free status probe.
- Live AWS scans use read-only, short-lived credentials (an SSO profile or `ArgusScannerRole` with an
  ExternalId and an explicit metadata-only allowlist). The IAM guard screens the identity before any read;
  it is a screening step, and the role policy is the control.
- Fix drafting runs on the machine. The remote model tier is off unless `ARGUS_T2_ENABLED=true`, and then
  receives only projected, tokenised and scrubbed records.
- The audit log is a SHA-256 hash chain. Recording a checkpoint (`/api/audit-log/checkpoint`) somewhere else
  lets you detect a rewritten log later; the chain alone cannot.

## Secrets in this repository

No real credentials, keys or customer data belong in this repository. Test fixtures use documentation values
such as `123456789012` and `AKIAIOSFODNN7EXAMPLE`. If you find a real secret in the code or the git history,
report it as above so it can be revoked first and then removed.
