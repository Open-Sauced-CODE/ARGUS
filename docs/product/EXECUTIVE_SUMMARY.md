# Executive summary

**What it is.** ARGUS is a desktop security tool for small teams that run AWS and Terraform. It reads
infrastructure code or live AWS configuration with a read-only identity, finds misconfigurations an attacker could
chain together, chooses the smallest set of fixes that cuts the most modeled exposure, drafts each fix as a
patch for a person to review, and keeps the evidence a reviewer needs under India's DPDP Rules. Analysis runs on
the customer's own machine; nothing is sent to the ARGUS team.

**Who it is for.** Engineering teams of roughly 2–20 people with no dedicated security staff, and the person who
has to show a compliance reviewer what was checked and fixed.

**How it works, in one loop.** Scan (Terraform folder, Git repository, plan JSON or live AWS) → attack graph and
fix plan → drafted fix checked by policy and graph gates → a person approves and exports a patch or opens a pull
request → a re-scan of the same target confirms the fix → an audit bundle with a verifiable hash chain records
what happened. Approval alone never marks a finding fixed.

**Where it stands.** The core loop works end to end and is tested: 253 backend and API tests, 273 module tests,
39 policy tests, 4 browser end-to-end tests, and the README walkthrough runs as a test (12 findings → approve →
`git apply` → re-scan → 1 verified). Local views never show sample data; the hosted preview is labelled as
fictional sample data.

**What blocks a commercial launch.** Mostly decisions outside the code:

- the current licence does not permit customers to run the software;
- the fine-tuned model's licence has not been verified;
- the Windows installer is not code-signed;
- there is no privacy policy, terms of service or support channel;
- the hosted preview runs on plain HTTP.

The [production readiness report](../release/PRODUCTION_READINESS_REPORT.md) classifies every open item from P0
to P3. Model management (which models ship, how they download, what runs where) is a separate proposal that
waits for the owner's approval before anything changes.

**Recommendation.** Resolve the two P0 licensing items, then run supervised pilots with design partners while the
P1 items (signing, legal pages, TLS, model-management approval) are completed.
