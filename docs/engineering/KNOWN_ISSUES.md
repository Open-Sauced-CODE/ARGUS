# Known issues

Open problems, limitations and decisions waiting on someone. Each item has a priority
(P0 launch blocker, P1 high, P2 important, P3 optional) and an owner type: **Eng** (engineering can fix),
**Owner** (needs a product, legal, business or infrastructure decision), **Research** (needs ML work).
Fixed items move to [CHANGELOG.md](../../CHANGELOG.md).

## Launch blockers and decisions (need the owners)

| ID | P | Issue | Owner | What would close it |
|---|---|---|---|---|
| K-01 | P0 | The licence is "All Rights Reserved" and forbids running or redistributing the software, so customers cannot legally install the released builds. | Owner | A commercial EULA or evaluation licence reviewed by a lawyer. The current text also names hackathon evaluation as an example; it was left unchanged because it is a legal document. |
| K-02 | P0 | The licence of the published fine-tuned model (GGUF) is unverified ([PHASE6_RESULTS.md](../PHASE6_RESULTS.md) §7). | Owner | Confirm the base-model and dataset licences allow commercial distribution; record it in the model card. |
| K-03 | P1 | The Windows installer is not code-signed, so SmartScreen warns on install. | Owner | Buy a code-signing certificate (paid) and add signing to the build. |
| K-04 | P1 | No privacy policy, terms of service, support channel or SLA exist. The hosted preview collects no personal data, but a commercial launch needs them. | Owner | Legal drafts; a support address. |
| K-05 | P1 | The hosted preview is plain HTTP on a bare IP address (`13.201.224.53`). | Owner | Domain and TLS (CloudFront or a load balancer). Deployment changes are on hold while the current deployment is in use. |
| K-06 | P1 | Stage 2 (model management) is waiting for approval: [MODEL_MANAGEMENT_PROPOSAL.md](../ai/MODEL_MANAGEMENT_PROPOSAL.md). An uncommitted base-model fallback list (`qwen3.5:4b` …) in `local_engine/ollama_manager.py` is part of that decision. | Owner | Approve or amend the proposal. |
| K-07 | P1 | GitHub private vulnerability reporting must be switched on for the route in [SECURITY.md](../../SECURITY.md) to work. | Owner | Repository settings → Code security → Private vulnerability reporting. |

## Product and engineering

| ID | P | Issue | Owner | Notes |
|---|---|---|---|---|
| K-10 | P1 | M2 is not certified, so automatic application is off. | Research | By design until certification ([PHASE6_RESULTS.md](../PHASE6_RESULTS.md)). Every fix needs a person. |
| K-12 | P2 | Finding IDs (`F-TF-001` …) are numbered per scan. After a re-scan the same ID can name a different finding. Carry-over and verification match on rule and resource, so the state is right, but bookmarks and links with an old ID can point at another finding. | Eng | Use a stable fingerprint (rule + resource address) as the public ID. |
| K-13 | P2 | Phase 7 endpoints with no dashboard caller: `/api/approval-queue`, `/api/audit-log`, `/api/trust/status`, `/api/trust-records/{id}`, `/api/findings/{id}/remediate`, `/api/trust/breaker/*`, `/api/tenant/status`. | Eng | Covered by API tests; surface them in the UI or document them as API-only. |
| K-14 | P2 | The dashboard bundle is one chunk over 500 kB (Vite warning). | Eng | Route-level code splitting. |
| K-15 | P2 | The sample pipeline walkthrough (`/api/pipeline/run`, hosted preview) reports `leaked_to_network: false` from the scenario, not from a network measurement. | Eng | It is labelled as a fictional sample; a real receipt is produced only by local scans. |
| K-16 | P2 | macOS and Linux have no packaged build; they run from source. There is no Docker image for the agent. | Eng | Plan in [DEPLOYMENT_AND_ONBOARDING_PLAN.md](../DEPLOYMENT_AND_ONBOARDING_PLAN.md). |
| K-17 | P2 | Real-model integration tests (T1 with Ollama, T2 with a real endpoint) are manual and deferred until Stage 2 is approved. CI uses no model. | Eng | See [docs/testing/TESTING.md](../testing/TESTING.md). |
| K-18 | P2 | Live AWS scanning is tested with botocore stubs only. A run against a real sandbox account (multi-account StackSet, SSO profile) has not been recorded. | Eng | Needs a sandbox AWS Organization (paid, owner approval). |
| K-19 | P3 | Hosted preview state is shared by all visitors: `/api/pipeline/run` and `/api/pipeline/reset` change what the next visitor sees. Visitor-typed values are no longer stored. | Eng | Per-session sample state if the preview gets more traffic. |
| K-20 | P3 | Presidio is optional; without it the airlock uses its built-in regex scrubbers. | Eng | Documented in the security review. |
| K-22 | P1 | Model trust is name-based: any Ollama tag containing `argus-m1-sft` counts as the fine-tuned model, and a pulled reference with that name is copied onto the trusted tag. The digests in `releases/manifest.json` are not checked at run time. | Eng | Fix proposed in [MODEL_MANAGEMENT_PROPOSAL.md](../ai/MODEL_MANAGEMENT_PROPOSAL.md) (digest-pinned catalogue); waits for Stage 2 approval. The gate still checks every draft. |
| K-23 | P2 | T1 drafting always calls Ollama at `127.0.0.1:11434`: the orchestrator passes `ollama.get("host")`, but the status reports the address as `endpoint`. A non-default local port is ignored. | Eng | Runtime model wiring; fixed with Stage 2. |
| K-24 | P2 | `ARGUS_M1_MODEL` is read by `remediate/local_model` but scans pass an explicit model name, so the variable has no effect on scans. | Eng | Decide in Stage 2 whether to honour or remove it. |
| K-21 | P3 | `docs/` still contains phase reports, the paper and other historical material next to product docs. | Eng | Indexed separately in [docs/README.md](../README.md). |
| K-25 | P2 | `/api/health` → `ollama_available` reports whether the `remediate.local_model` module imported, not whether Ollama is installed or running. | Eng | Rename it, or report the Ollama probe that `/api/local/status` already makes. |
| K-26 | P3 | Status codes: an unavailable scanner returns 500 instead of 503, and `/api/findings/{id}/remediate` returns 409 for every error, including ones that are not conflicts. | Eng | Map "dependency unavailable" to 503 and keep 409 for state conflicts. |
| K-27 | P3 | `/api/overview` → `waiting_findings` returns findings without the `lifecycle` field that the finding endpoints add. | Eng | Use the same lifecycle helper as `/api/findings`. |
| K-28 | P3 | Cloned GitHub repositories are deleted only when the clone fails. Successful clones stay in `<data dir>/repos` indefinitely. | Eng | Delete or rotate old clones after the scan (they are needed for patch export until then). |

## Environment notes

- `ml/train_m1/notebooks/01_sft_crossfit.ipynb` can show as modified locally because of line endings. It belongs to the ML track; leave it alone.
- The installed desktop app listens on `127.0.0.1:8742` and keeps its data in `%LOCALAPPDATA%\ARGUS`. When running from source next to it, use another port and `ARGUS_DATA_DIR`.
