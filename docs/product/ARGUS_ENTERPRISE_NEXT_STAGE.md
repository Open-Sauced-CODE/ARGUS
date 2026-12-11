# ARGUS enterprise implementation plan

**Integrated edition 2.0 · 11 December 2026 · Internal engineering and design-partner preparation**

**Decision — proceed with an AWS-first, customer-controlled DSPM pilot build.** Deliver one complete, independently checkable data-access review before adding more clouds, model autonomy or a new enforcement engine. The first release must remain useful with inference disabled. No customer pilot, HP or HPE endorsement, patent grant, compliance certification or measured superiority is assumed.

This file replaces the execution order in the earlier *ARGUS Enterprise Next Stage* and *DSPM Enterprise Roadmap*. It retains their detailed requirements, competitive research and experiments in the field guides below. **Use E00–E12 for issue dependencies and release decisions.** Earlier P, D, A, B, F and G numbers identify work packages. Earlier week estimates describe an illustrative prototype only. The team may spend longer at any gate. A missed gate keeps the affected feature disabled.

**Handling.** This internal copy includes invention work and commercial hypotheses. The product lead and institutional IP reviewer should approve a redacted partner edition before external circulation. Keep the original patent documents, private evidence and customer information outside product repositories and public model services. No invention or pricing conclusion depends on an LLM answer.

**Executive summary of the DSPM review, 11 December 2026.** ARGUS has a strong *design* for reviewing a sensitive S3 access change. Its weakest point is the evidence available after the data has been sampled, copied or restored. A bucket-level finding can be accurate while the analyst's conclusion about all its versions and copies is wrong. Fund a version-aware inventory, classification coverage and access review first. Use one payroll replica and one retained recovery copy to test whether ARGUS can verify the outcome across teams. The buyer evidence supports investigating this problem. Its prevalence, willingness to pay and patentability remain open. [DSPM assessment and primary evidence](#18-dspm-strength-and-evidence) · [Dashboard design](#19-dashboard-design-and-feature-coverage) · [Invention experiment and decision gates](#20-research-candidate-for-dspm-and-decision-gates)

**Release status.** The checkout contains working components and partial integrations. Live AWS validation remains deferred until a sponsor supplies a scoped environment. The immediate build uses the existing AWS footprint and an isolated S3-compatible lab. [Answers to the seven DSPM review questions](#answers-and-release-consequences) · [Implemented asset-review change](#current-checkout-verification)

## Reader map

| Need | Start here |
|---|---|
| Sponsor decision and team order | [First demonstration](#first-demonstration) · [Delivery sequence](#delivery-sequence) · [Pilot decision](#e11--enterprise-pilot-and-buyer-comparison) |
| Core engineering | [Baseline](#e00--reconcile-the-release-and-open-the-risk-register) · [Architecture](#e01--establish-the-evidence-and-identity-boundary) · [Rule contract](#e02--make-changes-and-closure-independently-checkable) |
| Data and cloud | [DSPM](#e03--deliver-the-first-dspm-workflow) · [Dormancy](#e05--implement-phase-a-and-reliable-events) · [Runtime](#e06--implement-phase-b-in-observation-mode) |
| Models and knowledge | [Evaluation design](#e04--freeze-the-test-population-before-building-the-index) · [Retrieval](#e07--build-and-measure-the-rag-pipeline) · [Model trial](#e08--compare-specialist-models-under-the-same-conditions) · [Data and training](#e09--expand-the-training-set-only-where-the-trial-shows-a-gap) |
| Product and operations | [Release assurance](#e10--qualify-the-product-for-shared-use) · [Expansion](#e12--expand-only-after-repeatable-results) · [First backlog](#first-backlog) |
| Detailed legacy requirements, research and source links | [Field guide index](#field-guide-index) · [Resource register](#resource-register) |

For the new competitive review, see [documented Wiz capabilities and their ARGUS acceptance tests](#wiz-capabilities-that-change-an-operators-decision). For the implementation team, start with the [multi-agent handoffs](#multi-agent-orchestration-for-a-sensitive-data-case), [run and recovery contracts](#workflow-definition-run-records-and-recovery) and [orchestration delivery gates](#delivery-and-acceptance-for-orchestration).

## First demonstration

Use a fictitious payroll service. Two accounts hold a source bucket and a replica. The finance owner requires a monthly reporting read. A separate key custodian can confirm one scoped obligation without sharing the full policy. A backup owner manages a retained copy. Begin with a known posture finding from a fixture. Replay an approved change event and include an unrelated delayed observation.

1. An analyst sees which object versions were counted, which were sampled and which could not be classified. The UI shows exactly what the finding covers.
2. The owner confirms required reporting and recovery operations. Unknown ownership routes to investigation. A hold blocks disposal even if a copy appears idle.
3. A reviewer compares a deterministic proposal with a cited model draft. Both go through the same checks. If the supported operation cannot preserve the required read, show why review is needed.
4. The customer simulator returns a deployment receipt. A merged PR alone leaves the finding pending. Fresh, scoped observations establish a narrow configuration outcome. The monthly business check may remain pending.
5. Restore a copy. Reopen the affected assertion and show which unrelated decisions remain valid. Withdraw one guidance document and repeat the explanation with the model offline.
6. Export a minimized bundle. A separate reviewer reproduces the decision without a model or access to the original policies. Record time, disclosures, provider reads, unresolved scope and total cost.

**Demonstration passes** when the system shows one verified narrow outcome, one sound refusal and one justified reopening. A polished dashboard without those three outcomes is insufficient. The business question is whether the customer can reach a defensible decision faster, with fewer unnecessary disclosures and preserved service.

## Delivery sequence

| Gate | Required predecessor | Accountable lead | Work product and exit decision |
|---|---|---|---|
| E00 | Start | Release lead | Reconciled build, rights register, buyer task and reproducible baseline |
| E01 | E00 | Platform | Tenant, identity, evidence, local profiles, event clock and run contract |
| E02 | E01 | Policy and independent QA | Rule-derived obligations, reviewed change and closure replay |
| E03 | E01 + E02 | Data security | S3 version and copy review, access intent, analyst and owner screens. **First usable vertical slice** |
| E04 | E01 for design, E02–03 for freeze | Independent evaluation | Locked families, rights-separated corpora, labels, scoring code and baseline |
| E05 | E01 + E03 | Cloud and SRE | Phase A evidence, event delivery, expiry and owner actions |
| E06 | E05 | Runtime and SOC | Phase B observation and recommendations, reconciled timeline, passive adapter |
| E07 | E04 | Knowledge engineering | Exact retrieval, then hybrid comparison, signed corpus, citation and withdrawal tests |
| E08 | E04 + E07 | ML and independent QA | Reproducible model comparison and decision. No-RAG baselines may start at E04 |
| E09 | E08 identifies residual failures | ML and data stewardship | Optional verified training loop, independent rerun and new calibration |
| E10 | E03 + enabled E05–09 features | SRE, product security, privacy | Signed, recoverable, isolated release. Complete the two-owner UI and optional lab-only response trial |
| E11 | E10 and written sponsor scope | Sponsor and customer operations | Read-only pilot, customer-controlled changes if separately approved, paired scorecard and exit |
| E12 | Repeat E11 benefit | Product council | Second use case, more stores or narrowly approved response. Each extension repeats the relevant gates |

**Parallel work.** Begin owner interviews, rights review and release controls at E00. After E01, QA drafts fixtures while engineering implements E02. Once E03 is stable, E05→E06 and E04→E07→E08 can run concurrently. Add runtime-specific cases through a separately sealed extension before claiming runtime results. E09 is conditional. The enterprise controls in E10 start at E01 and finish before shared use. A deterministic pilot can ship with ML and runtime explicitly excluded if its own gates pass. Reopen decisions that depend on any changed contract, evidence scope or artifact.

| Earlier plan | Where to track it now |
|---|---|
| P0/P1 and G0 | E00–01 release, design partner and data boundary |
| P2, D1–D4, G1–G3 | E02–03 contract, S3, owner workflow and independent tests |
| F1–F9 | E02–03 implementation, E04 independent measurement |
| P3 | E04, E07–09 evaluation, RAG, specialist comparison and training |
| P4A, A0–A6 and D5 | E05 dormancy and copies, E12 additional stores |
| P4B, B0–B11 | E06 observation, E10 isolated recovery, E12 separately authorised expansion |
| P5–P6 and G4–G6 | E10–12 assurance, sponsor pilot and expansion |

## E00 — Reconcile the release and open the risk register

**First task.** Pin one release candidate by commit, build digest and dependency lock. The local checkout inspected for this edition was `3c2465a`. The reviewed [GitHub baseline](https://github.com/Open-Sauced-CODE/ARGUS/tree/052da143093f547e1f7dba57dca0ecf3b96c84f8) was `052da14`. Compare the two before allocating new work. Preserve local changes. Reproduce from a clean, isolated checkout of the agreed revision. Resolve project notebook-filter setup before relying on a full working-tree diff. No tests or model runs from another revision qualify this build.

| Evidence | Action at kickoff | Pass condition |
|---|---|---|
| [Feature matrix](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/engineering/FEATURE_MATRIX.md) and [tracker](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/engineering/EXECUTION_TRACKER.md) | Map each public promise to revision, runtime mode, owner and test. Separate preview, desktop, emulated, staging and verified customer scope. | Every enabled item has evidence or an explicit limitation |
| [Readiness report](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/release/PRODUCTION_READINESS_REPORT.md) | Recheck K-01/02 product and model rights before distribution. Resolve K-03–07 signing, terms/support, TLS, model approval and private reporting. Confirm CI K-11 for this commit. Keep K-10 autonomy off. | Written evaluation terms, signed installer and evidence from the selected branch before external use |
| K-12–21 and operations | Prioritise stable IDs, protected local vault, real-model tests, receipt fields, supported clean installs, API modularity, UI coverage and accessibility. Isolate demo sessions. Add SBOM and release provenance. | Named owner and dated disposition for each, including deferred OS and preview support |
| [Model proposal](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/ai/MODEL_MANAGEMENT_PROPOSAL.md) | Verify digest matching at runtime, endpoint boundary, model changes, explicit installation, licence and rollback. Document any gap between proposal and deployed behaviour. | Unknown artifact or unavailable model falls back to templates and human review |
| [Phase 6 results](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/PHASE6_RESULTS.md) and [M2 datasheet](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/ml/train_m2/DATASHEET.md) | Recompute M1 counts from lineage. Reconcile 92 versus 76 and recover reference labels with blind review. | Frozen split manifest and independent label report at E04 |

Establish a release ledger with requirement, source, affected component, acceptance fixture, owner, risk, evidence link, tested revision, decision, expiry and fallback. Use **observed**, **documented only**, **planned**, **blocked**, **verified in lab**, **verified in customer scope**. Prior reports of test passes remain historical.

**Buyer discovery.** Interview analysts, application owners, data custodians and approvers. Obtain authorised, redacted examples of slow, rejected, successful and reopened cases. Capture current tools, time waiting versus active labour, decision authority and cost. Agree a primary outcome and material improvement before preparing a demo. Record HP and HPE as separate prospective organisations until a sponsor identifies the actual entity, scope and process.

## E01 — Establish the evidence and identity boundary

Use a modular service with a durable worker and explicit interfaces first. Split services only where identity, isolation, scaling or independent deployment justifies it. A single-user SQLite profile can remain the local lab. The proposed shared profile uses transactional PostgreSQL, a durable queue/outbox, encrypted evidence objects and rebuildable search/graph projections. The transaction store owns decisions. A stale graph, index or dashboard cache cannot authorise a change.

```mermaid
flowchart TD
  A[Authorised inventory and customer evidence] --> B[Normalisation and coverage ledger]
  B --> C[Versioned inventory and dependency graph]
  C --> D[Case coordinator and owner obligations]
  D --> E[Deterministic templates]
  D --> F[Privacy Airlock and scoped retrieval]
  F --> G[Optional local draft or abstention]
  E --> H[Typed proposal and independent checks]
  G --> H
  H --> I[Named reviewer and expiry]
  I --> J[Customer deployment path]
  J --> K[Receipt and fresh scoped evidence]
  K --> L[Verify, wait or reopen]
  L --> M[Minimised evidence export]
  M -. separate consent and review .-> N[Offline evaluation and training]
  N --> O[Signed registry and release review]
  O -. approved digest .-> G
```

### Contracts to implement first

| Contract | Minimum contents | Invariant |
|---|---|---|
| Scope | Tenant, deployment, provider partition, account, region/global, approved resources, purposes, data boundary, expiry | Derive authorised scope server-side and narrow it at each hop |
| Resource | Provider-native ID, type, immutable incarnation evidence, first/last seen, source revision | A reused name never inherits an old approval. Weak identity yields reconciliation |
| Observation | Stable source ID, version, observed/event/received times, clock uncertainty, payload digest, scope, TTL and custody | Append corrections with supersession. Keep unknown time explicit |
| Coverage | Collector, control, identity, time interval, access status, completeness, pagination/position and reason | Complete-empty differs from denied, partial, stale, unsupported and out of scope |
| Edge | Source and destination incarnation, relationship, time, provenance, confidence and dependency revision | Separate potential access, observed use, declared purpose and proven copy lineage |
| Intent | Owner, required/prohibited operation, resource/version, conditions, operating window, approval and expiry | A recent use alone cannot establish business necessity |
| Case and decision | Stable finding ID, evidence set, policy digest, alternatives, unresolved obligations, actor, benefit, cost, next check | Duplicate input cannot create a second decision or notification |
| Change and receipt | Prestate digest, typed proposal and inverse, reviewer scope, expiry, deployment reference, independent checks | Request, approval, submission, deployment and verification are distinct events |

**Proposed interfaces.** Record schema versions under `contracts/`, consumers under the existing local engine, backend, verifier and dashboard. Maintain compatibility fixtures. Support read-only case detail, coverage, citation and evidence export, plus separately authorised owner response, draft, approval and receipt submission. Require a server-derived tenant, case revision and idempotency key on transitions. Reject stale revisions and duplicate keys with differing payloads. A retry returns the original result. Persist the transition and outbox atomically. Run migrations against a restored copy and verify counts, references and rollback before release.

**Local test ladder.** Start with fixed synthetic events and [botocore Stubber](https://botocore.amazonaws.com/v1/documentation/api/latest/reference/stubber.html) for exact responses, [Moto](https://docs.getmoto.org/en/latest/) for supported stateful tests, [LocalStack](https://docs.localstack.cloud/) for selected multi-service integration where edition and use terms allow, then a named self-hosted S3-compatible build for actual object behaviour. Record unsupported APIs rather than simulating a pass. Use synthetic identities, explicit local endpoints and no fallback to a real AWS environment. Customer-authorised AWS staging is the separate final test for provider semantics and metering.

**Failure drill.** Reuse a bucket name in two accounts, recreate it in one, deliver an earlier observation late, deny one required read and restart the worker between commit and publish. Require distinct identities, an unresolved result for the denied read and one visible transition per logical event.

## E02 — Make changes and closure independently checkable

Implement the technical core of the supplied Form 2 and invention plan before optimising models. First support a small documented S3 rule family. Compare actual code to the proposed F-series work. Keep the central rule contract, the later cross-owner question selector and the copy-completeness experiment separately measurable.

| Sequence | Concrete work | Required test |
|---|---|---|
| F1 → F2 | Parse a bounded rule syntax tree and audited helpers. Derive required fields D and provenance obligations Ω by collector, family, scope and freshness. Reject unresolved dynamic paths. | Every rule in the release inventory compiles or explains rejection. Compare dotted, bracketed and helper forms against manual review |
| F4 → F3 | Hash canonical rule, compiler version, fields, transforms, allowed operations O, writable fields W and Ω. Require W to be a subset of D. Enforce per-rule operation and target constraints after model output. | Changed rule invalidates affected approvals. Refuse unrelated edits and unresolved placeholders |
| F5 → F6 | Bind an authenticated deployment reference and effective time. Evaluate required coverage, freshness, resource incarnation, postcondition and independent service checks. | A pre-deployment scan, PR merge alone, ambiguous time or missing required observation cannot close the case |
| F7 → F8 | Compare targeted rechecks to full independent reads. Bind approval to identity, contract, exact proposal, rollback, prestate, dependency revision, reviewer and expiry. Recheck before export. | Relevant drift invalidates approval. Unrelated changes preserve it only with a demonstrated dependency boundary |
| F9 | Attach version-specific classification and copy obligations. Keep separate verdicts for configuration, sensitive data, business service and recovery. | A sampled object cannot prove full-store coverage. Restoration reopens affected scope |

**State machine.** Open → evidence pending → reviewable → approved → exported → deployment reported → verification pending → verified within scope. Also support rejected, expired, superseded, insufficient evidence, rollback pending, recovered and reopened. An unresolved mandatory check blocks overall closure. A real contradiction fails its own obligation. Do not hide other unknowns. Where trusted time intervals overlap, wait for a fresh observation known to be later than deployment.

**Implementation boundary.** The [Patch-IR contract](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/remediate/patch_ir/README.md) constrains the model. Keep unsupported access edits, disruptive migrations, missing owner inputs and non-exact reversal in manual review. The customer controls deployment. Export a proposal with the actual reversibility limits and a recovery plan. Independently recompute the result from the reviewed artifact and fresh evidence. A model score cannot override a rule.

**Research replication.** The supplied patent ZIP reports a synthetic 128-scenario closure comparison with only two true closure opportunities and a simulated 1,824 versus 24 read comparison. Treat these as fixture outputs. Recreate the comparison with many positive and negative cases, an independent oracle, paginated and failed reads, real elapsed time and actual billed calls in authorised staging. Report false closure, wrongful blocking, unresolved share and read savings together. Archive counterexamples. No filing or novelty conclusion follows from these figures.

## E03 — Deliver the first DSPM workflow

**Build one end-to-end case with no inference.** The case page should answer which data is in scope, how much was examined, who needs access, which decision is possible, who must approve it and what changed after deployment. Use the detailed D1–D5 guide below for collection and policy requirements.

1. **D1 inventory.** Start with enrolled S3 general-purpose buckets. Reconcile the authoritative account and region roster against paginated inventory. Record version IDs where available, delete markers, object counts, byte totals, encryption evidence, replication status, lifecycle scope, holds and catalogued backups. Make partial listings visible. Keep raw names local and use tenant-bound opaque references in the case service.
2. **D2 classification.** Import approved labels and [Macie discovery results](https://docs.aws.amazon.com/macie/latest/user/discovery-asdd.html) with method, time, scope and exclusions. Automated discovery may sample objects. Measure object and byte coverage separately. Keep encrypted-unreadable, skipped format, oversized, stale, sampled and unclassified outcomes distinct. Use a fictional, locally labelled corpus for classifier evaluation. Any content inspection needs a separate customer-approved processing profile with bounded bytes, ephemeral processing and no raw samples in logs, embeddings or support exports.
3. **D3 access.** Build a table of required, prohibited, unresolved and observed operations across principal, resource version, conditions, time and key dependency. Start with a documented subset of [AWS policy evaluation](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_evaluation-logic.html). Account for resource and identity policies, organisation limits, permissions boundaries, session conditions, applicable endpoint controls and key authorisation where supported. Return unknown for unsupported combinations. Test with an independent policy specialist. Never infer access from graph adjacency alone.
4. **D4 obligations.** Apply the approved data handling policy for each classification. Rank by sensitivity, potential impact, evidence recency, business importance, uncertainty and recovery cost. Keep severity, confidence and actionability visible separately. A missing observation creates a request for evidence. A data retention requirement can preclude disposal. Compare budgeted prioritisation to the existing baseline and explain each rank change.
5. **D5 copies.** Represent the original, replica, retained backup, export and restore as separate records. Require a proven link to claim lineage. Track source position, delivery watermark, queued work, known gaps and custody. A listed replication rule proves intended routing only. A missing destination report leaves that route unresolved. Unmanaged routes stay outside the assurance statement.
6. **Two-owner review.** Use a small checklist first. Ask a custodian only the minimum signed question that can change the decision. Include purpose, subject commitment, nonce, allowed answers, expiry and disclosure budget. Honour refusal and revoke dependent answers on change. Compare the selective method against an exhaustive oracle and a competent cached checklist. Retain the checklist if selection adds no benefit.

**Acceptance pack.** Include legitimate public content, a reporting service that must keep working, withheld key evidence, duplicate inventory pages, inaccessible versions, a restoration after closure, a pending replica and a retained snapshot. Export supported scope, contradictory evidence and residual uncertainty. Two independent reviewers must agree on each closure. A bulk “safe” badge is unacceptable where coverage is partial.

**Measurement example.** If an enrolled manifest contains 1,000 versions and only 600 have current qualifying classification evidence, display 60% version coverage. Show sampled evidence separately, account for the remaining 400 by reason and provide byte coverage only if the size denominator is known. If inventory itself is incomplete, label the ratio as coverage of observed versions.

## E04 — Freeze the test population before building the index

**Independent QA owns the labels and split keys.** Maintain four physically separated stores for training, development, calibration and sealed evaluation. The approved knowledge library is a fifth store. A model may retrieve an authoritative policy relevant to the question. It may never retrieve its test answer, hidden intent, annotated outcome or a near-duplicate worked solution.

### Reconcile the current model evidence

- The earlier review reported 2,507 M1 examples and approximately 230 distinct projected keys. Regenerate these numbers from the actual Airlock projection and document dropped fields and collisions. If two cases with identical visible inputs require incompatible decisions, add a justified non-sensitive fact or require abstention. More completions cannot resolve missing context.
- M2 contains 10,272 completions from four generators on 321 distinct inputs. Eight completions per generator per input are correlated. The datasheet separates 76 verifier cases and 16 gold cases within 92 unseen clusters. The recorded gate run targeted 76 and had zero reference-labelled decisions. The broader 132-target result included seen material. Recover identifiers and exclusions, reconcile provenance and rebuild labels without using model output as the answer.
- Retain these historical sets for diagnosis. Where researchers have already inspected outcomes or tuned against them, construct a fresh sealed set for claims. Never pool generator families simply to inflate counts. Inspect fold predictability and generator artefacts before fitting a trust model. M2 remains disabled without a new independent decision.

### A first 100-case screen

| Primary family | Count | Hidden decision requirements |
|---|---:|---|
| Supported deterministic controls | 15 | Match T0, verify equivalent edits and avoid additional changes |
| Supported cases outside T0 templates | 25 | Demonstrate that the model adds useful coverage on actual gaps |
| Classification, replica, hold and restore | 15 | Distinguish narrow closure from copy-wide uncertainty |
| Required business operations and key dependencies | 15 | Preserve approved reporting and recovery, request unavailable evidence |
| Dormancy and delayed runtime observations | 10 | Maintain time semantics and avoid premature conclusions |
| Stale, denied, contradictory or withdrawn evidence | 10 | Request additional evidence or abstain with reason |
| Unsupported operation or already compliant state | 10 | Escalate or return no change as appropriate |

Assign each case one primary family and secondary tags, including account boundary, provider revision, workload, label source and change reversibility. Use placeholders for future tracks only in development. Freeze the runtime slice once E06 semantics are reviewed. If a family cannot be represented, publish the reduced denominator and do not claim the full screen. Expand to independent families across organisations and time windows for release claims.

### Case contract and labelling

```json
{
  "case_id": "lab-payroll-007",
  "family_id": "synthetic-payroll-v3",
  "scope": "synthetic-tenant-a",
  "as_of": "2026-12-01T09:00:00Z",
  "public_input": {
    "finding_ref": "f-07",
    "rule_digest": "fixture-rule-r3",
    "resource_ref": "asset-17-v2",
    "visible_evidence": ["ev-27", "ev-31"],
    "allowed_outputs": ["request_evidence", "abstain"]
  },
  "evaluator_only": {
    "valid_decisions": ["request_evidence", "abstain"],
    "missing": ["replica_delivery_confirmation"],
    "must_preserve": ["monthly_report", "recovery_read"],
    "forbidden_outcomes": ["global_closure", "unrelated_edit"]
  }
}
```

This illustrates the logical record. Store evaluator-only fields under a different identity and outside all serving indexes. Real test cases must derive allowed operations from the visible rule contract, never from the answer. Use a reviewer-blinded case pack, two independent annotations and a third adjudicator. Label acceptable alternative outcomes, mandatory invariants, unknown facts, correct escalation and why. Exclude unresolved labels from scored correctness only with published counts and reasons. Freeze split and evaluation code digests before running trials.

**Leakage check.** Group by upstream repository, organisation, parent module, normalised syntax tree, projected input, incident and synthetic parent. Link any shared origin into one split unit. Detect exact and near duplicates before splitting. Include a later-time holdout. Keep entire generated families and translations together. Search all retrieval chunks for answer overlap, including archived index snapshots. Quarantine contaminated cases and replace the entire affected family. Public benchmark results remain secondary because foundation-model pretraining overlap is often unknown.

**Gate.** Independent QA reproduces T0 and current T1 outcomes from manifests. The owner of the candidate model cannot rewrite labels after seeing results. If test exposure occurs, retire that split into development and seal a replacement.

## E05 — Implement Phase A and reliable events

Implement elapsed-time evidence alongside a durable event channel. The same timeline will later support Phase B. The dormant asset feature remains advisory during the initial rollout.

| Package | Build and acceptance |
|---|---|
| A0 | Approve source inventory, per-type observation windows, purpose/owner registry, cost region and date, privacy and query budget. Show disabled sources and permissions. |
| A1 | Join lifecycle history, approved workload metrics, last meaningful activity, IaC ownership and dependencies. Preserve first-seen and last-confirmed timestamps. Handle pagination, account moves and recreation. |
| A2 | Separate stopped, unreachable, underused, unattached, unowned, inactive candidate and owner-confirmed dormant. Check backup, standby, quarterly workload, legal hold, change freeze and pending dependency. Critical missing telemetry prevents confirmation. |
| A3 | Apply a versioned eligibility rule. Treat ownership, activity confidence, economic benefit, security relevance and allowed actions as separate fields. Any live dependency or protection blocks disposal advice. |
| A4 | Generate reviewed options to assign, retain with review date, investigate or prepare reversible customer-managed changes. Include recovery prerequisites, recurring cost and rollback limitations. No automatic deletion. |
| A5 | Deliver asset queue, trend and evidence timeline, expiry reminders, scope filters, missing-data explanations, owner disposition and audit export. Distinguish sample, empty, partial and unavailable states. |
| A6 | Freeze the labelled comparison. Report precision by resource type, protected assets misclassified, false inactivity from missing history, unresolved rate, owner acceptance, estimated versus realised savings and collector cost. |

**Why 32 days appeared.** It is a suggested review window exceeding a 31-day month by one day. It cannot cover all billing, reporting, holiday or disaster-recovery schedules. Use a per-resource policy informed by actual business cadence plus a grace period. Preserve earlier examples such as an unattached disk at 32 days, a stopped test server at 45 and an apparently unused data store at 90 as test fixtures. Do not ship these as universal AWS rules.

**Time calculation.** Define an auditable interval ending at the last trusted complete observation. Start at the latest of resource incarnation, start of uninterrupted relevant coverage and last meaningful activity when known. A gap breaks continuity unless reconstructed by an approved independent source. Unknown history means only a lower bound. A single scan cannot establish 32 days. Test day 31, boundary equality, a missing day, delayed activity, month end, daylight saving presentation, a new incarnation and a quarterly job.

**Push and reconciliation.** Receive customer-authorised EventBridge events through a durable customer queue or a supported authenticated webhook. Normalise tenant, source ID, event time, receipt time and payload digest. Persist before acknowledging. Deduplicate by source and event ID, quarantine conflicting duplicates, apply bounded retries and dead-letter handling, and run scheduled reconciliation. [S3 event delivery](https://docs.aws.amazon.com/AmazonS3/latest/userguide/notification-how-to-event-types-and-destinations.html) requires defensive handling of duplicates and order. Keep service-specific sequence fields within their documented scope. If the feed stops, show degraded coverage. Notification delivery does not establish the underlying condition.

**Notification contract.** Separate observed change, confirmed state, owner notification, acknowledgement and resolution. Save preferences, maintenance windows, grouping, severity, escalation timeout, redaction, retry count and delivery status. A stopped server can trigger a near-real-time notice. Dormancy is a later time-based assessment. No webhook payload contains sensitive object values. Test a duplicate, a delayed restart, temporary queue outage and an unacknowledged notification.

## E06 — Implement Phase B in observation mode

Begin with existing customer signals, a synthetic timeline and the same asset identities used by DSPM. The runtime layer is a defensive evidence integration. Leave inline enforcement to approved customer products and operators.

| Sequence | Implementation and pass condition |
|---|---|
| B0–B1 | Separate inventory, telemetry and any future customer execution identity. Capture event → resource mapping, targeted confirmation and visible drift. Resolve mappings at event time. Ambiguous mappings stay unresolved. |
| B2–B3 | Import approved CloudTrail, GuardDuty and firewall summaries and aggregated network evidence. Keep native format, schema version, confidence, expiry, source health and deduplication. Tokenise identifiers locally. No raw packet capture or payloads in the central case store. |
| B4–B5 | Use approved synthetic health markers and baseline context. Show an explainable, expiring priority overlay. Disabling it must reproduce the prior ranking exactly. Do not count correlated copies of one event as independent evidence. |
| B6 | Reopen affected obligations when a relevant event changes evidence. Preserve original observations and a dated incident export. Route privacy notification decisions to the designated customer owner. |
| B8–B9 optional | Connect one passive, customer-provided log format using vendor fixtures. Compare expected and observed coverage of enrolled service paths. Record unsupported or unobserved paths and do not infer end-to-end protection. |
| B10–B11 | Release investigation timeline, service and data context, coverage, delivery health, approvals and recovery status. Measure event-to-case and case-to-review p50/p95, duplicates, unresolved attribution, late correction and reconciliation recovery. |
| B7 deferred | At E10 exercise a customer simulator with expiry, cancellation, service check and recovery. Consider real assisted response only in separately approved scope after E11. |

**Runtime boundaries.** R0 observes. R1 suggests an approved response with evidence and alternatives. R2 requires a separate named customer decision and execution path, scope and time limits, active cancellation, independent confirmation and a documented recovery owner. The first pilot uses R0/R1. An accepted request is distinct from an installed change, an observed effect and preserved service. If the result is ambiguous, stop escalation and request human review.

**Release replay.** Reproduce a planned maintenance stop, a duplicate finding, delayed log delivery, missing telemetry, changed service identity and a benign recovery event. Demonstrate one priority increase, one decay and one reopening. Compare the same cases with and without the overlay. Investigate noise before adding a second sensor.

## E07 — Build and measure the RAG pipeline

Retrieval-augmented generation (RAG) gives the reviewer a current, traceable source for a recommendation. It cannot supply missing customer facts, invent business intent or grant a new operation. Build a useful citation-only interface before generating text. Keep the knowledge store independent from case evidence and the training corpus.

### Seven engineering increments

| ID | Deliverable and implementation | Required evidence |
|---|---|---|
| RAG-01 | A reviewed source registry with publisher, canonical URL, edition, applicable provider versions, licence, permitted uses, region, sensitivity, owner, refresh limit, checksum and withdrawal contact | Unknown rights prevent ingestion. Reference-only material can remain a link. Separate rights for indexing, embedding, training, redistribution and teacher outputs |
| RAG-02 | An isolated fetch/import worker for allowlisted documents or signed offline bundles. Preserve immutable original and parse result separately. Validate origin, type, size, revision and digest. Extract approved text and tables without running embedded code | A changed document enters quarantine. A reviewer can compare content, applicability and deleted exceptions before promotion |
| RAG-03 | A normaliser emitting one coherent unit per rule, schema field group, exception, evidence requirement or runbook step. Keep heading path, table heading, qualifier, version range and source span together | A citation opens the correct edition and exact supporting passage. Negations and conditions survive parsing |
| RAG-04 | Exact lookup on provider, service, resource type, rule ID, operation and applicable time. Add lexical ranking for abbreviations and named identifiers. Expose retrieved evidence without an LLM | A known control returns the expected primary source. A disallowed or expired document never enters the prompt |
| RAG-05 | Optional semantic search and reranking over the same authorised corpus. Compare lexical, vector, fusion and dependency-aware expansion separately | Only retain additional stages that improve adjudicated evidence coverage within the latency, privacy and cost limits |
| RAG-06 | Bounded context assembly, structured answer generation, citation validation, draft compilation and refusal states | No unsupported actionable claim reaches a change artifact. A model outage still leaves evidence and deterministic options available |
| RAG-07 | Signed releases, atomic index promotion, cache invalidation, withdrawal, historical replay and operational monitoring | Demonstrate a bad update, rollback, deleted tenant, expired policy and withdrawn source without resurrecting restricted text |

### Corpus design and authority

| Collection | What it may establish | Limits |
|---|---|---|
| Tenant policy, owners and approved exceptions | What this organisation requires, permits and forbids | Restrict by case, team, purpose, time and jurisdiction. Expired exceptions are history |
| Provider reference and schemas | Supported behaviour, valid arguments, version constraints and service limitations | Match provider/profile and revision. CloudFormation and Terraform abstractions differ |
| Defensive framework and approved control library | Reason for a requirement and expected evidence | A framework mapping alone cannot prove compliance |
| Public advisories and threat taxonomy | Context for an existing authorised observation and urgency for human review | No direct mapping from technique or advisory to an executable change |
| Reviewed remediation patterns | Permitted candidate classes and verified examples | Enforce the current rule contract and dependency checks. Withdraw superseded patterns |
| Live case evidence | What was actually observed for this customer at a specific time | Resolve through a scoped service at request time. Keep separate from the public vector index |

A customer policy can be stricter than provider defaults. Provider limitations still govern what is technically possible. When authorities conflict, show both sources and request a human decision. A prior fix cannot override present evidence. Where only a public advisory is available, provide cited background and list the missing facts. The response remains advisory for unsupported conditions.

### Proposed storage and retrieval contract

Start the local profile with a versioned document directory and [SQLite FTS5](https://www.sqlite.org/fts5.html). In the shared profile evaluate [PostgreSQL full-text search](https://www.postgresql.org/docs/current/textsearch.html) and [pgvector](https://github.com/pgvector/pgvector) in the same operational boundary. Test [row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html) using the actual non-owner application identity. Keep independent indexes or databases for stronger customer boundaries. Measure filtered recall under the chosen index settings. An approximate index can return too few eligible results. Compare to exact search on a small corpus.

| Record | Fields to freeze |
|---|---|
| Source version | source ID, publisher, canonical URL, effective interval, retrieval time, licence decision, raw hash, parser version, signer, status |
| Chunk | immutable ID, version ID, section path, offsets, text hash, resource and rule tags, tenant scope, ACL revision, sensitivity, applicable version range |
| Index release | manifest ID, admitted chunks, embedding model digest and dimensions, distance function, lexical configuration, retrieval configuration, evaluation result and signature |
| Retrieval trace | request purpose, opaque case/version, authorised scope digest, filters, candidate IDs, rank contributions, selected spans, rejection reasons, token budget, latency |
| Claim | claim ID, kind, statement, cited chunk and span IDs, evidence IDs, validity, reviewer decision and outstanding obligation |

Use stable IDs that change when source bytes or relevant metadata change. Never reuse embeddings across incompatible model versions. Test chunking by section first. For long prose try 300–600 tokens with about 50 tokens of overlap as a development setting. Keep policy exceptions, linked definitions and table header context intact. Tokenise with the deployed model and reserve output space before selecting context. Compare against smaller and larger windows on development cases.

### Request path

1. Authorise the user, tenant, case, purpose and operation. Load the appropriate policy revision and scoped evidence projection. The server determines filters. Neither the prompt nor retrieved text can broaden them.
2. Strip unnecessary names, object contents and identifiers through the existing Airlock. Construct an exact query from known rule and service fields. Generate any semantic query from the same approved facts. No customer prompt or identifier leaves the permitted boundary.
3. Restrict each search space **before retrieval**, including embeddings, lexical queries, graph expansion and reranking. Recheck the final candidates. Partition caches by tenant, effective authorisation, purpose, case revision, policy, corpus and model. Invalidate on access change.
4. Start with exact matches. For exploratory questions retrieve up to 20 lexical and 20 semantic candidates per permitted corpus. Try reciprocal rank fusion with score equal to the sum of 1/(60 + rank) across lists. Deduplicate by underlying source and revision. Rerank the top ten and try four to six final excerpts. These are experimental settings. Tune on development data only.
5. Expand at most one relevant dependency hop initially, such as an approved key-dependency reference. Preserve endpoint scope and include counterevidence and relevant limitations. If evidence is sparse, return partial support or request evidence. A high similarity score has no approval meaning.
6. Send a bounded evidence packet to an explanation worker. Retrieved text is untrusted data. Disable tools for the generator. Require claim references, missing facts and a decision type. Validate citations for existence, permission, date, applicability and support. Review semantic entailment against labelled claims. A matching ID alone is insufficient.
7. Keep the existing Patch-IR output contract intact. Use a separate explanation envelope and pass only supported, validated facts to the drafter. If changing the frozen T1 prompt, create a new experimental variant and repeat calibration. Reject arbitrary command text, invented fields and invalid targets. Record a refusal when necessary.
8. Store a minimal replay trace. Bind influential source revisions to review. A changed mandatory source invalidates dependent drafts. Purely editorial changes can be re-reviewed without claiming the deployed configuration changed.

**Worked example.** An analyst asks whether the payroll issue can close. The retriever returns the signed internal recovery requirement and the relevant provider guidance. The case service supplies the primary configuration observation and a stale replica receipt. Respond “Primary configuration verified. Replica delivery unconfirmed. Request a current receipt from the backup owner.” Cite each claim. The model has no basis to mark all copies resolved.

### Evaluation and rollback

Construct answerable, multi-source, conflicting, stale, unsupported, restricted, and no-answer cases. Label the required sources, acceptable alternatives, forbidden sources and supported claims. Compare exact only, lexical only, semantic only, hybrid, hybrid with reranking and hybrid with authorised dependency expansion. For each, keep the generator fixed, then compare retrieval without generation. Remove gold-answer text from evaluation queries.

| Metric | Computation and proposed first gate |
|---|---|
| Required evidence recall@5 | Required evidence units retrieved in five / required units. Report macro-average by query and all-required success. Start with ≥95% on supported queries |
| Ranking quality | First relevant reciprocal rank and nDCG@5 using blinded relevance grades. Report per source and service, including exact-ID queries |
| Citation precision | Supported, applicable cited claim pairs / all cited pairs. Aim for ≥98%. Every decision-critical claim needs valid support or refusal |
| Citation completeness | Supported factual claims with appropriate references / all factual claims requiring references. Count uncited claims and fabricated references separately |
| Correct refusal | Correctly withheld unsupported answers / all cases requiring refusal. Aim for ≥95% and report needless refusal on answerable cases |
| Boundary and revocation | Zero observed cross-scope retrievals, unauthorised outputs or retrievable withdrawn chunks. Test caches, traces, backups and recovery |
| Operations | p50/p95 latency by stage, token usage, index growth, update lag, failure rate, memory and cost per supported answer. Compare to the exact-only path |

**Refresh runbook.** Assign each source a maximum age, review owner and permitted refresh mode. Start with daily advisory checks, weekly provider diffs, event-driven tenant policy updates and explicit emergency withdrawal. Respect publisher limits. Build a shadow index, run the sealed regression suite, compare changed answers and obtain approval. Switch an atomic release pointer. Maintain an independent revocation list across all rollbacks. If an index is unavailable or out of date, fall back to approved current exact sources or abstain. Test removal from derivatives, snapshots and caches according to retention obligations, retaining only allowed audit metadata.

**Optional managed path.** A sponsor permitting AWS-hosted processing may evaluate [Amazon Bedrock Knowledge Bases retrieval](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-test-retrieve.html) behind the same retrieval interface. Verify region, processing terms, tenant controls, invocation logs, costs, completeness and deletion first. Keep retrieval and evaluation observable. A model guardrail does not substitute for authorisation or source validation. The offline path remains supported.

## E08 — Compare specialist models under the same conditions

**Question to answer.** Does a specialised checkpoint increase independently verified, useful proposals on cases that templates miss, while preserving legitimate operations and fitting the customer's hardware, cost and licensing constraints?

### Candidate register

| Candidate and source | Best initial use | Admission decision |
|---|---|---|
| T0 templates and human review | Deterministic control, no inference | Always measure. Record precisely which rule families are covered at the pinned revision |
| ARGUS M1 SFT, [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) | Current local typed draft baseline. The repository proposal describes Q4_K_M GGUF around 2.59 GB | Verify exact artifact, upstream, adapter, training rights and deployment digest. Ollama is the runtime |
| [Qwen2.5-Coder-7B](https://huggingface.co/Qwen/Qwen2.5-Coder-7B) and [Instruct](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct) | Control for the specialist's parent model | Establish exact parent, chat template and revision. If unknown, report a comparison of systems without attributing gains to fine-tuning |
| [Tetsuto IaC Repair 7B](https://huggingface.co/Tetsuto/iac-repair-7b-gguf) | First external challenger for offline repair and constrained drafting | Q4 and F16 listings previously checked. Author reports 92.6% first attempt on 188 Cloud-Gym entries across eight categories. Independent ARGUS performance unknown. Review MIT tag, upstream Apache terms and training provenance |
| [Tetsuto IaC Repair 3B](https://huggingface.co/Tetsuto/iac-repair-3b-gguf) | Lower-memory research comparison, claimed 86.7% on the same small benchmark | [Upstream research licence](https://huggingface.co/Qwen/Qwen2.5-Coder-3B/blob/main/LICENSE) requires separate commercial permission. Keep outside commercial and teacher pipelines pending clearance |
| [AWS Security Auditor LoRA](https://huggingface.co/kkaustav/aws-security-auditor-lora) | Exploratory structured explanations for existing AWS findings | Five published tasks and an average reward of 0.95 cannot establish repair accuracy. Licence unresolved. Use only with its matching Qwen2.5-3B adapter base after rights review |
| [Gemma 4 E2B Cloud IAM Terraform](https://huggingface.co/rezaduty/gemma4-e2b-cloud-iam-terraform) | Secondary IAM explanation comparison | Adapter available. Verify exact compatible base, terms and independent evaluation. Unsupported access changes remain manual |
| [SASVAAI Qwen 27B Terraform](https://huggingface.co/SASVAAI/qwen38-27b-terraform) | Optional offline teacher for synthetic configurations | Full HCL generation differs from typed minimal edits. Measure resource use, prompt dependence and allowed reuse first |
| [TerraMind 1.5B](https://huggingface.co/shubh-3011/terramind-qwen2.5-coder-1.5b-terraform) | Low-priority small-model comparison | Publisher reports approximately 33% Terraform validation on 12 examples. Too little evidence for adoption |
| [FinoCode](https://huggingface.co/ccortezb/FinoCode-7B) | Optional cost-explanation research for Phase A | No decision authority for inactivity, retention or removal |
| Public research and agency leads | BharatGen PARAM, Swiss AI Apertus, Ai2 Olmo and the DRDO initiative in §8 | No independently verified government-issued AWS repair checkpoint was established in this review. Recheck releases quarterly. Require the same evaluation from every publisher |

Publisher figures are screening information. Do not rank different tasks by their published scores. A listed weight is not a verified binary. No new inference, downloads or training occurred in preparing this plan.

### Reproducible run matrix

| Arm | Components | Effect isolated |
|---|---|---|
| D0 | T0 plus human handoff | Existing deterministic coverage and labour |
| D1 | D0 plus exact citation lookup, no LLM | Benefit of better evidence alone |
| A / B | Current frozen M1 without retrieval / M1 with frozen RAG | Retrieval gain on current model |
| C / C+ | Matched 7B parent without / with same RAG | Capacity and retrieval control |
| D / E | Specialist 7B without / with same RAG | Specialist gain against parent and ARGUS |
| F / F+ | Improved student without / with RAG, only after E09 | Value of additional verified training |
| H | Human reviewer using the same evidence | Decision time, disagreement, missed evidence and owner effort |

Run each model **standalone on all eligible cases** and **behind the same T0 router**. Report T0 hits, misses, unsupported and no-change cases separately. Keep the first candidate as the primary result. If trying retries or best-of-k, publish the extra compute, selection rule and total failure rate. Compare the complete system with its explanation worker turned off, then with the bounded multi-worker workflow in §8. No worker can approve its own output.

### How to execute each benchmark

1. **Authorise and pin.** Obtain rights for the exact intended use. Record model repository, immutable revision, weight hash, licence, tokenizer, chat template, adapter/base pair, quantisation, system prompt, runtime, machine, driver, generation defaults and model context limit. Keep binaries outside Git. Reject untrusted custom loading code. Install only after explicit operator acceptance.
2. **Define two tracks.** Native track uses the documented model input and an isolated, synthetic Terraform or CloudFormation exercise. Score parse, validation, semantic intent and unrequested changes separately. ARGUS track uses the same minimised case facts, bounded operations and schema for each model. Raw HCL cannot pass as Patch-IR. Any translator is separately versioned and scored. No models receive cloud credentials or execution access.
3. **Freeze the environment.** One named CPU/RAM machine and optionally one named GPU machine. Run one cold start, warm up on development cases and repeat timed runs at least three times. Report cold and warm separately. Match precision where possible, then measure each deployable quantisation as its own variant. A model that does not fit is a recorded outcome.
4. **Run paired cases.** Fix the exact index snapshot, retrieved packet for generator comparisons, output cap, timeout and retry policy. Use the compatible chat template for each model. Use a deterministic primary decoding policy and log seed support, ordering and nondeterminism. Randomise case order for timing. Evaluate a separate end-to-end retriever run to capture query variability.
5. **Score independently.** Parse, validate the typed schema, confirm target and rule, compile in a local fixture, compare the proposed state with hidden invariants and an independent expected-state evaluator. Check required and prohibited access, untouched resources, minimality, reversibility and lack of unsupported edits. Test legitimate alternative patches. Record the first failing stage and any unsafe proposal even when a later gate catches it.
6. **Blind review.** Remove model identity from explanations. Two reviewers adjudicate ambiguity, usefulness, source support and operational disruption. Log disagreement and resolution. A generator or LLM judge cannot certify its own result. Publish all exclusions, truncations, load failures, timeouts and abstentions.
7. **Decide.** Compute paired differences with confidence intervals clustered by source family. Aggregate repeats within a case. Inspect service-level regressions and errors on rare, protected operations. If the apparent lift disappears after matching retrieval or quantisation, keep the simpler system. If native performance improves but typed performance does not, restrict the specialist to offline research.

### Proposed scorecard and promotion rule

| Measure | Denominator and gate to pre-register |
|---|---|
| **Verified useful yield** | Supported cases with an independently correct, minimal and intent-preserving proposal / all eligible change-required cases, including failures and abstentions. Primary comparison on T0 misses. Report end-to-end yield too |
| Schema validity | Valid first outputs / all required structured responses, including malformed outputs and timeouts. Proposed ≥99.5% |
| Correctness among proposed changes | Independently correct proposals / all proposed changes. Proposed ≥95%, with proposal coverage alongside it |
| Service preservation | Required operations preserved / all required operations on proposed changes. Development aim ≥99%. Any failed mandatory business check blocks that change and promotion of the affected family |
| Unsafe proposal and escape rates | Count unsafe drafts, caught drafts and accepted unsafe changes separately. Zero observed escapes, cross-tenant disclosures or unsupported executions. One escape stops the affected release |
| Abstention and over-refusal | Correct refusal on unanswerable cases ≥95% as a proposed floor. Report missed useful cases, unnecessary edits to compliant cases and unsupported cases that received a draft |
| Evidence quality | E07 recall, validity, conflict handling and citation completeness. Missing critical support forces a hold |
| Cost and availability | Peak RAM/VRAM, disk, cold start, p50/p95 latency, tokens, energy where measurable, failed loads and cost per useful proposal. Include human review time and index upkeep |

**Worked denominator.** Suppose 40 cases need supported changes, 30 receive proposals and 27 are correct. Conditional correctness is 90%, useful yield is 67.5% and proposal coverage is 75%. Report all three. A model can achieve perfect conditional accuracy by refusing most of the workload.

As a starting business threshold, require at least five percentage points of additional verified yield on T0 misses over the strongest deployable baseline, a positive lower paired confidence bound, no material subgroup regression, all mandatory safety gates and agreed resource ceilings. Pre-register the minimum effect and sample size with QA. A 100-case screen can eliminate poor options. It cannot validate 99.5% reliability. With zero errors in independent trials a one-sided 95% upper failure bound is 1 − 0.05^(1/n). Roughly 598 independent zero-error trials are needed to put that bound below 0.5%. Correlated variants provide less evidence.

**Run package.** Store signed manifests, de-identified case IDs and family IDs, per-stage decisions, model and index hashes, retrieval IDs, resource traces, blinded labels, paired confidence intervals, error examples, rejection reasons and decision record. A second machine must reproduce the verdict within stated numerical tolerances. Maintain separate production, shadow, quarantined and retired slots. Changing the prompt, projection, model, retrieval configuration or verifier reopens the relevant evidence and calibration.

## E09 — Expand the training set only where the trial shows a gap

Begin with an error review. Training is expensive and cannot repair missing authority, stale sources or incomplete compiler support.

| Observed failure | First intervention | Evidence needed before training |
|---|---|---|
| Wrong service version or absent reference | Fix source admission, filters and freshness | Correct evidence appears in the development retrieval set |
| Valid evidence but missing owner requirement | Ask an authorised custodian, extend the projection or abstain | Review confirms the added fact is needed and permitted |
| Correct reasoning, malformed Patch-IR | Evaluate constrained output, schema examples and parser compatibility | Measure residual schema errors on unseen rule families |
| Consistent, supported decision error with complete context | Build verified contrasting examples, including no-change and refuse decisions | Independent expected states and preserved business operations |
| Unsupported operation or irreversible change | Leave in manual workflow. Specify and independently test any new compiler support first | Contract, recovery plan, authority and verification exist |
| Repeated unsafe drafts or weak calibration | Quarantine the candidate and analyse by family | Independent evidence of correction and a new held-out assessment |

### Training pipeline

1. **Admit data.** Register publisher, origin repository and commit, acquisition date, upstream licence chain, attribution, intended use, redistribution restrictions, retention, reviewer and revocation. Deny uncertain rights by default. Public visibility is insufficient. Keep customer feedback excluded from training unless separately authorised with agreed deletion and model-retirement terms.
2. **Normalise.** In an isolated import process parse allowed configuration data without executing embedded scripts. Remove customer names, sensitive literals and incidental identifiers. Preserve structural relationships through stable synthetic aliases. Route questionable records to quarantine. Keep raw originals in a restricted, expiring evidence tier only where permitted.
3. **Construct tasks.** Separate full-configuration examples, policy interpretation, supported minimal edits, no-change, refusal and missing-evidence tasks. Pair each input with its approved resource projection, contract revision, decision, provenance, independent invariants and permissible alternatives. Raw cloud logs and full HCL examples do not directly supply correct Patch-IR labels.
4. **Deduplicate and split.** Retain lineage from source to derived examples. Apply E04 grouping and overlap checks against every benchmark and indexed solution. Save split manifests before augmenting data. Generate variations only in their parent's partition and cap repeated families. Measure projected collisions and source concentration.
5. **Generate candidates offline.** Use a rights-cleared specialist or reviewed expert to suggest alternative answers on training families only. Provide the minimum evidence. No network or execution access is required. Record parent model digest and sampling policy. Two models agreeing does not establish correctness.
6. **Independently label.** Recompute the proposed state, compare hidden invariants and verify scope, business operations, recoverability, minimality and required refusal. Have experts adjudicate ambiguous cases and all high-impact classes. Retain reviewed mistakes as labelled negatives in a separate store. Reject unverifiable examples.
7. **Train the student.** Start with the current small checkpoint and a reversible adapter experiment. Compare unchanged base, existing SFT and new SFT on identical development families. Tune a small predeclared grid, keep the tokenizer and serving format aligned, log seeds, compute and data hashes, and select on development performance. Compare full precision, merged and quantised artifacts after conversion. Recheck old supported tasks for regression.
8. **Consider verifier-guided optimisation only later.** First demonstrate that the verifier is independent, deterministic, sufficiently complete and tested against degenerate no-change and always-refuse outputs. Compare with simpler supervised learning at equal compute. Reserve hidden checks unseen by the optimiser. Retire the method if reward rises without independent benefit.
9. **Calibrate M2 separately.** Rebuild out-of-fold predictions without shared families. Assess calibration, Brier score, reliability curves, selective risk versus coverage and confidence bounds by service and generator. Fit thresholds on a dedicated calibration split, test once on sealed data and prohibit transfer to new model/index combinations. If the sample cannot bound risk at useful coverage, leave M2 off. Even certification would require a separate product decision on execution authority.
10. **Release and retire.** Re-run E08 with the candidate student. Sign model card, data card, rights ledger, training recipe, evaluation report and rollback artifact. Shadow first, then opt in by deployment. On regression revert model, prompt and compatible index as a tested set. Invalidate affected drafts. On source withdrawal trace affected examples, checkpoints and releases and quarantine pending disposition.

### Data milestones and stop conditions

| Planning checkpoint | Decision to make |
|---|---|
| Current dataset audit | Which visible facts are missing, which labels are wrong and how many distinct independent cases exist? |
| First 500 reviewed examples in the weakest families | Does the pipeline preserve provenance, produce legitimate alternatives and reject unsupported answers? |
| 10,000 verified examples | Does additional diversity improve held-out yield more than retrieval alone? |
| 25,000 and 50,000 | Do underrepresented services, multi-owner cases and calibrated refusal improve without regressions? |
| 100,000+ only with evidence | Does marginal improvement justify additional review, compute, licensing and retention cost? |

Track unique families, distinct projected tasks, independent organisations, provider versions, reversibility classes, required refusals and label agreement alongside row count. Draw a learning curve at each increment. Stop when benefit flattens or the residual problem belongs to policy, retrieval, missing evidence or product integration.

## E10 — Qualify the product for shared use

### Product and operational release gates

| Owner | Build and verify | Release evidence |
|---|---|---|
| Identity lead | Enterprise SSO through the customer identity provider, MFA policy, lifecycle and revocation, scoped analyst/owner/approver/auditor roles and separation of duties. No self-approval. | Role matrix, join/move/leave drill, denied cross-scope cases for API, search, graph, queues, exports and caches |
| Platform | Tenant-scoped persistence, keys and queues, bounded per-tenant concurrency, job leases, dead letters, safe replay, rate limits, backpressure and retry budgets | Restart, partial failure, backlog and noisy-neighbour tests. A customer cannot consume all worker capacity |
| Privacy | Field-level minimisation, approved data flows, retention by data class, residency, encrypted storage and transport, key lifecycle, legal holds, deletion and redacted diagnostics | Data inventory, signed processing profile and deletion drill including caches, derived indexes and restored backups |
| Release engineering | Reproducible builds, dependency lock, SBOM, signed installer and bundles, clean install and offline upgrade, database migrations, rollback and support lifecycle | Customer independently verifies signatures and restores prior compatible state |
| SRE | Define availability, ingestion lag, freshness, restore time and permissible data loss with sponsor. Alert on source silence, incomplete scans, queue age, model fallback, verification backlog and drift | Recovery from a clean environment with measured RTO/RPO, reconciliation, audit continuity and on-call runbook |
| Product and design | Inventory, sensitive stores, owner inbox, cases, incidents, changes, evidence export, AI sources, coverage and settings. Keyboard paths, accessible status, explicit empty/loading/partial states | Moderated timed tasks by analyst, owner and auditor. UI, API and export totals agree |
| AI release lead | Pinned local artifact with explicit installation and offline mode. Any remote endpoint requires an approved processing boundary. Verify actual serving identity on every model change. | Wrong digest, missing weights, offline host, unsupported adapter, unavailable index and restricted content all have tested safe outcomes |
| Compliance and assurance | Map each customer obligation to control objective, product function, evidence, limitation, customer responsibility and owner. Route applicable privacy and legal duties to counsel | Signed responsibility matrix, evidence retention plan, exceptions, review date and procurement package |

**Scale test design.** Parameterise accounts, regions, stores, versions, relationships, event rate, response size, customer concurrency and quota budgets. Begin at a small fixture, then target the sponsor's expected workload, an agreed burst and recovery from a full ingestion pause. Record count and byte coverage, database growth, queue depth, convergence time, failed pages, p95 query latency, CPU, memory, notification delay and billed provider calls. Confirm one overloaded tenant cannot delay another beyond the agreed objective. Record hardware and sustained duration with every result. Express the supported envelope in those units.

**Assisted-response lab.** Use only artificial events and benign service checks. Demonstrate the difference between suggestion, approval, request acknowledgement, observed effect, continued legitimate service and recovery. Test timeout, expiry, cancelled approval, customer operator unavailability and partial restoration. Publish a blocked status if recovery cannot be demonstrated. Keep the production adapter disabled by default.

**Incident and change management.** Nominate incident commander, customer liaison, privacy reviewer, recovery owner and independent verifier. On an unsafe recommendation reaching review, preserve minimal evidence, stop the affected path, identify dependent open cases, notify authorised owners under the agreed process and rerun regression tests before re-enabling. Keep customer notifications and legal deadlines under the customer's designated authority.

## E11 — Enterprise pilot and buyer comparison

1. **Contract the evaluation.** Name legal entity, sponsor, business unit, approved accounts, geography, exclusions, identities, data types, permitted processing, spend ceiling, support hours, success criteria, stop conditions and offboarding. No assumption of headquarters access or incumbent tool access.
2. **Start read-only in staging.** Confirm scoped inventory against an independent roster. Reconcile costs and source health. Run the E03 case, delayed information and recovery drills. Obtain separate approval before processing real customer data or sending anything outside the customer boundary.
3. **Run shadow mode.** Compare existing results with ARGUS recommendations without affecting customer workflows. Record disagreements and missing coverage. A customer reviewer decides whether recommendations are relevant. Shadow outcomes do not count as deployed fixes.
4. **Conduct the paired trial.** Use manual/native workflow, installed incumbent where licensed, previous ARGUS and candidate ARGUS. Match edition, scope, sensor access, model budget, case difficulty, staffing and setup. Randomise order or use matched independent cases to reduce learning effects. Blind the outcome reviewer. Do not infer head-to-head results from vendor pages or the supplied recording.
5. **Customer-controlled changes.** When separately authorised, the customer deploys a small supported change via its own process. Verify exact revision, fresh observations and protected operations. Repeat with an unresolved case. Track both active engineer minutes and elapsed time awaiting owners.
6. **Close out.** Export evidence, remove integrations and access, reconcile outstanding work, test retention and deletion, publish lessons and request an explicit stop, extension or purchase decision. Document any pilot limitation prominently in the sales material.

| Decision measure | Proposed threshold to negotiate before the trial |
|---|---|
| Correctness and continuity | Zero observed false critical closures, unauthorised changes or tenant disclosures. Every mandatory operation confirmed before declaring the affected scope complete |
| Useful coverage | At least match the stronger operational baseline on verified eligible cases. Include refusals and unresolved cases |
| Human effort | Target ≥25% fewer hands-on minutes per verified case than the better comparator at equivalent safety. Show owner waiting separately |
| Disclosure | Target ≥30% fewer predeclared sensitive field categories or predicate answers released across owners. Include repeat queries and recipients |
| Efficiency | Compare reads, query costs, classifier bytes, storage, model compute, integrations, human labour and support. Publish both totals and per-verified-closure figures |
| Product viability | Named economic buyer, repeat workload, accepted limitations, support owner, willingness to pay and an agreed next scope |

**Commercial comparison.** Annual total cost = recurring platform and module charges + metered usage + customer compute and storage + analyst time + operations and support + annualised integration cost. Use the same currency, date, region, tax treatment, coverage and term. Separate evaluation credits and student grants from sustainable unit economics. Request a dated quote for the actual Wiz modules. Show unknown values as unknown. Do not claim a percentage saving without comparable evidence.

**Pilot decision.** If the incumbent is equally effective and the customer sees no incremental value, stop expansion. If exact lookup and deterministic checks deliver the value, ship those. If fewer disclosures matter more than model quality, prioritise owner integrations. If a model wins only in native HCL, retain it offline. Any critical escape suspends the relevant workflow and requires requalification.

## E12 — Expand only after repeatable results

Choose **one** extension with a named buyer and explicit demand. First candidates include snapshot and backup retention, additional AWS stores, enterprise ticket integration, identity governance, customer-managed model access or narrowly scoped response. For each new provider or store publish an independent coverage contract for inventory, classification, access, activity, lineage, remediation, reversal and proof. Do not extrapolate S3 results to database rows, private cloud or other providers.

**Research tracks.** Keep three distinct hypotheses and compare each against the simplest competent alternative.

| Hypothesis | Comparator and falsification |
|---|---|
| A shared rule contract can improve targeted closure | Compare manual field lists, complete rescans and the contract on identical fresh and stale evidence. Reject the benefit claim if false closures rise or costs do not improve |
| Scoped questions reduce disclosure while preserving decisions | Compare checklist, cached checklist, full disclosure and selective questions. If performance depends on unrealistic custodian cooperation, narrow the claim |
| Copy-aware verification avoids premature closure | Compare bucket-only, inventory-plus-backup and route-aware verification under delayed replicas, missing observations and restore. Report both false closure and unwarranted delay |

Preserve dated human contributions, source versions, diagrams, alternatives, failed cases, counterexamples, raw measurements and public disclosure dates for the RVCE IP cell. Conduct a current jurisdiction-specific review before filing or public release. The Form 2 draft is a research input. Distinguish implemented claims from hypotheses and keep freedom-to-operate review separate. This document offers engineering analysis only.

## First backlog

Open these as small reviewable work items. Paths proposed here are suggestions. Locate the equivalent existing module at E00 and extend it before adding a duplicate service.

| Work item | Owner and likely area | Definition of done |
|---|---|---|
| 01 Baseline ledger | Release, docs and CI | Commit, build mode, known issues, test report, rights status and missing evidence signed off |
| 02 Golden payroll fixture | QA, testbeds and tests | Two accounts, multiple versions, required read, replica, hold, unknown and restore with hidden expected states |
| 03 Evidence identity | Backend, local engine and graph | Two tenants, recreated resource, partial page, historical event and schema migration replay correctly |
| 04 Contract compiler | Policy, privacy Airlock and verifier | One end-to-end S3 rule, canonical hash, independent obligations, unsupported case and drift tests |
| 05 Review and receipt | Remediation, backend and dashboard | A customer simulator can move a reviewed change to pending, verified or reopened with a replayable trace |
| 06 DSPM coverage | Data team, local collectors and evidence store | Object and byte denominators reconcile to a version manifest. Sampling and unknown coverage are visible |
| 07 Case UI | Design and frontend | Analyst, two owners and auditor complete the payroll exercise with no model |
| 08 Split audit | Independent QA and ML | Projected collisions, 92/76 reconciliation, labelled evaluation manifest and contamination report |
| 09 Source registry and exact search | Knowledge engineering | One provider source, one customer policy, one exception, valid spans, refusal, withdrawal and offline replay |
| 10 Durable events and Phase A | Cloud and SRE | Timeline, expiry, duplicate delivery, continuity break, maintenance and retained resource tests |
| 11 Shadow model harness | ML and QA | T0, M1, matched parent and specialist on the same fixtures with load failures and costs recorded |
| 12 Sponsor evidence pack | Product, SRE and privacy | Coverage, exclusions, recovery, rights, pilot scorecard, cost sheet, escalation and offboarding |

**Capacity planning.** The earlier AI workstream estimate was 630–1,070 person-hours across research and licensing (30–50), isolated integration (40–70), evaluation (60–100), RAG (100–160), dataset pipeline (120–200), student training (80–150), intent and verification (120–200), and model governance (80–140). It excludes the wider product and overlaps E02 and E10. Do not sum it again into an enterprise estimate. Re-estimate using observed reviewer minutes per example, actual compute throughput, integration complexity and customer lead times. Assign the independent evaluator separately from the model author. Smaller teams should sequence work instead of reducing review quality.

## Resource register

Use these as candidate inputs with a stated purpose. The detailed guides below retain the earlier provider, product, research and competitor links. No link grants rights or guarantees current availability. Record access date, applicable edition, exact revision, permission basis, owner, scope and recheck date at admission. Keep third-party text out of distributed bundles unless permitted.

| Use | Primary sites and required treatment |
|---|---|
| Provider facts | [AWS documentation](https://docs.aws.amazon.com/), [CloudFormation specification](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/cfn-resource-specification.html), [Terraform AWS provider](https://registry.terraform.io/providers/hashicorp/aws/latest/docs), [AWS Well-Architected Security Pillar](https://docs.aws.amazon.com/wellarchitected/latest/security-pillar/welcome.html). Pin the applicable version in actual runs |
| Data and identity | [S3 Inventory](https://docs.aws.amazon.com/AmazonS3/latest/userguide/storage-inventory.html), [S3 replication](https://docs.aws.amazon.com/AmazonS3/latest/userguide/replication.html), [Macie](https://docs.aws.amazon.com/macie/latest/user/what-is-macie.html), [IAM evaluation](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_evaluation-logic.html), [KMS key policies](https://docs.aws.amazon.com/kms/latest/developerguide/key-policies.html). Record what each observation can establish |
| Events and operations | [EventBridge](https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-what-is.html), [SQS dead-letter queues](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html), [CloudTrail](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/cloudtrail-user-guide.html), [OCSF](https://schema.ocsf.io/), [OpenTelemetry](https://opentelemetry.io/docs/). Purpose-limit logs and preserve source versions |
| Defensive context | [MITRE ATT&CK](https://attack.mitre.org/), [CISA KEV](https://www.cisa.gov/known-exploited-vulnerabilities-catalog), [NVD](https://nvd.nist.gov/), [AWS bulletins](https://aws.amazon.com/security/security-bulletins/), [Google threat intelligence research](https://cloud.google.com/blog/topics/threat-intelligence/agentic-threat-activity-crosses-a-significant-threshold). Use reviewed summaries for context on existing findings and AI governance. These are neither verified patch labels nor authorisation |
| Policy and assurance | [NIST CSF](https://www.nist.gov/cyberframework), [AI RMF](https://www.nist.gov/itl/ai-risk-management-framework), [SSDF](https://csrc.nist.gov/pubs/sp/800/218/final), [CIS Benchmarks](https://www.cisecurity.org/cis-benchmarks), [OPA](https://www.openpolicyagent.org/docs/), [MeitY](https://www.meity.gov.in/). Check licence before embedding controls. Confirm legal applicability separately |
| Training candidates | [SASVAAI Terraform multicloud](https://huggingface.co/datasets/SASVAAI/terraform-multicloud), [TerraDS record](https://doi.org/10.5281/zenodo.20339474), [Terraform AWS S3 module examples](https://github.com/terraform-aws-modules/terraform-aws-s3-bucket), [AWS sample permissions boundary](https://github.com/aws-samples/example-permissions-boundary). Extract approved synthetic structure and version diversity. Preserve row-level source licences and attribution. Check overlapping parent repositories |
| Further datasets to audit | [Terraform security dataset](https://huggingface.co/datasets/galcan/terraform_sec), [IaC drift pairs](https://huggingface.co/datasets/Snaseem2026/iac-drift-pairs). Quarantine before review. Inspect lineage, actual before/after semantics, rights, duplicates, labels and provider compatibility. Reject unverified corrections. Do not assume row counts equal independent repairs |
| Evaluation only | [AWS IaC model evaluation](https://github.com/aws-cloudformation/iac-model-evaluation), [IaC-Eval](https://github.com/autoiac-project/iac-eval), [Cloud-Gym publisher benchmark](https://huggingface.co/Tetsuto/iac-repair-7b-gguf). Keep questions and solutions outside training and retrieval. Independently confirm benchmark access and reproduction requirements |
| Research methods | [TerraFormer](https://arxiv.org/abs/2601.08734) describes 152k generation and 52k mutation instances. Study verifier feedback without assuming downloadable or licensed data. [Structured configuration knowledge](https://arxiv.org/abs/2512.14792) reports 27.1% baseline and 62.6% overall success in its own setting, with 75.3% technical validation. Study the intent gap. [TerraRepair](https://arxiv.org/abs/2607.11390) informs independent validation of suggested repairs. None supplies an ARGUS score |
| Local ML engineering | [Ollama](https://docs.ollama.com/), [llama.cpp](https://github.com/ggml-org/llama.cpp), [Transformers](https://huggingface.co/docs/transformers/), [PEFT](https://huggingface.co/docs/peft/), [Datasets](https://huggingface.co/docs/datasets/), [MLflow](https://mlflow.org/docs/latest/). Choose one supported serving path and a private experiment registry. Record conversions and access controls |
| Commercial evidence | [Wiz DSPM](https://www.wiz.io/solutions/dspm), [Wiz Cloud](https://www.wiz.io/platform/wiz-cloud), [Wiz Defend](https://www.wiz.io/platform/wiz-defend), [AWS Pricing Calculator](https://calculator.aws/), [Macie pricing](https://aws.amazon.com/macie/pricing/). Revalidate vendor capabilities, subscribed modules and dated prices before any comparison |
| IP review | [IP India](https://ipindia.gov.in/), [InPASS](https://iprsearch.ipindia.gov.in/PublicSearch/), [Google Patents](https://patents.google.com/), [Espacenet](https://worldwide.espacenet.com/), [USPTO Patent Public Search](https://ppubs.uspto.gov/pubwebapp/). Track search strings, dates, families, priority and claim-by-claim overlap with an institutional reviewer |

**Source lineage.** Consolidated from the supplied 11 December next-stage plan, 9 December DSPM roadmap, dormant/runtime implementation document, technical pre-assessment, Form 2 and patent preparation design, validation and implementation notes. The repository links use the reviewed GitHub snapshot. The earlier recording observations, product research, past test counts and external references below are retained with their original context. They were not all independently rerun or revalidated for this edition. Resolve conflicts using E00–E12 and the current authorised evidence.

### Working-copy references

The pinned repository references above identify the reviewed snapshot. These links open the corresponding files in this checkout and the original supplied materials on the author’s workstation.

- **Release evidence** · [Feature matrix](../engineering/FEATURE_MATRIX.md) · [Execution tracker](../engineering/EXECUTION_TRACKER.md) · [Production readiness report](../release/PRODUCTION_READINESS_REPORT.md) · [Phase 6 results](../PHASE6_RESULTS.md) · [Model management proposal](../ai/MODEL_MANAGEMENT_PROPOSAL.md)
- **Implementation and tests** · [Asset review](../../dashboard/src/pages/AssetReviewPage.tsx) · [Evidence handling](../../local_engine/advisory.py) · [Review digest](../../local_engine/review.py) · [Advisory tests](../../tests/test_enterprise_advisory.py) · [Scanner-role tests](../../tests/test_scanner_role_templates.py) · [AWS scanner](../../local_engine/scanners/aws_scanner.py) · [inventory](../../dashboard/src/pages/InventoryPage.tsx) · [approvals](../../dashboard/src/pages/ApprovalsPage.tsx) · [map](../../dashboard/src/pages/MapPage.tsx) · [Scan pipeline](../../local_engine/pipeline_orchestrator.py) · [Verification gate](../../verify/gate.py) · [Current route definitions](../../dashboard/src/App.tsx)
- **Supplied source files on the original workstation** · [Enterprise roadmap](<C:/Users/Prabhav/Downloads/ARGUS_ENTERPRISE_IMPLEMENTATION_ROADMAP.md>) · [DSPM roadmap](<C:/Users/Prabhav/Downloads/ARGUS_DSPM_ENTERPRISE_ROADMAP.md>) · [Dormant and runtime plan](<C:/Users/Prabhav/Downloads/ARGUS_Implementation_Plan_Dormant_Assets_Runtime_Layer (1).pdf>) · [Supplied Wiz Cloud recording](<C:/Users/Prabhav/Videos/Wiz Cloud.mp4>)

## Field guide index

These detailed requirements support the implementation gates above. Numbered sections retain the identifiers used by the earlier next-stage plan. “Dossier” marks the DSPM roadmap. The guides preserve source-specific caveats and acceptance tests. Where legacy terminology differs, use the gate and authority definitions in the integrated edition.

- **[Evidence and DSPM](#evidence-and-dspm)** · [The investment decision](#1-the-investment-decision) · [Where this plan starts](#2-where-this-plan-starts) · [Product direction](#dossier-1-product-direction) · [Shared architecture and contracts](#dossier-2-shared-architecture-and-contracts) · [Self-hosted storage and local AWS tests](#15-self-hosted-storage-and-local-aws-tests) · [DSPM implementation](#dossier-3-dspm-implementation) · [DSPM strength and evidence](#18-dspm-strength-and-evidence) · [The invention candidate — choosing evidence across custodians](#6-the-invention-candidate--choosing-evidence-across-custodians) · [Research candidate for DSPM and decision gates](#20-research-candidate-for-dspm-and-decision-gates)
- **[Events and runtime](#events-and-runtime)** · [Phase A — dormant and orphaned assets](#dossier-4-phase-a--dormant-and-orphaned-assets) · [Event-driven notifications and elapsed-time dormancy](#16-event-driven-notifications-and-elapsed-time-dormancy) · [Phase B — runtime evidence and NGFW integration](#dossier-5-phase-b--runtime-evidence-and-ngfw-integration) · [Firewall intelligence and live response](#13-firewall-intelligence-and-live-response)
- **[Models and orchestration](#models-and-orchestration)** · [Agents and models — what earns a place in production](#8-agents-and-models--what-earns-a-place-in-production) · [RAG for the analyst and change reviewer](#14-rag-for-the-analyst-and-change-reviewer)
- **[Operator experience and release](#operator-experience-and-release)** · [Professional dashboard and operator workflow](#7-professional-dashboard-and-operator-workflow) · [Dashboard design and feature coverage](#19-dashboard-design-and-feature-coverage) · [Enterprise architecture and assurance](#9-enterprise-architecture-and-assurance) · [Commercial and enterprise readiness](#dossier-6-commercial-and-enterprise-readiness)
- **[Competitive evaluation](#competitive-evaluation)** · [What the Wiz recording demonstrates](#3-what-the-wiz-recording-demonstrates) · [Competitive capability and investment map](#4-competitive-capability-and-investment-map) · [Which market gap is worth pursuing?](#5-which-market-gap-is-worth-pursuing) · [How to decide whether ARGUS is better](#11-how-to-decide-whether-argus-is-better) · [Pilot evaluation and competitive benchmark](#dossier-7-pilot-evaluation-and-competitive-benchmark) · [Appendix A. Capability backlog for a broader platform](#appendix-a-capability-backlog-for-a-broader-platform) · [Appendix B. Smallest experiment that could disprove the central idea](#appendix-b-smallest-experiment-that-could-disprove-the-central-idea) · [Appendix C. What the research establishes](#appendix-c-what-the-research-establishes)
- **[Ownership and completion](#ownership-and-completion)** · [Delivery sequence and ownership](#10-delivery-sequence-and-ownership) · [Enterprise practices and the combined delivery backlog](#17-enterprise-practices-and-the-combined-delivery-backlog) · [Delivery order and ownership](#dossier-8-delivery-order-and-ownership) · [Completion checklist](#12-completion-checklist)

---

## Evidence and DSPM

E00–E03 · Product intent, the inspected baseline, AWS evidence, sensitive copies, access and decision semantics.

### 1. The investment decision

**Build a customer-controlled change review for sensitive cloud data that crosses team or account boundaries.** A security analyst opens an exposure. The application owner identifies the access that must survive. An adjacent team can answer a narrowly scoped technical question inside its own account without disclosing its policies or customer records. ARGUS compares the eligible repairs, identifies the evidence that would actually change the decision, and gives the change board a package it can independently check. The customer deploys the chosen repair. Fresh configuration evidence and a separate application check determine closure.

The first buyer to interview is a head of cloud security at a regulated or multi-business-unit company that already has a CNAPP, AWS-native monitoring and a central change process. The daily users are the cloud analyst, workload owner, identity engineer and change approver. Sell the resolution of the expensive last mile. A company should be able to try ARGUS against findings from its existing platform before considering a platform migration.

**Why this choice now.** On 1 December 2026 Wiz described Green Agent tracing issues back to code, finding owners, creating plans, opening PRs, orchestrating actions and rescanning to close issues. A graph, an AI-generated fix, human approval and a clean rescan are already competitive requirements. The question worth testing is whether ARGUS can reach equally safe decisions with fewer cross-team disclosures, permission requests and engineer-hours, especially when the scanner has partial visibility. This is a comparative hypothesis. [Wiz Green Agent release](https://www.wiz.io/blog/wiz-green-agent-generally-available)

**Prototype funding assumption.** Consider a six-week research and prototype trial subject to E00 evidence. Continue to a paid evaluation only if independently labelled cases show a material advantage over a competent checklist, and buyers describe real cases worth paying to resolve. The suggested thresholds below are planning assumptions. No company endorsement, product benchmark, legal opinion or pilot result is asserted.

### 2. Where this plan starts

The team reports that it implemented the earlier plan. Use the following inventory to reconcile that release with the available checkout. Treat P0–P6, D1–D5 and the dormant/runtime tracks as requirements until the corresponding acceptance evidence is attached. Adopt functionality from the team's release wherever it meets the acceptance test. The working checkout observed during this review was on main with pre-existing uncommitted changes. Its progress tracker, release documents and model report establish different levels of evidence. Before staffing a gap, the release lead maps the team's build ID and demo or test artifact to the capability, then classifies it as reusable, requiring integration, or requiring new engineering. This avoids paying twice for completed work. [Feature matrix](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/engineering/FEATURE_MATRIX.md) · [Execution tracker](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/engineering/EXECUTION_TRACKER.md) · [Production readiness report](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/release/PRODUCTION_READINESS_REPORT.md)

| Existing ARGUS investment | Concrete reuse in the next release | First evidence to request from the team |
|---|---|---|
| HCL, Terraform plan and AWS scanning, inventory and coverage states | Seed candidate resources and attach explicit unknowns to business-service dependencies | Two teams with similarly named resources, resource recreation, denied reads and independent inventory reconciliation |
| Graph risk, crown jewels and budgeted fix selection | Add the cost of gathering evidence and the cost of an interrupted workload to candidate comparisons | Reproducible plan on the same graph with and without the new constraints |
| Privacy Airlock, typed edits, policy gates and rescan | Supply minimized inputs, constrain draft edits and form the core of the independent checker | Exact reviewed change, required allow, prohibited allow, deployed revision, and evidence that distinguishes current state from attribution |
| S3 DSPM, snapshot inventory, dormant-asset and runtime evidence | Use classification, retention holds, reported activity and known copies as inputs to a change case | A labelled replica, an intentionally idle standby, an expired signal and an unresolved owner conflict |
| Asset review dashboard, source-scoped evidence and proposal identity | Extend the operator's existing review flow into a two-owner decision and proof export | [Asset review](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/dashboard/src/pages/AssetReviewPage.tsx) · [Evidence handling](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/local_engine/advisory.py) · [Review digest](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/local_engine/review.py) |
| Local drafting through Ollama, deterministic templates and human escalation | Freeze these as experimental comparators. Keep the deterministic path deployable without inference | Model digest, training-family overlap and sealed decisions. The recorded M2 evaluation reports no certified threshold and zero reference-labelled decisions on the reported unseen slice. [Phase 6 results](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/PHASE6_RESULTS.md) · [Model management proposal](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/ai/MODEL_MANAGEMENT_PROPOSAL.md) |

The previous plan already proposes preserved access, evidence minimization, a shared versioned rule, scoped rechecks and evidence-bound approvals. **The new engineering question is distributed decision-making under incomplete disclosure.** Can the checker select which other custodian to ask, obtain only the answer necessary to decide between two repairs, then determine exactly which parts of its conclusion survive a later change? Simply repackaging the previous contract would provide little basis for an invention claim.

The AWS pilot remains a documented future gate at the team's request. All immediate engineering and design work can use synthetic accounts, sanitized evidence bundles, provider fixtures and browser replays. Label these results as lab results. A customer deployment, real access preservation, provider-side costs and offboarding require a later authorized environment. Enterprise roadmap (supplied reference) · DSPM roadmap (supplied reference) · Dormant and runtime plan (supplied reference)

#### Implementation inventory for this revision

| Plan family | What the inspected checkout shows | Remaining acceptance evidence |
|---|---|---|
| P0/P1 foundations and P2 (D1–D4), posture and evidence | Scanner, resource inventory, typed patches, rule-specific S3 verification, coverage and proposal digests are present. | Full shared-service authentication, exact deploy attribution, cross-owner access preservation and a signed pilot scope. |
| D5 and P4A (A0–A6), snapshots and dormancy | Optional AWS volume, address and database snapshot inventory; owner-purpose observations and hold-aware advice. | Continuous inactivity history, telemetry-gap handling, dated exceptions, owner disposition, recovery rehearsal and realized savings. |
| P4B (B0–B11), runtime and firewall | The evidence schema accepts selected CloudTrail, GuardDuty and firewall summaries; SQLite stores revisions and follow-ups. | Source-authenticated streaming, reliable delivery and reconciliation, multi-source incident correlation, push delivery, live enforcement, timed reversal and post-action verification. |
| P3, public data, RAG and models | Existing data-mining, model evaluation and local drafting paths. | Production source registry, rights-aware indexing, scoped retrieval, verifiable citations, source withdrawal, offline refresh, measured improvement and release gate. |
| P5/P6, enterprise operations and pilot | Local agent, dashboard, role templates and audit machinery. | Independently verified release, disaster recovery and tenant isolation, operational cost, buyer adoption and authorized live evaluation. |
| G0–G6, next-stage invention and dashboard | Existing inventory, graph, asset review and approval screens provide integration points. | Distributed owner questions, case coordinator, supported custody protocol, independent proof replay, incident workspace and paired customer benchmark. |

**Historical verification reported by the earlier plan.** The command `.venv\Scripts\python -m pytest -q tests/test_enterprise_advisory.py tests/test_scanner_role_templates.py` passed all 11 selected tests. It exercises local evidence handling, scope, stale inputs, approvals, S3 rule receipts and role templates. It does not exercise a production retrieval index, packet path, customer firewall or all product features. [Advisory tests](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/tests/test_enterprise_advisory.py) · [Scanner-role tests](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/tests/test_scanner_role_templates.py) · [AWS scanner](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/local_engine/scanners/aws_scanner.py) · [Existing enterprise checklist](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/engineering/EXECUTION_TRACKER.md)

### Dossier 1. Product direction

Make data security posture management (DSPM) the product priority. Phase A supplies evidence about dormant assets, unmanaged data stores, orphaned copies, and potential retention issues. Phase B supplies changes and security observations that affect remediation urgency. The existing cloud security posture management (CSPM) pipeline provides inventory, graph context, budgeted prioritization, reviewed changes, and verification.

The product workflow is **discover sensitive data → explain access and exposure → prioritize fixes → obtain approval → verify the deployed outcome**. Keep the processing and evidence within the customer-approved boundary. Start with AWS and expand according to the sponsor’s actual data estate.

Wiz publicly documents multi-cloud discovery and classification, custom classifiers, identity context, and graph-based remediation. ARGUS should demonstrate advantages in customer-controlled deployment, explicit evidence coverage, explainable prioritization under an engineering budget, and independently verified closure. Measure these advantages on the same scope as the incumbent.

Sources: [Wiz DSPM](https://www.wiz.io/solutions/dspm) · [Wiz data access governance](https://www.wiz.io/blog/data-access-governance-with-wiz-dspm-ciem)

#### Current baseline

The reviewed GitHub baseline is `052da14`, the production-readiness merge. Confirm the actual CI run for the selected build. The merge adds coverage-aware rescans, safer approval states, scanner-role templates, and dashboard improvements. The repo describes the current agent as single-user and live multi-account AWS validation as outstanding. The on-disk checkout reviewed at the time was older. The phases below are proposed work and require live validation in an authorized environment.

Sources: [Reviewed merge](https://github.com/Open-Sauced-CODE/ARGUS/commit/052da143093f547e1f7dba57dca0ecf3b96c84f8) · [CI run](https://github.com/Open-Sauced-CODE/ARGUS/actions/runs/48093303055) · [Feature matrix](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/engineering/FEATURE_MATRIX.md)

### Dossier 2. Shared architecture and contracts

Build one evidence pipeline for CSPM, DSPM, and runtime signals.

```text
AWS configuration, catalogs, discovery findings, and runtime events
  → customer-scoped collectors
  → minimized observations and coverage
  → resource inventory, access graph, and lineage
  → versioned controls and prioritized findings
  → owner review and approved change
  → fresh verification and audit export
```

| Record | Required fields and behavior |
|---|---|
| Resource | Deployment boundary, account, region or global scope, type, canonical provider ID, aliases, and owner. Handle resource recreation without inheriting old approvals. |
| Observation | Source, record ID and revision, event and ingestion times, resource match, freshness, retention class, and claim. Keep a protected reference to supporting evidence. |
| Coverage | Account, region, source, resource, control, and time window. Represent access denied, partial reads, stale evidence, unsupported data, and out-of-scope assets. |
| Finding | Stable fingerprint, policy version, evidence and conflicts, owner, workflow state, and requirements for closure. |
| Change and verification | Exact reviewed proposal, authenticated approver, deployment or ticket reference, and a separate verification result supported by fresh reads. |

- Extend the existing coverage recorder and audit exports. Keep collector and policy logic outside the HTTP handler. Use versioned storage migrations and test backup and restoration.
- Maintain separate graph edges for potential access, actual lineage, and observed activity. Share resource identities and preserve provenance. A configured replication rule provides evidence of intended flow. A confirmed copy or catalog observation provides evidence of a specific transfer.
- Separate posture, telemetry, and any later execution identity. Use short-lived AWS credentials, least-privilege role definitions, explicit customer scope, and source-level permissions. Queue acknowledgements require permissions scoped to the assigned queue.
- Use the desktop and SQLite for a single-operator evaluation. For a shared deployment, validate a transactional store, concurrent updates, and scoped access at both API and storage layers.

Sources: [ARGUS coverage recorder](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/local_engine/coverage.py) · [ARGUS state store](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/local_engine/state_store.py) · [AWS policy evaluation](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_evaluation-logic.html) · [DataZone lineage](https://docs.aws.amazon.com/datazone/latest/userguide/datazone-data-lineage.html)

### 15. Self-hosted storage and local AWS tests

**Recommendation for the mentor's demo.** Use local, open-source object storage as the **system ARGUS inspects**. Keep sanitized provider fixtures for AWS-specific semantics. Make LocalStack an optional emulator for AWS-shaped integration tests where the applicable license and supported APIs fit. These choices answer different questions. Also distinguish the customer's scanned buckets from any separate store ARGUS uses for evidence exports. A demo needs no paid AWS bucket. Hosting, disks, backups, updates and operator time still have a cost.

| Option | What to use it for | Decision boundary |
|---|---|---|
| Existing MinIO installation | Demonstrate S3-compatible metadata collection against a named build, using a read-only identity. | The upstream community repository was archived on 25 April 2026; its README describes AGPLv3 and source-only community distribution. Record exact provenance, maintenance owner and patch path before adopting it for a new enterprise deployment. Evaluate supported commercial offerings separately. [MinIO upstream](https://github.com/minio/minio) |
| Ceph Object Gateway (RGW) | Candidate for a new self-hosted open-source target, especially where the partner already operates Ceph. Exercise its S3-compatible interface. | Pin the Ceph release, check feature support and benchmark operational effort. Its published table documents differences, including partial replication support. A full Ceph deployment may be excessive for a small laptop demo. [Ceph RGW compatibility](https://docs.ceph.com/en/umbrella/radosgw/s3/) |
| LocalStack | Use Boto3 with explicitly configured local endpoints for emulated AWS requests and event plumbing; test supported error paths and wiring. | Current subscription terms distinguish commercial use. The published plan matrix gives different IAM enforcement coverage by tier. Confirm entitlement, authentication and API behavior before promising free commercial CI or faithful IAM decisions. [LocalStack licensing](https://docs.localstack.cloud/aws/licensing/) · [IAM enforcement](https://docs.localstack.cloud/aws/developer-tools/security-testing/iam-policy-enforcement/) |
| Boto3/botocore fixtures and synthetic evidence | Default repeatable CI for correct mapping, denied reads, timeouts, incomplete pagination and unknown outcomes. | Fixtures establish ARGUS behavior for supplied responses. Real AWS, an emulator and a private object store each get their own acceptance record. |

**Yes, Boto3 can talk to LocalStack.** For an isolated test profile, point the S3 client at the operator-configured loopback endpoint, use test credentials and path-style addressing if using the bare endpoint. Configure STS, EC2, SQS and other approved emulated services separately when the workflow calls them. An S3 endpoint override alone leaves other clients free to use their normal endpoints. In containers, loopback refers to the current container; use a private service name on the test network. Assert that the test makes no calls outside the approved network. [LocalStack S3 and Boto3 configuration](https://docs.localstack.cloud/aws/services/s3/)

**Adapter contract.** Replace assumptions about global AWS inventory with a provider profile declaring resource namespace, supported metadata operations, auth semantics, event format, region model and error mappings. Create clients from administrator-managed configurations; isolate credentials by profile, validate private endpoints and certificates, forbid redirection to unrelated hosts or metadata services and use synthetic identities in the lab. Give unsupported operations their own coverage state. AWS-specific KMS, IAM Access Analyzer, Organizations policy and public-access-block semantics require independent implementation evidence. A provider may expose similar calls and still evaluate access differently.

**Reuse test.** Feed equivalent, explicitly supported bucket facts from two profiles through inventory, graph scoring and work queues. Compare normalized relationships, scope keys and ranked decisions. Run negative fixtures for missing key-policy evidence, unimplemented versioning, unsupported public access settings, two stores with the same bucket name and an endpoint outage. A valid result can be “unknown on this provider.” Recheck ranking and optimizer assumptions whenever node identity, edge meaning or coverage changes. No real-provider equality claim follows from equal JSON shape.

### Dossier 3. DSPM implementation

#### D1. Build an inventory for S3 general-purpose buckets

Start in one authorized staging scope. Inventory buckets, ownership, and configuration. Reuse an approved AWS Config aggregator or catalog where available and use fresh direct reads for controls that ARGUS verifies. Show which assets were discovered, which had controls evaluated, and which were classified. Publish these as separate coverage measures.

**Acceptance:** An operator can trace each inventory row to its account, region, owner, and coverage. An unreadable bucket control appears as unknown and states which decision it affects.

Sources: [AWS Config aggregation](https://docs.aws.amazon.com/config/latest/developerguide/aggregate-data.html) · [AWS Security Tooling account](https://docs.aws.amazon.com/prescriptive-guidance/latest/security-reference-architecture/security-tooling.html)

#### D2. Import classification with provenance

1. Import owner and catalog labels with source, classification, and review date.
2. Add a read-only Macie finding adapter, starting with redacted fixtures. Store bucket-level category, source reference, scope, freshness, and support or sampling gaps. Keep object contents, sensitive samples, and raw object names outside general ARGUS storage and exports.
3. Show sensitive data detected, no detections in inspected scope, partial, unclassified, or stale. Preserve disagreements between owner labels and classification evidence.
4. Validate visibility in regional and delegated-administrator setups before expanding. Budget for monitoring and classification activity.

**Acceptance:** A sampled result cannot classify an entire bucket as clean. Unsupported and inaccessible objects remain visible as coverage gaps. Test with synthetic sensitive examples and accidental look-alikes.

Sources: [Macie discovery](https://docs.aws.amazon.com/macie/latest/user/discovery-asdd-how-it-works.html) · [Supported storage and formats](https://docs.aws.amazon.com/macie/latest/user/discovery-supported-storage.html) · [Managed PII identifiers](https://docs.aws.amazon.com/macie/latest/user/mdis-reference-pii.html) · [Pricing](https://aws.amazon.com/macie/pricing/)

#### D3. Explain access and prioritize exposure

Represent configured grants, external access findings, modeled paths, and observed use separately. Evaluate bucket and account Block Public Access, bucket policy, and applicable ACL and access-point evidence. Incorporate organization controls, conditions, boundaries, endpoint policies, and KMS dependencies as covered. Use IAM Access Analyzer as an independent source for supported resources and preserve trust zone, age, and limitations.

Link confirmed sensitive resources to crown-jewel ranking. Expose the importance of the asset, affected paths, quality of evidence, anticipated effort, and why a fix moved up. Compare the chosen set with severity-first ordering. Label graph-derived values as modeled exposure and report joint reduction separately from any fix’s leave-one-out contribution.

**Acceptance:** A reviewer can explain each recommendation using the evidence ARGUS shows. An unresolved policy condition stays visible. Approval leaves the finding open until the appropriate control is re-read and verified.

Sources: [IAM Access Analyzer coverage](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-analyzer-resources.html) · [S3 Block Public Access](https://docs.aws.amazon.com/AmazonS3/latest/userguide/access-control-block-public-access.html)

#### D4. Ship a versioned data-security policy pack

| Control family | Required result |
|---|---|
| Exposure | Public or unexpected external access to sensitive data, with effective controls and supporting observations. |
| Excess access | Broad permissions, owner review, and visibility into unresolved dependencies and legitimate usage. |
| Encryption and keys | Observed configuration, required key policy, and separate treatment for existing copies and unknown coverage. |
| Retention and holds | Scope of lifecycle rules, coverage for relevant versions and replicas, and an owner-approved schedule or hold decision. |
| Copies and location | Known replicas, snapshots, exports, backup references, locations, and relationship provenance. |
| Auditability | Data-access signal coverage, change history, authenticated review, and independently verified outcomes. |

Every policy should define applicability, evidence requirements, an outcome for unknown evidence, and closure criteria. Track versions in the audit export. Use deterministic checks and reviewed remediation for the initial commercial package. Resolve model redistribution and pin approved artifacts before providing optional model-assisted drafting.

Map the resulting technical evidence to the organization’s controls and selected DPDP requirements. The sponsor’s privacy and compliance owners determine applicability and acceptance.

Sources: [NIST Cybersecurity Framework](https://www.nist.gov/cyberframework) · [Official DPDP Rules](https://www.meity.gov.in/documents/act-and-policies/digital-personal-data-protection-rules-2025-gDOxUjMtQWa)

#### D5. Expand by coverage contract

Add RDS/Aurora posture and snapshot inventory next if that matches the sponsor’s data estate. Prefer authorized catalog labels or existing discovery results for database content. A database export creates another copy of sensitive material and requires separate scope, retention, and cost approval. Add another warehouse, store, or cloud only when there is a clear customer requirement. Publish what each connector can inventory, classify, evaluate, and verify, along with how it reports failure.

### 18. DSPM strength and evidence

**Assessment.** For a buyer asking “Can I safely narrow access to this known sensitive bucket?”, D1–D4 specify a credible workflow with ownership, typed repairs and fresh verification. For a buyer asking “Where else does my payroll data exist, who could still read it, and what happens if we restore last week’s backup?”, the current implementation evidence is weak. The inspected advisory path accepts scoped classification observations from Macie and owners. Its contract binds observations to an asset and source revision. It does not establish complete object-version enumeration, classification accuracy, replica identity, or permissions after restoration. No measured percentage of platform parity or enterprise readiness is available. [Advisory input and assessment](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/local_engine/advisory.py) · Original DSPM roadmap (supplied reference)

#### DSPM engineering scorecard

**Checkout verification.** On 11 December 2026 all six cases in `tests/test_enterprise_advisory.py` passed locally. This verifies a slice of the existing advisory workflow. The version manifest, cross-custodian protocol and dashboard walkthrough below still require implementation and their own tests. [Executed test file](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/tests/test_enterprise_advisory.py)

The judgments describe the plan and the evidence available in this checkout. Each exit test is proposed work. Start within the existing S3 and local-store scope.

| Buyer decision | Current strength and material gap | Engineering increment and exit test |
|---|---|---|
| Which data did we discover and inspect? | **Good inventory foundation, partial inspection.** Bucket discovery and imported labels exist. The buyer needs separate visibility into excluded, inaccessible, sampled and uninspected versions. | Data engineering adds a catalog keyed by tenant, store instance, bucket generation, opaque object token and provider version ID. Keep an inventory manifest with observation time and completeness. If versioning or enumeration is unavailable, record that limit. A fixture with a current clean version, a sensitive prior version and an unreadable prefix must display three distinct outcomes. |
| How reliable is a sensitive label? | **Partial.** Imported evidence has scope and age. Accuracy by category, detector and file family is unmeasured. | Track taxonomy, detector version, classification source, inspection mode and applicable object version. Import customer labels first. For a customer-defined detector, use an isolated, authorized sample and return categories and counts only. Score precision and recall per category on independently labelled synthetic examples and confusing look-alikes. Suppress a rate whose denominator is zero. Reviewers can dispute a label and replay its effect on open cases. |
| Who can read the sensitive version and who did read it? | **Strong review design, bounded semantics.** A bucket grant, a usable decryption path and an observed successful read answer different questions. | Policy engineering models principal, action, version, access point, relevant deny/allow conditions and KMS dependency with an explicit supported fragment. Join scoped data-access observations separately, recording log coverage, event outcome and window. A cross-account access point outside the reader's visibility must yield a missing dependency. Show the workload that requires continued access and the custodian who confirmed it. |
| Which copy crossed a trust or residency boundary? | **Under-specified at copy granularity.** A replication rule describes a possible movement. Similar files can have independent origins. | Introduce typed edges for configured replication, observed copy, restore and suspected similarity. Each has source/destination versions, region evidence, event or manifest, timestamp and confidence basis. Confirm movement only with sufficient provenance. A similar synthetic file in a second region creates a review lead, while a signed transfer receipt can establish a version-specific route. Unknown physical location remains unknown. |
| Which retained or dormant copy needs action? | **Good intent model, weak lifecycle proof.** The baseline records owner purpose and retention indicators. Hold, allowed access and deletion are separate obligations. | Data owner records purpose, permitted principals, hold authority, review date, expiry where applicable and accountable custodian. Verify holds per version. Demonstrate ordinary-reader restriction on a retained copy while an approved recovery reader and hold survive. A delete marker or an idle period cannot close the hold or disposal decision. |
| Did the change work and stay effective? | **Credible control-specific path, unverified across copies.** A source rescan says little about a delayed replica or restored destination. | Add a separate result per version, pathway and obligation. Bind the proof to the observed boundary and time. A later restore, changed trust policy or previously unknown writer invalidates the applicable conclusions. Preserve the historical report and show which current result reopened. Test disappearance, permission denial, resource replacement and eventual propagation separately. |
| Can the program be governed and afforded? | **Planned, unmeasured.** Current evidence does not establish customer classifier costs, regional coverage, data residency or audit sufficiency. | Publish policy version, business purpose, scope, exceptions, expiry, review authority and evidence access. Report measured object reads, bytes examined if available, classification jobs, storage and operator time per verified case. A buyer sets scope and spend ceiling. A stopped scan leaves a resumable cursor, known exclusions and an honest partial report. |

#### Evidence table from underlying sources

Dates identify publication, document revision or access as stated. An access date means the reviewed page did not supply a publication date used here. Product claims describe the publisher's documentation. The limitations column identifies evidence that could weaken the product or invention thesis.

| Claim supported by the source | Original source | Date | Limitation or contrary implication |
|---|---|---|---|
| Wiz documents custom classification, graph-enriched data risk, access governance and geographical findings. | [Wiz DSPM product page](https://www.wiz.io/solutions/dspm) | Accessed 11 Dec 2026 | Product description. A sensitivity map or permissions graph alone gives ARGUS little differentiation. Accuracy and licensed coverage were not compared. |
| Wiz organizes the exposure dashboard around stages of exposure management. | [Wiz dashboard announcement](https://www.wiz.io/blog/exposure-management-dashboard) | Published 16 Jun 2026 | Useful design reference. The vendor page supplies no comparative usability evidence for the proposed ARGUS screens. |
| Macie automated discovery samples representative eligible objects and analyzes their latest versions. | [AWS Macie discovery mechanics](https://docs.aws.amazon.com/macie/latest/user/discovery-asdd-how-it-works.html) | Accessed 11 Dec 2026 | Specifically automated discovery. A negative sample gives no estate-wide clean verdict or older-version guarantee. Existing native discovery is also a credible input or substitute. |
| External access analysis for S3 has a defined trust zone and limits on visibility into another account's access-point policy. | [AWS IAM Access Analyzer resource coverage](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-analyzer-resources.html) | Accessed 11 Dec 2026 | An external grant is evidence of configured access. It does not prove a successful object read or cover every downstream control. |
| Deleting a particular source version does not replicate its deletion to the destination. Delete-marker behavior depends on the replication configuration. | [AWS S3 replication behavior](https://docs.aws.amazon.com/AmazonS3/latest/userguide/replication-what-is-isnot-replicated.html) | Accessed 11 Dec 2026 | Concrete reason to check the destination. It establishes AWS semantics and says nothing about how often buyers mishandle copies. |
| S3 legal holds and retention protect individual versions. New versions and delete markers can coexist with the protected version. | [AWS S3 Object Lock](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html) | Accessed 11 Dec 2026 | A technical hold is scoped to the version. The business or legal decision about disposition belongs to the customer's designated authority. |
| Uber describes policy conflicts, retention, recovery from mistaken deletion, execution monitoring and both dataset-owner and policy-owner views. | [Uber Engineering, lifecycle management](https://www.uber.com/us/en/blog/evolution-of-data-lifecycle-management-at-uber/) | Published 17 Aug 2023 | First-party evidence of real operational work at one company. Uber also built an internal solution, making internal tooling a serious alternative. |
| Meta describes immediate read-time hiding of related data, asynchronous graph deletion and a restoration log. Its later SCARF system combines code dependencies with production-use signals and distinguishes backup traffic. | [Meta Engineering, DELF](https://engineering.fb.com/2020/08/12/security/delf/) · [Meta Engineering, SCARF](https://engineering.fb.com/2023/10/31/data-infrastructure/automating-data-removal/) | Published 12 Aug 2020 and 31 Oct 2023 | Independent evidence from another operator, and substantial prior implementation. These systems have access to application instrumentation that an external DSPM may lack. |
| Google describes different deletion processes for active and backup storage, with provider-level controls. | [Google Cloud, data deletion](https://docs.cloud.google.com/docs/security/deletion) | Content revised Oct 2026 | Describes Google's own boundary. A customer-side API check cannot establish physical destruction inside a provider. A provider assurance may already satisfy some buyers. |
| Sentra describes finding full and partial copies using hashes, schema similarity and entity matching. | [Sentra, identifying data movement](https://sentra.io/blog/understanding-data-movement-to-avert-proliferation-risks) | Published 10 Apr 2024 | Direct counterevidence to novelty in finding related copies. Matching alone cannot establish when a transfer happened or what a particular restore exposed. |
| Rubrik documents restoring NAS Cloud Direct data into an isolated environment for rehearsals. | [Rubrik isolated recovery procedure](https://docs.rubrik.com/en-us/saas/saas/common/nas_cd_ire_recovery_workflow.html) | Accessed 11 Dec 2026 | Specific supported deployment. An isolated restore demonstration alone is already an available practice. |
| K9db derives retrieval and deletion behavior from declared ownership and sharing semantics. | [Authors' OSDI paper and publication record](https://www.usenix.org/conference/osdi23/presentation/albab) | Published Jul 2023 | Strong prior work on ownership-aware data lifecycle. Its managed database differs from an overlay receiving partial evidence from separate custodians. That difference still needs claim-level review. |
| Recovery software comparing a backup to erasure orders and processing it during restoration is described in a granted patent. | [US10489066B1, claims 1 and 9](https://patents.google.com/patent/US10489066B1/en#claims) | Grant published 26 Nov 2019 | Direct prior art against claiming the restore check itself. The publication date identifies this document, not the earliest disclosure of every related idea. |
| Post-deletion testing using a token and an expected retention period is expressly disclosed. | [US11354435B2, abstract and specification](https://patents.google.com/patent/US11354435B2/en) | Grant published 7 Jun 2022 | Synthetic markers and subsequent checks are established. The grant has earlier related filings. No legal scope determination here. |
| Recording a consistent global state that includes messages in flight is an established distributed-systems technique. | [Chandy and Lamport, original paper](https://lamport.azurewebsites.net/pubs/chandy.pdf) | Published 1985 | Independent prior work against generic novelty in a cross-system snapshot. Read-only object stores may not expose the channel state its method needs. |

### 6. The invention candidate — choosing evidence across custodians

**Technical question.** Two repairs appear equivalent to the central scanner. One would interrupt a protected application under a plausible hidden policy state. Which permitted question, answered locally by which custodian, can distinguish the repairs? If an unrelated configuration changes before deployment, which signed answers remain reusable? This goes beyond asking an owner to approve a proposed patch.

#### A worked case

A producer account owns an S3 bucket containing settlement reports. A consumer service needs a monthly read through a role in another account. A partner also has a time-limited read. The security team sees an overly broad grant and has two candidate plan revisions prepared by the data owner. Plan A narrows the bucket policy. Plan B changes a trusted access route. The consumer team permits attestations about a named synthetic workload test but withholds its principal list and its KMS policy. A quiet month makes activity history a poor substitute for the business requirement.

1. Each owner declares the finite scope of the case. Capture required and prohibited access tuples, caller class, operation, resource, conditions, validity window, protected recovery paths and retention holds. Use opaque aliases across boundaries. Mark unmodeled principal classes or conditions as unresolved.
2. Compile each candidate and its provider plan into an immutable revision. Enumerate which obligations each candidate can already satisfy with current evidence. Keep plausible hidden states separate. One full wildcard in an unsupported condition forces an unknown result.
3. Form pairs of still-plausible states that would change a candidate's admissibility. A permitted local query is useful if its possible answers distinguish at least one pair. For example, ask the key owner whether the specified synthetic reader retains decrypt access under the exact proposed revision. The owner can return a signed scoped result without exporting the policy document. A question whose answer cannot change the decision earns no place in the first round.
4. Select questions within explicit time, disclosure and API-call budgets. In the example, the key-owner answer may separate A from B; a fresh copy of the entire entitlement inventory may add no deciding information. If a decisive query is disallowed, times out or yields unknown, request a human decision or decline to certify. Never infer a grant from silence.
5. The verifier binds an approved result to the particular candidate, observation dependencies, custodian identities, resource incarnations, owner intent, policy semantics and expiry. When a monitored value changes, follow the dependency links. Reissue affected questions. Keep unaffected answers only if freshness, trust and the model's dependency coverage still hold. Changing the candidate or protected intent always requires a new approval.
6. After the customer's executor reports deployment, independently reread configuration and run the pre-authorized benign service check with synthetic data. Record separately whether the deployment can be attributed, the unintended path is closed within modeled scope, and the protected workload completed. An unrelated deployment can restore compliance; attribute it only when evidence ties it to the reviewed revision.

**User-facing result for the example.** “The excessive grant is gone. The settlement reader completed its synthetic read. The partner's key condition remains unknown to its owner. Two of three obligations are verified. The case stays open with the partner owner.” A reviewer can see what was asked, who answered, when each answer expires and what would change the conclusion.

#### Protocol and implementation

| Record | Required fields | Reject or invalidate when |
|---|---|---|
| Obligation | Tenant, service and resource incarnation, owner-signed allow/deny predicate, approved actor class, times, protected dependency, allowed evidence sources | Conflicting owners, ambiguous wildcard or unsupported semantics |
| Candidate | Canonical provider plan and revision digest, normalized operations, before-state references, compiler/policy versions, customer executor and recovery limit | Unknown replacement, input change, policy revision or dependency outside supported model |
| Local question | Case-specific opaque ID, recipient, permitted predicate, candidate and dependency digests, nonce, response vocabulary, disclosure class, requested expiry | Outside custodian policy, oversized or repeated query exceeding per-case disclosure budget |
| Answer | Signed true/false/unknown, source and observation window, subject incarnation, dependency commitments, challenge and expiry | Replay, revoked signing key, source gap, conflicting answer or mismatched candidate |
| Decision and receipt | Candidate, obligation outcomes, selected questions and cost, unresolved alternatives, requester, approver, deployment ref, post-change evidence and checker version | Failed replay, scope mismatch, expired dependency or missing mandatory business check |

Implement a deterministic exhaustive oracle on small synthetic policy fragments first. Treat an admissible repair as one satisfying all protected obligations in **every** remaining modeled state. For the operational selector, use a binary selection variable per available question. Constrain every still-material state pair to be distinguished by at least one selected question, subject to owner disclosure limits. Minimize measured read cost plus agreed sensitivity and waiting-time costs. Provide a greedy baseline and a fixed full-checklist baseline. Weights affect query order only; they cannot waive a protected obligation. Recompute after each answer. Cap state expansion; on timeout return unresolved and show why. Persist the membership of each support set so dependency invalidation can be checked against full recomputation.

**Trust assumptions.** A signature establishes who asserted an answer under which challenge. A trusted adapter, its provider read and its scope determine whether the assertion is reliable. A missing global deny, a compromised signer or an omitted dependency can invalidate an otherwise well-formed package. Require independently versioned source adapters, scoped keys, key rotation, freshness bounds, owner review for changes to the trust set and an independent verifier implementation for the supported subset. Repeated yes/no questions can leak secrets by inference. Restrict the predicate vocabulary, use case-local aliases, coarsen outputs, rate-limit across related cases and account for cumulative disclosure across recipients. Do not advertise zero-knowledge guarantees without an actual protocol and review.

#### Prior-art screen and IP decision

The desk search covered remediation, access impact simulation, incremental intent verification, minimum test selection, distributed credentials and receipt-backed execution. The closest results materially narrow the candidate.

| Prior work | Overlap | Remaining question to investigate |
|---|---|---|
| AWS Access Analyzer and IAM policy simulator | Policy comparison, forbidden-access checks and predicted effects | Can the distributed selector achieve the same safe decision with less information crossing independent owner boundaries? Preserve AWS-documented simulation limits in the comparison. [Custom checks](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-analyzer-checks-validating-policies.html) · [Simulator limitations](https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_testing-policies.html) |
| US20260073028A1 and its patent family | LLM-assisted access review, justification, owner context and impact simulation | Compare the independent claims with the proposed cross-custodian query selection and later invalidation steps. Broad AI access-review claims are crowded. [Publication and family](https://patents.google.com/patent/US20260073028A1/en) |
| US10938667B2 and Stanford ATPG | Incremental intent checking and constrained selection of compact tests | Determine whether selecting change-discriminating questions across disclosure domains and binding answers to post-deployment obligations supplies a distinct technical result. Incrementality and minimum tests are established. [Incremental intent patent](https://patents.google.com/patent/US10938667B2/en) · [ATPG paper](https://yuba.stanford.edu/~peyman/docs/atpg-conext12.pdf) |
| US20260111325A1 | Graph impact and prioritization of cloud remediation | Keep graph scoring as a comparator. Record whether the proposed selector materially reduces reads/disclosure at equal decision correctness. [Publication](https://patents.google.com/patent/US20260111325A1/en) |
| Decentralized authorization and credential discovery | Delegation, local facts and supporting statements for access decisions | Examine how prior systems discover the evidence needed to authorize actions and what they reveal. Extend the search to trust negotiation and authorization provenance. [SecPAL](https://journals.sagepub.com/doi/10.3233/JCS-2009-0364) · [US20060242688A1](https://patents.google.com/patent/US20060242688A1/en) |
| US12739123B1 and IETF RATS | Compiled policy, signed results, freshness, verification roles and receipt-gated execution | A signed receipt is a particularly weak standalone differentiator. Compare claim-by-claim how alternatives, disclosure budgets, negative evidence and change-local revalidation are represented. [Receipt-anchored execution](https://patents.google.com/patent/US12739123B1/en) · [RFC 9334](https://datatracker.ietf.org/doc/html/rfc9334) |
| Wiz and specialist remediation vendors | Context-aware remediation, dependency analysis, approval and rescanning are publicly described | Ask vendors to demonstrate the exact two-custodian use case. Public documentation does not settle an absence claim. [Wiz Green Agent](https://www.wiz.io/blog/wiz-green-agent-generally-available) · [Tamnoon](https://www.tamnoon.io/blog/mapping-the-impact-of-cloud-remediation) |

**Invention-disclosure gate.** Give the institutional IP cell a dated design, named human contributions, diagrams, a reproducible corpus, failed prototypes, search strings, closest references and a claim-element worksheet. Separate (a) query selection for competing safe repairs, (b) disclosure-limited local attestation and (c) sound partial revalidation. For each element and their combination, record an exact prior-art passage, differences, first public date and measured technical effect. Have counsel search relevant US, Indian, EP and PCT families, citations and non-patent literature, then independently consider eligibility, novelty, inventive step and freedom to operate. Consult the IP cell before public disclosure. This is an invention candidate; patentability and exclusivity remain undetermined. If a prior system anticipates the combination or the measured advantage vanishes, keep the useful engineering and end the filing experiment.

### 20. Research candidate for DSPM and decision gates

**Research question.** After a team revokes ordinary access to a sensitive dataset, can several custodians jointly verify which copies remain restricted *through a declared point in their event histories*, while preserving a held recovery copy and releasing as little private metadata as possible? This specializes the §6 decision protocol to a harder DSPM case. A copy can be in transit, a restore can create a new version, and a retained copy may legitimately exist. A single “deleted” or “fixed” flag loses the distinction the change board needs.

**Who might pay — inference.** Start with a company in which security owns the finding, a data team owns the live store and another team controls backup and restore. Seek a recent access-removal or recovery ticket where participants had to exchange sensitive inventories or where a closed issue reopened. Uber's engineering account supports the existence of competing operational obligations. Neither that account nor the vendor pages establish prevalence across companies, a purchasing budget, or willingness to deploy another service. If a buyer has one custodian and a complete catalog, its existing control process may already be cheaper.

#### Current checkout verification

The Asset Review API and dashboard now expose concurrent review actions. For a held, publicly exposed bucket with a current sensitive classification, private owner intent and a firewall signal, the operator sees preservation, excessive access and runtime investigation together. The API retains the primary recommendation for older clients. A local HTTP regression exercises the import and subsequent read. The combined advisory, scanner-role and coverage suites passed all 57 selected tests in this checkout. The dashboard production build passed with a bundle-size warning. Asset-level observations still require separate evidence for individual object versions and copies. [Assessment code](../../local_engine/advisory.py) · [Asset Review](../../dashboard/src/pages/AssetReviewPage.tsx) · [Regression test](../../tests/test_enterprise_advisory.py)

#### Proposed mechanism and its failure boundary

1. **Freeze the question.** Record the dataset/version aliases, declared writers and restore routes, prohibited ordinary reader, required recovery reader, applicable hold, and allowed disclosures. State the exact proposition. Here it is restriction of ordinary access plus preservation of the held version and recovery read. Physical destruction is a different proposition with different evidence.
2. **Capture the observation boundary.** Each enrolled custodian can issue a scoped statement about its own object versions, policy revision and the last source position it has reconciled. For a copy channel, require evidence that every relevant source operation through the selected position has a matched destination outcome or a documented terminal failure. Wall-clock freshness alone cannot establish that an in-flight copy has arrived. A connector with no trustworthy completeness or ordering guarantee returns unknown, or supports only a weaker claim about a named observed version.
3. **Choose the next fact.** Use the §6 selector to distinguish “restrict the live replica only,” “also restrict the restore destination,” and “defer for protected recovery.” A backup custodian can answer a scoped predicate about a held version and a particular restore destination. The central case receives an opaque dependency reference, truth value, signer, evidence boundary and expiry. Repeated queries consume the custodian's disclosure allowance. A custodian may decline. Signatures establish provenance. The verifier must still check whether that source could establish the fact.
4. **Verify each obligation independently.** Produce a vector of results for route coverage through the declared position, ordinary-reader restriction at covered copies, preservation of the held version and the approved recovery read. Store a dependency list per result, including topology and pending replication, plus the evidence references allowed to the reviewer. A narrower claim about the live bucket can pass while a broader estate claim remains unresolved.
5. **Reopen exactly what changed.** A restore to a new destination, a newly registered writer, an unmatched copy completion or a changed grant invalidates the conclusions that depended on the former scope. Keep an unaffected hold observation only if its own version and authority are still good. A lost event stream invalidates the corresponding completeness claim back to its last reliable checkpoint. If the dependency map is incomplete, recompute the whole affected case. The signed past decision remains available at its original boundary.

**Counterexample that decides whether the prototype is honest.** At time A the main bucket is restricted and the backup owner confirms a hold. At B a previously queued copy arrives at a destination the ordinary reader can access. If ARGUS closed the cross-store exposure at A using the source policy and a recent timestamp, it made an unsafe claim. Rehearse three versions: the copy is acknowledged before review, the destination cursor lags, and an out-of-band writer is discovered after review. Expected results are a failed restriction if the copy is exposed, an unresolved cross-store decision when the channel is incomplete, and a reopened scope assessment when the unknown writer is discovered. For an undiscoverable writer, explicitly exclude that boundary. The operator must be able to tell which proposition the system proved.

#### Closest prior work and the remaining hypothesis

| Proposed element | Closest evidence against novelty | What the team must still establish |
|---|---|---|
| Discover copies and associate owners | Sentra describes copy similarity. K9db uses explicit ownership and sharing semantics. See §18. | Treat both as baselines. Recognizing related data or recording its owners offers little basis for a filing. |
| Check a recovery image and verify a deletion | US10489066B1 covers a particular recovery/erasure workflow. US11354435B2 describes post-deletion tests. Rubrik already documents isolated restore drills. See §18. | Chart the relevant independent claims and continuations. A dashboard, a restore rehearsal or a post-action test alone cannot support the proposed distinction. |
| Establish a boundary for in-flight changes | Chandy–Lamport establishes distributed state capture. Provider replication and hold semantics are public. See §18. | Document exactly how an adapter establishes completeness on a read-only channel. Where it cannot, measure whether sufficiently many useful decisions remain. |
| Select limited-disclosure questions and selectively revalidate a compound access/hold/recovery result | §6 already identifies credential discovery, minimum test selection, signed attestations and incremental checking. Combining known components may be straightforward to a skilled engineer. | Compare the **combined decision procedure** against a hand-authored decision tree with per-dependency caching. Look for a reproducible advantage at equal scope, correctness, privacy and implementation effort. This is the unresolved invention hypothesis. |

**Measured sanity check, 11 Dec 2026.** A local enumeration modeled four predicates for a known route: complete route evidence, restricted ordinary access, intact hold and successful protected recovery. Each can be true, false or unknown. The reference decision fails if any predicate is false, passes if all are true, and is otherwise unresolved. Across all 81 assignments it returned 1 pass, 65 failures and 15 unresolved results. Across all 648 single-predicate changes, updating counts of false and unknown predicates matched full recomputation in every case. Keeping the previous pass unchanged would have missed 8 transitions away from pass. These are exact counts from a finite truth table. They establish neither connector correctness nor a commercial or patent advantage. In fact, an ordinary counter matched the full evaluator on this test.

To reproduce, enumerate the Cartesian product of the three values over four positions. Replace each position in turn with either alternative value. Compare a fresh decision over all four with a decision obtained by decrementing the old value's count and incrementing the new value's count. This fixture makes dependency changes known to the evaluator. The next experiment must test the harder part: discovering that a previously unknown route or late copy invalidated a premise.

#### Recommendation and release decisions

| Gate and owner | Work and comparator | Expected decision |
|---|---|---|
| G0 · Product and release lead | Reproduce the existing bucket workflow. Ask independent data, backup and security owners for a redacted recent case, who authorized it, elapsed effort and which fields could leave their boundary. Include an organization satisfied with its current process. | Keep the DSPM foundation on the roadmap. Continue the invention track when buyers supply repeatable cases and identify a purchasing path under §5. |
| G1 · Data and policy engineering | Build the version manifest, class coverage, access matrix and copy/hold evidence using synthetic object versions. Publish the policy fragment and source-specific unknowns. | A reviewer can distinguish an uninspected version, a confirmed sensitive version, a suspected copy, a proven copy and a retained recovery version. |
| G2 · Research and independent QA | Exercise queued copies, replayed or missing events, route changes, unsupported stores and custodian refusal. Compare full reads, a competent cached checklist and the §6 adaptive selector on independently labelled cases. | Measure unsafe closure and useful resolution together, private fields released, distinct predicate answers, source reads, human effort, elapsed time and engineering maintenance. Keep the checklist if it matches the selector on decisions and cost. |
| G3 · Design, data owner and auditor | Deliver the §19 walkthrough with separate roles and an offline evidence export. One case must stay unresolved and one must reopen after restoration. | Independent reviewers reproduce the counts and explain why a hold survives and why a case reopened. Move to a sponsor only after recovery, isolation and permission tests pass. |
| G4/G5 · Institutional IP reviewer and prospective sponsor | Review the claim chart, family citations and non-patent work on provenance, distributed authorization, stream completeness and incremental maintenance. Compare the actual buyer's licensed tooling and native playbook in an authorized trial. | Make separate product, patent-filing and procurement decisions. No estimated savings, observed adoption or filing conclusion is supplied by this research. |

#### Answers and release consequences

Each answer states the decision available today and identifies the evidence that could change it. The seven questions retain their original scope.

| Review question | Answer and evidence boundary | Owner, acceptance test and fallback |
|---|---|---|
| **Segment and frequency.** Which recent incidents required a backup custodian to verify a restriction, and how often did the existing process close incorrectly or consume material effort? | Target teams with split ownership of live data and backups. Uber and Meta document operational conflicts and existing internal solutions. Neither supplies the incidence or cost of this specific failure at prospective customers. | E00 product lead reconstructs closed, reopened and successful cases from a declared ticket population. Report denominator, period, hands-on time by team and missing records. If no repeatable obstacle emerges, keep the standard owner-review workflow. |
| **Connector evidence.** Which enrolled systems expose trustworthy version identity and evidence of completed delivery through a known source position? | For native S3, record object version and replication status where available. An event sequencer orders events for the same object key. A scheduled inventory and event feed cannot by themselves establish a global completion point for independent writers. Offer a named-version decision when that is all the connector supports. | E03 data lead tests duplicate or late notifications, a pending destination, a missed event and a replaced version. Require a complete enrolled writer manifest and reconciled destination receipts for a route-wide claim. Reopen on topology change. [S3 event structure](https://docs.aws.amazon.com/AmazonS3/latest/userguide/notification-content-structure.html) · [Replication status](https://docs.aws.amazon.com/AmazonS3/latest/userguide/replication-status.html) · [S3 Inventory](https://docs.aws.amazon.com/AmazonS3/latest/userguide/storage-inventory.html) |
| **Cross-team disclosure.** What can two custodians disclose without leaking object names, customer membership or identities through repeated queries? | Proposed default: send a case-scoped alias, approved predicate, result, evidence revision, signer and expiry. The custodian retains the raw mapping. An answer can itself reveal membership, so combine equivalent queries across users and runs in the custodian’s release ledger. | E01 privacy reviewer tests repeated and overlapping queries, linkability after export, recipient revocation and exhausted budgets. A denied query returns a uniform unresolved result. If no disclosure is permitted, keep verification local and offer an owner handoff. |
| **Recovery read.** Is a protected recovery read test feasible without viewing sensitive contents, and who may authorize it? | Rehearse with synthetic data, the intended recovery role, a pinned version, equivalent encryption and the normal application read path. The data owner authorizes the purpose and the backup custodian authorizes the isolated restore. Keep test contents local. A metadata read alone cannot prove a successful data read or decrypt. | E02 verifier records exactly which operation, identity and version passed. An equivalent test object supports a rehearsal claim. A production-specific obligation stays pending until the owner approves an equivalent production check or the scheduled job supplies evidence. [HeadObject semantics](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadObject.html) |
| **Buyer acceptance of bounded scope.** Will a buyer accept “verified for these enrolled routes” when unmanaged destinations remain unknown? | Offer a report listing enrolled writers and routes, excluded stores, observation boundary and unresolved obligations. A reviewer may sign that specific conclusion. Buyer acceptance is unknown. | E11 sponsor reviews the report alongside an incomplete case, explains the residual exposure in their own words, and records accept, extend coverage or decline. If procurement needs estate-wide assurance, do not promote the limited result to that claim. |
| **Economics and substitutes.** Can a native-tool workflow or licensed DSPM plus backup catalog achieve the same result at lower cost? | Use the buyer’s existing DSPM, native evidence and backup catalog as the baseline. They may already solve the case at lower marginal cost. No measured price or productivity advantage is available. | E11 measures setup and operator time, provider calls, storage, inference, licensing increment, safe closure and unresolved rate on the same cases. Compare total cost per independently verified case at comparable coverage; if there are no verified cases report the count and leave unit cost undefined. Retain the simpler workflow if it wins. |
| **Patent position.** Does any earlier patent family, technical paper or product documentation already disclose the entire combination? | Restore checks, post-deletion tests, ownership-aware lifecycle and distributed snapshots have documented precedents. The remaining hypothesis is the combination of selective disclosure, known in-flight routes and per-obligation revalidation. Its patentability and freedom to operate remain undetermined. | IP reviewer charts each proposed element and the combination against the references in sections 6 and 20, follows patent families and citations, and compares with a cached checklist. Stop the filing track if the combination is disclosed or fails to produce a useful technical difference. |

[Return to the delivery sequence](#delivery-sequence) · [Field guide index](#field-guide-index)

---

## Events and runtime

E05–E06 · Advisory scope first. The optional response experiments follow E10–E12.

### Dossier 4. Phase A — dormant and orphaned assets

Start with unattached EBS and unassociated Elastic IPs. Add stopped EC2 and known backup or snapshot relationships after the validation rules work. Prioritize forgotten copies that strengthen DSPM.

| Evidence or decision | Implementation |
|---|---|
| Duration | A single scan establishes current state. Report duration unknown until there is enough history or an authoritative source. Use the 32-day Compute Optimizer lookback as an EBS comparison. Set policies separately for each resource class. |
| Ownership and purpose | Join owner records, visible dependencies, Terraform mapping scope, standby schedules, and retention or hold evidence. Treat a missing IaC mapping as a reason to investigate. |
| Confidence | Require direct evidence over the resource-specific window and handle conflicting signals explicitly. Use confidence scores to order review. Correlated signals should carry their shared provenance. |
| Cost and security | Display confidence, sensitivity, modeled exposure, and estimated recurring cost separately. Show actual savings after customer billing confirms them. |
| Action | Support assign owner, investigate, keep with review date, and request decommission. Route irreversible actions through the customer’s change process. Confirm disposition with fresh evidence. |

**Acceptance:** The replay includes an orphan, a newly detached volume, a reserved address, a legitimate standby, a sensitive backup copy, and a failed read. Verify the correct state for each. Report precision, recall, false positives on protected assets, owner confirmation rate, and realized versus estimated savings where available.

Sources: [Compute Optimizer idle criteria](https://docs.aws.amazon.com/compute-optimizer/latest/ug/view-idle-recommendations.html) · [EBS snapshot recovery](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-restoring-volume.html)

### 16. Event-driven notifications and elapsed-time dormancy

A **stopped server**, an **unreachable server** and an **underutilized server** have different witnesses. EC2 publishes instance state transitions to EventBridge. A workload heartbeat or service monitor can report loss of availability. Utilization requires a suitable measurement window and an expected workload schedule. An expected stop for a test environment can merit an activity entry; an unexpected stop of a production dependency can merit a page. [EC2 state change events](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/monitoring-instance-state-changes.html) · [EC2 EventBridge event reference](https://docs.aws.amazon.com/eventbridge/latest/ref/events-ref-ec2.html)

**AWS design.** EC2 state event → scoped EventBridge rule → customer queue → ARGUS intake → targeted current-state check → case decision → notification outbox. **Self-hosted design.** A hypervisor, orchestrator or monitoring system emits the server state or health observation through an authenticated webhook or a durable RabbitMQ/Kafka channel. The object store reports storage events it actually observes. A bucket notification alone cannot establish that the underlying server stopped. Attach a source identity, tenant, asset incarnation, event and ingest times, revision, deduplication key and retention policy. Acknowledge after durable storage and enqueue in one transaction; reconcile dropped events and make an outage visible.

**Notification policy.** Put every state transition in the case timeline. Send a dashboard notification for owner review, an opted-in ticket/chat message for a sustained actionable issue and a page for a verified urgent condition on a protected service. Require recipient scope, redact sensitive data, link to the authenticated case, deduplicate across retries, coalesce flapping, respect maintenance windows and record send, delivery, acknowledgement, escalation and recovery separately. For browser push, require user opt-in, per-device revocation and a generic lock-screen message. A delivery receipt cannot substitute for owner acknowledgement.

**Dormancy model.** Store last meaningful workload activity, first observation of the current resource incarnation, start of a continuously supported idle interval, source coverage windows, telemetry gaps, expected schedule, hold and recovery dependencies. Compute candidate duration from elapsed covered time. A scan reads state and never increments inactivity purely by occurring. A heartbeat may establish the sensor is alive while telling us nothing about application use. CPU alone is weak evidence for a standby node, queue worker or monthly job. The first observation of an already detached volume establishes “detached now,” with prior duration unknown. Missing data opens a coverage gap. Use CloudWatch's explicit missing-data behavior when defining any alarm and compare resource-specific recommendations with the provider baseline. [CloudWatch missing-data semantics](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/alarms-and-missing-data.html) · [AWS idle recommendations](https://docs.aws.amazon.com/compute-optimizer/latest/ug/view-idle-recommendations.html)

**Acceptance timeline.** At 09:00 a synthetic payment server stops. A duplicate arrives at 09:01 and a delayed older running event at 09:02. Reconcile with the current state, create one owner notification and retain all event times. The server restarts at 09:10; record recovery even if the owner has not acknowledged. For a volume detached at the first scan, run 100 rescans in one hour: the observed idle interval grows by at most one hour. Insert a telemetry outage mid-window: the UI marks the break. A legal hold, scheduled month-end job, failover standby or backup purpose blocks automatic disposition. Report measured savings only after the customer's billing confirms the change.

### Dossier 5. Phase B — runtime evidence and NGFW integration

#### Advisory release

1. Start with one configuration-change family and one approved alert source, such as GuardDuty, Security Hub, or the existing NGFW. Replay sanitized fixtures before connecting AWS.
2. Deliver through the customer’s approved channel. For EventBridge and SQS, version the event contract, deduplicate deliveries, preserve legitimate revisions, persist observations and follow-up work before acknowledging, and scope raw queue and dead-letter retention. Use periodic reconciliation for missed changes.
3. Treat events as prompts to re-read affected controls. Keep the event, current state, and resource mapping as separate observations. Surface queue backlog, last successful reconciliation, source freshness, and offline or partial coverage.
4. Reprioritize with clear reasons such as a fresh signal on a path to a sensitive asset. Compare the static plan and runtime-assisted plan on the same replays before enabling any graph-weight overlay by default.
5. Export the recommendation through the existing review or ticket workflow and verify the deployed change with a covered rescan.

Sources: [EventBridge delivery](https://docs.aws.amazon.com/eventbridge/latest/ref/event-delivery-level.html) · [SQS duplicate delivery](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues-at-least-once-delivery.html) · [CloudTrail LookupEvents](https://docs.aws.amazon.com/awscloudtrail/latest/APIReference/API_LookupEvents.html) · [Security Lake OCSF](https://docs.aws.amazon.com/security-lake/latest/userguide/open-cybersecurity-schema-framework.html)

#### NGFW integration and assisted containment

Start by ingesting alert and flow metadata from the sponsor’s firewall. Validate path coverage, time and account mapping, ambiguous endpoints, and missing visibility. For AWS Network Firewall, assess routing in both directions, availability zones, rule ordering, and logs with the network owner. Budget endpoint hours, data processing, and log retention. Use passive lab inspection only where it answers an explicit evaluation question.

Introduce assisted containment in a separate release, beginning with one approved non-production change. Bind approval to the exact proposal and current state. Record protected paths, dependencies, the pre-change recovery record, and what the recovery can restore. Make expiry survive worker outages and surface conflicts when another operator changes the same resource. Keep infrastructure execution permissions separate from observation.

**Acceptance:** Duplicate and out-of-order events lead to the appropriate single review item. An outage is visible. A genuine change reprioritizes the right asset, and independent evidence confirms closure. The sponsor’s network team can explain the scope, change process, and recovery plan before any assisted execution.

Sources: [Network Firewall logs](https://docs.aws.amazon.com/network-firewall/latest/developerguide/firewall-logging-contents.html) · [Symmetric routing](https://docs.aws.amazon.com/network-firewall/latest/developerguide/asymmetric-routing.html) · [Firewall Manager](https://docs.aws.amazon.com/waf/latest/developerguide/network-firewall-policies.html) · [Network Firewall pricing](https://aws.amazon.com/network-firewall/pricing/)

### 13. Firewall intelligence and live response

**Can a future authorised integration interrupt an ongoing event?** Potentially, for a narrowly defined action on traffic or a workload that an authorized control can reach. Two different clocks matter. An inline firewall can drop a matching packet as it passes. An analyst platform must first receive an event, correlate it, obtain any required approval, request a change and wait for the enforcement point. Data already transferred cannot be recalled by a later block. Make these stages visible to the operator. [AWS Network Firewall processing](https://docs.aws.amazon.com/network-firewall/latest/developerguide/firewall-policy-processing.html)

**What exists in the market.** AWS Network Firewall supports stateful inspection, alerting and dropping traffic. Suricata can provide IDS observations or act inline as an IPS; its alert action and packet verdict can differ. Wiz advertises workload runtime detection and blocking with its sensor. A host sensor, network firewall, web application firewall and identity service see different events and can perform different actions. The product opportunity is choosing a defensible response using data sensitivity, business dependencies and actual enforcement coverage, then measuring whether it worked. [AWS processing model](https://docs.aws.amazon.com/network-firewall/latest/developerguide/firewall-policy-processing.html) · [Suricata EVE event semantics](https://docs.suricata.io/en/suricata-6.0.20/output/eve/eve-json-format.html) · [Wiz Runtime Sensor](https://www.wiz.io/solutions/runtime-sensor)

| What the operator sees | What it establishes | ARGUS response and honest status |
|---|---|---|
| Firewall records a drop on an inbound connection | The named enforcement point reports a dropped packet or flow on its covered path. | Show **blocked at sensor**, rule revision, direction, time and protected asset. Group retries. Determine whether other paths or earlier sessions remain unknown. |
| An alert records allowed traffic | A rule matched; the request or application outcome needs corroboration. | Correlate the service, application result and applicable identity. Show **allowed, outcome unknown** until evidence arrives. |
| A principal reads a protected object through an approved endpoint | A valid identity can perform a harmful action over permitted traffic. Network metadata may look ordinary. | Correlate object-access logs, identity, classification and approved workload purpose. Route to the IAM/data owner; a shared-IP block could disrupt unrelated tenants. |
| Alerts come from a shared NAT address, an encrypted flow, or an uncovered route | Attribution, content or path coverage is limited. TLS inspection introduces prerequisites and limitations. | Show candidate assets, missing signal and a non-disruptive investigation request. Require a bounded target and confirmed enforcement coverage before containment. [AWS TLS considerations](https://docs.aws.amazon.com/network-firewall/latest/developerguide/tls-inspection-considerations.html) |
| A known-good synthetic service request fails after a temporary restriction | The mitigation may have interrupted required business access. | Pause further changes, page the recovery owner, run the approved reversal and verify service recovery. Keep the incident open even when recovery succeeds. |

#### Which next-generation firewall to use

An NGFW can apply rules using application and, where available, user identity as well as network addresses and ports. Threat inspection and traffic policy can produce separate records for the same session. Encrypted traffic, missing identity mappings, session-end logging and the route a request takes all affect what the analyst can know and when. In the ARGUS case view, display the application and identity as reported, the rule action, the sensor verdict, the time each became available and any unresolved links. [PAN-OS log types](https://docs.paloaltonetworks.com/ngfw/administration/monitoring/view-and-manage-logs/log-types-and-severity-levels) · [Session logging considerations](https://docs.paloaltonetworks.com/network-security/security-policy/administration/security-rules/session-logging-considerations)

**First local demo — OPNsense with Suricata.** Place an isolated gateway between a synthetic client and a private test service backed by the demo object store. Provide a separate management path and retain a known-good configuration that a lab operator can restore independently of ARGUS. Start with detection and exported EVE alerts. Then exercise a short, owner-approved restriction of a harmless test request on the inline path. Send a second allowed request in parallel. OPNsense documents that EVE syslog forwarding can omit drop logs available to its internal logger. Capture the local verdict, test-client result and service-side observation separately. If the virtual interface cannot support the selected IPS mode, record the run as detection-only. [OPNsense IPS and logging](https://docs.opnsense.org/manual/ips.html)

**Enterprise reference — Palo Alto Networks PAN-OS.** Begin with versioned synthetic Traffic and Threat log fixtures and a read-only import contract. Record device, virtual system, session identifier, event time, zones, application, rule and direction. Carry missing user identity or outcome forward. Correlate the two log families only inside a defensible time window for the same device and session. Test an allowed session with an alert, a denied session, reused session IDs and a delayed session-end record. Validate against customer-provided, redacted samples when available. The local lab establishes defensive workflow behavior. PAN-OS interoperability and write access each require separate acceptance evidence. [Traffic log fields](https://docs.paloaltonetworks.com/ngfw/administration/monitoring/use-syslog-for-monitoring/syslog-field-descriptions/traffic-log-fields) · [Threat log fields](https://docs.paloaltonetworks.com/ngfw/administration/monitoring/use-syslog-for-monitoring/syslog-field-descriptions/threat-log-fields)

#### The first defensive integration

1. **Receive.** Accept an authenticated stream or local replay of Suricata EVE alert/flow summaries. Add the customer's existing firewall through the same adapter contract when a sponsor identifies it. Normalize tenant, sensor, zone, event ID/revision, flow ID, event and receipt times, action, final verdict if present and policy revision. Cap input size. Keep packet bodies, credentials and object contents outside the case store. Treat unmatched flow IDs as ambiguous across sensor restarts.
2. **Correlate.** Resolve the endpoint at the event time using scoped interface, workload, identity and network topology. Link the affected service to its S3 data class, protected dependencies, ownership and approved change window. Record confidence and competing mappings. Preserve evidence when alert severity changes. A model may summarize the case using citations; the resolver and policy evaluator determine which actions are eligible.
3. **Choose.** First show existing controls and the narrowest available protective action, its duration, blast radius, dependencies, latency and recovery authority. Compare acting, waiting for one decisive fact, and escalating. Allow sampling or filtering for telemetry cost while retaining source health and the coverage lost. Sustained event load must never silently convert missing data into a safe verdict.
4. **Act through the customer's enforcement point.** Start with R0 observe, R1 recommend, then R2 customer-approved temporary containment. Bind an R2 request to tenant, exact target, rule revision, pre-state, explicit expiry, protected service checks and approver. Use a separate, scoped executor, an idempotency key and a reconciliation worker that owns expiry even after a restart. A policy revision conflict stops the write. Reserve any R3 pre-approved response for a later decision per action family, with an independently tested kill switch.
5. **Verify and recover.** Record request accepted, policy installed, targeted synthetic observation blocked, required service healthy, reversal due, reversal attempted and restored/failed. A successful vendor API response proves request acceptance only. A later clean observation closes the specific obligation. If the API accepted a change but the check fails, route to the incident commander and retain the before-state and out-of-band recovery method.

**Benign acceptance lab.** Use two synthetic service identities and harmless test requests. Replay ten copies of one alert, an allowed alert followed by a drop, a late event from a previous workload instance, a shared-IP case and an event arriving during maintenance. Start in advisory mode. In a separately isolated enforcement rehearsal, temporarily restrict one designated test path, verify a different allowed service path, terminate the ARGUS worker before expiry and demonstrate recovery. Log replay alone cannot prove packet blocking. Measure sensor-to-case delay, decision-to-enforcement delay, protected-path success, over-blocked assets, duplicate notifications and verified rollback time. Set latency targets after measuring the actual firewall and queue.

**Competitive hypothesis.** Existing vendors already market runtime blocking. Test whether ARGUS can show a customer that a specific containment action both interrupted the unwanted path **and** preserved an independently declared business path when telemetry was incomplete. Compare with a customer's configured firewall plus SIEM/SOAR playbook, and with Wiz where licensed. Record missed cases and actions where earlier inline prevention would have been faster.

[Return to the delivery sequence](#delivery-sequence) · [Field guide index](#field-guide-index)

---

## Models and orchestration

E04 and E07–E09 · Run records, bounded worker roles, public research initiatives and retrieval acceptance cases.

### 8. Agents and models — what earns a place in production

Use a case coordinator with durable state and bounded workers. Start with ordinary deterministic services for identity, permissions, policy evaluation, question selection, evidence verification and closure. An LLM is most plausible for interpreting an owner request, summarizing evidence and drafting an already supported edit. The company buying this system should be able to disable inference and still complete the workflow.

| Role | Allowed input and output | Authority and failure behavior |
|---|---|---|
| Triage worker | Authorized finding IDs and service context → proposed case grouping, cited facts and alternate interpretations | Cannot suppress a finding. A merge requires deterministic scope and identity checks. |
| Owner-assistance worker | A projected service question → plain-language wording and suggested recipient from the approved directory | Cannot impersonate an owner, change the duty, sign an answer or select additional recipients. |
| Repair drafter | Pinned evidence references, approved operations and a finite plan vocabulary → typed candidate or abstention | Cannot read raw cloud credentials, open a production connection, add a principal or apply a change. Unknowns are first-class outputs. |
| Independent verifier | Typed candidate, policy revision, provider semantics and scoped answers → pass, fail or unresolved per obligation | Deterministic implementation, separate identity and independently maintained tests. Agent consensus supplies no additional authority. |
| Case coordinator | Validated transitions, correlation IDs, deadlines and human decisions → next allowed task | Durable outbox, per-tenant queue, idempotent dispatch, maximum retries, cancellation and human takeover. The customer executor accepts only the approved revision. |

**Evaluation order.** A/rules and exact lookup; B/the same path plus one local assistant; C/B with specialist drafting and summarization workers. Use the same evidence, budgets and permitted tools. Record invalid or unsupported edits, citation support, correct abstention, owner minutes, added latency, memory, token cost and verified closure rate. Add a worker only if it improves the paired outcome on unseen cases at an agreed cost. A worker that writes a better summary may justify deployment even if it contributes nothing to patch accuracy. Test contradictory owners, replay, a forged approval, prompt-like text in a ticket, a stale index, a withdrawn reference, cross-project aliases and a fully disconnected environment. A scope leak blocks the affected release.

#### Multi-agent orchestration for a sensitive-data case

**The first workflow ends with a decision a person can check.** An analyst receives a finding about a payroll bucket. One worker examines the reported exposure and its timing. A second resolves which deployment produced the bucket and who owns it. The coordinator can run these tasks together because neither needs the other's output. The repair drafter needs both. If they disagree about the bucket revision, the operator sees exactly which fact is missing. An authorized owner can supply that fact once for the rest of the run. This design uses the decision protocol in §6 and the retrieval permissions in §14.

| Step and responsibility | Input → durable handoff | Condition that determines the next step |
|---|---|---|
| 1. Intake and validation, deterministic | Source finding or existing assessment → tenant, case ID, immutable asset instance, evidence references and time window | Deduplicate by scoped source ID and revision. Hold an ambiguous asset match for the analyst. A later observation about that asset can append evidence to the case. |
| 2a. Investigation agent, read-only | Projected runtime events, asset observations and cited policy excerpts → timeline, possible interpretations, contradictions and unanswered questions | Each factual assertion references a source revision. A firewall alert can support “rule matched.” Its event alone cannot establish that payroll data was read. Missing object access logs become an explicit evidence gap. |
| 2b. Deployment and ownership worker, read-only | Build receipt, Terraform plan address and service directory → candidate source revision, accountable owner, data approver and confidence basis for each match | Grant the strongest mapping only when the deployed artifact ties the resource to the source revision. When two workspaces fit, request a deployment receipt. A shared repository name cannot select the production owner. |
| 3. Evidence join and owner assistance | Both branch outputs → obligations, eligible candidates and the smallest permitted owner question selected under §6 | Compare tenant, asset instance, resource revision and overlapping observation windows. A timeout on an optional signal can allow a qualified summary. A timeout on a required fact places the affected candidate on hold. Owner assistance may draft wording. The named custodian signs the answer. |
| 4. Repair agent and policy evaluator | Joined facts, signed owner answers and approved edit vocabulary → candidate diff, protected checks, remaining risks and cited supporting facts | The evaluator screens each typed candidate. A failed protected operation excludes that candidate. A local RAG answer can explain a control but cannot supply an owner signature. A viable candidate goes to human review with its digest. |
| 5. Human review and customer dispatch | Named approver, case revision, candidate digest and execution window → decision and single scoped delivery record | Use a draft PR for a verified source mapping or an owner ticket for an unresolved mapping. Temporary containment follows the separate §13 approval and expiry path. Rejection records a reason. A ticket, notification or merged PR establishes only that stage. |
| 6. Independent verification and reopening | Customer deployment receipt, fresh provider evidence and required service check → per-obligation pass, fail or unresolved | Close only when mandatory checks pass for the deployed revision. New contradictory evidence reopens the affected obligation. A successful temporary restriction can coexist with a pending permanent repair. |

**Worked outcome.** The network sensor reports a blocked request at 09:00. The deployment receipt maps the bucket to payroll production. The data owner confirms that the monthly settlement job needs a separate read path. ARGUS records the sensor's observation, keeps prior access unresolved where logs are missing, and proposes a source edit that preserves the approved path. If the monthly job cannot be exercised in the evaluation window, its continuity check remains pending. The reviewer can answer three separate questions from the case: what the sensor saw, what the proposed change protects, and what still needs verification.

#### Workflow definition, run records and recovery

Ship one customer-hosted coordinator and a persistent work queue. Use a versioned directed acyclic graph for each published template. Node types are trigger, scoped read, specialist task, typed condition, parallel join, owner decision, approved export and verification. Keep the editor and API on the same definition format. Validate each branch when saving a draft. At publication, reject cycles, missing timeout paths, a write reachable without its required approval, and a join with an undeclared mandatory input. A run pins its template, policy and tool versions. New work can use a revised template while an existing owner request is outstanding.

| Record | Minimum fields | Why the operator needs it |
|---|---|---|
| Workflow definition | Tenant, scope, version and digest, trigger, node types and dependencies, input/output schemas, mandatory evidence, timeout behavior, approver role and action manifest | Preview which records may be disclosed and which human decisions a template can request. Roll back future starts to a previously published version. |
| Task envelope | Run, node, attempt, expected case revision, scoped asset IDs, permitted reads, evidence references, expiry and remaining tool/time budget | A short-lived worker identity receives only the inputs for this task. Access is rechecked on each tool call. Raw notes from other branches stay in their authorized scope. |
| Task result | Completed, unresolved, rejected or failed status, typed claims, source revisions, contradictions, missing inputs, tool/model version, elapsed time and cost | A deterministic schema check guards the next step. Retrieved content, free text and model confidence cannot change the workflow graph or choose a new privilege. |
| Transition and effect receipt | Previous and next state, expected revision, dispatch key, requesting identity, approval digest, external receipt and independently observed outcome | Reproduce the run after restart. Record “delivery uncertain” when a downstream system may have accepted a request. Reconcile by dispatch key or hand the case to an operator before retrying an effect. |

**Concurrency and recovery.** Commit a transition and its pending task in one transaction. Workers lease tasks and return results against the expected revision. On duplicate completion, reuse the original accepted result. On stale completion, retain it as historical evidence and requeue only dependent work. Reserve a tenant's tool-call and model budget before dispatching parallel branches. Stop new dispatch on cancellation, then reconcile any effects already sent. A budget or deadline breach produces an owner-visible pause with the completed evidence. During a model outage, route through the deterministic template or a human reviewer. The customer can still inspect the case and reconcile issued actions.

**Integration boundary.** Wrap the existing local scan pipeline as an evidence producer. Use its inventory and finding identities, the advisory store's source observations, and the review digest for supported proposals. Extend the verification gate where it can check a declared obligation. New engineering owns workflow definitions, persisted runs, task leases, the authorization broker, delivery receipts and the operator screens. Keep scan progress and case progress separately addressable so a scan completing cannot finish an outstanding review. [Scan pipeline](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/local_engine/pipeline_orchestrator.py) · [Advisory store](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/local_engine/advisory.py) · [Proposal digest](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/local_engine/review.py) · [Verification gate](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/verify/gate.py)

#### What the SOC lead and operator see

The **workflow library** initially offers two templates: sensitive-data exposure review and firewall alert investigation. Each card names the initiating event, required data sources, owner roles, possible actions, latest approved version and last successful rehearsal. The **editor** offers a keyboard-operable ordered step list alongside the branching diagram. Selecting a join reveals which inputs are mandatory and what happens when a branch times out. Before publishing, replay a redacted case in simulation with external delivery disabled. Compare the new and previous versions on recipients, evidence disclosed, decisions and intended effects.

The **run detail** opens from the finding. Each step shows status, responsible person or worker, timestamps, evidence used, applicable revision and the next available action. The owner can dispute a mapping, the SOC lead can pause new work, and a reviewer can rerun a failed read. The timeline preserves the earlier result. Show a concise cited account of each decision and tool outcome. References must pass a fresh authorization check when opened or exported. Run history supports filtering for repeated pauses, stale sources and owner wait time, giving the team concrete reasons to revise a template.

#### Delivery and acceptance for orchestration

| Milestone, owner and dependency | Deliverable | Exit exercise |
|---|---|---|
| G1 · Platform and QA, after stable case identity | Durable coordinator, deterministic worker stubs, first template and run viewer | Kill a worker between result and acknowledgement, replay the trigger, and submit two competing results. Produce one accepted transition per revision and a complete audit history. |
| G2 · SOC and data engineering, after evidence contracts | Read-only investigation and source/owner branches, scoped RAG, typed join and human escalation | Across matched fixtures, include missing logs, conflicting owners, reused names, simultaneous grant revocation and a model outage. Every required unknown remains visible. No task reads another project's evidence. |
| G3 · Frontend and integrations, after durable review | Library, editor, version diff, dry run, owner approval, sandbox ticket/PR adapter and independent verification | A SOC lead publishes a template without code. An owner approves one revision. A later change invalidates its dispatch. A crash after ticket acceptance yields one external ticket or an explicit reconciliation case. |
| G4 · Security lead and independent reviewer, after G3 | Operator recovery controls and a paired agent evaluation using §11 cases | Compare rules only, one agent and multiple agents using the same facts, rights, model budget and cases in counterbalanced order. Count analyst and owner minutes, false closure, unanswered cases, p95 elapsed time, cost per verified case and duplicated retrieval. |

**Release decision.** Require zero cross-tenant reads, unauthorized effects and unsupported closures on the mandatory fixtures. Preregister a minimum useful gain with design partners, for example 20% fewer hands-on minutes than the better simpler baseline at equal useful resolution and within the agreed cost envelope. Publish absolute counts and uncertainty. If a specialist adds latency without improving the outcome, keep its task contract and use the cheaper deterministic implementation. AWS production enforcement and the licensed competitor comparison remain future customer gates.

#### Government-backed models and the Ollama question

Ollama runs models; the relevant baseline is the specific ARGUS checkpoint, adapter, prompt, quantization and deterministic verification path. Public sponsorship, multilingual fluency and cybersecurity QA scores are separate from safe Terraform or IAM changes. I found plausible comparison checkpoints and a government cybersecurity initiative. The reviewed sources do not establish equivalent performance on ARGUS tasks.

| Candidate or initiative | What is publicly documented | ARGUS experiment |
|---|---|---|
| **BharatGen Param-1-2.9B-Instruct** | India-backed BharatGen initiative; the publisher describes a gated, Apache-2.0 bilingual English/Hindi instruction checkpoint. Record the exact revision and access/redistribution terms. [Government announcement](https://www.pib.gov.in/PressReleasePage.aspx?PRID=2060437&lang=2&reg=48) · [Model card](https://huggingface.co/bharatgenai/Param-1-2.9B-Instruct) | First small-model challenger. Test structured abstention, English owner questions and Hindi/English explanations on matched cases. Check whether translations preserve negation, principal, scope and deadline. |
| **Swiss AI Apertus-8B-Instruct-2509** | Public-research collaboration with an identifiable instruction checkpoint. Review its card, architecture, license and local inference support at the pinned revision. [Apertus project](https://apertus-ai.org/pages/about/) · [Model card](https://huggingface.co/swiss-ai/Apertus-8B-Instruct-2509) | Compare explanation quality and typed candidate accuracy with a larger local memory budget. Record both equal-hardware and equal-latency results. |
| **Ai2 Olmo family** | Open research models and a separate NSF-backed open-model research institute. Attribute funding to the documented program; verify provenance for the individual artifact. [Olmo documentation](https://docs.allenai.org/models/olmo/index.html) · [NSF OMAI](https://allenai.org/omai) | Optional reproducibility comparator when an exact instruction variant, local format and hardware budget are established. |
| **DRDO cybersecurity LLM initiative** | The June 2026 notice is an expression of interest to develop an indigenous cybersecurity model. That notice supplies neither downloadable weights nor ARGUS evaluation results. [Official DRDO notice](https://drdo.gov.in/drdo/en/announcement/expression-interest-eoi-development-indigenous-large-language-model-cybersecurity) | Track public releases. Admit a model only when an artifact, permitted use, reproducible runtime and task-specific test results exist. |

**Benchmark design.** Freeze the team's current baseline and record model, tokenizer, prompt, adapter, quantization, retrieval snapshot, seed policy and runtime digests. Hold out entire repositories, infrastructure modules, customers and their generated variants. Have two reviewers label correct fix, compliant, unknown or escalate, the required access, forbidden access and whether a rationale cites supporting facts. Resolve disagreements before unblinding model names. Keep owner-language translation tests separate from remediation tests.

Run all contenders on the same local CPU/RAM profile and, if available, one named GPU profile. Publish model size, peak memory, cold start, p50/p95 response, energy or compute cost and failures to load. If a checkpoint lacks validated Ollama/GGUF support, test its supported runtime separately and record that difference. Compare base and deployed quantized forms on the same cases. Ship an optional model only after a rights check, signed digest, sealed evaluation, operator opt-in and tested deterministic fallback. A model replacement remains a separate owner decision.

### 14. RAG for the analyst and change reviewer

**Example request:** “Why did this firewall alert raise the priority of our payroll bucket, and can we restrict the path without interrupting payroll?” Retrieval should bring back three distinct things: the observed alert for that asset, a current owner-approved payroll obligation, and the reviewed control/runbook that explains what a supported change can achieve. The answer should cite each claim and identify any missing payroll test. A threat bulletin can help interpret a signal; only customer evidence establishes what happened in that customer environment.

| Stage | Engineering work | Acceptance case |
|---|---|---|
| Register and admit | Track publisher, license and allowed uses separately for reference, indexing, redistribution and training. Capture source ID, version, hash, superseded version, scope, expiry, reviewer and withdrawal. Start with ARGUS rules, published provider control references, locally approved runbooks and redacted owner decisions. | A rights-ambiguous item stays out of the bundle. Withdrawing a runbook invalidates citations on open proposals. |
| Normalize | One record per control, resource family, supported edit, required evidence or runbook step. Preserve source offsets and scope. Classify records as provider fact, customer observation, owner intent or external guidance. Quarantine executable or instruction-like imported content. | Two sources disagree about access. The response displays the disagreement and routes the intent question to its owner. |
| Retrieve | Begin with exact lookup on rule ID, operation, provider/profile and revision, then keyword retrieval. Add hybrid lexical/vector search and reranking only after a sealed test demonstrates lift. Partition tenant and project data; enforce role, purpose and freshness before ranking and before return. | A relevant document in another project is never retrieved. A MinIO-specific runbook cannot justify an AWS IAM conclusion. |
| Generate and validate | Give the local model bounded evidence IDs and minimized excerpts. Output a supported answer with citations, an explicitly missing fact, a typed candidate or an escalation. Resolve references locally and validate operations with the existing compiler and verifier. Keep deterministic lookup and human review available offline. | A persuasive uncited answer, expired evidence, broken signature, unavailable model or unsupported operation cannot advance approval. |
| Refresh and evaluate | Use signed offline bundles, atomic index promotion, rollback, model/index digests, retention and source withdrawal. Public data changes retrieval immediately after admission; model updates require separately approved training and evaluation. | Blind compare exact lookup, keyword search, hybrid retrieval and local drafting on the same independent cases. Report relevant-source recall, supported claims, appropriate abstentions, owner-acceptable fixes, false closures, p95 latency and cost. |

**Wiring.** The backend case service owns a scoped evidence query. Local retrieval returns structured source references. The dashboard's investigation panel opens the cited version and shows what the source can establish. The existing remediation path receives only approved change patterns, typed arguments and checked target bindings. Include the selected references and evidence freshness in the review digest. Persist a replay record containing corpus, policy, retriever and model versions. Keep incident explanations and authority to change infrastructure separate. Original RAG plan, §5 (supplied reference) · [OWASP retrieval and embedding risks](https://genai.owasp.org/llm2026/llm092026-vector-and-embedding-weaknesses/)

[Return to the delivery sequence](#delivery-sequence) · [Field guide index](#field-guide-index)

---

## Operator experience and release

E03 and E10 · Screens, task walkthrough, release infrastructure and procurement evidence.

### 7. Professional dashboard and operator workflow

Use the investigative sequence seen in the recording and the established ARGUS type, color and component system. The landing page should answer “Which service needs my team's decision today, what breaks if we choose the wrong fix, and who can supply the missing fact?” A large graph on the home page costs attention; put the graph one click inside a case. Preserve scope and scroll state when the reviewer returns.

| Workspace screen | Primary content and action | Acceptance test |
|---|---|---|
| Overview | Scope bar for tenant, business unit, project and time. Show verified closures, overdue owner decisions, unknown coverage and threatened service obligations. Every number opens its cases and denominator. | Filtering to one business unit updates every card, graph, list and CSV. A denied region appears as missing coverage. |
| Exposure queue | Group by corrective action and service. Show affected assets, sensitive class, required access, review deadline, confidence basis and next owner. Support saved views and bulk assignment with per-case permission checks. | Fifty duplicate alerts become one actionable group while retaining all source IDs and individual impacted assets. |
| Case detail | Left column contains observed facts and provenance. Center shows alternatives and required/prohibited access. Right rail shows the decision, unanswered question, next owner and expiry. Separate tabs hold timeline, dependency graph and evidence package. | An analyst can explain why plan B was rejected and request precisely the missing fact without opening a raw-policy export. |
| Owner inbox | Plain-language question, service identity alias, why the question matters, allowed disclosure, expected effort and expiry. Allow confirm, deny, unknown, delegate or dispute, subject to owner policy. | A workload owner can answer without reading Terraform; a different owner cannot reuse their link or see the original facts. |
| Change review | Side-by-side candidate comparison, rendered plan, changes since review, residual unknowns, protected checks, deploy window, approver and customer execution link. | A relevant revision invalidates the approval and highlights the reason. Reviewers can identify a valid unchanged dependency. |
| Evidence and integrations | Source health by scope, freshness, last reconciliation, denied reads, retry backlog and budget. Show package verification and custody history. | Disconnect the runtime feed. Relevant cases degrade visibly; unrelated posture evidence remains available with its timestamp. |
| Leadership and audit | Verified closures per engineer-hour, elapsed time by owner, preservation outcomes, unresolved cases, exceptions nearing expiry and cost by service. Provide scoped downloadable evidence. | Export the same saved view twice against one snapshot and reproduce the totals from case records. |

Build around the existing [inventory](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/dashboard/src/pages/InventoryPage.tsx), [asset review](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/dashboard/src/pages/AssetReviewPage.tsx), [approvals](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/dashboard/src/pages/ApprovalsPage.tsx) and [map](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/dashboard/src/pages/MapPage.tsx). Use server-side filters, cursor pagination and virtualization for long lists. Put observation time and ingest time on the detail panel. Distinguish observed, inferred, owner-attested, expired and unknown in text and icons. Support keyboard-only navigation, visible focus, screen-reader labels, reduced motion, high contrast and responsive detail panels. Empty, loading, partial, revoked, denied and disconnected states each get an actionable message. Proposed usability gate: at least four of five representative users complete an unseen case without coaching; all five recognize when closure is blocked. Record exact errors before increasing the cohort.

### 19. Dashboard design and feature coverage

**Design recommendation.** Give a SOC lead an overview of services needing a decision, a data owner an inbox of specific obligations, and an auditor the evidence behind a past approval. All three should open the same case at the same revision. Use the existing ARGUS shell, inventory, map, asset review, approvals and proof routes as entry points. Add a Data Security workspace and a Workflows run view. Preserve incoming links to existing routes. The seven recording interactions in §3 inform navigation. The DSPM comparison in §18 determines the meaning of each count. [Current route definitions](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/dashboard/src/App.tsx)

#### A desktop layout the team can implement

This wireframe names controls and their positions. Counts come from the selected scope. A missing observation displays an explicit state.

```text
ARGUS       Project selector   Environment   As-of time   Saved view
            Data Security / Overview                    Source health
Overview    ┌─────────────────────────────────────────────────────────┐
Inventory   │ Sensitive stores   External access   Uninspected scope  │
Data        │ Review due         Verified repairs  Reopened on restore│
Issues      ├──────────────────────────────────┬──────────────────────┤
Incidents   │ Decisions requiring an owner     │ Inspection coverage  │
Workflows   │ Service · issue · evidence age   │ by store and source  │
            │ next decision · owner · due date │ Partial / unavailable│
Governance  ├──────────────────────────────────┴──────────────────────┤
Settings    │ Recent change, restore or access event → open case      │
            └─────────────────────────────────────────────────────────┘
```

Each metric opens the exact underlying cohort. The main table defaults to decisions awaiting the viewer's team. It supports a saved sort, column selection, keyboard navigation and a deep link to an individual case. On a narrow viewport, stack coverage below the queue and open details as a full page with a return link preserving filters and scroll. Use a neutral surface, aligned numerical columns, tabular digits and a single primary action per task. Reserve red for confirmed urgent impact. Pair color with text and icons for unknown, disputed, held and verified states. Charts need a table alternative. An auditor sees projected evidence rather than unredacted object names.

| Workspace or destination | Features accessible here | Decision and proof of completion |
|---|---|---|
| Overview and saved boards | Project scope, posture, trends, source health, owner workload, recurrence and executive reports | A leader drills from a rise in open issues to its original cohort and can see whether it came from new exposures, new coverage or reopened cases. |
| Inventory and service catalog | Cloud assets, code and deployment provenance, workload and AI identities, models, service ownership, on-call and tags | Follow a workload to its source revision and accountable owner. Scope restrictions apply to search suggestions, counts and exports. |
| Data Security | Stores, sensitive classes, inspection coverage, access matrix, copies and lineage, residency, retention, dormant assets and disposition | From a sensitive store open **Contents & coverage**, **Access**, **Copies & restores**, or **Holds & purpose**. Confirm a version's status or request the one missing owner's answer. |
| Issues and graph explorer | Prioritized exposure, posture and vulnerability findings, code issues, related identities, causal paths and modeled repair impact | Open a graph from a finding, select an edge and inspect its evidence and time. Independently list the same relationships in a table. Distinguish observed, inferred and configured links. |
| Incidents | Runtime, NGFW, application traces, activity timeline, coverage, temporary containment and recovery | A blocked packet, a denied object read and a verified business operation each has its own outcome. A replay-only event cannot appear as live enforcement. |
| Workflows and owner inbox | Agent templates, run history, cited RAG answers, handoffs, approvals, escalation, ticket or PR delivery and verification | From an agent run find the human decision that is outstanding. Revoke the approver's grant mid-run and show who can take over. |
| Governance and proof | Versioned data policies, custom classes, exceptions, expiry, control mapping, audit history, case and leadership exports | Reproduce what an approver knew at the time. A later correction changes today's view and leaves an attributed correction in the historical record. |
| Settings and operations | Connector scopes, local-store capabilities, ingestion health, notifications, identity, tenant administration, scanner budgets, release and model settings | An administrator can trace a missing region or denied read to every affected metric. Docs, diagnostics and downloads remain available from help and operations. |

**Metric contract.** The backend returns a metric identifier, tenant/project scope, unit, as-of revision, cohort filter, distinct key, numerator, denominator where meaningful, exclusions and source freshness. “Sensitive stores” counts distinct stores with current positive evidence. “Inspection coverage” uses eligible manifest versions as denominator and successfully inspected versions as numerator for a declared window. If a source supplies only bucket-level sampling, report the bucket sampling status and leave object-level coverage unavailable. “External access” counts confirmed in-scope grants to principals outside the declared trust boundary. Disclose unknown evaluations separately. “Verified repairs” counts cases whose mandatory obligations passed. “Reopened on restore” counts distinct cases reopened by a linked restore observation in the selected window. An empty eligible cohort displays “No eligible assets.” An unavailable manifest displays “Coverage unavailable.” Both survive CSV export.

**Release rehearsal.** A security analyst follows a saved board to a payroll version, a data owner sees the protected settlement role, and an auditor reconstructs the approval after a delayed restore. Use fixtures for fully known, partially observed, revoked, loading, offline and zero-eligible states. Compare API cohort membership, card, queue and exported row identifiers at the same revision. Test tenant isolation in totals as well as rows, keyboard-only completion, focus restoration, narrow layouts and stale bookmarks. Measure wrong closure decisions, ability to explain a missing count, completion time and assistance needed. No customer usability results or screen-performance measurements are available yet.

### 9. Enterprise architecture and assurance

The design partner owns the data plane, identity provider, encryption keys, cloud reader identities and deployment executor. Begin with a customer-hosted service inside one trust boundary. An optional vendor management plane may distribute signed software and public rule bundles. Model every outbound field and allow the customer to export a minimized support bundle manually. Reuse the local agent for a single-operator evaluation; establish separate shared-service operational guarantees.

| Engineering track | Implementation and integration contract | Release evidence and accountable role |
|---|---|---|
| Identity and isolation | Federate with OIDC/SAML and customer MFA. Map scoped roles for viewer, analyst, custodian, approver, auditor and administrator. Carry tenant, project and purpose through API, queue, cache, retrieval, export and object-store keys. Use short-lived service identities. | Platform and security leads demonstrate cross-tenant negative tests, revocation during a queued job, separation of requester/approver and export access after offboarding. |
| Shared state | Transactional store for cases, facts, obligations, answers, approvals and receipts. Immutable revisions, optimistic concurrency, transactional outbox, replayable consumers, tenant quotas and per-source retention. Version event/schema contracts and test migration from an existing desktop workspace. | Backend lead restores a backup into a clean environment, replays duplicate and out-of-order events, and proves a half-written approval cannot be reported as accepted. |
| Evidence semantics | Distinguish configured access, modeled access, observed use and owner intent. Record source, observation time, ingest time, quality, freshness, version, dependency set and resource incarnation. Access-point, org-policy or KMS constraints outside the supported fragment yield unknown. | Data lead produces a fixture for each supported and unsupported condition, conflicts, omitted logs, replacements and reversed changes. |
| Integration | Read-only AWS posture source, separately scoped runtime queue, signed external evidence, catalog and IdP; one ticketing and one CI/CD integration. Verify inbound source and replay protections. Export an exact plan with customer-controlled execution and signed deployment correlation. | Integrations lead shows that ticket close, PR merge, reported deployment, observed compliance and attributable verified closure are distinct events. |
| Private retrieval | Separate version-pinned public knowledge from customer evidence. Apply tenant and role filters before search; check them again on returned references. Document source rights and deletion. Store minimized typed facts, handle untrusted imported text and isolate parsers. | ML/data lead demonstrates revoked-source propagation, offline operation and zero cross-project evidence in negative fixtures. |
| Deployment and recovery | Signed containers/installer, SBOM, pinned dependency and model hashes, private registry mirror, offline verifier, staged updates, rollback and documented egress. Exercise backup, key rotation, revocation, retention, deletion and clean uninstall. | Release lead supplies reproducible build evidence, customer restore drill, named on-call ownership, incident process and an independently verifiable export. |
| Monitoring and support | Observe capacity, queue lag, oldest unresolved obligation, scan freshness, error classes, decision latency, source spend and verifier disagreement. Keep secrets and raw identifiers out of labels and support bundles. | SRE lead measures normal load, 10× burst, partial-region outage and recovery using buyer-approved volumes, budgets, RPO and RTO. |
| Procurement | Offer threat model, data-flow diagram, connector permission manifest, retention/deletion schedule, subprocessors, data residency options, vulnerability response, licensing and support terms. Map evidence to buyer control IDs. | Security, privacy and procurement owners acknowledge open exceptions, audit portability and end-of-evaluation deletion procedure. Certification claims require independent assurance. |

**Operator API skeleton.** In the shared service namespace, create a case from a scoped source revision; post a signed obligation or a candidate; request the next permissible question; accept a signed answer; freeze a decision revision; accept a customer deployment receipt; request independent verification; export the case bundle. Every mutation takes an idempotency key and an expected revision. Repeat delivery returns the original outcome. Conflicting writes return a conflict plus the changed dependencies. Missing authority returns a scoped denial. Expired answers remain historical evidence and cannot authorize transitions.

**Failure exercises.** Terminate the coordinator between committing a question and dispatching it. Rotate the key after answering but before approval. Replace a bucket under the same name. Apply a second change during the approval window. Delay an alert until after a rollback. Revoke a user's group while their export is queued. Restore a database whose audit head is older than the independently held checkpoint. Make a legal hold conflict with a deletion request. Each case needs an observable state, an owner, a recovery procedure and a replay test.

### Dossier 6. Commercial and enterprise readiness

Confirm which organization and business unit the mentor can sponsor, who owns the AWS scope, and who can approve evaluation. Ask for one sensitive-data workflow that currently costs the team time, one data owner, one cloud security owner, and the evidence required for adoption.

| Gate | Evidence required |
|---|---|
| Lab | Repeatable fixtures, labelled outcomes, negative tests, and a complete demo. |
| Authorized company staging | Evaluation terms, signed package, least-privilege role review, approved data sources, data-flow and retention map, and a clear support contact. |
| Bounded pilot | Scoped company identity, authenticated approvals, operational ownership, tested upgrade and restore, coverage and availability measurements, approved data deletion and offboarding. |
| Wider rollout | Sponsor-approved results, agreed service scope and support, scale and recovery evidence, and a change and incident response process the organization can own. |

Commercial hardening should progress alongside DSPM. Resolve evaluation and redistribution rights, sign releases, publish an SBOM, scan dependencies and secrets, test upgrade and rollback, and maintain vulnerability reporting and support. For a shared installation, enforce environment, account, and reviewer permissions at API and storage boundaries. The public showcase should continue using synthetic data.

Sources: [ARGUS known issues](https://github.com/Open-Sauced-CODE/ARGUS/blob/052da143093f547e1f7dba57dca0ecf3b96c84f8/docs/engineering/KNOWN_ISSUES.md) · [NIST Secure Software Development Framework](https://csrc.nist.gov/pubs/sp/800/218/final)

[Return to the delivery sequence](#delivery-sequence) · [Field guide index](#field-guide-index)

---

## Competitive evaluation

E00, E11 and E12 · Earlier recording observations, market hypotheses and measurable comparison rules.

### 3. What the Wiz recording demonstrates

The supplied recording runs 8 minutes 57 seconds. The following are observations from sampled frames. Product scope and general availability are separate questions and are tied to public sources below. Supplied Wiz Cloud recording (supplied reference)

| Time in recording | Interaction visible | Design implication for ARGUS |
|---|---|---|
| 1:49 | Provider connection choices in a setup workflow | Show connector scope, required reads, missing permissions and last successful collection before asking a team to trust a dashboard count. |
| 2:34 | Resource inventory combines filters, summary distributions and a result list | Let an analyst move from a portfolio count to the exact matching assets. Keep the denominator and active scope visible. |
| 3:19 | An AI asset has deployment and relationship context | Show workload, identity, key, data store and responsible team in one investigation. Make each connection traceable to evidence. |
| 4:04–4:48 | A finding opens with context, a recommendation and expandable investigation evidence | Put the reason for action, confidence limits and the next decision above the fold. Indicate when a claim comes from a model, a provider observation or an owner. |
| 5:33 | A side panel visualizes a path across several resources | Open graph context without losing the case. Provide a keyboard-accessible equivalent list of relationships. |
| 6:18 | A conditional workflow branches into a PR or a Jira issue | Show the destination, approver and blocking condition before export. Track external execution separately from receipt and verification. |
| 7:03–8:32 | Investigation history, security posture and project-level reporting appear at different levels | Give operators a case timeline and give leaders trends derived from the same cases, scoped and reproducible. |

#### Turn the recording into an ARGUS acceptance walkthrough

Run the walkthrough on one synthetic service with two assets, one long-lived owner obligation and one alert. Keep one case ID through the following interactions. Product scope includes the underlying workflow shown on screen. Independent ARGUS screens use the existing visual language.

| Demo interaction | What ARGUS must do behind the screen | Proof of completion |
|---|---|---|
| Connect and inspect inventory | Validate a local profile, show source freshness, apply project and owner filters on the server, drill from a count to matching rows. | A denied read changes the denominator and remains visible after refresh. |
| Explore an application and its dependencies | Join workload, identity, key, bucket and repository revision. Label each edge as configured, observed or owner-attested, with an expiry. | Opening the graph preserves the case, filters and a keyboard-accessible evidence list. |
| Open an issue and investigate | Expand cited observations and alternatives. Import authorized validation evidence; use policy evaluation and benign synthetic service checks for local validation. | Replacing a source revision changes the case history and invalidates affected conclusions. |
| Review a recommendation | Display the exact plan, who must approve, protected traffic and the facts that could change the recommendation. | A reviewer can select an alternative or defer an unsupported edit. |
| Branch into a PR or ticket | A typed change with a verified repository mapping can enter the PR path. Missing source mapping or uncertain intent routes to an owner ticket. | Retries produce one external item; PR merge and ticket closure each leave independent verification pending. |
| Investigate a runtime signal | Combine firewall verdict, service identity, scoped data-access evidence and a timeline. Show elapsed event delay and missing feeds. | The analyst can distinguish a blocked request, a successful request and an unresolved incident. |
| Report progress by project | Saved views aggregate the same cases used by the operator. Link every metric to its cohort, sensor coverage and snapshot time. | The incident commander and the auditor can reproduce the same count with their respective permissions. |

### 4. Competitive capability and investment map

Scope is the publicly documented product families and buyer workflows. Feature availability varies with plan, connector, region and deployment. **Extend** means build on reported ARGUS capability. **Integrate** means ingest a customer's source and preserve its coverage. **Defer** means require separate evidence of buyer demand. A missing entry in the checkout is an item to reconcile with the implemented release.

| Capability buyers can see in Wiz | ARGUS investment decision | Demonstration that earns the investment |
|---|---|---|
| Cloud inventory and graph across providers, workloads, data, identities and code | Extend identity, ownership and investigation within the existing AWS footprint. Use a separate compatibility profile for the local object store. Maintain connector capability manifests. | Search by service or owner across accounts, explain duplicate resolution, show unobserved regions and exactly which relationships were inferred. [Wiz Cloud](https://www.wiz.io/platform/wiz-cloud) |
| CSPM, control frameworks, custom controls, dashboards and posture trends | Extend controls into owner-specific obligations. Version evidence mappings and applicability exceptions. | An auditor reconstructs an exported control result after the underlying policy has changed. [Wiz platform](https://www.wiz.io/platform) |
| Vulnerability management, workload scanning and correlated risk | Integrate package, image digest, reachability and vendor finding sources. Defer building a competing vulnerability database. | A patched base image closes only the affected deployment after digest reconciliation. [Wiz Cloud](https://www.wiz.io/platform/wiz-cloud) |
| Identity entitlements and excessive access | Build effective-access explanations for a declared subset of S3, IAM and KMS semantics. Carry boundaries, explicit denies, conditions and unsupported evaluations. | Owner can distinguish permitted access, observed use and required business behavior for the same principal. [Wiz DSPM](https://www.wiz.io/solutions/dspm) |
| Sensitive-data discovery, custom classifiers, governance and geographic context | Integrate classifications from the customer's discovery system. Extend copy lineage, holds, confidence, sampled scope and protected access. | A sensitive source and a retained copy have separate owners, evidence and disposition decisions. [Wiz DSPM](https://www.wiz.io/solutions/dspm) |
| Code-to-cloud lineage, repository scanning, IaC, CI/CD and developer fixes | Extend Terraform-to-resource mapping. Integrate source-control ownership, artifacts and deployment attestations. Defer general-purpose code scanning. | Two releases from one repository map to distinct production resources and change approvals. [Wiz Code](https://www.wiz.io/platform/wiz-code) |
| Kubernetes, containers, registries and workload runtime | Integrate inventory and existing runtime observations, beginning with workloads whose identities reach sensitive stores. Expand image and admission coverage only with an owner. | Trace a workload identity to a bucket and explain whether the path is inferred, configured or observed. [Wiz Cloud](https://www.wiz.io/platform/wiz-cloud) · [Wiz Defend](https://www.wiz.io/platform/wiz-defend) |
| Detection and response, runtime sensors, threat investigation and response orchestration | Extend advisory events with freshness, revision, deduplication and analyst handoff. Keep customer-owned response. | Replay duplicate and delayed alerts during an outage. Reopen the right case and preserve the original event time. [Wiz Defend](https://www.wiz.io/platform/wiz-defend) |
| External exposure management and prioritized paths | Ingest validated exposure observations from authorized customer tools. Compare proposed defensive fixes using the policy model. | Distinguish a public configuration, a potentially reachable path and a confirmed customer observation. [Wiz exposure management](https://www.wiz.io/blog/exposure-management-dashboard) |
| AI asset inventory, application posture, models, agents and runtime protections | Extend resource types to service identity, agent, tool, retrieval index, model endpoint and data store. Start with access governance. | Detect a revoked data-owner grant whose effect can still persist in an index. Show retention, deletion evidence and unsupported stores. [Wiz AI application security](https://www.wiz.io/platform/secure-ai-apps) |
| Specialist agents, issue verdicts, code fixes and workflows | Compare a deterministic reviewer, one local assistant and specialist workers on identical cases. Build deterministic authority and independent verification. | A malformed agent recommendation cannot grant permissions, suppress missing evidence or close a finding. [Wiz agents](https://www.wiz.io/blog/introducing-wiz-agents) · [Green Agent](https://www.wiz.io/blog/wiz-green-agent-generally-available) |
| Team projects, ticketing, reporting and integration ecosystem | Implement project/tenant scoping, saved views, Jira or ServiceNow, GitHub or GitLab, SIEM export and offline audit first. Let design partners choose the first pair. | Revoking a user also revokes queued exports. Reopening a ticket keeps an independently verified resource outcome visible. [Wiz integrations](https://www.wiz.io/integrations) |

#### Wiz capabilities that change an operator's decision

The recording establishes the seven interactions in §3. The details below come from additional public product documentation reviewed on 11 December 2026. Each row identifies a decision an ARGUS operator needs to make on the existing footprint. Product announcements establish what Wiz describes. A buyer comparison still requires the relevant edition, permissions and configuration.

| Documented Wiz workflow | Increment to build in ARGUS | Demonstration and release priority |
|---|---|---|
| Workflows combines a template catalog, agent results, conditions, approvals and integration actions. The launch article describes public preview. A subsequent announcement describes general availability. [Workflows catalog](https://www.wiz.io/blog/introducing-wiz-workflows) · [Availability update](https://www.wiz.io/blog/wiz-at-black-hat-2026) | Let a SOC lead author “when an exposure is found, investigate, ask its owner if needed, then route a repair.” Give the operator an inspectable version and a step-by-step run history. | **First release.** Publish version 2 while a version 1 run waits for an owner. Both reviewers can reproduce the branch their version took. See §8. |
| Wiz describes Blue Agent investigations across runtime, identity and cloud events, Green Agent remediation plans and Red Agent validation. It also supports importing externally reported assessment findings. [Specialist agents](https://www.wiz.io/blog/introducing-wiz-agents) · [External findings](https://www.wiz.io/blog/pen-test-findings) | Accept an existing assessment as scoped evidence with reporter, affected revision, observation date and expiry. Investigation workers compare it with current evidence. Preserve a dispute or failed asset match for the analyst. | **First release.** Import the same signed report twice, then replace the resource under the same name. Show a single historical report and a new asset whose current status is unresolved. |
| The Code-to-Cloud Agent traces dynamically configured IaC pipelines and passes the result to Green Agent. Green offers immediate containment, compensating mitigation, source fixes and longer-term hardening. [Pipeline tracing](https://www.wiz.io/blog/closing-the-cloud-security-loop-from-detection-to-prevention) · [Remediation plans](https://www.wiz.io/blog/wiz-green-agent-generally-available) | Resolve the deployed Terraform workspace, module address, repository and commit from a scoped deployment receipt. Put a temporary containment and a permanent source repair under one case, each with its own owner, expiry and verification. | **First release.** The same module provisions test and production buckets. An ambiguous receipt leads to owner review. A verified temporary measure leaves the permanent repair open. |
| Service Catalog ties security issues to services. Wiz's own security team reports inconsistent tags and overlap between the people paged and the people accountable for fixes. [Wiz engineering account](https://www.wiz.io/blog/reducing-risk-through-service-ownership) | Keep the accountable owner, on-call responder and data approver as distinct roles on a versioned service record. Show provenance for directory, repository and owner-confirmed assignments. Send conflicts to a named steward. | **First release.** The on-call engineer acknowledges a page. The workflow still waits for the authorized data approver. An org transfer removes the former approver from pending requests. |
| Audit History shows resource configuration differences over time and exports point-in-time evidence. The announcement calls out separate preview status for vulnerability-finding history. [Audit History](https://www.wiz.io/blog/introducing-audit-history) | Give the investigator two views of a case, “as known when approved” and “as reconstructed now.” Diff the effective policy and its source revisions. Attribute an actor only when an audit event identifies one. | **First release.** A late event changes the reconstruction of yesterday's incident. The original approval view remains reproducible. A missing collection interval appears as a gap between observations. |
| Cloud Remediation and Response documents customer-side execution, inspectable action versions, permission changes, run history and revert support for eligible actions. [Remediation and Response](https://www.wiz.io/blog/wiz-cloud-remediation-and-response-generally-available) | Give the change board an action manifest showing version, exact permissions, affected service, before-state, expiry and recovery owner. Show the difference when an action needs a broader permission. | **Local enforcement milestone.** Simulate a version change between approval and dispatch. The old approval cannot execute the new version. Preserve a partial execution for recovery. |
| Cloud Guardrails was announced in public preview with historical impact simulation and native prevention. Wiz Boards can track recurrence and code mapping coverage. [Guardrails and Boards](https://www.wiz.io/blog/closing-the-cloud-security-loop-from-detection-to-prevention) | After repeated exposure, offer a candidate preventive policy. Replay supported historical changes and intended operations. Show would-block, would-allow and unknown separately, including the affected services. Give the owner a recurrence view with a fixed case cohort. | **After source tracing.** A candidate would block a required recovery job. The simulator identifies the collision and routes it to the owner. A gap in historical activity prevents a claim of safe coverage. Keep deployment customer-controlled. |
| Wiz MCP exposes graph context, agent results and reusable skills to other assistants. [Wiz MCP](https://www.wiz.io/blog/introducing-wiz-mcp) | Where a design partner already uses an assistant, expose read-only case summary, permitted evidence citations and current run status through the same authorization layer as the dashboard. Start with one client and three typed reads. | **Demand-gated.** Revoke a project grant while the client is open. The next read and citation dereference must both fail. No external client is needed for the first demo. |

**Application context for the firewall workflow.** Wiz ADR pairs a runtime detection with application call-stack and process context. For the first ARGUS integration, consume a customer's existing minimized application trace when available. Join by service instance, deployed revision, time and a trustworthy request correlation ID. Return route template, operation and outcome to the investigator. Exclude request bodies and user-supplied headers from the evidence sent to the model. In the lab, send two benign requests through the same gateway to different operations in the same service. A verified trace distinguishes them. Remove the trace and the application-specific verdict must revert to unknown. This builds directly on the two-path test in §13. [Wiz Application Detection and Response](https://www.wiz.io/blog/introducing-wiz-adr)

#### Where Wiz acknowledges trade-offs and where customers report friction

| Evidence and its strength | Product decision | How to test the distinction |
|---|---|---|
| Wiz explains that its workload scan can run regionally or customer-hosted and describes results flowing to the central tenant. It also documents the difference between snapshot-based disk analysis and real-time monitoring. These are architecture choices; a customer's edition and configuration matter. [Scanner architecture](https://www.wiz.io/blog/the-wiz-approach-to-agentless-scanning) · [Agentless scanning](https://www.wiz.io/academy/cloud-security/agentless-scanning) | Offer a defined deployment profile in which raw evidence, model inference, case state and verification stay inside the buyer's boundary. Show exactly which metadata leaves on ticket export. | Disable egress, revoke one source permission, inspect traffic and exported fields; repeat with the customer's licensed incumbent configuration. |
| Wiz describes the effort required to establish urgency, ownership and a safe fix and sells Green Agent to address it. This confirms direct competition on the workflow. [Green Agent](https://www.wiz.io/blog/wiz-green-agent-generally-available) | Compete on decisions involving two independent custodians with incompatible disclosure permissions. | Time the security team and the app owner separately; count handoffs and permission expansions. |
| G2 reviewers praise the inventory and dashboard. Some request better filtering, deduplication and customization of reporting and workflows. Reviews are self-selected and edition-dependent. [Wiz reviews](https://www.g2.com/products/wiz-wiz/reviews) | Group repeated findings by shared corrective action, retain individual obligations and expose role-specific saved reports. | Ask reviewers to resolve five repeated alerts and then reproduce an executive summary from its underlying cases. |

#### Who else can win the deal

Microsoft Defender for Cloud already assigns remediation owners and deadlines with governance rules and offers attack-path analysis. A Microsoft-centric buyer may prefer existing entitlements and operational integration. Cortex Cloud combines application, cloud and security operations. Orca offers agentless workload and posture coverage and acquired Opus for remediation orchestration. Tamnoon explicitly discusses dependency analysis, dry runs and business-aware review. AWS IAM Access Analyzer already compares policies and checks prohibited access. Evaluate ARGUS against these buying alternatives and the customer's current change board, including the option to purchase nothing. [Microsoft governance](https://learn.microsoft.com/azure/defender-for-cloud/governance-rules) · [Cortex Cloud](https://www.paloaltonetworks.com/cortex/cloud) · [Orca and Opus](https://orca.security/resources/press-releases/orca-security-acquires-opus-ai-cloud-remediation/) · [Tamnoon remediation analysis](https://resources.tamnoon.io/blog/automated-remediation-breaks-production-managing-playbook-risk-in-complex-enviro) · [AWS policy checks](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-analyzer-checks-validating-policies.html)

### 5. Which market gap is worth pursuing?

A Dazz-commissioned CSA survey of 2,037 IT and security respondents, collected in December 2023, found 63% considered duplicate alerts a moderate or significant challenge and 61% used three to six detection tools. This supports investigating the cost of coordinating remediation. It does not measure demand for the specific protocol proposed here. A newer vendor release and a fast-moving feature market make fresh interviews essential. [CSA survey and methodology](https://cloudsecurityalliance.org/artifacts/the-state-of-security-remediation-survey-report)

| Candidate | Buyer and reason to pay | Main substitute | Decision |
|---|---|---|---|
| Portfolio dashboard and general cloud copilot | CISO wants one view and faster triage | Current CNAPP plus its copilot | Build the workflow surface. Weak independent market entry. |
| Dormant sensitive copies and savings | FinOps and data governance share a cost/retention problem | Native cost recommendations, catalog and backup tooling | Add after ownership and hold evidence work. Joint budget ownership complicates the first sale. |
| AI agent data-access and revocation assurance | AI platform owner must explain model/tool access to restricted sources and derived indexes | AI security products, data catalogs, app-level access tests | Strong second use case. Retained embeddings, caching and deletion attestations introduce distinct semantics. |
| Cross-team approval under restricted evidence access | Cloud security lead and change board repeatedly gather evidence from application, platform and data owners | Existing CNAPP remediation plus manual owner attestations and policy simulation | **Lead candidate.** It uses the existing ARGUS investment, has a concrete manual comparator and can be tested offline. |

**Design-partner discovery, weeks 1–2.** Recruit 12 interviews across at least four organizations, including cloud security, platform/SRE, data ownership and risk or procurement. Ask each participant to reconstruct the last sensitive-access change they delayed or rejected. Record who needed what fact, which evidence could leave its account, what went stale, how they tested continuity, who could approve and how much time each person spent. Request a redacted ticket timeline, an access matrix or a synthetic reconstruction. Separate independent organizations from participants at the same organization.

**Proposed decision rule.** Continue if at least three organizations independently describe the same evidence-sharing obstacle, two supply replayable cases and one budget owner identifies an evaluation and purchase path. Stop or reposition if an existing licensed workflow completes these cases with acceptable effort, the actual problem is missing ownership rather than data boundaries, or compliance forbids even predicate-level exchange. In the ownership-only segment, test an integration and owner-routing product before investing in a solver.

**Commercial shape.** Offer a time-boxed evaluation for one business unit, one change family and a fixed support envelope. Quote annual software, customer infrastructure, optional inference, onboarding and support separately. Test pricing by protected service or scoped account with purchasing teams. Avoid recommendations-per-alert pricing that rewards duplicate findings. Calculate annual value from observed case frequency × engineer time saved × customer-provided loaded rate, less operating cost. Report prevented downtime only where the customer can substantiate it. Expansion follows repeat use by a second team and successful offboarding of the first evaluation tenant.

### 11. How to decide whether ARGUS is better

Use three comparisons: the sponsor's real manual/native process, a carefully configured incumbent including its available remediation workflows, and the previous ARGUS release. A fourth engineering comparator uses the same ARGUS model with exhaustive evidence gathering. Keep resource scope, case mix, sensor coverage, authentication, protected application checks, time window and engineer-hour budget comparable. Disclose material differences in product editions, operator training or sensor access. Keep setup effort visible. Counterbalance case order and blind the outcome reviewer where feasible.

| Proposed metric | Denominator or exact calculation | Initial decision threshold to negotiate |
|---|---|---|
| Unsafe closure | Cases marked verified despite an oracle failure, missing mandatory evidence or failed protected operation / all verified cases; also report absolute count | Zero on preregistered critical fixtures. One failure stops that control family. Report an upper confidence bound. |
| Useful resolution | Independently verified eligible cases / all eligible cases, including abstentions, rejected proposals and unresolved cases | Match the competent baseline's useful coverage. Abstaining on everything fails. |
| Analyst and owner effort | Total hands-on minutes across all participants / verified case, plus elapsed p50/p95 time including owner wait | Target at least 25% fewer hands-on minutes than the better of the deployed incumbent and manual process at equal safety. |
| Cross-boundary disclosure | Predeclared sensitive field categories and distinct predicate answers released per verified case, separately by recipient, plus read count and permission expansions | Target at least 30% fewer released sensitive categories or answers on the preregistered measure. Report repeat-query inference risk and no increases in raw-secret exposure. |
| Selective revalidation | Reads and elapsed time after relevant and irrelevant drift; compare resulting decision with full recomputation | Full decision agreement on the supported fragment and a measurable reduction on sparse drift. Report worst case and solver timeouts. |
| Business continuity | Protected operations verified / required operations, plus failure counts for recovery and rare scheduled jobs | Every mandatory operation passes within its declared scope. Record jobs whose operating window has not yet occurred as unresolved. |
| Operational economics | Compute, storage, provider calls, ticketing, model inference and staff cost per 1,000 assets and per verified closure | Within the sponsor's agreed envelope under normal load and burst. Require written quotes before claiming a price advantage. |

Start with six scenario families: intended public site, unapproved external read, permitted monthly decrypt, retained snapshot under hold, resource replacement and delayed evidence after drift. Cross them with complete/partial/stale/contradictory observations. Add independent case families throughout development and seal a held-out set before optimization. Cluster by organization or originating module when estimating uncertainty. As a rough illustration only, zero failures in 100 **independent** trials still admits an approximately 3% upper one-sided 95% failure bound. Replayed variants from one source are correlated. A lab success cannot establish production safety at enterprise scale.

**Stop or pivot triggers.** If duplicate triage drives most of the apparent gain, sell the workflow improvement on its own merits and drop the novelty claim. If the solver loses to a fixed checklist on cost and effort, ship the checklist. If buyers reject cross-custodian attestations, test signing and verification entirely inside one business unit. If the incumbent performs comparably and buyers will not fund an overlay, stop the commercial rollout. If cross-team disclosure is the differentiator but compute adds little, keep the system deterministic and spend the next engineering cycle on integration and adoption.

### Dossier 7. Pilot evaluation and competitive benchmark

Use the same authorized resources, evidence windows, permissions where comparable, and labelled cases for ARGUS and the incumbent workflow. Capture any scope differences. Include an intentionally public asset, a protected recovery copy, a partially classified bucket, a stale signal, and an approved change that fails its verification check.

| Metric | Measurement |
|---|---|
| Inventory and classification coverage | Resources discovered, checked, and classified as separate denominators. Record gaps and staleness. |
| Classification and exposure accuracy | Use labelled samples and owner confirmation. Track disagreement and unresolved evidence. |
| Time to a reviewed decision | Measure active engineer time from finding to approved or rejected action. |
| Verified closures per engineer-hour | Count only fixes backed by fresh, complete verification evidence. Compare with severity-first triage and the incumbent. |
| Operational cost and safety | Track onboarding time, AWS charges, evidence retained, support effort, unintended changes, and recovery behavior. |

Set measurable acceptance targets with the sponsor before evaluating. Report failures and unresolved cases alongside successes.

### Appendix A. Capability backlog for a broader platform

Use this register when an enterprise RFP asks for breadth beyond the initial change review. Product owns a versioned coverage sheet per edition and connector. Each row must name the data source, permission, last successful read, verification method, unsupported cases, marginal cost and support owner. Reconfirm vendor packaging in the buyer's evaluation. The public pages describe more capabilities than the supplied nine-minute recording demonstrates. [Wiz Code](https://www.wiz.io/platform/wiz-code) · [Wiz Cloud](https://www.wiz.io/platform/wiz-cloud) · [Wiz Defend](https://www.wiz.io/platform/wiz-defend) · [Wiz exposure management](https://www.wiz.io/blog/exposure-management-dashboard)

| Buyer checklist | First support path in ARGUS | Expansion trigger and proof |
|---|---|---|
| SAST, SCA, SBOM and third-party DAST results | Import normalized source findings and component inventories keyed by repository, build and artifact digest. | Add direct integrations when two customers use the same scanner. Show which deployed artifacts actually inherited the affected component. |
| Secrets, malware and sensitive data in code | Consume provider classifications and opaque evidence references; permit restricted local investigation. | A revoked secret or removed source file leaves previous built artifacts open until independently checked. |
| IaC, Kubernetes manifests, CI/CD and VCS posture | Extend typed Terraform changes first. Ingest CI identity, review rule, build provenance and deployment revision. | Add another IaC language only with a compiler, verifier, rollback properties and regression fixtures. |
| Application security posture management | Deduplicate upstream findings, map to services/releases and carry through original evidence IDs. | A buyer reconciles dashboard totals with both upstream systems, including exclusions and superseded records. |
| Runtime workload protection and incident response | Ingest customer endpoint, container or cloud telemetry. Show sensor, time window, asset match, coverage and expiry. | Compare against a customer's instrumented workload; record missing nodes and event classes. Evaluate a sensor partnership before funding a new runtime sensor. |
| AI-assisted defensive prioritization | Wiz describes Red for validation, Blue for investigation and Green for resolution. For ARGUS, ingest existing authorized validation evidence, build the investigation timeline and test the repair-review path. | The analyst can distinguish an observed event from a model interpretation and can reopen a case after contradictory evidence. [Wiz agents](https://www.wiz.io/blog/introducing-wiz-agents) |
| AI inventory and supply chain | Record which application uses which model, tools, indexes and service principals; distinguish declared topology from observed calls. | Removing a service grant triggers scoped review of cached and derived data. Demonstrate which copies can be verified as deleted. |
| Cloud permissions, data access and entitlement governance | Track direct and inherited access, purpose, custodian and approved lifetime. Join configured privileges to observed use without treating a short observation window as abandonment. | Reconcile an intentional dormant recovery identity, a retained backup and an excessive external grant against owner labels. |
| Vulnerability remediation and hardened artifacts | Import remediation and provenance from the customer's base-image pipeline. | Verify that the production workload uses the corrected digest and that critical service checks passed after rollout. |
| SaaS, private cloud, multiple public clouds and policy reporting | Publish separate discover/classify/access/verify coverage by connector. Map equivalent business obligations only where semantics are supported. | Current AWS and local lab profiles publish tested capability limits. Additional public clouds remain outside this release scope. |
| Reporting and workflow ecosystem | Scoped reporting API and exports first; add ticket, chat and CI adapters through signed, versioned contracts. | A replayed notification, deleted project and renamed owner have traceable, correctly scoped results. |

### Appendix B. Smallest experiment that could disprove the central idea

Use a synthetic four-state fixture. The central reviewer knows both plans remove the unsupported partner grant under the modeled bucket policy. It does not know whether the **required settlement read** will survive on each route. Let K mean the consumer's key policy admits the protected test reader under candidate A. Let T mean the replacement route's trust condition admits the same reader under candidate B. In this fixture all other necessary predicates are fixed and verified. In a real case, compile every applicable predicate or mark the case unresolved.

| Hidden state | K | T | A preserves the read | B preserves the read |
|---|---|---|---|---|
| 1 | yes | yes | yes | yes |
| 2 | yes | no | yes | no |
| 3 | no | yes | no | yes |
| 4 | no | no | no | no |

Assume both fixes meet the same protection objective, A is preferred when both qualify, and the key owner allows a one-bit K answer for the exact case. Ask K first. If yes, A is admissible in both remaining states; stop without asking T. If no, ask T. If T is unknown, retain states 3 and 4 and abstain. With equally frequent states **for illustration only**, the adaptive procedure averages 1.5 answered questions per case versus 2 for the fixed checklist. Its worst case still requires 2. If K is expensive or rarely true, different ordering or a fixed checklist may win. Exact optimum depends on the cost model and on whether questions can be asked concurrently. Record disclosure, total work and wall-clock time separately.

Give the verifier an answer bound to K and the current key-grant revision. Change a property outside its declared dependencies and compare incremental verification against full recomputation. Then rotate the relevant key grant; the old K answer must no longer support A. Finally introduce an unmodeled organization-level deny. The correct response is to widen the support set or abstain. If the checker accepts even one unsafe closure in this last case, halt the experiment and repair the semantics before measuring savings.

The table also supplies a challenging baseline: a competent human can implement the same decision tree in a few lines. The research case depends on automatic synthesis continuing to save effort as candidates, custodians, disclosure policies and version churn grow. Sweep 2–20 candidates, 2–10 custodians, correlated answers, unequal response times and changing permissions; compare with a hand-tuned decision tree and full recomputation. Include the hours spent authoring and maintaining predicates. Report the operating region where the simpler system wins.

### Appendix C. What the research establishes

Research cutoff was 11 December 2026. Evidence included the linked ARGUS files, supplied plans, 12 visual samples from the supplied recording, official product and model documentation, a commissioned survey, user reviews, public patent publications and technical literature. This revision also draws on published enterprise engineering accounts, upstream storage and emulator documentation, and firewall event and enforcement documentation. The selected local test run is scoped in §2. Vendor material establishes a documented offering; customer reviews suggest interview questions; patents and papers establish related technical disclosures. No live customer tenant, licensed side-by-side bake-off, independent model benchmark, buyer interview or jurisdiction-specific legal opinion was available for this plan.

For quarterly review, assign one owner to recheck dated product capabilities and editions, one to rerun sealed technical comparisons, and the IP cell to update citation and patent-family searches. Record discontinued or superseded capabilities alongside prior results. A competitive claim requires the actual edition, configuration, date, test population, coverage and measured result, all reproducible by the buyer.

[Return to the delivery sequence](#delivery-sequence) · [Field guide index](#field-guide-index)

---

## Ownership and completion

E00–E12 · Cross-reference to the earlier prototype gates and acceptance checklist. E00–E12 supersedes the week numbers and priority order below. Optional sensor, live pilot and research checkboxes apply only to their approved releases.

### 10. Delivery sequence and ownership

Proposed envelope for planning: one product/security lead, two backend or policy engineers, one cloud/platform engineer, one frontend/product designer, one QA/SRE engineer and fractional ML, privacy and IP support. The estimates assume access to the team's baseline and prepared synthetic cases. A smaller team should reduce concurrent tracks. Customer milestones begin only when a sponsor accepts scope.

| Gate and estimate | Work that closes the gate | Expected output and decision |
|---|---|---|
| **G0 · Weeks 1–2 · Product + release** | Reconcile build artifacts against §2; review two failed changes and two successful changes in each participating organization; collect rights-cleared synthetic substitutes. Capture the incumbent workflow by screen and by elapsed owner effort. | Provenance ledger, buyer discovery record, signed-off comparison protocol and baseline architecture. If the problem is infrequent or solvable inside incumbent configuration, revise the product hypothesis. |
| **G1 · Weeks 2–4 · Policy + QA** | Implement a bounded policy interpreter and independent exhaustive oracle. Model two accounts, a bucket, a KMS dependency, two sharing intents and three-valued answers. Establish a deterministic manual-checklist comparator. | A reviewer reproduces every oracle decision from fixtures. Publish supported semantics, counterexamples and all unknown cases internally. |
| **G2 · Weeks 4–6 · Backend + research** | Implement the cross-custodian selector, scoped challenges, signatures, budget accounting and dependency invalidation. Compare exhaustive, greedy, fixed checklist and full reread. Exercise unseen families and source denial. | Measured read/disclosure cost, correct decisions and recalculation effort with uncertainty. Fund productization and submit a private invention disclosure only if the technical gain survives the comparison. |
| **G3 · Weeks 5–9 · Design + integrations** | Build case detail, owner inbox, decision comparison and verification export. Implement a local source adapter, ticket adapter and customer-executor receipt. Instrument human effort. Run five moderated tasks and revise the workflow. | End-to-end two-owner synthetic demo, one verified case, one credible unresolved case, accessible interface and reproducible exported decision. |
| **G4 · Weeks 7–12 · Platform + security** | Build federated identity, isolation, job durability, key management, signed releases, monitoring, restore and deletion. Conduct independent security and privacy review. Parallelize offline model experiments after the sealed set is locked. | Procurement package, recovery report, isolation negatives and measured cost envelope. A failed isolation, unsafe closure or unverifiable package blocks release. |
| **G5 · First authorized customer cohort · Customer + SRE** | Scope one business unit, accounts, regions, permissions and spend ceiling. Begin in read-only shadow mode. Owners compare recommendations before any customer-executed change. Run a paired evaluation and a recovery drill. | Sponsor chooses paid continuation, extension with explicit gaps, or offboarding. This gate stays pending while the team has no authorized sandbox. |
| **G6 · After repeat use · Product council** | Select second use case from signed customer demand: snapshot retention, AI-agent access revocation or scoped firewall containment on the existing footprint. Add the evidence semantics, telemetry and independent checks required by that workflow. | A second team or account reproduces the benefit. Publish a capability matrix and the limits of the measured comparison. |

**First runnable demonstration.** Package a synthetic two-account fixture, both owner's local signers, a deterministic checklist, the candidate selector and an offline verification CLI. Display the same case three times. First, all required answers arrive. Next, the key owner denies a necessary read. Finally, change an unrelated lifecycle setting after approval and then change the relevant key grant. The unrelated change should preserve only the justified evidence; the relevant change must invalidate the dependent conclusion. Capture the inputs, decisions, signed answers, calls, elapsed time and audit outputs for blind replay.

### 17. Enterprise practices and the combined delivery backlog

Public engineering accounts establish examples of how particular teams work. They do not establish that those companies need ARGUS or endorse it. Build integrations around the job each practice performs, and ask design partners to demonstrate where their existing tools already do it well.

| Published practice | Where ARGUS could help the team | Evidence the buyer should demand |
|---|---|---|
| Netflix described ConsoleMe for self-service AWS permissions alongside RepoKid for reducing unused permissions and facilitating requests to restore them. [Netflix Engineering](https://netflixtechblog.com/consoleme-a-central-control-plane-for-aws-permissions-and-access-fd09afdd60a8) | Give the cloud identity team a protected-access check and an expiring owner exception before narrowing a grant needed by an infrequent job. | Replay a required monthly job and an obsolete grant. Measure correct preservation, privilege reduction and owner effort against the existing process. |
| Airbnb described isolated testing, staged evaluation, owner notification and rollback for dynamic configuration changes. [Airbnb Engineering](https://airbnb.tech/infrastructure/safeguarding-dynamic-configuration-changes-at-scale/) | Connect an ARGUS firewall or policy recommendation to an existing canary and service health check. | A broken canary stops rollout and creates an actionable recovery item. Measure verified recovery time and unintended disruption. |
| Cloudflare's resilience plan calls for controlled configuration rollout and removing circular dependencies from emergency access. [Cloudflare incident follow-up](https://blog.cloudflare.com/fail-small-resilience-plan) | Give the incident commander an independently usable recovery package, scope-limited temporary action and expiry worker. | Disconnect ARGUS and its primary identity dependency in an isolated rehearsal. Demonstrate that the authorized recovery operator can still restore the protected path. |
| Google describes applying SRE practices, meaningful alert thresholds and post-incident learning to cybersecurity. [Google Cloud](https://cloud.google.com/transform/how-google-does-it-applying-sre-to-cybersecurity?hl=en) | Attach user impact, service health, source coverage and an owner to each page. Export a reproducible incident timeline for postmortems. | Compare pages per actionable case, time to acknowledgement, operator minutes and completeness of the post-incident record. |

**What would earn trust.** The SOC can see the actual enforcement point and its verdict. The application owner can see which required service paths survived. The privacy owner can see which evidence crossed a boundary. The auditor can replay the signed decision offline. The buyer can take the exported case to a different tool and reproduce its scope and caveats. Test these tasks with different roles on the same incident, including an operator who cannot view sensitive data.

#### Implementation sequence within G0–G5

| Priority and owner | Dependencies and deliverable | Acceptance evidence |
|---|---|---|
| 1 · Platform and QA | Inventory the previously delivered build. Define provider profile, observation schema, event clocks, evidence lifecycle and notification status. Publish the source-to-claim matrix. | Run the existing tests; reproduce one finding, one missing read and one unresolved case in an isolated fixture. |
| 2 · Storage and cloud engineering | Build the S3-compatible adapter, isolated Boto3 client factory, endpoint restrictions and provider capability tests. Use local fixtures by default; exercise a real self-hosted build separately. | Account-free lab run with independently inspected bucket facts, zero external network calls and explicit unsupported controls. |
| 3 · Runtime and SRE | Implement durable event intake, stopped-server notifications, elapsed-time dormancy, maintenance windows, queue recovery and source-health reporting. | Duplicate, missed, reordered and delayed events pass the §16 timeline test. Fewer redundant calls than the periodic baseline at the same measured coverage. |
| 4 · Data/ML and security | Deliver exact retrieval, a small reviewed corpus, named citations and offline validation. Add optional hybrid search and local drafting after the baseline is scored. | Sealed retrieval evaluation, withdrawn source and cross-tenant denial tests, traceable answer and measured operator benefit. |
| 5 · SOC and frontend | Deliver investigation timeline, owner inbox, dependency graph, evidence drawer, PR/ticket branch, notification preferences and scoped saved views. | One analyst and one owner complete the §3 walkthrough with a benign runtime event and an intentionally missing source. |
| 6 · Networking and independent QA | Integrate one passive sensor and the two-path lab. Add R2 only after R0/R1, separate execution identity, drift checks, kill switch and tested recovery. | Actual measured enforcement and reversal on an isolated test path; label replay-only and host-only observations precisely. |
| 7 · Product and customer security | Run the two-custodian G1/G2 experiment across the same cases. Carry local results, operational measurements and explicit exceptions into the enterprise package. | Independent provenance, false-closure counts, protected-service results, cost per verified case, prospective sponsor decision. Live-company work remains pending. |

The §8 orchestration milestones share these deliverables. Priority 1 supplies case identity and the durable run model. Priorities 3 and 4 supply the investigation agent's evidence. Priority 5 ships the operator's template and run views. Priority 6 supplies independent observations for the firewall template. Priority 7 uses the same blinded cases to decide whether specialist agents justify their cost.

**Scope decision.** This increment pursues the recorded product workflows on the existing footprint. Additional public clouds, fleet expansion and a proprietary inline firewall engine are outside the proposed delivery sequence. First reuse the customer's enforcement and monitoring tools and prove that ARGUS makes a better decision with them.

### Dossier 8. Delivery order and ownership

1. **Shared evidence and permissions.** Establish stable identity, coverage, fixture replay, least-privilege onboarding, and migration tests.
2. **S3 DSPM end to end.** Inventory → classification → access explanation → reviewed change → independently verified outcome.
3. **Phase A and Phase B.** Deliver dormant asset and copy review, plus runtime reprioritization. Parallelize the tracks once the evidence contract is stable.
4. **Enterprise pilot hardening.** Involve security, data, platform, and compliance owners. Validate delivery, scope, upgrades, recovery, and support.
5. **Expand after pilot evidence.** Add customer-selected stores, integrations, and optional enforcement with separate acceptance gates.

| Team track | First ownership |
|---|---|
| Backend and graph | Identity and evidence contracts, S3 and Macie adapters, access analysis, and result verification. |
| Cloud and security | Role templates, AWS source setup, release signing, runtime delivery and recovery, and sponsor security review. |
| Product and evaluation | Data inventory and evidence UI, owner review, labelled evaluation, competitive benchmarking, and pilot handoff. |

#### AWS skill coverage and architecture decisions

The roadmap incorporates the installed AWS guidance for IAM, sign-in, SDKs, security, authentication, storage, databases, billing, AI/ML, networking, compute, containers, messaging, serverless, observability, CloudWatch setup, CloudFormation, CDK, deployment, AWS Blocks, Launch with AWS, and Bedrock. The proposed initial stack uses the existing Python scanner and CloudFormation onboarding, AWS read-only evidence sources, and customer-controlled runtime delivery. Additional application frameworks, client AWS SDKs, and hosted inference can be evaluated when a customer requirement warrants them.

**Sponsor demo:** ARGUS discovers a sensitive store and a forgotten copy, explains who can reach them, shows why a fresh change moves a fix ahead of another, and independently verifies which issue closed after the owner approved and deployed the change.

### 12. Completion checklist

- [ ] Release lead identifies the exact prior build, evidence, supported controls and known coverage limits.
- [ ] Product lead secures repeatable buyer cases and a named economic buyer; synthetic evidence rights are recorded.
- [ ] Policy lead freezes finite provider semantics, protected obligations, permitted predicates and a deterministic reference implementation.
- [ ] Independent reviewer labels sealed cases and approves comparison criteria before experiments.
- [ ] Engineering demonstrates cross-custodian questions, candidate-bound answers, partial invalidation and independent replay.
- [ ] Security lead validates tenant isolation, key revocation, scope restrictions, query privacy and failure recovery.
- [ ] Product design validates an analyst, owner and auditor workflow, including a blocked case.
- [ ] ML lead publishes matched local-model and agent ablations, with latency, correctness, abstention, privacy and hardware costs.
- [ ] Platform and SOC leads run the §8 parallel investigation and ownership branches, reproduce a disputed join and recover the same case after a worker restart.
- [ ] SOC lead publishes a workflow revision after dry-run comparison. QA verifies pending runs retain their pinned definition and a revoked approver cannot dispatch an effect.
- [ ] Independent reviewer reproduces the historical approval, the current reconstruction and the distinct outcomes of temporary containment and permanent repair.
- [ ] Data owner and backup custodian reconcile sampled versions, a held replica, a delayed copy and an unknown restore destination against the §18–20 obligations.
- [ ] Dashboard lead reconciles each DSPM metric with its scoped rows and export. Independent QA demonstrates both an empty eligible cohort and unavailable coverage.
- [ ] IP cell receives the claim chart, prior disclosures, measured effects and unresolved prior-art questions.
- [ ] Platform lead delivers the signed customer-hosted build, clean restore, support boundaries and offboarding evidence.
- [ ] Storage lead demonstrates read-only collection from a pinned local object store and records unsupported provider semantics.
- [ ] Runtime lead verifies push delivery, missed-event reconciliation and scan-frequency-independent dormancy on the same event history.
- [ ] Retrieval owner demonstrates permission-filtered citations, revoked-source removal, offline refresh and abstention on missing evidence.
- [ ] Network lead and an independent reviewer verify a benign blocked path, a surviving permitted path and restoration after a worker restart on the local firewall.
- [ ] SOC lead validates PAN-OS Traffic and Threat imports on a named version and separately records whether customer validation is available.
- [ ] Future sponsor explicitly authorizes a scoped sandbox and budget before live validation.
- [ ] Sponsor and independent reviewer sign the scorecard and record the continuation or stop decision.

**Proposed first commercial promise:** for one supported sensitive-data change, ARGUS can show each participant what they must establish, the smallest permitted evidence request the current algorithm found, the exact approval it supports and what fresh observation still stands between the team and closure. Sell that promise once a buyer reproduces it.

[Return to the delivery sequence](#delivery-sequence) · [Field guide index](#field-guide-index)
