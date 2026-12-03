"""
ARGUS Phase 7 - the drift breaker.   CLOSED -> OPEN -> HALF_OPEN -> CLOSED

    DriftBreaker(path).state                         -> "CLOSED" | "OPEN" | "HALF_OPEN"
    .record_outcome(ok, *, finding_id, note="")      -> new state   (a person's verdict on an auto-applied change)
    .reset(*, by)                                    -> "HALF_OPEN" (a person re-arms autonomy after an incident)

decide() only auto-applies while the breaker is CLOSED (handoff section 7.5). The breaker opens after
`trip_after` consecutive bad outcomes (a rolled-back or rejected auto-applied change), or at once on an outcome
marked `severe`. Only a person can move it out of OPEN, and then only to HALF_OPEN: every decision stays with a
human until `close_after` consecutive good outcomes have been recorded. State is a small JSON file next to the
audit log, so it survives restarts; a missing or unreadable file reads as OPEN (fail closed) unless it has never
existed, in which case the breaker starts CLOSED.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

CLOSED, OPEN, HALF_OPEN = "CLOSED", "OPEN", "HALF_OPEN"
STATES = (CLOSED, OPEN, HALF_OPEN)


class DriftBreaker:
    def __init__(self, path: Path, *, trip_after: int = 2, close_after: int = 5):
        self.path = Path(path)
        self.trip_after = int(trip_after)
        self.close_after = int(close_after)
        self._lock = threading.Lock()

    def _read(self) -> Dict[str, Any]:
        if not self.path.exists():
            return {"state": CLOSED, "consecutive_bad": 0, "consecutive_good": 0, "history": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("state") not in STATES:
                raise ValueError("bad state")
            return data
        except Exception:
            return {"state": OPEN, "consecutive_bad": 0, "consecutive_good": 0,
                    "history": [{"at": _now(), "event": "state file unreadable: opened (fail closed)"}]}

    def _write(self, data: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data["history"] = (data.get("history") or [])[-50:]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    @property
    def state(self) -> str:
        return self._read()["state"]

    def snapshot(self) -> Dict[str, Any]:
        d = self._read()
        return {"state": d["state"], "consecutive_bad": d.get("consecutive_bad", 0),
                "consecutive_good": d.get("consecutive_good", 0), "trip_after": self.trip_after,
                "close_after": self.close_after, "history": d.get("history", [])[-10:]}

    def record_outcome(self, ok: bool, *, finding_id: str, note: str = "", severe: bool = False) -> str:
        with self._lock:
            d = self._read()
            ev = {"at": _now(), "finding_id": finding_id, "ok": bool(ok), "note": note[:200]}
            if ok:
                d["consecutive_bad"] = 0
                d["consecutive_good"] = d.get("consecutive_good", 0) + 1
                if d["state"] == HALF_OPEN and d["consecutive_good"] >= self.close_after:
                    d["state"] = CLOSED
                    ev["event"] = f"closed after {self.close_after} good outcomes"
            else:
                d["consecutive_good"] = 0
                d["consecutive_bad"] = d.get("consecutive_bad", 0) + 1
                if severe or d["state"] == HALF_OPEN or d["consecutive_bad"] >= self.trip_after:
                    if d["state"] != OPEN:
                        ev["event"] = "opened: " + ("severe outcome" if severe else
                                                    f"{d['consecutive_bad']} consecutive bad outcome(s)")
                    d["state"] = OPEN
            d.setdefault("history", []).append(ev)
            self._write(d)
            return d["state"]

    def reset(self, *, by: str) -> str:
        with self._lock:
            d = self._read()
            if d["state"] == OPEN:
                d.update(state=HALF_OPEN, consecutive_bad=0, consecutive_good=0)
                d.setdefault("history", []).append({"at": _now(), "event": f"re-armed to HALF_OPEN by {by[:60]}"})
                self._write(d)
            return d["state"]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def default_breaker(data_dir: Optional[Path] = None) -> DriftBreaker:
    if data_dir is None:
        from local_engine.paths import get_data_dir
        data_dir = Path(get_data_dir())
    return DriftBreaker(Path(data_dir) / "trust" / "drift_breaker.json")
