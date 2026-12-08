# ArgusReadOnly permission set (AWS IAM Identity Center)

Use this when engineers sign in with AWS IAM Identity Center (SSO) and run ARGUS with
their own short-lived credentials, instead of assuming `ArgusScannerRole`.

ARGUS only reads control-plane metadata. Before every scan it runs `privacy/iam_guard`
against the identity it was given. If that identity can read data (object contents,
secrets, parameters, table rows, queue messages), the scan is **blocked**. Use a permission
set that cannot do that.

## 1. Create the permission set (Identity Center admin)

1. Open **IAM Identity Center > Permission sets > Create permission set > Custom permission set**.
2. Name it `ArgusReadOnly`. Session duration: **1 hour**.
3. **Do not attach AWS managed policies.** `SecurityAudit` and `ViewOnlyAccess` grant far more
   than ARGUS uses (for example `s3:ListBucket`, which lists object keys).
4. **Inline policy:** paste the contents of [`argus-scanner-policy.json`](argus-scanner-policy.json).
   It has two statements:
   - `ArgusScannerReadMetadata` (Allow): exactly the calls the scanner and `iam_guard` make.
     `tests/test_scanner_role_templates.py` fails if the scanner starts making a call that is not
     on this list, or if the list grants anything the scanner does not use.
   - `DenyDataPlaneReads` (Deny): mirrors `privacy/iam_guard.py` `FORBIDDEN_ACTIONS`.
5. Tag the permission set `argus:managed=true`.

The same allowlist is used by `argus-scanner-role.yaml` and `argus-scanner-stackset.yaml`.

## 2. Assign it

Assign `ArgusReadOnly` to the engineers (or a group) who will run ARGUS, on each target account.

## 3. Engineers: sign in before scanning

```bash
aws configure sso          # once: choose the account and the ArgusReadOnly role, name the profile e.g. argus
aws sso login --profile argus   # before each scan session
```

Then in ARGUS choose **Connect > AWS account > profile `argus`**. Add more accounts as extra
targets (one profile per account), or use `ArgusScannerRole` role ARNs with the ExternalId.

## Using the scanner role instead

`argus-scanner-role.yaml` (one account) and `argus-scanner-stackset.yaml` (an AWS Organization)
create `ArgusScannerRole` with the same allowlist. Its trust policy requires:

- the per-install **ExternalId** shown in ARGUS (Setup > Scanner role), and
- a caller whose ARN matches `TrustedPrincipalArnPattern` (for example the Identity Center role
  `arn:aws:iam::<acct>:role/aws-reserved/sso.amazonaws.com/*/AWSReservedSSO_ArgusReadOnly_*`).
  Trusting the whole account is not allowed by the template.

Sessions last at most one hour (`MaxSessionDuration: 3600`).

Both templates are checked in CI with `cfn-lint` and with the `cfn-guard` rules in
[`rules/argus-scanner-role.guard`](rules/argus-scanner-role.guard).

## Notes

- **iam_guard still checks the identity:** it ignores Deny statements on purpose and checks the
  Allow statements. If an Allow ever grants a forbidden action, ARGUS refuses to scan (fail
  closed). The Deny is defence in depth, and `iam_guard` is a screening step, not a proof that
  the identity cannot read data through other paths (resource policies, for example).
- ARGUS never writes to your account. Fixes are exported as Terraform patches, pull requests or
  AWS CLI commands for a human to review and run.
