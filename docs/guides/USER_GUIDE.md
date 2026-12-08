# User guide

For people using the ARGUS desktop agent. The README has a step-by-step walkthrough with the sample
Terraform; this guide explains each screen and what to do when something goes wrong.

## Installing

- **Windows:** run the installer (or unzip the portable build) and start ARGUS. The build is not code-signed yet,
  so Windows SmartScreen may ask you to confirm; check the SHA-256 published with the release first.
- **macOS / Linux:** run from source; see [docs/deployment/DEPLOYMENT.md](../deployment/DEPLOYMENT.md).

ARGUS opens your browser at `http://127.0.0.1:8742/`. Always open the dashboard from the tray icon or that address:
the page carries a session token, and other pages cannot talk to the agent.

## Screens

| Screen | What it shows | What you do there |
|---|---|---|
| **Overview** | Headline for the latest scan, findings waiting for you, the fix plan summary, scan time | Start a scan; jump to the next thing to fix |
| **Setup** | Agent, OPA, model and AWS readiness; scanner-role templates and commands | Fix anything red before scanning AWS |
| **Attack Map** | Assets and the modeled paths between them; node details | Mark crown jewels and entry points (triggers a re-scan) |
| **Inventory** | Every resource the scan read, and the coverage table (what was complete, partial, unreadable or out of scope) | Check what was *not* checked before trusting a clean result |
| **Plan** | The fix set chosen for a budget of K fixes; joint improvement first, then each fix's leave-one-out share (modeled exposure) | Pick how many fixes to take on |
| **Approvals** | Each finding with the drafted change, gate checks, privacy receipt and trust decision | Approve, export `.patch`, open a PR, copy an AWS CLI fix, re-scan, download the audit ZIP |
| **Compliance** | DPDP rule status from the latest scan; approved-but-unverified fixes still count as open | Track readiness; give reviewers evidence |
| **Privacy Proof** | Receipts: which fields a model was shown, what was masked, the digest of the record | Confirm what left the airlock |
| **Pipeline / Architecture / Docs / Results** | How the system works; fictional walkthroughs; benchmark reports | Learn; no data changes |

### Finding states

| Label | Meaning |
|---|---|
| Open | The latest scan reports it |
| Approved, awaiting verification | A person approved the fix; nothing has been confirmed in your infrastructure |
| Patch exported / PR opened, awaiting verification | The change left ARGUS; apply or merge it, then re-scan |
| Verified | A re-scan that covered the resource no longer reports it |
| Not re-checked | The last re-scan could not read the resource, so ARGUS cannot say |
| Escalated | No safe draft was produced (or the change is disruptive, e.g. RDS encryption); fix it by hand |

## Scanning AWS safely

1. In **Setup → Scanner role**, deploy `ArgusScannerRole` with CloudFormation (or create an SSO permission set from
   the policy JSON). It can read configuration metadata only and is denied object, secret and database reads.
2. Log in as usual (`aws sso login --profile …`).
3. **New scan → Live AWS (Read-Only)**: choose the profile or role, add accounts and regions.
4. If the IAM guard refuses the identity, it lists the permissions that are too broad; use the scanner role instead
   of an administrator identity.

## Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| Every page shows "Missing or invalid ARGUS session token" | The agent restarted (new token) or the page was opened from another address | Reopen the dashboard from the tray icon or `http://127.0.0.1:8742/` |
| "Host not allowed" | The page was opened through a hostname other than `127.0.0.1` / `localhost` | Use the loopback address, or add the host to `ARGUS_ALLOWED_HOSTS` |
| Pages show an error and "results from the scan taken …" | The agent stopped or a refresh failed; the last results are kept and labelled | Start ARGUS again, then refresh |
| Port 8742 already in use | Another ARGUS instance is running | Use that instance, or start from source with `--port` |
| Scan finished but the gate shows "not run" | OPA was not found | Reinstall, or set `OPA_BIN` to the `opa` binary; **Setup** shows the status |
| Findings escalate instead of getting a draft | No local model, or no template for that rule | Expected without a model; fix by hand or install a model (see the model-management proposal) |
| AWS scan fails before reading anything | The IAM guard refused an over-privileged identity, or the SSO session expired | Use `ArgusScannerRole` / the permission set; run `aws sso login` again |
| Coverage shows "unreadable" for some controls | The identity lacks a read permission, or a service is off in that region | Deploy the current scanner-role template (it lists every action the scanner uses) |
| A fix you applied is still open after re-scan | The change did not reach the scanned source (wrong branch/folder/account), or the re-scan could not read the resource | Check the scan target and the coverage table; re-scan the same target |
| `git apply` fails on an exported patch | The file changed since the scan | Re-scan, then export again |
| Open PR fails | `git` or `gh` is not installed or not logged in, or no push rights | Install and log in to `gh`, or use **Export .patch** |
| The finding ID changed after a re-scan | IDs are numbered per scan | Follow the rule and resource names (known issue K-12) |

Logs are in `%LOCALAPPDATA%\ARGUS\logs` (or `$ARGUS_DATA_DIR/logs`). When reporting a problem, include the log and
the scan ID, never your credentials.
