# verify — the Phase 7 verification gate

`verify/gate.py` decides whether a candidate fix is safe to show a person, or safe to apply. Every candidate from
every tier (T0 template, T1 local model, T2 remote model) goes through it before M2 is asked anything.

```python
from verify.gate import verify_many
results = verify_many(cases, graph_ctx={"G": G, "entries": [...], "crowns": [...]})
# case = {"record": airlock output, "patch": tokenized Patch-IR,
#         "raw_finding": scanner finding, "rehydrated_patch": Patch-IR with real identifiers}
```

## The four checks

| Check | What it proves | Where |
|---|---|---|
| (a) policy | On the simulated post-patch state, the rule that fired is silent and no rule that was silent now fires. Both Rego libraries (DPDP and CIS) run in one OPA call. | frozen Phase 5 gate (`ml/mutation_engine/qa/gate_stub.py`) |
| (b) risk | Personalized PageRank re-run on the post-patch attack graph: exposure goes up for no node and goes down for the patched one. | `risk_check` |
| (c) intent | No deletion, no emptied or protected attribute, no access-changing op (`add/remove_policy_statement` never pass automatically). | frozen Phase 5 gate |
| (d) principal | No identifier enters the configuration that the finding or the current attack graph does not already know. Checked on the tokenized patch (Phase 5) and again after rehydration against every graph node, label and finding value (`principal_check`). Covers ARNs, AWS resource ids, 12-digit account ids, vault tokens and CIDRs. | both |

Result per case: `{"passed", "outcome": "fixed" | "escalated" | "rejected", "checks", "reasons", "risk", "unsafe"}`.

## How check (b) measures risk

`risk.pagerank.score_digraph` returns a normalised distribution. Cutting one edge sends the freed probability mass back
over every other node, so all of them rise by the same factor although no attacker gained anything. On the CloudGoat
replay, restricting the open SSH group cut its score by about 90% while every other node rose by about 7%.

The check therefore compares **exposure per unit of attacker start mass**: each score divided by the total score of the
entry nodes. Entry nodes have no inbound edges, so that total is exactly the restart mass. With this measure,
unaffected nodes come out equal (within `REL_TOL = 1e-6`) and only the cut branch goes down.

Controls that do not change reachability (encryption, versioning, logging, lifecycle) map to no graph delta and are
reported `not_applicable`. This counts as a pass, because the control cannot raise risk.

Some scans have no attack graph, for example a legacy scan result. There (b) reports `not_available` with
`checks["b_graph_risk"] = None`. The gate does not fail on that, but the pipeline never auto-applies a candidate whose
risk check did not run.

## Tests

`tests/test_phase7_gate.py` runs all four checks on the CloudGoat `iam_privesc_by_rollback` replay
(`testbeds/cloudgoat/replay_iam_privesc_by_rollback.json`). Checks (b) and (d) run without OPA; (a) and (c) need the
OPA binary and are skipped without it.
