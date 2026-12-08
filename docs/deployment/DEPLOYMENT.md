# Deployment

ARGUS has two deployable parts: the **local agent**, which customers run on their own machine, and the
**hosted preview**, a public page with fictional sample data. Customer data only ever lives with the agent.
The longer-term plan (Docker image, pip package, CloudFront portal, CI release pipeline) is in
[DEPLOYMENT_AND_ONBOARDING_PLAN.md](../DEPLOYMENT_AND_ONBOARDING_PLAN.md).

## 1. Runtime modes

| | Local agent | Hosted preview |
|---|---|---|
| `ARGUS_RUNTIME_MODE` | `local_agent` | `cloud_showcase` (default when unset) |
| Binds | `127.0.0.1:8742` (desktop app falls back to a free port) | `0.0.0.0:<port>` |
| Data | Real scans, SQLite under `ARGUS_DATA_DIR` (default `%LOCALAPPDATA%\ARGUS`, `~/.argus` elsewhere) | Fictional sample in memory, shared by all visitors, reset on restart |
| Access | Session token, loopback `Host`, restricted CORS | Public, no credentials |
| Can scan | Yes | No |

## 2. Local agent

### Windows desktop app

Build on Windows with Python, Node.js 20 and (for the installer) Inno Setup 6:

```powershell
.\packaging\build_win.ps1            # dashboard build, PyInstaller app, ARGUS.exe --smoke-test, portable ZIP, installer
```

Artifacts land in `dist\local-release\`. `-Release` also updates `releases\manifest.json` and writes to
`releases\files\`; use it only when cutting a public release. OPA is taken from `-OpaBin`, `OPA_BIN`, `PATH`, or
downloaded at the pinned version and checked against its SHA-256. The build is **not code-signed** yet.

The tray app starts the agent and opens the dashboard. Data, exports and logs are under `%LOCALAPPDATA%\ARGUS`.

### From source (any OS)

```bash
pip install -r requirements-ci.txt
cd dashboard && npm ci && npx vite build && cd ..
export ARGUS_DATA_DIR="$HOME/.argus"          # optional
python deploy_dashboard.py --local            # http://127.0.0.1:8742/
```

Use `--port` when another agent already uses 8742. Optional: Ollama with an ARGUS model for T1 (see the
model-management proposal before choosing a model); `ARGUS_T2_ENABLED=true` plus `ARGUS_T2_URL`,
`ARGUS_T2_MODEL`, `ARGUS_T2_API_KEY` for the remote tier. All variables are listed in [`.env.example`](../../.env.example).

## 3. Connecting AWS (customer side)

ARGUS uses credentials the customer already has. Choose one:

| Option | When | Setup |
|---|---|---|
| SSO / CLI profile | One account, fastest | Create a permission set or role with [`deploy/aws/argus-scanner-policy.json`](../../deploy/aws/argus-scanner-policy.json); `aws sso login --profile <p>`; pick the profile in **New scan → Live AWS** |
| `ArgusScannerRole` | Reproducible scanner identity, several accounts | Deploy [`argus-scanner-role.yaml`](../../deploy/aws/argus-scanner-role.yaml) per account (or [`argus-scanner-stackset.yaml`](../../deploy/aws/argus-scanner-stackset.yaml) across an organization) with `TrustedAccountId`, `TrustedPrincipalArnPattern` and an `ExternalId`. The Setup page shows the exact commands. |

The role allows only the 37 metadata actions the scanner calls and denies data-plane reads; sessions last at most
one hour. Check the templates before deploying:

```bash
cfn-lint deploy/aws/argus-scanner-role.yaml deploy/aws/argus-scanner-stackset.yaml
cfn-guard validate -r deploy/aws/rules/argus-scanner-role.guard -d deploy/aws/argus-scanner-role.yaml
```

Details: [argus-readonly-permission-set.md](../../deploy/aws/argus-readonly-permission-set.md).

## 4. Hosted preview

The current preview runs on one EC2 instance in `ap-south-1`, published by `packaging/deploy_ec2.ps1`
(scp + ssh, systemd service). The script now verifies the SSH host key against `packaging/ec2_known_hosts`;
create that file once from the instance's console output before the next deploy (instructions at the top of the
script). **The deployment is currently frozen and was not changed by this work.**

Before the preview is used commercially it needs TLS on a domain, rate limiting, and a CDN for static files
(see [KNOWN_ISSUES.md](../engineering/KNOWN_ISSUES.md) K-05, K-19). The preview must never be given AWS
credentials or real data.

## 5. Research services (not part of the product)

`docker-compose.yml` starts Neo4j for the research scripts in `risk/` and `seed_neo4j.py`. It binds to
`127.0.0.1` only and requires `NEO4J_PASSWORD` in `.env`:

```bash
cp .env.example .env    # set NEO4J_PASSWORD
docker compose up -d neo4j
```

## 6. Release checklist

1. All CI jobs green on the release branch.
2. `README.md` walkthrough test passes; numbers in the README match.
3. `CHANGELOG.md` updated; version bumped in `packaging/build_win.ps1 -Version` and `releases/manifest.json`.
4. `packaging\build_win.ps1 -Release` on a clean Windows machine; smoke test passes; publish SHA-256 sums.
5. Owner sign-off on the open items in [PRODUCTION_READINESS_REPORT.md](../release/PRODUCTION_READINESS_REPORT.md) (licence, signing, legal pages).
