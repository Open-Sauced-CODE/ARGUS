"""Phase 7 steps 1, 5, 6: interface contract with the frozen upstream code, T2 off by default (no network), and M2
at run time (TrustEngine + drift breaker) failing closed."""

from __future__ import annotations

import inspect
import json
import socket
import sys
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase7_support import VERSIONING_FIX, build_toy_m2, cohort_rows  # noqa: E402

from remediate import remote_opt  # noqa: E402
from remediate.pipeline import t1 as T1  # noqa: E402
from remediate.pipeline.breaker import CLOSED, HALF_OPEN, OPEN, DriftBreaker  # noqa: E402
from remediate.pipeline.trust import UNCERTIFIED_BANNER, TrustEngine  # noqa: E402

RULE = "dpdp.rule6_versioning"
PATCH = {"finding_id": "F-TF-005", "resource_ref": "RESOURCE_1", "ops": [VERSIONING_FIX], "rationale_ref": RULE}


# ------------------------------------------------------------------------------------------ step 1: signature sync
def _params(fn):
    return [(p.name, p.kind.name) for p in inspect.signature(fn).parameters.values()]


def test_upstream_signatures_phase7_depends_on_are_unchanged():
    """Stands in for the team signature sync: if a frozen interface moves, this fails before the pipeline does."""
    from ml.mutation_engine.qa.gate_stub import gate_many
    from ml.train_m2.decide import decide
    from ml.train_m2.features.compute import compute_features
    from ml.train_m2.harvest.client import chat_once_v2
    from privacy.airlock.airlock import run_airlock
    from privacy.vault.tokenizer import rehydrate
    from remediate.local_model import generate
    from remediate.templates import match
    from risk.pagerank import score_digraph
    from risk.simulate import apply_delta

    assert _params(run_airlock) == [("raw_finding", "POSITIONAL_OR_KEYWORD"), ("rule_id", "POSITIONAL_OR_KEYWORD"),
                                    ("vault", "KEYWORD_ONLY"), ("policy_dir", "KEYWORD_ONLY")]
    assert [n for n, _ in _params(rehydrate)] == ["obj", "vault_refs", "vault"]
    assert [n for n, _ in _params(match)] == ["finding"]
    assert [n for n, _ in _params(generate)] == ["tokenized_finding", "n", "model"]
    assert [n for n, _ in _params(gate_many)] == ["cases"]
    assert [n for n, _ in _params(compute_features)] == ["row", "cohort", "ctx"]
    assert _params(decide) == [("features", "POSITIONAL_OR_KEYWORD")] + [
        (n, "KEYWORD_ONLY") for n in ("gate_passed", "escalated_only", "breaker", "config", "tau_info", "art")]
    assert [n for n, _ in _params(chat_once_v2)][:8] == ["model", "record", "temperature", "top_p", "seed", "host",
                                                         "num_predict", "top_logprobs"]
    assert [n for n, _ in _params(score_digraph)] == ["G", "entry_nodes", "damping"]
    assert [n for n, _ in _params(apply_delta)] == ["G", "delta"]


def test_generation_contract_profile_a():
    from ml.train_m2.harvest.profiles import sample_params

    first = sample_params("A", 0)
    assert (first.temperature, first.seed, first.top_p) == (0.0, 0, None)
    for i in range(1, 8):
        sp = sample_params("A", i)
        assert (sp.temperature, sp.seed, sp.top_p) == (0.7, i, None)
    assert (T1.N_SAMPLES, T1.TOP_LOGPROBS, T1.NUM_PREDICT) == (8, 5, 1024)
    assert T1.generator_for("argus-m1-sft") == "sft"


def test_t1_sampler_sends_the_contract_and_parses_rows():
    calls = []

    def chat(model, record, *, temperature, top_p, seed, host, num_predict, top_logprobs):
        calls.append((model, temperature, top_p, seed, num_predict, top_logprobs))
        return {"content": json.dumps(PATCH), "tokens": [{"t": "{", "lp": -0.01, "top": [["{", -0.01]]}]}

    rows = T1.sample_profile_a({"finding_id": "F"}, "argus-m1-sft", chat=chat)
    assert [r["sample_idx"] for r in rows] == list(range(8))
    assert calls[0] == ("argus-m1-sft", 0.0, None, 0, 1024, 5)
    assert all(c[1] == 0.7 and c[3] == i for i, c in enumerate(calls) if i)
    assert rows[0]["patch"] == PATCH and rows[0]["generator"] == "sft"


# ------------------------------------------------------------------------------------------ step 5: T2 off
@pytest.fixture
def no_network(monkeypatch):
    """Any socket connect or urlopen fails the test."""
    attempts = []

    def refuse(*a, **k):
        attempts.append(a)
        raise AssertionError(f"network call attempted: {a[1:] if len(a) > 1 else a}")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    return attempts


@pytest.mark.parametrize("value", [None, "", "1", "yes", "TRUE ", "on", "false"])
def test_t2_is_off_unless_the_flag_is_exactly_true(value, monkeypatch):
    env = {} if value is None else {remote_opt.FLAG: value}
    expected = str(value or "").strip().lower() == "true"
    assert remote_opt.enabled(env) is expected


def test_t2_off_makes_no_network_call(no_network, monkeypatch):
    monkeypatch.delenv(remote_opt.FLAG, raising=False)
    monkeypatch.setenv(remote_opt.URL, "https://remote.example/v1/chat/completions")
    monkeypatch.setenv(remote_opt.MODEL, "some-model")
    with pytest.raises(remote_opt.T2Disabled):
        remote_opt.generate({"finding_id": "F", "rule_id": RULE, "resource_ref": "RESOURCE_1", "fields": {}})
    assert no_network == []


def test_t2_on_sends_only_the_sanitized_record_and_schema_checks_the_reply():
    seen = {}

    def transport(url, headers, body, timeout):
        seen.update(url=url, headers=headers, body=json.loads(body))
        return json.dumps({"choices": [{"message": {"content": json.dumps(PATCH)}}]}).encode()

    record = {"finding_id": "F-TF-005", "rule_id": RULE, "resource_ref": "RESOURCE_1",
              "fields": {"versioning_status": "Suspended", "name": "BUCKET_1"}}
    env = {remote_opt.FLAG: "true", remote_opt.URL: "https://remote.example/v1", remote_opt.MODEL: "m",
           remote_opt.KEY: "k"}
    out = remote_opt.generate(record, env=env, transport=transport)
    assert out == [PATCH]
    assert seen["headers"]["Authorization"] == "Bearer k"
    assert "BUCKET_1" in json.dumps(seen["body"]["messages"])            # the tokenized name, not a real one
    assert seen["body"]["response_format"]["type"] == "json_schema"
    junk = remote_opt.generate(record, env=env, transport=lambda *a: b'{"choices":[{"message":{"content":"no"}}]}')
    assert junk == []


# ------------------------------------------------------------------------------------------ step 6: M2 at run time
def _features(lp=-0.01):
    from ml.train_m2.features.compute import compute_features

    rows = cohort_rows(PATCH, lp=lp)
    return compute_features(rows[0], rows, {"rule_id": RULE, "route": "fix"})


def test_no_artifacts_fails_closed_to_human_review(tmp_path):
    eng = TrustEngine(root=tmp_path, config_path=tmp_path / "missing.json")
    st = eng.status()
    assert st["autonomy"] == "OFF" and st["banner"] == UNCERTIFIED_BANNER and not st["certified"]
    assert "m2.joblib not installed" in st["problems"]
    d = eng.decide({"spec_hash": "x"}, gate_passed=True, escalated_only=False, breaker=CLOSED)
    assert d["action"] == "human_review" and d["p_hat"] is None and d["threshold_used"] is None
    assert any("autonomy off" in r for r in d["reasons"])
    assert d["bayes_cutoff"] == pytest.approx(0.95)


def test_gate_fail_is_reject_and_escalate_only_bypasses_m2(tmp_path):
    eng = TrustEngine(root=tmp_path, config_path=tmp_path / "missing.json")
    assert eng.decide(None, gate_passed=False, escalated_only=False, breaker=CLOSED)["action"] == "reject"
    esc = eng.decide(None, gate_passed=True, escalated_only=True, breaker=CLOSED)
    assert esc["action"] == "human_review" and esc["reasons"] == ["escalate-only patch: M2 is not consulted"]


@pytest.fixture(scope="module")
def toy(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("m2")
    return tmp, build_toy_m2(tmp, rule_id=RULE, patch=PATCH)


def test_certified_toy_m2_auto_applies_a_confident_draft_with_explanation(toy):
    tmp, cfg = toy
    eng = TrustEngine(root=tmp, config_path=cfg)
    st = eng.status()
    assert st["autonomy"] == "ON" and st["banner"] is None and st["problems"] == []
    assert st["feature_spec_hash"].startswith("0c099708cff3be6d")
    d = eng.decide(_features(), gate_passed=True, escalated_only=False, breaker=CLOSED)
    assert d["action"] == "auto_apply" and d["p_hat"] >= 0.95
    assert d["threshold_used"] == pytest.approx(max(0.90, 0.95))         # max(tau, Bayes cut-off)
    assert len(d["top_contributors"]) == 5 and all(c["text"] for c in d["top_contributors"])
    rec = eng.trust_record(d, {"finding_id": "F-TF-005"}, "tr-1")
    assert rec["decision"]["action"] == "auto_apply" and rec["context"]["model_sha256"] == eng.model_sha256


def test_unsure_draft_and_open_breaker_go_to_a_person(toy):
    tmp, cfg = toy
    eng = TrustEngine(root=tmp, config_path=cfg)
    low = eng.decide(_features(lp=-1.9), gate_passed=True, escalated_only=False, breaker=CLOSED)
    assert low["action"] == "human_review" and low["p_hat"] < 0.5
    tripped = eng.decide(_features(), gate_passed=True, escalated_only=False, breaker=OPEN)
    assert tripped["action"] == "human_review" and "drift breaker is not closed" in tripped["reasons"]


def test_pipeline_facts_override_a_confident_m2(toy):
    tmp, cfg = toy
    eng = TrustEngine(root=tmp, config_path=cfg)
    d = eng.decide(_features(), gate_passed=True, escalated_only=False, breaker=CLOSED,
                   reasons_extra=["not auto-applicable: needs operator input: <log-bucket>"])
    assert d["action"] == "human_review" and d["p_hat"] >= 0.95
    assert d["reasons"][0].startswith("not auto-applicable")


def test_uncertified_tau_null_is_never_replaced(tmp_path):
    cfg = build_toy_m2(tmp_path, rule_id=RULE, patch=PATCH, certified=False)
    eng = TrustEngine(root=tmp_path, config_path=cfg)
    assert eng.status()["autonomy"] == "OFF" and eng.status()["tau"] is None
    d = eng.decide(_features(), gate_passed=True, escalated_only=False, breaker=CLOSED)
    assert d["action"] == "human_review" and d["threshold_used"] is None and d["tau"] is None
    assert "no certified threshold: autonomy off" in d["reasons"]
    assert d["p_hat"] is not None                                      # still shown to the reviewer


def test_artifact_checks_refuse_a_tampered_model_or_split(tmp_path):
    cfg = build_toy_m2(tmp_path / "a", rule_id=RULE, patch=PATCH)
    (tmp_path / "a" / "m2" / "m2.joblib.sha256").write_text("0" * 64, encoding="utf-8")
    eng = TrustEngine(root=tmp_path / "a", config_path=cfg)
    assert not eng.usable and "m2.joblib does not match m2.joblib.sha256" in eng.status()["problems"]

    cfg = build_toy_m2(tmp_path / "b", rule_id=RULE, patch=PATCH, splits_mismatch=True)
    eng = TrustEngine(root=tmp_path / "b", config_path=cfg)
    assert not eng.usable
    assert any("different split" in p for p in eng.status()["problems"])
    d = eng.decide(_features(), gate_passed=True, escalated_only=False, breaker=CLOSED)
    assert d["action"] == "human_review" and d["p_hat"] is None


# ------------------------------------------------------------------------------------------ drift breaker
def test_breaker_trips_after_two_bad_outcomes_and_only_a_person_rearms_it(tmp_path):
    b = DriftBreaker(tmp_path / "breaker.json")
    assert b.state == CLOSED
    assert b.record_outcome(False, finding_id="F1") == CLOSED
    assert b.record_outcome(False, finding_id="F2") == OPEN
    assert b.record_outcome(True, finding_id="F3") == OPEN                 # good news does not close it
    assert b.reset(by="reviewer") == HALF_OPEN
    for i in range(4):
        assert b.record_outcome(True, finding_id=f"G{i}") == HALF_OPEN
    assert b.record_outcome(True, finding_id="G4") == CLOSED
    assert DriftBreaker(tmp_path / "breaker.json").state == CLOSED       # survives a restart


def test_breaker_severe_outcome_trips_at_once_and_unreadable_state_is_open(tmp_path):
    b = DriftBreaker(tmp_path / "breaker.json")
    assert b.record_outcome(False, finding_id="F", severe=True) == OPEN
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert DriftBreaker(tmp_path / "bad.json").state == OPEN
