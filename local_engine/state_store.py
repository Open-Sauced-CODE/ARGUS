"""Persistent SQLite workspace state store for local_agent mode."""

from __future__ import annotations

import hashlib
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


GENESIS_HASH = "0" * 64


def audit_entry_hash(prev: str, at: str, kind: str, finding_id: Optional[str], actor: str, payload_json: str) -> str:
    blob = json.dumps([prev, at, kind, finding_id, actor, payload_json], separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def verify_audit_rows(rows: List[Dict[str, Any]], *, expect_seq: Optional[int] = None,
                      expect_hash: Optional[str] = None) -> Dict[str, Any]:
    """Verify rows (seq order, raw payload_json) and optionally an externally recorded checkpoint."""
    prev = GENESIS_HASH
    head_seq = 0
    for r in rows:
        if r["prev_hash"] != prev or audit_entry_hash(prev, r["at"], r["kind"], r["finding_id"], r["actor"],
                                                      r["payload_json"]) != r["hash"]:
            return {"ok": False, "entries": len(rows), "broken_at": r["seq"]}
        prev = r["hash"]
        head_seq = r["seq"]
    out: Dict[str, Any] = {"ok": True, "entries": len(rows), "head": prev, "head_seq": head_seq}
    if expect_seq is not None or expect_hash is not None:
        match = next((r for r in rows if r["seq"] == expect_seq), None)
        out["checkpoint"] = {
            "seq": expect_seq,
            "hash": expect_hash,
            "matches": bool(match is not None and expect_hash and match["hash"] == expect_hash),
            "reason": None if match is not None else "no entry with that sequence number (the log may have been truncated)",
        }
        if not out["checkpoint"]["matches"]:
            out["ok"] = False
    return out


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
                    CREATE TABLE IF NOT EXISTS audit_log (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        at TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        finding_id TEXT,
                        actor TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        prev_hash TEXT NOT NULL,
                        hash TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS approval_queue (
                        finding_id TEXT PRIMARY KEY,
                        queued_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        status TEXT NOT NULL,
                        route TEXT NOT NULL,
                        item_json TEXT NOT NULL,
                        resolved_by TEXT,
                        resolution TEXT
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

    # ------------------------------------------------------------------ audit log (append-only, hash-chained)
    @staticmethod
    def _audit_hash(prev: str, at: str, kind: str, finding_id: Optional[str], actor: str, payload_json: str) -> str:
        blob = json.dumps([prev, at, kind, finding_id, actor, payload_json], separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def append_audit(self, kind: str, payload: Dict[str, Any], *, finding_id: Optional[str] = None,
                     actor: str = "argus-pipeline") -> Dict[str, Any]:
        """Append one entry. Each entry's hash covers the previous entry's hash, so an edit anywhere breaks the chain."""
        payload_json = json.dumps(payload, sort_keys=True, default=str)
        at = _now()
        conn = sqlite3.connect(str(self.db_path), isolation_level=None)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
            prev = row[0] if row else "0" * 64
            digest = self._audit_hash(prev, at, kind, finding_id, actor, payload_json)
            cur = conn.execute(
                "INSERT INTO audit_log (at, kind, finding_id, actor, payload_json, prev_hash, hash) VALUES (?,?,?,?,?,?,?)",
                (at, kind, finding_id, actor, payload_json, prev, digest),
            )
            seq = cur.lastrowid
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return {"seq": seq, "at": at, "kind": kind, "finding_id": finding_id, "actor": actor, "payload": payload,
                "prev_hash": prev, "hash": digest}

    def list_audit(self, limit: int = 200, *, finding_id: Optional[str] = None, kind: Optional[str] = None,
                   after_seq: int = 0) -> List[Dict[str, Any]]:
        sql = "SELECT seq, at, kind, finding_id, actor, payload_json, prev_hash, hash FROM audit_log WHERE seq > ?"
        args: List[Any] = [int(after_seq)]
        if finding_id:
            sql += " AND finding_id = ?"
            args.append(finding_id)
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        sql += " ORDER BY seq DESC LIMIT ?"
        args.append(max(1, min(int(limit), 5000)))
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            rows = conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            try:
                payload = json.loads(r[5])
            except Exception:
                payload = None
            out.append({"seq": r[0], "at": r[1], "kind": r[2], "finding_id": r[3], "actor": r[4], "payload": payload,
                        "prev_hash": r[6], "hash": r[7]})
        return out

    def export_audit(self) -> List[Dict[str, Any]]:
        """Every entry in chain order, with the exact stored payload_json so the chain can be re-verified elsewhere."""
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            rows = conn.execute(
                "SELECT seq, at, kind, finding_id, actor, payload_json, prev_hash, hash FROM audit_log ORDER BY seq"
            ).fetchall()
        return [{"seq": r[0], "at": r[1], "kind": r[2], "finding_id": r[3], "actor": r[4], "payload_json": r[5],
                 "prev_hash": r[6], "hash": r[7]} for r in rows]

    def verify_audit_chain(self, *, expect_seq: Optional[int] = None,
                           expect_hash: Optional[str] = None) -> Dict[str, Any]:
        """Re-hash the whole chain. With a checkpoint (seq, hash) recorded elsewhere, also confirm the
        entry at that seq still has that hash: a chain rewritten from scratch would be internally
        consistent but would not match a checkpoint taken before the rewrite."""
        return verify_audit_rows(self.export_audit(), expect_seq=expect_seq, expect_hash=expect_hash)

    # ------------------------------------------------------------------ approval queue
    def upsert_queue_item(self, finding_id: str, item: Dict[str, Any], *, route: str, status: str = "pending") -> None:
        """Queue (or refresh) a finding for a person. A re-scan refreshes a pending item but never reopens a resolved one."""
        now = _now()
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            with conn:
                row = conn.execute("SELECT status FROM approval_queue WHERE finding_id = ?", (finding_id,)).fetchone()
                if row and row[0] != "pending":
                    conn.execute(
                        "UPDATE approval_queue SET item_json = ?, route = ?, updated_at = ? WHERE finding_id = ?",
                        (json.dumps(item, default=str), route, now, finding_id),
                    )
                    return
                conn.execute(
                    """
                    INSERT INTO approval_queue (finding_id, queued_at, updated_at, status, route, item_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(finding_id) DO UPDATE SET
                        updated_at = excluded.updated_at, status = excluded.status, route = excluded.route,
                        item_json = excluded.item_json
                    """,
                    (finding_id, now, now, status, route, json.dumps(item, default=str)),
                )

    def list_queue(self, *, status: Optional[str] = "pending", limit: int = 500) -> List[Dict[str, Any]]:
        sql = "SELECT finding_id, queued_at, updated_at, status, route, item_json, resolved_by, resolution FROM approval_queue"
        args: List[Any] = []
        if status:
            sql += " WHERE status = ?"
            args.append(status)
        sql += " ORDER BY queued_at, finding_id LIMIT ?"
        args.append(max(1, min(int(limit), 5000)))
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            rows = conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            try:
                item = json.loads(r[5])
            except Exception:
                item = {}
            out.append({"finding_id": r[0], "queued_at": r[1], "updated_at": r[2], "status": r[3], "route": r[4],
                        "item": item, "resolved_by": r[6], "resolution": r[7]})
        return out

    def resolve_queue_item(self, finding_id: str, *, status: str, by: str, resolution: str = "") -> bool:
        if status not in ("approved", "rejected", "applied", "dismissed"):
            raise ValueError(f"unknown queue status: {status}")
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            with conn:
                cur = conn.execute(
                    "UPDATE approval_queue SET status = ?, resolved_by = ?, resolution = ?, updated_at = ? WHERE finding_id = ?",
                    (status, by[:120], resolution[:500], _now(), finding_id),
                )
                return cur.rowcount > 0

    def remove_queue_items_not_in(self, finding_ids: Iterable[str]) -> int:
        """Drop pending items whose finding no longer exists after a scan; resolved items stay as history."""
        keep = set(finding_ids)
        with closing(sqlite3.connect(str(self.db_path))) as conn:
            with conn:
                rows = conn.execute("SELECT finding_id FROM approval_queue WHERE status = 'pending'").fetchall()
                gone = [r[0] for r in rows if r[0] not in keep]
                conn.executemany("DELETE FROM approval_queue WHERE finding_id = ?", [(g,) for g in gone])
        return len(gone)
