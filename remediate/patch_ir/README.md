# remediate/patch_ir — the fix language

`schema.json` (frozen since Phase 5) defines Patch-IR. This is the only form a fix takes between the model and the
cloud:

```json
{"finding_id": "F-TF-005", "resource_ref": "BUCKET_1",
 "ops": [{"op": "set_attr", "attr": "versioning_status", "value": "Enabled"}],
 "rationale_ref": "dpdp.rule6_versioning"}
```

Ops: `set_attr`, `enable_feature`, `restrict_cidr`, `set_lifecycle_rule` (attribute changes), `add_policy_statement`,
`remove_policy_statement` (access changes), and `escalate` (hand the finding to a person, with a reason).
Identifiers are vault tokens (`BUCKET_1`, `RESOURCE_1`) until the pipeline rehydrates them locally.

## Compiler and inverse (Phase 7): `remediate/compiler`

```python
from remediate import compiler as C
plan = C.compile_patch(rehydrated_patch, resource)   # Terraform attribute changes + boto3 calls, never executed
undo = C.invert(patch, before_fields)                # the Patch-IR that restores the previous values
C.auto_applicable(plan)                              # (False, why) for anything a person must handle
```

- **Deterministic.** The same patch and resource always give the same plan and the same `patch_sha`.
- **Inverse.** Every attribute op inverts to a `set_attr` with the old value, and
  `apply_ops(apply_ops(before, p), invert(p, before)) == before`. Where AWS cannot restore byte-for-byte (removing
  default encryption leaves S3's own SSE-S3; suspending versioning leaves the existing object versions),
  `inverse_exact` is false.
- **Never automatic:**
  - Access ops and escalations do not compile, and access ops have no automatic inverse.
  - RDS storage encryption is `disruptive` (snapshot, copy, restore, new endpoint).
  - Root-account MFA and region moves are not compilable.
  - Values ARGUS cannot know become `<placeholder>`s listed in `requires_input`: a trusted CIDR for `INTERNAL_CIDR`,
    a log bucket, a retention period.
- **Ordering.** A security-group restriction authorizes the trusted range before it revokes the open one, so access is
  never cut mid-change.

ARGUS holds read-only credentials by design. An auto-applied change is therefore delivered as two files: the compiled
plan and its rollback (`remediate/pipeline/applier.py`). The customer's own deployment path runs them.
