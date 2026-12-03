"""Persistent SQLite workspace state store for local_agent mode."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from local_engine.paths import get_state_db_path


# Columns added to scan_history after the first release (migrated in place).
_SCAN_HISTORY_EXTRA_COLUMNS = (
    ("state", "TEXT NOT NULL DEFAULT 'done'"),
    ("error", "TEXT"),
    ("finished_at", "TEXT"),
    ("account_ids_json", "TEXT"),
    ("regions_json", "TEXT"),
    ("warnings_count", "INTEGER NOT NULL DEFAULT 0"),
    ("resources_count", "INTEGER NOT NULL DEFAULT 0"),
    ("rescan_of", "TEXT"),
)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _json_list(raw: Optional[str]) -> List[Any]:
    if not raw:
        return []
    try:
        val = json.loads(raw)
    except Exception:
        return []
    return val if isinstance(val, list) else []


class LocalStateStore:
    """Stores workspace snapshots (findings, graph, compliance, interdiction, receipts, tenant) in SQLite.

    Also keeps the scan history, the parameters of the last completed scan (for re-scan)
    and the user's Attack Map node marks (crown jewel / entry point overrides).
    """

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path or get_state_db_path())
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workspace_state (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        updated_at TEXT NOT NULL,
                        source_mode TEXT NOT NULL,
                        payload_json TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS scan_history (
                        scan_id TEXT PRIMARY KEY,
                        scanned_at TEXT NOT NULL,
                        source_type TEXT NOT NULL,
                        target TEXT NOT NULL,
                        findings_count INTEGER NOT NULL,
                        nodes_count INTEGER NOT NULL,
                        edges_count INTEGER NOT NULL
                    )
                    """
                )
                existing = {row[1] for row in conn.execute("PRAGMA table_info(scan_history)").fetchall()}
                for col, decl in _SCAN_HISTORY_EXTRA_COLUMNS:
                    if col not in existing:
                        conn.execute(f"ALTER TABLE scan_history ADD COLUMN {col} {decl}")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS scan_params (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        saved_at TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        params_json TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS node_marks (
                        node_id TEXT PRIMARY KEY,
                        crown_jewel INTEGER,
                        entry INTEGER,
                        updated_at TEXT NOT NULL
                    )
                    """
                )

    # ------------------------------------------------------------------ workspace
    def load(self) -> Optional[Dict[str, Any]]:
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            row = conn.execute(
                "SELECT source_mode, payload_json, updated_at FROM workspace_state WHERE id = 1"
            ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row[1])
            payload["_store_source_mode"] = row[0]
            payload["_store_updated_at"] = row[2]
            return payload
        except Exception:
            return None

    def save(self, payload: Dict[str, Any], source_mode: str = "demo_seed") -> None:
        serialized = json.dumps(payload)
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO workspace_state (id, updated_at, source_mode, payload_json)
                    VALUES (1, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        updated_at = excluded.updated_at,
                        source_mode = excluded.source_mode,
                        payload_json = excluded.payload_json
                    """,
                    (_now(), source_mode, serialized),
                )

    # ------------------------------------------------------------------ history
    def record_scan(
        self,
        scan_id: str,
        source_type: str,
        target: str,
        findings_count: int,
        nodes_count: int,
        edges_count: int,
        *,
        state: str = "done",
        error: Optional[str] = None,
        scanned_at: Optional[str] = None,
        finished_at: Optional[str] = None,
        account_ids: Optional[Iterable[str]] = None,
        regions: Optional[Iterable[str]] = None,
        warnings_count: int = 0,
        resources_count: int = 0,
        rescan_of: Optional[str] = None,
    ) -> None:
        now = _now()
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO scan_history
                    (scan_id, scanned_at, source_type, target, findings_count, nodes_count, edges_count,
                     state, error, finished_at, account_ids_json, regions_json, warnings_count,
                     resources_count, rescan_of)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        scan_id,
                        scanned_at or now,
                        source_type,
                        target,
                        int(findings_count),
                        int(nodes_count),
                        int(edges_count),
                        state,
                        error,
                        finished_at or now,
                        json.dumps([str(a) for a in (account_ids or []) if a]),
                        json.dumps([str(r) for r in (regions or []) if r]),
                        int(warnings_count),
                        int(resources_count),
                        rescan_of,
                    ),
                )

    def list_scans(self, limit: int = 10, *, state: Optional[str] = None) -> list[Dict[str, Any]]:
        where = "WHERE state = ?" if state else ""
        args: tuple = ((state, limit) if state else (limit,))
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            rows = conn.execute(
                f"""
                SELECT scan_id, scanned_at, source_type, target, findings_count, nodes_count, edges_count,
                       state, error, finished_at, account_ids_json, regions_json, warnings_count,
                       resources_count, rescan_of
                FROM scan_history {where} ORDER BY scanned_at DESC, rowid DESC LIMIT ?
                """,
                args,
            ).fetchall()
        return [
            {
                "scan_id": r[0],
                "scanned_at": r[1],
                "source_type": r[2],
                "target": r[3],
                "findings_count": r[4],
                "nodes_count": r[5],
                "edges_count": r[6],
                "state": r[7] or "done",
                "error": r[8],
                "finished_at": r[9],
                "account_ids": _json_list(r[10]),
                "regions": _json_list(r[11]),
                "warnings_count": r[12] or 0,
                "resources_count": r[13] or 0,
                "rescan_of": r[14],
            }
            for r in rows
        ]

    def get_scan(self, scan_id: str) -> Optional[Dict[str, Any]]:
        for row in self.list_scans(limit=500):
            if row["scan_id"] == scan_id:
                return row
        return None

    # ------------------------------------------------------------------ last scan parameters
    def save_scan_params(self, kind: str, params: Dict[str, Any]) -> None:
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO scan_params (id, saved_at, kind, params_json) VALUES (1, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        saved_at = excluded.saved_at, kind = excluded.kind, params_json = excluded.params_json
                    """,
                    (_now(), kind, json.dumps(params)),
                )

    def load_scan_params(self) -> Optional[Dict[str, Any]]:
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            row = conn.execute("SELECT kind, params_json, saved_at FROM scan_params WHERE id = 1").fetchone()
        if not row:
            return None
        try:
            params = json.loads(row[1])
        except Exception:
            return None
        return {"kind": row[0], "params": params if isinstance(params, dict) else {}, "saved_at": row[2]}

    # ------------------------------------------------------------------ node marks
    def get_node_marks(self) -> Dict[str, Dict[str, Optional[bool]]]:
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            rows = conn.execute("SELECT node_id, crown_jewel, entry FROM node_marks ORDER BY node_id").fetchall()
        return {
            r[0]: {
                "crown_jewel": None if r[1] is None else bool(r[1]),
                "entry": None if r[2] is None else bool(r[2]),
            }
            for r in rows
        }

    def set_node_mark(self, node_id: str, crown_jewel: Optional[bool], entry: Optional[bool]) -> None:
        """Store an override for one node; both values None removes the row."""
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            with conn:
                if crown_jewel is None and entry is None:
                    conn.execute("DELETE FROM node_marks WHERE node_id = ?", (node_id,))
                    return
                conn.execute(
                    """
                    INSERT INTO node_marks (node_id, crown_jewel, entry, updated_at) VALUES (?, ?, ?, ?)
                    ON CONFLICT(node_id) DO UPDATE SET
                        crown_jewel = excluded.crown_jewel, entry = excluded.entry, updated_at = excluded.updated_at
                    """,
                    (
                        node_id,
                        None if crown_jewel is None else int(bool(crown_jewel)),
                        None if entry is None else int(bool(entry)),
                        _now(),
                    ),
                )
