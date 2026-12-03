"""
ARGUS Phase 7 - M2 at run time: load, verify, decide, and build the audit TrustRecord.

    TrustEngine(root=None, config_path=None)
        .status()                                       -> dict   what is installed and why autonomy is on or off
        .decide(features, *, gate_passed, escalated_only, breaker, reasons_extra=()) -> dict  (DecideOutput shape)
        .trust_record(decision, context, record_id)     -> dict   (TrustRecord shape)

The frozen interface is ml/train_m2/decide.py (confidence, decide). This module only wires it in and fails CLOSED:

  * no m2.joblib, no tau_star.json, the M2 libraries not importable, or any artifact check failing
    -> action "human_review" with the reason, p_hat None. The model is never consulted on a guess.
  * tau_star.json says certified=false -> decide() itself returns human_review ("no certified threshold:
    autonomy off"). Phase 7 never replaces tau=null with a number (handoff section 5).

Artifact checks on load (handoff section 8): splits.json matches its own sha256; the model card, tau_star.json and
splits.json name the same splits hash; the model, tau_star.json and the running feature registry name the same
feature-spec hash. The sha256 of m2.joblib is recorded in every TrustRecord, and compared with m2.joblib.sha256 when
that sidecar file exists.
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional

DEFAULT_CONFIG = {"alpha": 0.05, "delta": 0.05, "c_FA": 20.0, "c_esc": 1.0, "ood_missing_frac": 0.30,
                  "ood_range_margin": 0.25, "model_path": "ml/train_m2/out/m2/m2.joblib",
                  "tau_path": "ml/train_m2/out/tau_star.json", "model_version": "m2-v1"}
UNCERTIFIED_BANNER = "Autonomous Apply: Disabled (Awaiting Certification)"


def _repo_root() -> Path:
    try:
        from local_engine.paths import get_bundle_root
        return Path(get_bundle_root())
    except Exception:
        return Path(__file__).resolve().parents[2]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _spec_hash() -> Optional[str]:
    try:
        from ml.train_m2.features import registry as R
        return R.spec_hash()
    except Exception:
        return None


def bayes_cutoff(c_fa: float, c_esc: float) -> float:
    if not (c_fa > c_esc > 0):
        raise ValueError("require c_FA > c_esc > 0")
    return 1.0 - c_esc / c_fa


class TrustEngine:
    def __init__(self, root: Optional[Path] = None, config_path: Optional[Path] = None):
        self.root = Path(root) if root else _repo_root()
        self.config_path = Path(config_path) if config_path else self.root / "ml" / "train_m2" / "configs" / "decision.json"
        self._lock = threading.Lock()
        self._loaded = False
        self.config: Dict[str, Any] = dict(DEFAULT_CONFIG)
        self.tau_info: Dict[str, Any] = {"certified": False, "tau": None}
        self.art: Optional[Dict[str, Any]] = None
        self.problems: list = []
        self.model_sha256: Optional[str] = None
        self._decide_mod = None

    # ------------------------------------------------------------------ loading
    def _path(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else self.root / p

    def load(self) -> "TrustEngine":
        with self._lock:
            if self._loaded:
                return self
            self._loaded = True
            try:
                self.config.update(json.loads(self.config_path.read_text(encoding="utf-8")))
            except FileNotFoundError:
                self.problems.append("decision.json not found: using the documented defaults")
            except Exception as exc:
                self.problems.append(f"decision.json unreadable ({type(exc).__name__}): using the documented defaults")

            tau_path = self._path(self.config["tau_path"])
            if tau_path.exists():
                try:
                    self.tau_info = json.loads(tau_path.read_text(encoding="utf-8"))
                except Exception as exc:
                    self.problems.append(f"tau_star.json unreadable ({type(exc).__name__})")
                    self.tau_info = {"certified": False, "tau": None}
            else:
                self.problems.append("tau_star.json not installed")

            model_path = self._path(self.config["model_path"])
            if not model_path.exists():
                self.problems.append("m2.joblib not installed")
                return self
            try:
                from ml.train_m2 import decide as decide_mod
            except Exception as exc:
                self.problems.append(f"M2 libraries not importable ({type(exc).__name__}: {str(exc)[:80]})")
                return self
            self.model_sha256 = _sha256_file(model_path)
            side = model_path.with_name(model_path.name + ".sha256")
            if side.exists() and side.read_text(encoding="utf-8").split()[0].strip().lower() != self.model_sha256:
                self.problems.append("m2.joblib does not match m2.joblib.sha256")
                return self
            try:
                art = decide_mod.load_model(model_path)
            except Exception as exc:
                self.problems.append(f"m2.joblib could not be loaded ({type(exc).__name__})")
                return self
            self._verify_chain(art, model_path)
            if not any(p.startswith("artifact check") for p in self.problems):
                self.art = art
                self._decide_mod = decide_mod
            return self

    def _verify_chain(self, art: Mapping[str, Any], model_path: Path) -> None:
        running = _spec_hash()
        if art.get("spec_hash") != running:
            self.problems.append("artifact check: model feature-spec hash differs from the running feature registry")
        tau_spec = self.tau_info.get("feature_spec_hash")
        if tau_spec is not None and tau_spec != art.get("spec_hash"):
            self.problems.append("artifact check: tau_star.json was certified for a different feature spec")
        splits_path = model_path.with_name("splits.json")
        if splits_path.exists():
            try:
                from ml.train_m2.splits import read_splits
                sp = read_splits(splits_path)  # raises if the file does not match its own sha256
            except Exception as exc:
                self.problems.append(f"artifact check: splits.json failed its own hash ({type(exc).__name__})")
                return
            if art.get("splits_sha256") and art["splits_sha256"] != sp.get("sha256"):
                self.problems.append("artifact check: model was trained on a different split than splits.json")
            if self.tau_info.get("splits_sha256") and self.tau_info["splits_sha256"] != sp.get("sha256"):
                self.problems.append("artifact check: tau_star.json was calibrated on a different split")

    # ------------------------------------------------------------------ state
    @property
    def usable(self) -> bool:
        self.load()
        return self.art is not None and self._decide_mod is not None

    def status(self) -> Dict[str, Any]:
        self.load()
        certified = bool(self.tau_info.get("certified")) and self.usable
        return {"model_installed": self.art is not None, "model_sha256": self.model_sha256,
                "model_version": self.config.get("model_version"), "certified": certified,
                "tau": self.tau_info.get("tau") if certified else None,
                "bayes_cutoff": bayes_cutoff(self.config["c_FA"], self.config["c_esc"]),
                "alpha": self.config["alpha"], "delta": self.config["delta"],
                "cost_ratio": self.config["c_FA"] / self.config["c_esc"], "feature_spec_hash": _spec_hash(),
                "autonomy": "ON" if certified else "OFF",
                "banner": None if certified else UNCERTIFIED_BANNER, "problems": list(self.problems)}

    # ------------------------------------------------------------------ decisions
    def _closed(self, reasons: Iterable[str], breaker: str, action: str = "human_review") -> Dict[str, Any]:
        cfg = self.config
        return {"action": action, "p_hat": None, "tau": self.tau_info.get("tau") if self.tau_info.get("certified") else None,
                "bayes_cutoff": bayes_cutoff(cfg["c_FA"], cfg["c_esc"]), "threshold_used": None,
                "reasons": list(reasons), "top_contributors": [], "breaker_state": breaker,
                "model_version": str(cfg.get("model_version", "m2")), "feature_spec_hash": _spec_hash() or "",
                "alpha": float(cfg["alpha"]), "delta": float(cfg["delta"]), "cost_ratio": cfg["c_FA"] / cfg["c_esc"]}

    def decide(self, features: Optional[Mapping[str, Any]], *, gate_passed: bool, escalated_only: bool, breaker: str,
               reasons_extra: Iterable[str] = ()) -> Dict[str, Any]:
        """DecideOutput-shaped dict. `reasons_extra` are pipeline facts that force human review on their own."""
        self.load()
        extra = [r for r in reasons_extra if r]
        if not gate_passed:
            return self._closed(["gate failed"], breaker, action="reject")
        if escalated_only:
            return self._closed(["escalate-only patch: M2 is not consulted"], breaker)
        if not self.usable:
            return self._closed(["M2 not available: " + "; ".join(self.problems or ["unknown"]) + ": autonomy off"]
                                + extra, breaker)
        if features is None:
            return self._closed(["no M2 feature vector for this candidate (not an M1 profile-A sample)"] + extra, breaker)
        try:
            d = self._decide_mod.decide(features, gate_passed=True, escalated_only=False, breaker=breaker,
                                        config=self.config, tau_info=self.tau_info, art=self.art)
        except Exception as exc:
            return self._closed([f"M2 decision failed ({type(exc).__name__}): autonomy off"] + extra, breaker)
        out = {"action": d.action, "p_hat": d.p_hat, "tau": d.tau, "bayes_cutoff": d.bayes_cutoff,
               "threshold_used": d.threshold_used, "reasons": list(d.reasons),
               "top_contributors": [{"feature": c.feature, "value": c.value, "contribution": c.contribution, "text": c.text}
                                    for c in d.top_contributors],
               "breaker_state": d.breaker_state, "model_version": d.model_version,
               "feature_spec_hash": d.feature_spec_hash, "alpha": d.alpha, "delta": d.delta, "cost_ratio": d.cost_ratio}
        if extra and out["action"] == "auto_apply":
            out["action"] = "human_review"
            out["reasons"] = extra + ["M2 would auto-apply, but the pipeline facts above require a person"]
        elif extra:
            out["reasons"] = out["reasons"] + extra
        return out

    def trust_record(self, decision: Mapping[str, Any], context: Mapping[str, Any], record_id: str) -> Dict[str, Any]:
        from datetime import datetime, timezone
        ctx = dict(context)
        ctx.setdefault("model_sha256", self.model_sha256)
        rec = {"record_id": record_id, "timestamp": datetime.now(timezone.utc).isoformat(), "decision": dict(decision),
               "context": ctx}
        try:  # validate against the frozen Pydantic schema when the M2 libraries are present
            from ml.train_m2.api_schemas import TrustRecord
            rec = TrustRecord.model_validate(rec).model_dump(mode="json")
        except ImportError:
            pass
        return rec


_DEFAULT: Dict[str, TrustEngine] = {}


def get_engine() -> TrustEngine:
    if "engine" not in _DEFAULT:
        _DEFAULT["engine"] = TrustEngine().load()
    return _DEFAULT["engine"]


def reset_engine() -> None:
    _DEFAULT.clear()
