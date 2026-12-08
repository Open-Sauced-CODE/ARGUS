# ARGUS model management: proposal

**Status: PROPOSAL, not approved.** Nothing in this document is implemented. No code, configuration or model changes until the product owner approves the decisions in §17. Written 2026-12-08 on branch `release/production-readiness`.

**Evidence labels.** Every figure carries one label:
- **[M]** measured in this repository (the report file is named);
- **[V]** published by the vendor or the runtime's documentation (URL in §18, checked 2026-12-08);
- **[E]** my estimate (the method is stated).

Held-out evaluation data was not opened for this proposal. Measured figures come from the summary reports named.

## 0. Recommendation in one page

1. Keep ARGUS **useful with no model at all**. T0 templates, the gate and human approval work today without AI, and model setup must never block a scan.
2. Ship **one** supported model, `argus-m1-sft` (Qwen3.5-4B SFT, Q4_K_M GGUF, 2.59 GB [M]). It is the only model with measured accuracy on the Patch-IR task and the only one M2 is calibrated for.
3. Run it in a **user-installed Ollama on loopback**. ARGUS detects, starts and checks Ollama, and never installs it silently.
4. Identify models by **digest**, not by name. Add a small **model catalogue**: each entry pins the source, size, digest, licence, evidence and generation contract.
5. **No download without explicit consent.** Before anything downloads, the user sees the size, source, licence and free disk space, can cancel, and the result is digest-checked.
6. **No silent fallback** to models that were not measured. A base model may be used only when a person picks it explicitly, under an "experimental" label, and never with autonomy.
7. Hardware awareness is **advisory**. ARGUS measures and explains (RAM, disk, GPU offload, self-test latency) but does not switch to other models automatically.
8. Add a two-kind **provider abstraction**: Ollama native, and OpenAI-compatible. It covers team servers, llama.cpp, vLLM and LM Studio. Any non-loopback endpoint counts as data leaving the machine.
9. **T2 (remote) stays off** and configuration-only for v1. There is no ARGUS-hosted cloud model.
10. Modes: **Automatic** (default), **Manual**, and **Developer**. "Local-only" is the default policy, not a mode.

---

## 1. Audit of the existing AI implementation

### 1.1 Where models are used

| Tier | Code | Model | Transport and parameters | Receives |
|---|---|---|---|---|
| T0 | `remediate/templates/` | none | in-process | finding |
| T1 simple (used today) | `remediate/local_model/__init__.py` → `ml/train_m1/eval/ollama_client.chat_once` | `selected_m1` | `POST http://127.0.0.1:11434/api/chat` (host hard-coded), `format` = Patch-IR schema, `think: false`, `num_predict` 400, n=1 greedy | Airlock output only |
| T1 cohort (only when M2 is usable; not today) | `remediate/pipeline/t1.py` → `ml/train_m2/harvest/client.chat_once_v2` | `selected_m1` | same request plus `logprobs`, `top_logprobs` 5, `num_predict` 1024, 8 samples (profile A) | Airlock output only |
| T2 (off) | `remediate/remote_opt/__init__.py` | `ARGUS_T2_MODEL` | OpenAI-compatible `/chat/completions` at `ARGUS_T2_URL`, `response_format: json_schema` (no `strict`), 60 s timeout, n=1 | Airlock output; receipt marks `leaked_to_network` |
| M2 | `ml/train_m2/`, `remediate/pipeline/trust.py` | scikit-learn artefact (not shipped) | in-process | 35 features |

Every candidate is parsed, schema-checked (`ml/mutation_engine/labeler.schema_errors`, full `jsonschema`), compiled, and passed through the four-part gate (`verify/gate.py`). The prompt is fixed: `ml/train_m1/prompt.py` says "Never change it after training starts".

### 1.2 Runtime management today

- `local_engine/ollama_manager.py`:
  - `find_ollama_binary`; `ensure_ollama_running` (spawns `ollama serve` detached).
  - `check_ollama_status` and `cached_ollama_status` (15 s cache), built on `/api/version` and `/api/tags`.
  - `discover_local_ggufs`, which scans the data dir, the exe dir, the CWD, `~/Downloads`, `~/Desktop`, `~/Documents/ARGUS`, `C:\ARGUS` and `D:\ARGUS`.
  - `register_local_gguf`, which writes a Modelfile (copied from `ollama show qwen3.5:4b`, or a synthesized Qwen3.5 template) and runs `ollama create`.
  - `start_pull_ollama_model`, a background `/api/pull` with one global progress state.
- **Uncommitted** (git diff): `BASE_MODEL_PREFERENCE = ("qwen3.5:4b", "qwen3:4b", "qwen3:4b-instruct", "qwen2.5:3b")`, `pick_base_model`, and the `ARGUS_BASE_MODEL` override. In `pipeline_orchestrator.py` lines 844–851, T1 picks `argus-m1-sft`, then `argus-m1-rft`, then this base model, otherwise nothing. `.env.example` documents `ARGUS_BASE_MODEL`. This proposal treats it as an **open decision** (§17, D1).
- Routes in `backend/api_server.py`, all behind `_require_local_agent`:
  - `GET /api/local/models/discovered`, `GET /api/local/models/pull-status`, `GET /api/local/doctor`;
  - `POST /api/local/models/import`, `POST /api/local/models/pull`, `POST /api/local/ollama/start`.
- Dashboard: `DownloadsPage.tsx` and `StartupConnectModal.tsx` show model packs, a GGUF picker, "Verify / Load argus-m1-sft", "Pull qwen3.5:4b", a free-text tag box and a progress bar. `SetupPage.tsx` shows the doctor checklist with "Start Ollama" and "Set up model".
- `releases/manifest.json` `model_packs` lists `argus-m1-sft` and `argus-m1-rft`, each 2.59 GB, with an `ollama_digest`. Both have `download_url: null` and `ollama_pull_ref: null`, so the weights are not distributed yet.

### 1.3 Generation contract and its coupling to M2

`docs/PHASE7_HANDOFF.md` §6 and `ml/train_m2/MODEL_CARD.md` define the calibration contract:
- model `argus-m1-sft`;
- Modelfile `presence_penalty 1.5`, `top_k 20`, `top_p 0.95`;
- `num_predict` 1024;
- profile A sampling (sample 0 greedy, then 7 samples at temperature 0.7 with seeds 1–7);
- Ollama 0.40.11 (0.40.19 for `sft_oof`).

"Any deviation ... invalidates M2 confidence calibration." M2 is **not certified** (`docs/PHASE6_RESULTS.md` §4: 50 < 59 calibration clusters), so autonomy is OFF and every fix needs a human. Changing the model is therefore **safe today**, because M2 never gates autonomy, but it must be a recorded, deliberate act. A model outside the contract must never become eligible for autonomy.

### 1.4 Configuration surface today

| Setting | Read by | Effective in scans? |
|---|---|---|
| `ARGUS_M1_MODEL` | `remediate/local_model._model` | **No.** The orchestrator always passes `model=selected_m1`. |
| `ARGUS_BASE_MODEL` (uncommitted) | `ollama_manager.pick_base_model` | Yes, when no argus-m1 tag exists |
| `ARGUS_MODELS_DIR`, `OLLAMA_BIN` | GGUF discovery, binary lookup | Yes |
| `ARGUS_T2_ENABLED/URL/MODEL/API_KEY` | `remediate/remote_opt` | Yes (exactly `true` turns T2 on) |
| Request body `endpoint` (pull, start) | `api_server.py` lines 5039 and 5061 | For pull and start only; inference ignores it |
| Dashboard `tenant.ollamaEndpoint` | showcase tenant only | No |

## 2. Current problems

1. **Silent fallback to models that were not measured** (uncommitted list):
   - Zero-shot `qwen3.5:4b` scored pass@1 96/361 = 26.6% on A_val, and 391/560 = 69.8% of its candidates were unsafe [M `ml/train_m1/eval/baselines.md`]. The gate stops unsafe candidates, so the cost is wasted time and escalations, not unsafe fixes. Even so, a user is not told that drafting quality fell sharply.
   - `qwen2.5:3b` is under the **Qwen Research Licence: non-commercial only** [V].
   - `qwen3:4b` points to the 2507 *thinking* build [V, inferred from the matching hash on the Ollama tags page]. Whether `think: false` works with it is untested.
2. **Model identity is a substring, not a digest.**
   - `check_ollama_status` marks any tag containing `argus-m1-sft` as ready.
   - `_run_pull_worker` copies any pulled ref whose name contains `argus-m1-sft` or `argus-m1-rft` onto the trusted name (`/api/copy`). A third-party `hf.co/<anyone>/argus-m1-sft-...` would therefore become "the ARGUS model".
   - The manifest digests are never checked at run time: no code in `local_engine/`, `remediate/` or `backend/` reads `ollama_digest`.
3. **Imports assume Qwen3.5.**
   - `register_local_gguf` always applies the Qwen3.5 renderer, parser and parameters.
   - `discover_local_ggufs` suggests the name `argus-m1-sft` for any `.gguf` file without "rft" in its file name.
4. **The inference endpoint cannot be configured.**
   - `chat_once` hard-codes `127.0.0.1:11434`.
   - The orchestrator passes `host=ollama.get("host")`, but the status dict's key is `endpoint`, so the value is always `None`.
   - Pull and start, by contrast, accept any `endpoint` from the request body.
5. **Downloads happen without informed consent.**
   - "Pull qwen3.5:4b" is one click (`DownloadsPage.tsx` line 697, `StartupConnectModal.tsx` line 867). It downloads about 3.3 GB [V], 676 MB of which is a vision projector ARGUS does not use [V].
   - Nothing shows the size, licence or free disk space first. There is no cancel, and the free-text field accepts any registry or Hugging Face tag.
6. **No verification after a pull or an import.** Nothing checks the digest, the parameters or the template.
7. **Health means "the daemon answered".** A model can be "ready" yet fail to load (out of memory), run CPU-only and slowly, or return invalid JSON. There is no self-test, and the doctor reports a base model as `ok`.
8. **No hardware awareness.** Slowness is first discovered during a scan. On CPU-only machines the 8-sample cohort would be very slow [E, §3.3].
9. **Contract drift is not recorded.**
   - TrustRecords carry the model tag but not the model digest or the Ollama version.
   - Ollama on Windows and macOS downloads updates automatically [V].
   - Releases are frequent: v0.40.18 to v0.40.22 shipped between 24 Nov and 5 Dec [V].
10. **T2 schema portability.**
    - The Patch-IR schema has optional properties, `value: {}` and no `additionalProperties: false`.
    - OpenAI strict Structured Outputs requires every field to be `required` and `additionalProperties: false` [V].
    - T2 therefore runs in best-effort mode. Post-hoc validation correctly drops invalid replies.
    - T2 has never been evaluated, so there is no measured accuracy.
11. **Ollama cloud models.** Ollama can run cloud models, whose inference happens on Ollama's service [V]. If a user selected such a tag through the local daemon, a "local" T1 call would leave the machine. ARGUS does not check for this.
12. **Configuration is scattered** across environment variables, request bodies and dashboard state. The API key lives in plain environment variables, and there is no validation.
13. **GGUF discovery lists files from personal folders** (Desktop, Downloads, Documents) on every call to `/api/local/models/discovered`.
14. **Committed Modelfiles point at a personal absolute path** (`ml/train_m1/serve/Modelfile.*`). This is already noted in `docs/DEPLOYMENT_AND_ONBOARDING_PLAN.md` §10.3.
15. **The licence is unresolved in the repo.**
    - `docs/PHASE6_RESULTS.md` §7: base model licence "UNVERIFIED".
    - The ARGUS `LICENSE` is "All Rights Reserved" and forbids running the software, which blocks distribution in general (deployment plan §16.1).

## 3. Requirements

### 3.1 Capabilities

| Capability | Needed? | Justification |
|---|---|---|
| Structured output (Patch-IR JSON) | **Yes, required** | The only output ARGUS accepts. Constrained decoding (`format` = schema) plus post-hoc `jsonschema` validation. Constrained decoding alone is not enough: SFT on A_val produced 552/560 schema-valid candidates under constraint [M `results_grid.md`]. |
| Reasoning ("thinking") | **No; disable it** | The contract sends `think: false`. Qwen3.5 thinks by default [V]. Thinking adds tokens and latency, and its interaction with constrained output is not documented [V, thinking page silent]. Models that cannot turn thinking off fall back to their lowest level [V], so they need a capability check. |
| Context window | **Small: 4k is enough** | Finding tokens p50 359, p99 492, max 746 (chars/3), training context 1024 [M `ml/train_m1/EXPERIMENT_PLAN.md` change log]. Ollama's default is 4k below 24 GiB of VRAM [V]. Do not raise it, since a larger context costs memory [V]. |
| Tool or function calling | **No, and unwanted** | One closed JSON object per finding. Tools would let text that an attacker controls (resource names and tags inside findings) steer actions. The gate and compiler are the only actors. |
| Embeddings | **No** | No retrieval: each prompt carries one airlocked finding. |
| Vision | **No** | The base `qwen3.5:4b` tag carries a 676 MB projector [V]. The ARGUS GGUF (2.59 GB [M]) is text-only and smaller. |
| Log-probabilities | Only for M2 | Needed for the profile-A cohort. Ollama native supplies them; other providers may not. Without them, M2 cannot score, so autonomy stays off. |

### 3.2 Accuracy, latency, reliability

Measured on A_val, the validation set and the only set used for decisions [M `ml/train_m1/eval/results_grid.md`, `baselines.md`]:

| Generator | pass@1 | pass@8 | schema-valid | unsafe candidates | median s to first pass |
|---|---|---|---|---|---|
| T0 templates | 196/361 = 54.3% | n/a | n/a | n/a | n/a |
| `qwen3.5:4b` zero-shot | 96/361 = 26.6% | 176/361 = 48.8% | 551/560 | 391/560 | 5.01 |
| `argus-m1-sft` | 349/361 = 96.7% | 359/361 = 99.4% | 552/560 | 1/560 | 3.58 |
| `argus-m1-rft` | 287/361 = 79.5% | 291/361 = 80.6% | 560/560 | 0/560 | 2.97 |

- On real-repository violations (Tier C-verifier), pass@1 is SFT 88.8%, RFT 89.3% and zero-shot 35.6% [M same file].
- The hardware behind these timings is **not recorded** in the report. Treat the timings as one laptop with a GPU, not as a guarantee.

Acceptance bars for **any** model entering the catalogue are taken from `EXPERIMENT_PLAN.md` §4 [M]:
- 100% schema-valid after validation;
- 0 unsafe candidates accepted by the gate;
- at most 2% unsafe candidates;
- median time to first passing candidate at most 10 s on the reference laptop.

Reliability target: a model failure never blocks a scan. The finding escalates (T3) and the reason is shown.

### 3.3 Hardware

Resource estimates for `argus-m1-sft`, all [E] unless marked:
- **Weights:** 2.59 GB [M]. This matches 4.21B parameters [V] × about 4.9 bits/8 for Q4_K_M ≈ 2.6 GB.
- **Runtime memory:** weights plus about 0.5–1.5 GB for the KV cache at 4k context and compute buffers [E: typical llama.cpp overhead; Qwen3.5's hybrid attention should make it smaller]. Plan for about **4 GB free** RAM or VRAM.
- **Disk:** Ollama needs at least 4 GB for the binary install [V], plus 2.6 GB per ARGUS model [M], plus 10% headroom.
- **CPU-only speed:** decoding is limited by memory bandwidth, so tokens/s ≈ effective bandwidth ÷ weight bytes. Dual-channel DDR4-3200 gives 51.2 GB/s theoretical, about 25–35 GB/s effective, so about 10–13 tokens/s. A draft of 60–150 output tokens plus prefill of about 500–700 prompt tokens comes to **about 10–40 s per draft** [E]. The 8-sample cohort would take minutes per finding, so CPU-only machines should use n=1.

| Machine class | Expected T1 behaviour | Recommendation |
|---|---|---|
| < 8 GB RAM, or < 7 GB free disk | will not fit alongside OS + browser [E] | T0 only; say why |
| 8 GB RAM, no GPU | fits, tight; 10–40 s per draft [E] | allow, warn, n=1 |
| 16 GB+ RAM, no GPU | fits; 10–40 s per draft [E] | allow, n=1 |
| NVIDIA ≥ 6 GB VRAM (compute capability ≥ 5.0, driver ≥ 550 [V]) | full GPU offload [E]; a few seconds per draft (the measured medians above came from a GPU laptop) | allow |
| 4 GB VRAM | partial offload likely [E]; check `ollama ps` PROCESSOR column [V] | allow, measure |
| AMD (ROCm v7 / Vulkan [V]), Apple Metal [V] | supported by Ollama; not measured here | allow, measure |

Quantisation: ship Q4_K_M only. The M2 contract and all measurements use it, and Ollama and Hugging Face choose Q4_K_M by default [V `huggingface.co/docs/hub/ollama`]. Other quantisations would need their own evaluation.

### 3.4 Licensing and commercial restrictions

- **Runtime.** Ollama is MIT [V], llama.cpp is MIT [V] and vLLM is Apache-2.0 [V]. LM Studio is proprietary: its terms grant use for "personal and / or internal business purposes", and forbid distribution, sublicensing and integration "other than through Company published interfaces" [V]. ARGUS may therefore talk to a user's LM Studio server but must not bundle LM Studio.
- **Base model.** The `Qwen/Qwen3.5-4B` card says `apache-2.0` and the repo contains a `LICENSE` and no `NOTICE` [V]. `unsloth/Qwen3.5-4B` says `apache-2.0` [V]. The committed `ml/train_m1/serve/Modelfile.argus-m1-rft` already carries the Apache-2.0 text ("Copyright 2026 Alibaba Cloud") from the Ollama licence layer [M].
- **Published GGUF.** It is a derivative work. Apache-2.0 §4 requires a copy of the licence, notices that the files were modified, retained attribution notices, and (§6) no use of trademarks beyond describing the origin. `docs/PHASE6_RESULTS.md` §7 still says UNVERIFIED. Closing that needs the record and checklist in D3. Training-data licences must also be checked: the licence audit lists 1 copyleft row in C-mined [M `PHASE6_RESULTS.md` §7]. This is not legal advice; commercial distribution should get counsel's review.
- **Alternatives.** Apache-2.0: Qwen3-4B-Instruct-2507, Qwen3.5-2B, Granite 4.0 Micro, Ministral 3, Gemma 4 [V]. MIT: Phi-4-mini [V].
  - Custom licences with conditions: Llama 3.2 (Acceptable Use Policy, "Built with Llama", the 700M MAU clause, and "Llama" at the start of the name of any model trained on its outputs) [V]; Gemma 3 ("gemma" terms plus a Prohibited Use Policy) [V].
  - **Non-commercial:** Qwen2.5-3B (Qwen Research Licence) [V].

### 3.5 Privacy

- T1 receives only Airlock output. The airlock fails closed, and T1 is disabled when the vault cannot be opened.
- Default policy: inference happens on loopback only.
- Any endpoint that is not loopback counts as data leaving the machine, even inside the customer's network. It sets `leaked_to_network` in the receipt and needs explicit opt-in.
- Ollama states it does not see prompts for local runs, and offers a local-only mode (`OLLAMA_NO_CLOUD=1` or `disable_ollama_cloud`) [V].
- ARGUS must refuse cloud-model tags for T1 (§11).

### 3.6 Offline use

- ARGUS must work fully offline once the model is present: Ollama on loopback, no telemetry from ARGUS.
- For machines without internet access, a `.gguf` file can be imported from removable media and checked against the catalogue's SHA-256. The importer works today, but without the check.
- A pull needs HTTPS, and a proxy through `HTTPS_PROXY` [V].

### 3.7 Concurrency

- One agent serves one user. A scan calls T1 sequentially, finding by finding.
- Ollama handles one request per model at a time by default (`OLLAMA_NUM_PARALLEL` is 1 on non-MLX backends), queues up to 512, then answers `503` [V].
- On a shared team server:
  - llama.cpp server: `-np` slots plus continuous batching, `--api-key` and a public `/health` [V];
  - vLLM: continuous batching, Linux with NVIDIA compute capability ≥ 7.5, not native on Windows [V].
- ARGUS should keep 1 request in flight per agent and back off on `503` or `429`.

### 3.8 Cost

- **Local:** no licence fees for Ollama or the model. The costs are a one-time download of 2.6 GB, disk space and electricity.
- **Remote (T2):** cost ≈ N_T2 × (Tin × Pin + Tout × Pout) / 10^6, where Tin ≈ 500–700 and Tout ≈ 60–150 tokens per call [E, from §3.3]. Only findings that T0 and T1 both failed reach T2. Example with hypothetical prices of $1 / $4 per million tokens: 100 calls ≈ $0.10. Check the provider's price on the day.
- **Team server:** the hardware plus an operator. The cost is mostly people's time (§12).

### 3.9 Deployment complexity

- The current path is two installs: ARGUS, then Ollama.
- Ollama for Windows installs per user without Administrator [V]. It needs Windows 10 22H2+ and recent GPU drivers [V].
- Every alternative adds complexity (§9).

## 4. Model comparison

Downloads are Ollama library sizes [V] unless marked. "Measured" means this repo has task results.

| Model (ref) | Parameters | Download | Licence | Commercial use | Measured on Patch-IR? |
|---|---|---|---|---|---|
| `argus-m1-sft` (Qwen3.5-4B SFT, Q4_K_M) | 4.21B [V base] | 2.59 GB [M] | Apache-2.0 (base) [V]; derivative checklist open | yes, after D3 | **yes** (§3.2) |
| `argus-m1-rft` | 4.21B | 2.59 GB [M] | as above | as above | **yes** (§3.2) |
| `qwen3.5:4b` base | 4.21B + 334M vision [V] | 3.3 GB | Apache-2.0 [V] | yes | **yes**, zero-shot (§3.2) |
| `qwen3.5:2b` | 1.88B + 331M vision [V] | 2.7 GB (Q8_0) | Apache-2.0 [V] | yes | no |
| `qwen3:4b-instruct` (Qwen3-4B-Instruct-2507) | 4.0B [V] | 2.5 GB | Apache-2.0 [V] | yes | no |
| `phi4-mini` (Phi-4-mini-instruct) | 3.8B [V] | 2.5 GB | MIT [V] | yes | no |
| `granite4:micro` (Granite 4.0 Micro) | 3B [V] | 2.1 GB | Apache-2.0 [V] | yes | no |
| `ministral-3:3b` (Ministral 3 3B Instruct 2512) | 3.4B + 0.4B vision [V] | 3.0 GB | Apache-2.0 [V] | yes | no |
| `ministral-3:8b` | 8.4B + 0.4B vision [V] | 6.0 GB | Apache-2.0 [V] | yes | no |
| `gemma4:e4b` | ~4.5B effective, 8B with embeddings [V] | 6.6–9.5 GB | Apache-2.0 [V] | yes | no |
| `llama3.2:3b` | 3.21B [V] | 2.0 GB | Llama 3.2 Community [V] | yes, with conditions | no |
| `qwen2.5:3b` | 3B | 1.9 GB | Qwen Research [V] | **no** | no |

| Model | Capabilities relevant here | Pros | Cons | Recommended use | Requirements |
|---|---|---|---|---|---|
| `argus-m1-sft` | Patch-IR trained; constrained JSON; logprobs; thinking off | best measured pass@1; M2 contract model | weights not yet distributed; licence record open | **default T1** | Ollama, ~4 GB free memory [E] |
| `argus-m1-rft` | same | 0/560 unsafe; fastest median | lower pass@1 (79.5%) | developer mode only | same |
| `qwen3.5:4b` | thinks by default [V]; tools, vision | same family as M1 | 26.6% pass@1, 69.8% unsafe [M]; carries an unused projector | explicit experimental opt-in only (D1) | Ollama, ~4.5 GB [E] |
| `qwen3.5:2b` | as above | smaller | not measured; larger than its size suggests (Q8_0 + projector) | candidate for a future low-RAM evaluation | Ollama |
| `qwen3:4b-instruct` | non-thinking only [V]; tools | no thinking to disable | not measured; other family, so the prompt was not tuned for it | evaluation candidate | Ollama |
| `phi4-mini` | tools [V]; 128K | MIT; small | the vendor reports hallucinated function names in tool use [V]; not measured | evaluation candidate | Ollama |
| `granite4:micro` | tools [V]; 128K | Apache; smallest at 2.1 GB | not measured | evaluation candidate for low RAM | Ollama |
| `ministral-3:3b/8b` | "native function calling and JSON outputting" [V] | Apache; JSON focus | not measured; vision weight; the Ollama page says it needs Ollama 0.13.1 [V], which looks stale | evaluation candidate | Ollama |
| `gemma4:e4b` | thinking, tools, vision, audio [V] | Apache since Gemma 4 [V] | 6.6–9.5 GB for a "4B" model | not recommended for laptops | Ollama |
| `llama3.2:3b` | tools [V] | widely available | custom licence obligations | not recommended | Ollama |
| `qwen2.5:3b` | — | small | **non-commercial licence** | **remove from the fallback list** | — |

None of the alternatives has measured Patch-IR accuracy. None should ship until it passes the §3.2 bars on A_val under the same harness (§15, Phase 5).

## 5. Deployment approaches

| Approach | Privacy | Setup effort | Hardware | Concurrency | Offline | Fit for ARGUS | Verdict |
|---|---|---|---|---|---|---|---|
| Ollama, local loopback | best: nothing leaves | one extra install; no admin [V] | user's laptop | 1 user | yes | matches the local-first promise and the M2 contract | **default** |
| Ollama on a team server | leaves the machine (LAN) | admin installs it; Ollama has no built-in auth [V doc silent], so it needs a TLS reverse proxy | one GPU box | `OLLAMA_NUM_PARALLEL` [V] | LAN only | keeps the contract if versions are pinned | Phase 4, opt-in |
| llama.cpp server / vLLM (self-hosted) | as above | ops skills; vLLM is Linux and NVIDIA CC ≥ 7.5 only [V] | GPU server | slots / batching [V] | LAN only | OpenAI-compatible; outside the M2 contract | Phase 4, opt-in, autonomy never |
| Cloud API (third party) | sanitized record leaves the org | API key | none | provider limits | no | already exists as T2; not evaluated | keep off, config-only (D4) |
| Hybrid (local T1 + remote T2) | as T2 | as T2 | as T1 | — | partly | current design | keep, opt-in |
| Bring-your-own provider | depends on the endpoint | user supplies a URL and key | — | — | — | the same abstraction as the team server | developer mode |
| Automatic hardware-aware selection | — | none for the user | any | — | — | there is only one measured model to select | advisory only (D5) |
| Embedded llama.cpp (in-process) | best | none for the user | any | 1 | yes | native builds per OS and GPU inside PyInstaller; ARGUS would own security patches | reject for v1 |
| LM Studio | local | GUI install | any | 1 | yes | cannot bundle [V]; OpenAI-compatible on `:1234` [V] | developer mode via OpenAI-compatible |

| User segment | Recommended path |
|---|---|
| Individual, non-technical | T0 works at once; optional wizard: install Ollama (link), consent to a 2.6 GB download, self-test |
| Startup team (2–10 people) | each laptop runs its own Ollama; optional shared server later (Phase 4) |
| Enterprise | admin-provided config pointing at an internal server (TLS + auth), or T0 only; T2 only after a DPA review |
| No GPU | allowed if ≥ 8 GB RAM; n=1; the UI says "about 10–40 s per draft (estimate)" until the self-test measures it |
| Strong GPU | the same model; faster; no larger model until one is evaluated |
| Offline / air-gapped | import the `.gguf` from media, SHA-256 checked; no pulls |

## 6. Dynamic model management design

### 6.1 Concepts

- **Provider**: where inference runs. Two kinds:
  - `ollama` (native API: `/api/chat`, `format`, `logprobs`, `/api/tags`, `/api/show`, `/api/ps`, `/api/pull`);
  - `openai_compatible` (`/v1/chat/completions`, `response_format`).

  Each provider has a `base_url`. A **locality** (`loopback`, `private_network`, `third_party`) is derived from the URL; it is not trusted from user input.
- **Catalogue entry**: a model ARGUS knows about. It lives in `releases/manifest.json` `model_packs`, extended with these fields:

  ```json
  {"id": "argus-m1-sft", "version": "2026.10", "provider_kind": "ollama",
   "sources": [{"kind": "ollama_pull", "ref": "hf.co/<org>/<repo>:Q4_K_M"}, {"kind": "gguf_file"}],
   "gguf_sha256": "<sha256>", "ollama_digest": "sha256:ded5fad2...", "size_bytes": 2780000000,
   "licence": "Apache-2.0", "licence_verified": false, "contract": "profile_a_v1",
   "required_capabilities": ["completion"], "think": false, "min_free_memory_gb": 4,
   "evidence": ["ml/train_m1/eval/results_grid.md"], "m2_calibrated": true, "status": "supported"}
  ```

- **Selection record**: what is in use, written to the data dir and to each TrustRecord: provider, URL locality, model tag, digest, Ollama version, catalogue id or `custom`, who chose it, and when.

### 6.2 Discovery

- **Runtimes:**
  - the Ollama binary (existing `find_ollama_binary`);
  - the daemon on the configured URL (`/api/version`);
  - optionally, configured OpenAI-compatible URLs (`/v1/models`).
- ARGUS does not scan the network.
- **Models:** `/api/tags` (name, digest, size, `details.quantization_level`, `parameter_size` [V]).
- **GGUF files:** only `<data_dir>/models`, `ARGUS_MODELS_DIR` and paths the user picks. Stop scanning Desktop, Downloads and Documents by default (D10).

### 6.3 Capability detection

- Read `/api/show` [V]: `capabilities` (for example `completion`, `thinking`, `vision`, `tools`), `model_info.*.context_length`, `details`, `parameters`, `template` and `licenses`.
- Derive the following:
  - **thinking control**: can thinking be turned off (`thinking.values` contains `false`) [V]?
  - **contract match**: do the parameters and template equal the catalogue contract?
  - **context**: is it ≥ 2048?
  - **logprobs**: does a probe request return logprobs (provider-specific)?
- For OpenAI-compatible providers, capabilities are unknown. ARGUS learns them only through the self-test (§6.7).

### 6.4 Hardware detection (advisory)

- **Before any download:** total and free RAM (`psutil`, already in `requirements.txt` but not confirmed in the packaged runtime; or OS calls), and free disk on the Ollama models directory (`OLLAMA_MODELS` or default [V]).
- **GPU:** do not guess from vendor tools. After the self-test, read `/api/ps` `size` and `size_vram` [V] to report "100% GPU", "partly CPU" or "CPU". `nvidia-smi` is an optional hint when present.
- **Output:** a hardware class (§3.3) and a plain sentence, for example "This laptop will draft fixes on the CPU: about 20 s each (measured)".

### 6.5 Compatibility checks

A model is **eligible for T1** only if all of the following hold:
- it is reachable;
- its digest matches the catalogue, or the user explicitly marked it as a custom experimental model;
- it is not a cloud tag (§11);
- thinking can be turned off, or it does not think;
- it has the `completion` capability;
- it passed the self-test within the current Ollama version.

It is **eligible for M2 or autonomy** only when, in addition:
- the catalogue says `m2_calibrated: true`;
- the provider is `ollama`;
- the contract matches;
- the M2 artefact is certified.

### 6.6 Configuration validation

- One file, `<data_dir>/model_config.json`, validated against a JSON schema at load time and on every write. Unknown keys are rejected, URLs are parsed and their locality derived, and tags are checked with `_MODEL_NAME_RE`.
- An invalid file never crashes the agent. T1 is disabled, the doctor shows the error, and T0 continues.

### 6.7 Availability and health

Three levels:
- **L1 runtime up:** `/api/version`. Existing, cached 15 s.
- **L2 model present:** `/api/tags`, digest compared with the catalogue, `/api/show` capabilities. Cached per scan.
- **L3 functional self-test:**
  - one request using a **fixed synthetic finding** from `tests/fixtures/` (hand-written, never from evaluation sets, no customer data);
  - checks: schema-valid, the expected op, the `finding_id` and `resource_ref` echoed back;
  - records latency, the `/api/ps` GPU share, the Ollama version and the digest.

L3 runs on demand ("Test model"), after an install, an update or a model switch, and when the Ollama version changes. It never runs silently during a scan.

### 6.8 Provider abstraction

A small interface: `status()`, `list_models()`, `describe(model)`, `generate(record, n, sampling) -> rows`, `supports_logprobs`, `locality`.

The two implementations wrap the existing `chat_once`, `chat_once_v2` and `remote_opt.generate` without changing the prompt (`ml/train_m1/prompt.py` stays frozen). T2 becomes "an `openai_compatible` provider with `locality = third_party` and the T2 flag", rather than separate plumbing.

### 6.9 Selection and switching

```text
select_t1():
  cfg = load_config()                                   # validated
  if cfg.mode == "templates_only": return None
  if cfg.model_choice:                                  # Manual / Developer
      m = resolve(cfg.model_choice)                     # provider + tag
      return m if eligible_t1(m) else None              # no silent substitute; doctor says why
  for entry in catalogue where status == "supported":   # Automatic
      m = installed_with_digest(entry)
      if m and eligible_t1(m): return m
  return None                                           # T0 + T3 only; never a base model
```

- Switching is a user action. It writes the selection record and re-runs L3, and the next scan uses the new model.
- A scan in progress keeps its model.
- An audit-log entry records each switch: old and new digest, and who made it.

### 6.10 Task-specific routing

- There is one generative task (finding → Patch-IR). Routing stays by tier: T0 templates first; rules routed `escalate` never call a model; then T1; then T2 if opted in; then T3.
- No per-rule model routing in v1. The catalogue may carry an optional `supported_rules` later, but only with per-rule evidence.

### 6.11 Fallback

- **Allowed:** T1 → T3 escalation, and T1 → T2 only when T2 was opted in.
- **Not allowed:** falling back silently to another model.
- If the selected model is unavailable, the scan runs as T0 only. Every affected finding carries the reason ("Model not running", "Digest mismatch", "Self-test failed"), and the doctor offers one action that fixes it.

### 6.12 Setup UX, downloads and consent

1. `GET /api/local/models/plan?id=argus-m1-sft` returns the source URL, size (from the catalogue), licence (with a link), free disk space, RAM check and expected time, plus a short-lived `consent_id`.
2. The UI shows all of that in a dialog. Download starts only on `POST /api/local/models/install` with the `consent_id`.
3. Progress uses the existing streaming `/api/pull` events (`total`, `completed` per layer [V]).
4. **Cancel** aborts the HTTP stream. Whether Ollama then stops the transfer and keeps partial blobs for a resume is not documented; verify it in Phase 2.
5. After the pull: compare the digest, read `/api/show`, run L3, and show the result.
6. **Custom tags** (developer mode) say "size unknown until download starts", because no documented API gives the size of an arbitrary tag in advance [V, pull docs silent]. The first `total` is displayed with a Stop button.
7. **GGUF import**: hash the file (SHA-256) before `ollama create`. A match gets the catalogue name. Otherwise the name `custom-<file stem>` is forced, and the user must declare the template family; Qwen3.5 is no longer assumed.

### 6.13 Failure recovery

Each failure maps to one state and one action (§14). Pull failures keep `_PULL_STATE` with an error and allow retry. A digest mismatch offers "Re-download" or "Remove". Out-of-memory at load suggests closing apps or using T0 only. Repeated schema failures in a scan (for example 5 in a row) stop T1 for the rest of that scan.

### 6.14 Resource management

- During a scan, send `keep_alive` (for example `"10m"`) so the model is not reloaded for each finding.
- Afterwards, either leave Ollama's default (unload after 5 min [V]) or offer "Free memory after scan" (`keep_alive: 0` [V]).
- Never load two ARGUS models at once.
- Delete (`/api/delete`) only models that ARGUS installed, and only with confirmation.
- Respect the user's own `OLLAMA_*` settings, and never change other models.

### 6.15 Updates and version pinning

- **Models:**
  - A new model version is a **new catalogue entry** with its own evidence.
  - ARGUS shows "Update available (size)", the user consents, the old version stays until the new one passes L3, and rolling back means re-selecting the old version.
  - Pin by `gguf_sha256` (weights) and `ollama_digest` (manifest).
  - Whether the `/api/tags` digest is identical across machines for the same GGUF plus Modelfile is **unverified**. Until it is, the GGUF hash plus a parameter and template comparison is the authoritative check.
- **Ollama:**
  - Do not block updates, since they carry security fixes.
  - Record the version in every TrustRecord, and require a minimum version that supports `format` and `logprobs`.
  - When the version changes, re-run L3. If M2 is ever certified, treat a version outside the calibrated set as out-of-distribution, which means human review.

### 6.16 Structured-response validation

1. Constrained decoding where the provider supports it (`format` [V]; `response_format: json_schema` on OpenAI-compatible servers [V for vLLM, LM Studio, llama.cpp `json_schema`]).
2. `json.loads`.
3. `schema_errors` (full `jsonschema`, including the `resource_ref` pattern). Whether Ollama enforces `pattern` during decoding is **not documented**, so the post-hoc check is the authority.
4. Echo checks: `finding_id`, `resource_ref` and `rationale_ref` must equal the input tokens and rule.
5. Compiler, then the four-part gate.

Never "repair" JSON heuristically: it would hide model failures. Count parse failures, schema failures, gate failures and passes per model, and show them on the Setup page.

### 6.17 Which modes are justified

| Mode | Justified? | Definition |
|---|---|---|
| Automatic | **yes, default** | catalogue default if installed and healthy; otherwise T0 only |
| Manual | **yes** | pick among installed catalogue models, or "Templates only" |
| Developer | **yes, hidden behind a setting** | custom tags, RFT, base models, OpenAI-compatible URLs, environment overrides; persistent "experimental" banner; autonomy never |
| Local-only | **not a mode** | it is the default policy: T2 off, loopback only |
| Cloud | **no** | no ARGUS-hosted model; a remote endpoint is T2 or a developer provider |
| Hybrid | **already exists** | T2 opt-in; no new mode |

## 7. Customer journeys

**A. First-time user: no Ollama, no API key, modest laptop, not technical.**
1. Install ARGUS and open `/setup`. It shows "Scanning and template fixes: ready. AI drafting: optional, not set up." A scan works immediately (T0 + T3).
2. Click "Set up AI drafting". The hardware check runs. If RAM or disk is too small, the wizard says so in one sentence and stops ("ARGUS will keep using templates; nothing was downloaded").
3. "Install Ollama" opens the official download page [V]. ARGUS does not install it silently, and the install needs no admin rights [V]. ARGUS polls for the binary or daemon and offers "Start Ollama".
4. A consent dialog shows "Download ARGUS model (2.6 GB) from <source>, licence Apache-2.0, free disk 41 GB, estimated time on this connection ...". The user clicks Download; there is a progress bar and a Cancel button.
5. ARGUS verifies the digest, runs the self-test, and shows "Ready: drafts on CPU, about 18 s each (measured)."
6. The next scan uses T1. Every fix still needs approval; the M2 banner is unchanged.

**B. Existing local AI user: Ollama already running with other models.**
1. ARGUS detects Ollama and lists the installed models with capability and digest status. It does not start, stop or unload anything.
2. Recommendation: install `argus-m1-sft` (consent dialog as above).
3. If the user prefers their own model, they turn on Developer mode and pick it. ARGUS shows "Not evaluated for ARGUS; experimental; autonomy never", then runs the self-test. If it fails, the model is not selected and the reason is shown.
4. An LM Studio or llama.cpp server on loopback is configured as an OpenAI-compatible provider (Phase 4). No logprobs means no M2, which is shown.

**C. Offline machine.** Copy the `.gguf` and use "Import from file". ARGUS checks the SHA-256 against the catalogue, registers the model, and runs the self-test, with no network at any step.

**D. Team server.** An admin deploys Ollama, llama.cpp or vLLM behind TLS and authentication and distributes the config. The desktop shows "Model runs on <host> (leaves this machine)", and receipts record the egress.

## 8. Recommended architecture

```text
 Dashboard (/setup, Downloads)                       Agent (127.0.0.1:8742)
 ─ wizard, consent dialog, Test model  ──HTTP──▶  model_service
                                                   ├─ config (validated JSON, data dir)
                                                   ├─ catalogue (releases/manifest.json model_packs)
                                                   ├─ hardware probe (RAM, disk; GPU share from /api/ps)
                                                   ├─ health L1/L2/L3 + selection record
                                                   └─ providers
                                                       ├─ ollama (loopback default)  ──▶ Ollama :11434
                                                       └─ openai_compatible (opt-in)  ──▶ team server / LM Studio / T2
 pipeline_orchestrator ── select_t1() ──▶ provider.generate() ──▶ validate ──▶ compile ──▶ gate ──▶ M2 / human
```

The existing modules stay where they are; `ollama_manager.py` becomes the `ollama` provider's helper set.

## 9. Alternative architectures considered

| Alternative | Why not now |
|---|---|
| Bundle the Ollama standalone CLI (MIT [V]; Windows offers a zip for embedding [V]) | larger installer; clashes with a user's own Ollama on :11434; ARGUS would own runtime security updates. Revisit if the support burden from separate installs proves high. |
| Embed llama.cpp in-process | per-OS and per-GPU native builds inside PyInstaller; harder to keep the generation contract; ARGUS owns parser vulnerabilities |
| ARGUS-hosted cloud model | breaks "zero egress to us" (deployment plan §5); needs a DPA, billing and operations |
| Auto-select the "best model for this hardware" | only one model is measured; switching would silently change quality and invalidate M2 |
| Many-model catalogue now | no evidence for the others; each needs an A_val run (Phase 5) |

## 10. Configuration strategy

- **Precedence:** environment (developer, CI) > `model_config.json` (written by the UI) > catalogue defaults. The doctor shows the effective value and its source.
- **Keys:** `mode`, `provider.kind`, `provider.base_url`, `model_choice`, `n_samples` (default 1, max 8), `keep_alive`, `t2.enabled` (mirrors `ARGUS_T2_ENABLED`; both must agree for T2 to run, so neither alone turns on egress).
- **Secrets:**
  - T2 or provider API keys are stored with the OS keyring (Windows Credential Manager) or kept in environment variables only.
  - Never in `model_config.json`, logs, the `/api` responses or exports.
  - `ARGUS_T2_API_KEY` keeps working.
- **Clean-ups** (each needs approval):
  - make `ARGUS_M1_MODEL` effective, or remove it;
  - remove the request-body `endpoint` parameter from pull and start (use the configured URL);
  - drop the showcase-only `ollamaEndpoint` from local-agent UI paths.

## 11. Security and privacy

- **Loopback by default.** Ollama binds to 127.0.0.1 by default [V], and its docs show no authentication for the local API, so ARGUS must never suggest `OLLAMA_HOST=0.0.0.0` without a TLS, authenticating proxy.
- **Egress labelling.** Locality is derived from the resolved address. `private_network` and `third_party` both set `leaked_to_network` and need an explicit opt-in that shows a sample of exactly what is sent.
- **Ollama cloud tags.** Refuse tags ending `:cloud` or `-cloud` for T1, and recommend `OLLAMA_NO_CLOUD=1` [V]. The exact client-side signal for "this is a cloud model" is not documented on the pages checked; verify it in Phase 1.
- **Supply chain:**
  - pin digests and hashes;
  - stop the auto-alias of third-party refs to `argus-m1-*`;
  - only the catalogue may assign `argus-m1-*` names;
  - ship catalogue updates inside the signed release manifest.
- **Prompt injection.** Findings may contain attacker-chosen strings. The defences are a closed output schema, no tools, echo checks, the gate, and a human approving every fix. Keep all of them.
- **SSRF-style misuse.** The pull and start routes must not take arbitrary URLs from the request body (§10).
- **Privacy of discovery.** Stop listing files from personal folders by default (D10).

## 12. Infrastructure

- **v1:** none beyond the user's laptop.
- **Model hosting:**
  - Hugging Face repo `hf.co/<org>/<repo>:Q4_K_M` (Ollama pulls it directly [V]) plus an S3 mirror. This follows deployment plan §10.3, and the catalogue records both.
  - The model is not bundled in installers: 2.59 GB exceeds the 2 GiB GitHub Releases single-file limit cited on the Downloads page.
- **Team server (Phase 4):** a documented reference deployment (Ollama or llama.cpp server behind Caddy or nginx with TLS and a token). It is the customer's infrastructure, not ARGUS's.

## 13. Cost summary

| Item | Cost |
|---|---|
| Local T1 | $0 licence; 2.6 GB download once; disk ~7 GB with Ollama [V/M] |
| ARGUS hosting of weights | Hugging Face public repo; S3 mirror egress ≈ 2.6 GB × downloads × the S3 per-GB price [E] |
| T2 (if enabled) | formula in §3.8; small per scan [E] |
| Engineering | Phases 1–4 ≈ 4–6 engineer-weeks [E: sized from the file counts touched in §15] |

## 14. Failure handling

| Failure | Detected by | State shown | Action offered |
|---|---|---|---|
| Ollama not installed | `find_ollama_binary` | "AI drafting not set up" | open the download page |
| Installed, not running | L1 | "Ollama stopped" | Start Ollama |
| Port taken by another app | L1 bad response | "Something else is on :11434" | change URL (developer mode) |
| Model missing | L2 | "Model not installed" | Install (consent) / Import file |
| Digest mismatch | L2 | "Model does not match the ARGUS release" | Re-download / Remove |
| Cloud tag selected | L2 | "Refused: cloud model" | choose a local model |
| Out of memory at load | L3 or HTTP 500 | "Not enough memory" | close apps / Templates only |
| Too slow (timeout 600 s today; lower to 120 s) | provider | finding escalated, reason recorded | Test model; hardware advice |
| Invalid JSON / schema | §6.16 | per-finding reason; counter on Setup | after 5 in a row, T1 paused for this scan |
| Ollama version changed | L1 vs record | "Runtime updated; re-testing" | automatic L3 on the next Setup visit |
| Disk full during pull | pull error | "Download failed: disk full" | free space, retry |
| Network or proxy failure | pull error | "Download failed" | retry; `HTTPS_PROXY` hint [V] |
| T2 4xx / 5xx / 429 / timeout | `remote_opt` | escalate to T3 | none (no retry storm) |
| Airlock or vault failure | existing | T1 disabled (fail closed) | existing warning |

## 15. Implementation plan

Each phase is shippable and testable on its own. CI never needs Ollama, a GPU or AWS (`docs/engineering/EXECUTION_TRACKER.md` C-01).

| Phase | Scope | Tests in CI (fake transports) | Real-model tests deferred until approval |
|---|---|---|---|
| 0 | Owner decisions (§17); licence record for the base model and the derivative checklist | — | — |
| 1. Identity and config | catalogue fields; `model_config.json` + schema; `select_t1()`; digest check; remove substring readiness and auto-alias; plumb the configured URL into `chat_once` and `t1.py`; record digest and Ollama version in TrustRecords; cloud-tag refusal; resolve the uncommitted fallback per D1 | selection matrix; digest mismatch; cloud tag refused; config rejects unknown keys; no network when the model is unset | live: digest of a fresh import equals the catalogue; `/api/show` capability parsing on a real daemon |
| 2. Consent downloads and import | plan/consent/install API; cancel; disk check; post-pull verification; SHA-256 on import; `custom-` naming; dashboard dialog replaces the one-click pulls (per D8) | streamed fake pull with progress, cancel, disk-full and error paths; "no download without consent_id" | real pull of the published model (needs D3); cancel and resume behaviour of real Ollama |
| 3. Health and hardware | L1–L3; synthetic fixture; `/api/ps` GPU share; hardware advisory; per-model validation counters; doctor states | each doctor state from fake responses; L3 refuses a fake reply missing `finding_id` | latency and GPU-share table per hardware class, measured and recorded with the machine spec |
| 4. Providers | `openai_compatible` provider; locality derivation; T2 rebuilt on it (behaviour unchanged); team-server docs; T2 consent UX only if D4 = (c) | locality from URL; egress flag set; T2-off socket test still passes | llama.cpp server / vLLM / LM Studio against the fixture |
| 5. Evaluation gate for new models | harness that scores a candidate on **A_val only** under the frozen prompt and §3.2 bars, and writes a run record | harness unit tests with fake rows | every alternative in §4; none enters the catalogue before this |

## 16. Testing strategy

- **Fake versus real is explicit:**
  - fake transports live in `tests/fakes/`;
  - fixture replies carry `"_fake": true`;
  - test names say `fake`.
- **No "verified" label from mocks.**
  - The UI shows "Ready (tested)" only when there is an L3 record containing a real digest, the Ollama version, a timestamp and the machine class.
  - CI cannot create one; a unit test asserts this.
  - Docs and release notes may quote a model figure only with a run-record path.
- **Opt-in live tests:**
  - gated by `ARGUS_LIVE_MODEL_CHECK=1`, following the existing `ARGUS_LIVE_IAM_CHECK` pattern in `privacy/tests/test_iam_guard.py`;
  - they skip with a reason otherwise;
  - results go to a dated run log with the hardware.
- **Data rules:**
  - self-tests use hand-written synthetic fixtures;
  - model selection or evaluation uses A_val only (`EXPERIMENT_PLAN.md` §5 rule 2);
  - held-out sets are never touched by this work.
- **Regression guards:**
  - the frozen-signature test (`test_upstream_signatures_phase7_depends_on_are_unchanged`) and `tools/check_frozen.py` must stay green;
  - the generation-contract tests (`test_generation_contract_profile_a`) are unchanged;
  - the T2-off no-socket tests are unchanged.
- **Security tests:** auto-alias removed; a `custom-` name is forced on hash mismatch; the API never returns a secret; pull and start reject a URL in the request body.

## 17. Open decisions requiring the owner's approval

**D1. The uncommitted base-model fallback list** (`BASE_MODEL_PREFERENCE`, `ARGUS_BASE_MODEL`).
- Options:
  - (a) keep all four tags as an automatic fallback;
  - (b) remove the fallback entirely;
  - (c) keep only `qwen3.5:4b` as an **explicit, opt-in experimental** choice: never picked automatically, a banner, autonomy never, and the doctor state is `warn`, not `ok`.
- **Recommendation: (c).** It honours "just set up the qwen 4b model only" without silent quality loss (26.6% vs 96.7% pass@1 on A_val [M]).
- Whatever is chosen, remove `qwen2.5:3b` (non-commercial licence [V]) and `qwen3:4b` (thinking build; untested).

**D2. Which default model ships.**
- Options: (a) `argus-m1-sft`; (b) `argus-m1-rft`; (c) both offered equally; (d) no model; ARGUS is T0-only.
- **Recommendation: (a)** as the only Automatic-mode model, with download optional and consent-gated. RFT is developer-only: it has lower pass@1 (79.5%) and is outside the M2 contract.

**D3. Licence verification for the published GGUF.**
- Options:
  - (a) publish on the strength of the Hugging Face card;
  - (b) complete the checklist first:
    1. record the `Qwen/Qwen3.5-4B` Apache-2.0 evidence in `licence_audit`;
    2. include `LICENSE` and a "modified by ARGUS" notice in the model repo;
    3. use origin-only wording for the Qwen name;
    4. review the training-data licences (manifest licence column; the copyleft C-mined row);
    5. get counsel's sign-off, together with the ARGUS `LICENSE` question;
  - (c) do not publish; import from file only.
- **Recommendation: (b).** Use (c) until it is done.

**D4. Whether T2 / cloud is offered at all.**
- Options:
  - (a) remove T2;
  - (b) keep it configuration-only (environment or admin config), off by default, not advertised (status quo);
  - (c) add a UI opt-in with a consent screen and a provider data-handling note;
  - (d) an ARGUS-hosted cloud model.
- **Recommendation: (b) for v1.** Reconsider (c) only after T2 is evaluated on A_val and a DPA template exists. Reject (d).

**D5. Hardware-aware automatic selection.**
- Options: (a) auto-select a model or quantisation by hardware; (b) advisory only: detect, measure, explain, and suggest T0 only when the machine is insufficient; (c) none.
- **Recommendation: (b).** There is only one measured model.

**D6. Team or central inference server in v1.**
- Options: (a) in v1; (b) Phase 4, after the local path is solid; (c) never.
- **Recommendation: (b)**, with any non-loopback endpoint treated as egress.

**D7. Exposure of `argus-m1-rft` and `argus-m1-rft-v2`.**
- Options: (a) as now (RFT is the automatic second choice); (b) developer mode only; (c) remove.
- **Recommendation: (b).**

**D8. One-click "Pull qwen3.5:4b" buttons and the free-text tag box.**
- Options: (a) keep; (b) replace both with the consent dialog, and move free-text tags to developer mode; (c) remove both.
- **Recommendation: (b).**

**D9. Ollama version policy.**
- Options: (a) pin one version and refuse others; (b) set a minimum version, record the version, re-test on change, and treat it as out-of-distribution for autonomy; (c) ignore versions.
- **Recommendation: (b).** Pinning would block security updates, and Ollama updates itself [V].

**D10. GGUF discovery scope.**
- Options: (a) keep scanning Desktop, Downloads, Documents and the drive roots; (b) only the data dir, `ARGUS_MODELS_DIR` and picked paths.
- **Recommendation: (b).**

**D11. Alternative runtimes (LM Studio, llama.cpp server, vLLM).**
- Options: (a) none; (b) through the `openai_compatible` provider in developer mode (Phase 4); (c) first-class support.
- **Recommendation: (b).** Never bundle LM Studio [V terms].

## 18. Sources (all checked 2026-12-08)

Repository:
- Code: `local_engine/ollama_manager.py`, `local_engine/pipeline_orchestrator.py`, `backend/api_server.py`, `remediate/local_model/__init__.py`, `remediate/remote_opt/__init__.py`, `remediate/pipeline/t1.py`, `ml/train_m1/eval/ollama_client.py`, `ml/train_m1/prompt.py`, `ml/train_m2/harvest/client.py`, `remediate/patch_ir/schema.json`, `releases/manifest.json`, and the dashboard pages named in §1.2.
- Reports: `ml/train_m1/EXPERIMENT_PLAN.md`, `ml/train_m1/eval/results_grid.md`, `ml/train_m1/eval/baselines.md`, `ml/train_m2/MODEL_CARD.md`, `docs/PHASE6_RESULTS.md`, `docs/PHASE7_RESULTS.md`, `docs/PHASE7_HANDOFF.md`, `docs/DEPLOYMENT_AND_ONBOARDING_PLAN.md`.

Models:
- Qwen3.5: <https://huggingface.co/Qwen/Qwen3.5-4B>, <https://huggingface.co/Qwen/Qwen3.5-4B/tree/main>, <https://huggingface.co/unsloth/Qwen3.5-4B>, <https://huggingface.co/Qwen/Qwen3.5-2B>, <https://ollama.com/library/qwen3.5>, <https://ollama.com/library/qwen3.5:4b>, <https://ollama.com/library/qwen3.5:2b>
- Qwen3: <https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507>, <https://ollama.com/library/qwen3/tags>
- Qwen2.5: <https://ollama.com/library/qwen2.5>, <https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/blob/main/LICENSE>
- Phi-4-mini: <https://huggingface.co/microsoft/Phi-4-mini-instruct>, <https://ollama.com/library/phi4-mini>
- Llama 3.2: <https://huggingface.co/meta-llama/Llama-3.2-3B-Instruct>, <https://ollama.com/library/llama3.2>
- Granite 4.0: <https://huggingface.co/ibm-granite/granite-4.0-micro>, <https://ollama.com/library/granite4>
- Ministral 3: <https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512>, <https://huggingface.co/mistralai/Ministral-3-8B-Instruct-2512>, <https://ollama.com/library/ministral-3>
- Gemma: <https://huggingface.co/google/gemma-4-E4B-it>, <https://ollama.com/library/gemma4>, <https://huggingface.co/google/gemma-3-4b-it>

Runtimes:
- Ollama docs: <https://docs.ollama.com/faq>, <https://docs.ollama.com/windows>, <https://docs.ollama.com/gpu>, <https://docs.ollama.com/context-length>, <https://docs.ollama.com/capabilities/structured-outputs>, <https://docs.ollama.com/capabilities/thinking.md>, <https://docs.ollama.com/openai>, <https://docs.ollama.com/api/pull>, <https://docs.ollama.com/api/ps>, <https://docs.ollama.com/api/tags>, <https://docs.ollama.com/api-reference/show-model-details.md>, <https://docs.ollama.com/cloud>
- Ollama repository: <https://github.com/ollama/ollama>, <https://github.com/ollama/ollama/releases>
- Hugging Face + Ollama: <https://huggingface.co/docs/hub/ollama>
- llama.cpp: <https://github.com/ggml-org/llama.cpp>, <https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md>
- vLLM: <https://docs.vllm.ai/en/latest/features/structured_outputs.html>, <https://docs.vllm.ai/en/stable/getting_started/installation/gpu.html>, <https://github.com/vllm-project/vllm>
- LM Studio: <https://lmstudio.ai/docs/app/api/structured-output>, <https://lmstudio.ai/app-terms> (version dated August 23, 2026)
- OpenAI: <https://developers.openai.com/api/docs/guides/structured-outputs>, <https://developers.openai.com/api/docs/guides/your-data>

**Could not verify (treat as open):**
- whether Ollama enforces JSON-Schema `pattern` during decoding;
- whether cancelling a pull stops the transfer, and whether partial blobs resume;
- how a client detects an Ollama cloud model;
- whether `/api/tags` digests are reproducible across machines for the same GGUF plus Modelfile;
- llama.cpp's JSON-schema feature coverage (the README points to its tests);
- OpenAI data-residency regions;
- the Gemma 4 release date;
- the stale "Ollama 0.13.1" note on the Ministral 3 page;
- the hardware behind the repository's latency figures (not recorded);
- the full Gemma 3 terms (only the licence name and Prohibited Use Policy were confirmed);
- that `qwen3:4b` is the 2507 thinking build (inferred from matching hashes).
