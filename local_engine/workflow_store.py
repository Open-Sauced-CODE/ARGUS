"""Transactional SQLite store for durable multi-agent remediation workflow runs, tasks, evidence, and effects."""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from local_engine.paths import get_state_db_path


class WorkflowConflictError(Exception):
    """Raised on stale revision, idempotency payload mismatch, or invalid transition."""


class WorkspaceAccessError(PermissionError):
    """Raised when a caller requests a run or evidence outside its authorized workspace."""


class WorkflowNotFoundError(KeyError):
    """Raised when a workflow run, template, or evidence record does not exist."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _future_iso(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="seconds").replace("+00:00", "Z")


def _canon_digest(obj: Any) -> str:
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


DEFAULT_TEMPLATE_V1: Dict[str, Any] = {
    "template_id": "s3-pab-remediation",
    "version": 1,
    "title": "Sensitive S3 Public Access Block Remediation",
    "description": (
        "Bounded multi-agent workflow: parallel Investigation & Source/Ownership workers, "
        "deterministic Evidence Join, human Owner Decision, deterministic/optional-Ollama Patch-IR "
        "drafting, Independent Verifier, frozen Human Review, GitHub Draft PR publication, and "
        "separate Source vs Deployment verification."
    ),
    "trigger_rules": ["cis.s3_public_access_block", "dpdp.rule6_public_exposure"],
    "approver_role": "security_reviewer",
    "owner_role": "data_owner",
    "nodes": [
        {"id": "intake", "type": "trigger", "label": "Intake & scope pinning", "next": ["investigation", "source_ownership"]},
        {"id": "investigation", "type": "specialist_task", "label": "Investigation worker (read-only)", "parallel_branch": "left", "timeout_sec": 30, "next": ["evidence_join"]},
        {"id": "source_ownership", "type": "specialist_task", "label": "Source & ownership worker (read-only)", "parallel_branch": "right", "timeout_sec": 30, "next": ["evidence_join"]},
        {"id": "evidence_join", "type": "parallel_join", "label": "Join current evidence", "mandatory_inputs": ["investigation", "source_ownership"], "next": ["owner_decision"]},
        {"id": "owner_decision", "type": "owner_decision", "label": "Owner intent decision", "next": ["repair_draft"]},
        {"id": "repair_draft", "type": "specialist_task", "label": "Repair drafter (T0 / optional Ollama)", "next": ["independent_verify"]},
        {"id": "independent_verify", "type": "typed_condition", "label": "Independent verifier", "next": ["human_review"]},
        {"id": "human_review", "type": "owner_decision", "label": "Frozen diff & destination review", "next": ["publish_draft"]},
        {"id": "publish_draft", "type": "approved_export", "label": "GitHub Draft PR / branch export", "requires_approval": True, "next": ["source_recheck"]},
        {"id": "source_recheck", "type": "verification", "label": "Independent source re-scan", "next": ["deployment_verify"]},
        {"id": "deployment_verify", "type": "verification", "label": "Live deployment verification", "next": []},
    ],
    "action_manifest": ["create_isolated_commit", "push_fix_branch", "open_draft_pr", "export_patch"],
}


def validate_template_definition(defn: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Validate DAG structure: acyclic, join has mandatory_inputs, write reachable only via approval."""
    errors: List[str] = []
    nodes = defn.get("nodes") or []
    if not isinstance(nodes, list) or not nodes:
        return False, ["Workflow definition must have a non-empty nodes list."]
    by_id = {n.get("id"): n for n in nodes if isinstance(n, dict) and n.get("id")}
    if len(by_id) != len(nodes):
        errors.append("Every node must have a unique id.")
    for n in nodes:
        nid = n.get("id")
        for nxt in n.get("next") or []:
            if nxt not in by_id:
                errors.append(f"Node {nid!r} points to unknown next node {nxt!r}.")
        if n.get("type") == "parallel_join" and not n.get("mandatory_inputs"):
            errors.append(f"Join node {nid!r} must declare mandatory_inputs.")
        if n.get("type") == "approved_export" and not n.get("requires_approval"):
            errors.append(f"Export/write node {nid!r} must set requires_approval=true.")

    # Cycle detection (Kahn / DFS)
    visiting, visited = set(), set()

    def dfs(u: str) -> bool:
        if u in visiting:
            return True
        if u in visited:
            return False
        visiting.add(u)
        for v in by_id.get(u, {}).get("next") or []:
            if v in by_id and dfs(v):
                return True
        visiting.remove(u)
        visited.add(u)
        return False

    for nid in by_id:
        if dfs(nid):
            errors.append("Workflow definition contains a cycle.")
            break
    return (len(errors) == 0), errors


class WorkflowStore:
    """Durable SQLite workflow coordinator store."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path or get_state_db_path())
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._seed_default_template()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workflow_templates (
                        template_id TEXT NOT NULL,
                        version INTEGER NOT NULL,
                        digest TEXT NOT NULL,
                        definition_json TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'published',
                        published_at TEXT NOT NULL,
                        PRIMARY KEY (template_id, version)
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workflow_runs (
                        run_id TEXT PRIMARY KEY,
                        workspace_id TEXT NOT NULL,
                        scan_id TEXT,
                        source_revision TEXT,
                        finding_id TEXT NOT NULL,
                        finding_identity_json TEXT NOT NULL,
                        rule_id TEXT NOT NULL,
                        resource_id TEXT,
                        resource_address TEXT,
                        template_id TEXT NOT NULL,
                        template_version INTEGER NOT NULL,
                        template_digest TEXT NOT NULL,
                        status TEXT NOT NULL,
                        revision INTEGER NOT NULL DEFAULT 1,
                        is_simulated INTEGER NOT NULL DEFAULT 0,
                        execution_profile TEXT NOT NULL DEFAULT 'rules_only',
                        start_idempotency_key TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        state_json TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_wf_runs_ws ON workflow_runs(workspace_id, created_at DESC)"
                )
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_wf_runs_start_idem ON workflow_runs(workspace_id, start_idempotency_key) WHERE start_idempotency_key IS NOT NULL"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workflow_tasks (
                        task_id TEXT PRIMARY KEY,
                        run_id TEXT NOT NULL,
                        node_id TEXT NOT NULL,
                        attempt INTEGER NOT NULL DEFAULT 1,
                        expected_run_revision INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        lease_owner TEXT,
                        lease_expires_at TEXT,
                        result_json TEXT,
                        started_at TEXT NOT NULL,
                        finished_at TEXT
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_wf_tasks_run ON workflow_tasks(run_id, node_id, attempt)")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workflow_evidence (
                        evidence_id TEXT PRIMARY KEY,
                        run_id TEXT NOT NULL,
                        workspace_id TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        source_revision TEXT,
                        title TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        data_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_wf_ev_run ON workflow_evidence(run_id, workspace_id)")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workflow_effects (
                        effect_id TEXT PRIMARY KEY,
                        run_id TEXT NOT NULL,
                        workspace_id TEXT NOT NULL,
                        dispatch_key TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        status TEXT NOT NULL,
                        destination_json TEXT NOT NULL,
                        receipt_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_wf_eff_run ON workflow_effects(run_id, dispatch_key)")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workflow_idempotency (
                        run_id TEXT NOT NULL,
                        endpoint TEXT NOT NULL,
                        idempotency_key TEXT NOT NULL,
                        request_hash TEXT NOT NULL,
                        status_code INTEGER NOT NULL,
                        response_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        PRIMARY KEY (run_id, endpoint, idempotency_key)
                    )
                    """
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def _seed_default_template(self) -> None:
        digest_val = _canon_digest(DEFAULT_TEMPLATE_V1)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT 1 FROM workflow_templates WHERE template_id=? AND version=1",
                    (DEFAULT_TEMPLATE_V1["template_id"],),
                ).fetchone()
                if not existing:
                    conn.execute(
                        "INSERT INTO workflow_templates VALUES (?,?,?,?,?,?)",
                        (
                            DEFAULT_TEMPLATE_V1["template_id"],
                            1,
                            digest_val,
                            json.dumps(DEFAULT_TEMPLATE_V1, sort_keys=True),
                            "published",
                            _now_iso(),
                        ),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------------ templates
    def get_template(self, template_id: str = "s3-pab-remediation", version: Optional[int] = None) -> Dict[str, Any]:
        with closing(self._connect()) as conn:
            if version is not None:
                row = conn.execute(
                    "SELECT template_id, version, digest, definition_json, status, published_at "
                    "FROM workflow_templates WHERE template_id=? AND version=?",
                    (template_id, int(version)),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT template_id, version, digest, definition_json, status, published_at "
                    "FROM workflow_templates WHERE template_id=? AND status='published' ORDER BY version DESC LIMIT 1",
                    (template_id,),
                ).fetchone()
        if not row:
            raise WorkflowNotFoundError(f"Workflow template {template_id!r} (version={version}) not found.")
        return {
            "template_id": row["template_id"],
            "version": row["version"],
            "digest": row["digest"],
            "definition": json.loads(row["definition_json"]),
            "status": row["status"],
            "published_at": row["published_at"],
        }

    def list_templates(self) -> List[Dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT template_id, version, digest, definition_json, status, published_at "
                "FROM workflow_templates ORDER BY template_id, version DESC"
            ).fetchall()
        return [
            {
                "template_id": r["template_id"],
                "version": r["version"],
                "digest": r["digest"],
                "definition": json.loads(r["definition_json"]),
                "status": r["status"],
                "published_at": r["published_at"],
            }
            for r in rows
        ]

    def publish_template_version(self, template_id: str, definition: Dict[str, Any]) -> Dict[str, Any]:
        ok, errs = validate_template_definition(definition)
        if not ok:
            raise ValueError("; ".join(errs))
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) AS max_v FROM workflow_templates WHERE template_id=?",
                    (template_id,),
                ).fetchone()
                next_ver = int(row["max_v"]) + 1
                defn = dict(definition, template_id=template_id, version=next_ver)
                dg = _canon_digest(defn)
                now = _now_iso()
                conn.execute(
                    "INSERT INTO workflow_templates VALUES (?,?,?,?,?,?)",
                    (template_id, next_ver, dg, json.dumps(defn, sort_keys=True), "published", now),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self.get_template(template_id, version=next_ver)

    # ------------------------------------------------------------------ runs
    def _row_to_run(self, row: sqlite3.Row) -> Dict[str, Any]:
        state = json.loads(row["state_json"])
        state.setdefault("agent_trace", [])
        return {
            "run_id": row["run_id"],
            "workspace_id": row["workspace_id"],
            "scan_id": row["scan_id"],
            "source_revision": row["source_revision"],
            "finding_id": row["finding_id"],
            "finding_identity": json.loads(row["finding_identity_json"]),
            "rule_id": row["rule_id"],
            "resource_id": row["resource_id"],
            "resource_address": row["resource_address"],
            "template_id": row["template_id"],
            "template_version": row["template_version"],
            "template_digest": row["template_digest"],
            "status": row["status"],
            "revision": row["revision"],
            "is_simulated": bool(row["is_simulated"]),
            "execution_profile": row["execution_profile"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            **state,
        }

    def create_run(
        self,
        *,
        workspace_id: str,
        scan_id: Optional[str],
        source_revision: Optional[str],
        finding_id: str,
        finding_identity: Any,
        rule_id: str,
        resource_id: Optional[str],
        resource_address: Optional[str],
        template_id: str = "s3-pab-remediation",
        is_simulated: bool = False,
        execution_profile: str = "rules_only",
        idempotency_key: Optional[str] = None,
        initial_state: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Dict[str, Any], bool]:
        """Create a run atomically; if `idempotency_key` matches an existing run in the workspace, return it."""
        tpl = self.get_template(template_id)
        now = _now_iso()
        run_id = f"wfr-{uuid.uuid4().hex[:12]}"
        state = copy.deepcopy(initial_state or {})
        state.setdefault("timeline", [])
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if idempotency_key:
                    existing = conn.execute(
                        "SELECT * FROM workflow_runs WHERE workspace_id=? AND start_idempotency_key=?",
                        (workspace_id, idempotency_key),
                    ).fetchone()
                    if existing:
                        existing_run = self._row_to_run(existing)
                        if existing_run["finding_id"] != finding_id or existing_run["rule_id"] != rule_id:
                            conn.execute("ROLLBACK")
                            raise WorkflowConflictError(
                                "Idempotency key already used for a different finding or rule."
                            )
                        conn.execute("COMMIT")
                        return existing_run, False
                conn.execute(
                    """
                    INSERT INTO workflow_runs (
                        run_id, workspace_id, scan_id, source_revision, finding_id,
                        finding_identity_json, rule_id, resource_id, resource_address,
                        template_id, template_version, template_digest, status, revision,
                        is_simulated, execution_profile, start_idempotency_key,
                        created_at, updated_at, state_json
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        run_id,
                        workspace_id,
                        scan_id,
                        source_revision,
                        finding_id,
                        json.dumps(finding_identity, sort_keys=True),
                        rule_id,
                        resource_id,
                        resource_address,
                        tpl["template_id"],
                        tpl["version"],
                        tpl["digest"],
                        "queued",
                        1,
                        1 if is_simulated else 0,
                        execution_profile,
                        idempotency_key,
                        now,
                        now,
                        json.dumps(state, sort_keys=True),
                    ),
                )
                row = conn.execute("SELECT * FROM workflow_runs WHERE run_id=?", (run_id,)).fetchone()
                conn.execute("COMMIT")
                return self._row_to_run(row), True
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

    def get_run(self, run_id: str, *, workspace_id: Optional[str] = None) -> Dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM workflow_runs WHERE run_id=?", (run_id,)).fetchone()
            if not row:
                raise WorkflowNotFoundError(f"Workflow run {run_id!r} not found.")
            if workspace_id is not None and row["workspace_id"] != workspace_id:
                raise WorkspaceAccessError("Workflow run belongs to another workspace.")
            tasks = conn.execute(
                "SELECT task_id, node_id, attempt, expected_run_revision, status, lease_owner, "
                "lease_expires_at, result_json, started_at, finished_at "
                "FROM workflow_tasks WHERE run_id=? ORDER BY started_at ASC, attempt ASC",
                (run_id,),
            ).fetchall()
            effects = conn.execute(
                "SELECT effect_id, dispatch_key, kind, status, destination_json, receipt_json, created_at, updated_at "
                "FROM workflow_effects WHERE run_id=? ORDER BY created_at ASC",
                (run_id,),
            ).fetchall()
            ev_rows = conn.execute(
                "SELECT evidence_id, kind, source_revision, title, summary, created_at "
                "FROM workflow_evidence WHERE run_id=? ORDER BY created_at ASC",
                (run_id,),
            ).fetchall()

        run = self._row_to_run(row)
        run["tasks"] = [
            {
                "task_id": t["task_id"],
                "node_id": t["node_id"],
                "attempt": t["attempt"],
                "expected_run_revision": t["expected_run_revision"],
                "status": t["status"],
                "lease_owner": t["lease_owner"],
                "lease_expires_at": t["lease_expires_at"],
                "result": json.loads(t["result_json"]) if t["result_json"] else None,
                "started_at": t["started_at"],
                "finished_at": t["finished_at"],
            }
            for t in tasks
        ]
        run["effects"] = [
            {
                "effect_id": e["effect_id"],
                "dispatch_key": e["dispatch_key"],
                "kind": e["kind"],
                "status": e["status"],
                "destination": json.loads(e["destination_json"]),
                "receipt": json.loads(e["receipt_json"]),
                "created_at": e["created_at"],
                "updated_at": e["updated_at"],
            }
            for e in effects
        ]
        run["evidence_refs"] = [
            {
                "evidence_id": ev["evidence_id"],
                "kind": ev["kind"],
                "source_revision": ev["source_revision"],
                "title": ev["title"],
                "summary": ev["summary"],
                "created_at": ev["created_at"],
            }
            for ev in ev_rows
        ]
        return run

    def list_runs(
        self,
        *,
        workspace_id: str,
        limit: int = 100,
        status: Optional[str] = None,
        finding_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM workflow_runs WHERE workspace_id=?"
        args: List[Any] = [workspace_id]
        if status:
            sql += " AND status=?"
            args.append(status)
        if finding_id:
            sql += " AND finding_id=?"
            args.append(finding_id)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        args.append(max(1, min(int(limit), 500)))
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, args).fetchall()
        return [self._row_to_run(r) for r in rows]

    def transition_run(
        self,
        run_id: str,
        *,
        workspace_id: str,
        expected_revision: int,
        new_status: Optional[str] = None,
        patch_state: Optional[Dict[str, Any]] = None,
        timeline_event: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Atomically update status/state only if current revision == expected_revision."""
        now = _now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM workflow_runs WHERE run_id=?", (run_id,)).fetchone()
                if not row:
                    raise WorkflowNotFoundError(f"Workflow run {run_id!r} not found.")
                if row["workspace_id"] != workspace_id:
                    raise WorkspaceAccessError("Workflow run belongs to another workspace.")
                if int(row["revision"]) != int(expected_revision):
                    raise WorkflowConflictError(
                        f"Stale workflow revision: expected {expected_revision}, actual {row['revision']}. Refresh and retry."
                    )
                state = json.loads(row["state_json"])
                if patch_state:
                    for k, v in patch_state.items():
                        state[k] = v
                if timeline_event:
                    tl = list(state.get("timeline") or [])
                    tl.append({"at": now, "revision": int(expected_revision) + 1, **timeline_event})
                    state["timeline"] = tl
                next_status = new_status or row["status"]
                next_rev = int(row["revision"]) + 1
                cur = conn.execute(
                    "UPDATE workflow_runs SET status=?, revision=?, updated_at=?, state_json=? "
                    "WHERE run_id=? AND revision=?",
                    (next_status, next_rev, now, json.dumps(state, sort_keys=True), run_id, expected_revision),
                )
                if cur.rowcount != 1:
                    raise WorkflowConflictError("Concurrent modification detected during transition.")
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
        return self.get_run(run_id, workspace_id=workspace_id)

    def record_trace_step(
        self,
        run_id: str,
        *,
        workspace_id: str,
        step_id: str,
        agent: str,
        title: str,
        status: str,
        thought: str,
        observation: Optional[str] = None,
        tool: Optional[str] = None,
        status_override: Optional[str] = None,
    ) -> None:
        """Upsert a structured agent thinking/execution step in state_json without bumping revision."""
        now = _now_iso()
        entry: Dict[str, Any] = {
            "step_id": step_id,
            "agent": agent,
            "title": title,
            "status": status,
            "thought": str(thought or "")[:600],
            "observation": str(observation)[:600] if observation else None,
            "tool": tool,
            "updated_at": now,
        }
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT status, revision, state_json FROM workflow_runs WHERE run_id=? AND workspace_id=?",
                    (run_id, workspace_id),
                ).fetchone()
                if not row:
                    conn.execute("COMMIT")
                    return
                if row["status"] == "cancelled":
                    conn.execute("COMMIT")
                    return
                state = json.loads(row["state_json"])
                trace = list(state.get("agent_trace") or [])
                idx = next((i for i, item in enumerate(trace) if item.get("step_id") == step_id), None)
                if idx is not None:
                    entry["started_at"] = trace[idx].get("started_at") or now
                    trace[idx] = entry
                else:
                    entry["started_at"] = now
                    trace.append(entry)
                state["agent_trace"] = trace[-40:]
                next_status = status_override if (status_override and row["status"] != "cancelled") else row["status"]
                conn.execute(
                    "UPDATE workflow_runs SET status=?, updated_at=?, state_json=? WHERE run_id=? AND revision=?",
                    (next_status, now, json.dumps(state, sort_keys=True), run_id, row["revision"]),
                )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

    # ------------------------------------------------------------------ tasks & leases
    def create_task(
        self,
        run_id: str,
        *,
        node_id: str,
        expected_run_revision: int,
        lease_owner: str = "coordinator",
        lease_seconds: int = 30,
    ) -> Dict[str, Any]:
        now = _now_iso()
        exp = _future_iso(lease_seconds)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT COALESCE(MAX(attempt), 0) AS max_a FROM workflow_tasks WHERE run_id=? AND node_id=?",
                    (run_id, node_id),
                ).fetchone()
                attempt = int(row["max_a"]) + 1
                task_id = f"wft-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    "INSERT INTO workflow_tasks VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (task_id, run_id, node_id, attempt, expected_run_revision, "leased", lease_owner, exp, None, now, None),
                )
                conn.execute("COMMIT")
                return {
                    "task_id": task_id,
                    "run_id": run_id,
                    "node_id": node_id,
                    "attempt": attempt,
                    "expected_run_revision": expected_run_revision,
                    "status": "leased",
                    "lease_owner": lease_owner,
                    "lease_expires_at": exp,
                    "started_at": now,
                }
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def complete_task(
        self,
        task_id: str,
        *,
        expected_run_revision: int,
        status: str,
        result: Dict[str, Any],
    ) -> Tuple[bool, str]:
        """Complete a task atomically; reject stale completion if run revision moved or lease expired."""
        now = _now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                t = conn.execute("SELECT * FROM workflow_tasks WHERE task_id=?", (task_id,)).fetchone()
                if not t:
                    conn.execute("COMMIT")
                    return False, "task_not_found"
                if t["status"] != "leased":
                    conn.execute("COMMIT")
                    return False, f"duplicate_or_final:{t['status']}"
                run = conn.execute("SELECT revision, status FROM workflow_runs WHERE run_id=?", (t["run_id"],)).fetchone()
                if not run:
                    conn.execute("COMMIT")
                    return False, "run_not_found"
                if run["status"] == "cancelled":
                    conn.execute(
                        "UPDATE workflow_tasks SET status='cancelled', result_json=?, finished_at=? WHERE task_id=?",
                        (json.dumps(result, sort_keys=True), now, task_id),
                    )
                    conn.execute("COMMIT")
                    return False, "run_cancelled"
                if int(run["revision"]) != int(expected_run_revision):
                    conn.execute(
                        "UPDATE workflow_tasks SET status='stale', result_json=?, finished_at=? WHERE task_id=?",
                        (json.dumps(result, sort_keys=True), now, task_id),
                    )
                    conn.execute("COMMIT")
                    return False, "stale_run_revision"
                if t["lease_expires_at"] and t["lease_expires_at"] < now:
                    conn.execute(
                        "UPDATE workflow_tasks SET status='failed', result_json=?, finished_at=? WHERE task_id=?",
                        (json.dumps({"error": "lease_expired", **result}, sort_keys=True), now, task_id),
                    )
                    conn.execute("COMMIT")
                    return False, "lease_expired"
                conn.execute(
                    "UPDATE workflow_tasks SET status=?, result_json=?, finished_at=? WHERE task_id=?",
                    (status, json.dumps(result, sort_keys=True), now, task_id),
                )
                conn.execute("COMMIT")
                return True, "accepted"
            except Exception:
                conn.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------------ scoped evidence
    def add_evidence(
        self,
        *,
        run_id: str,
        workspace_id: str,
        kind: str,
        source_revision: Optional[str],
        title: str,
        summary: str,
        data: Dict[str, Any],
    ) -> Dict[str, Any]:
        ev_id = f"ev-{uuid.uuid4().hex[:12]}"
        now = _now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT INTO workflow_evidence VALUES (?,?,?,?,?,?,?,?,?)",
                    (ev_id, run_id, workspace_id, kind, source_revision, title, summary, json.dumps(data, sort_keys=True), now),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {
            "evidence_id": ev_id,
            "run_id": run_id,
            "kind": kind,
            "source_revision": source_revision,
            "title": title,
            "summary": summary,
            "created_at": now,
        }

    def get_evidence(self, run_id: str, evidence_id: str, *, workspace_id: str) -> Dict[str, Any]:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM workflow_evidence WHERE evidence_id=? AND run_id=?",
                (evidence_id, run_id),
            ).fetchone()
        if not row:
            raise WorkflowNotFoundError(f"Evidence {evidence_id!r} not found.")
        if row["workspace_id"] != workspace_id:
            raise WorkspaceAccessError("Evidence belongs to another workspace.")
        return {
            "evidence_id": row["evidence_id"],
            "run_id": row["run_id"],
            "workspace_id": row["workspace_id"],
            "kind": row["kind"],
            "source_revision": row["source_revision"],
            "title": row["title"],
            "summary": row["summary"],
            "data": json.loads(row["data_json"]),
            "created_at": row["created_at"],
        }

    # ------------------------------------------------------------------ outbox effects & idempotency
    def record_effect(
        self,
        *,
        run_id: str,
        workspace_id: str,
        dispatch_key: str,
        kind: str,
        status: str,
        destination: Dict[str, Any],
        receipt: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        eff_id = f"eff-{uuid.uuid4().hex[:12]}"
        now = _now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT * FROM workflow_effects WHERE run_id=? AND dispatch_key=?",
                    (run_id, dispatch_key),
                ).fetchone()
                if existing:
                    conn.execute(
                        "UPDATE workflow_effects SET status=?, receipt_json=?, updated_at=? WHERE effect_id=?",
                        (status, json.dumps(receipt or {}, sort_keys=True), now, existing["effect_id"]),
                    )
                    eff_id = existing["effect_id"]
                else:
                    conn.execute(
                        "INSERT INTO workflow_effects VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (
                            eff_id,
                            run_id,
                            workspace_id,
                            dispatch_key,
                            kind,
                            status,
                            json.dumps(destination, sort_keys=True),
                            json.dumps(receipt or {}, sort_keys=True),
                            now,
                            now,
                        ),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {"effect_id": eff_id, "dispatch_key": dispatch_key, "status": status, "receipt": receipt or {}}

    def check_idempotency(
        self, run_id: str, endpoint: str, idempotency_key: Optional[str], payload: Any
    ) -> Optional[Tuple[int, Dict[str, Any]]]:
        if not idempotency_key:
            return None
        req_hash = _canon_digest(payload)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT request_hash, status_code, response_json FROM workflow_idempotency "
                "WHERE run_id=? AND endpoint=? AND idempotency_key=?",
                (run_id, endpoint, idempotency_key),
            ).fetchone()
        if not row:
            return None
        if row["request_hash"] != req_hash:
            raise WorkflowConflictError("Idempotency-Key reused with a different request payload.")
        return int(row["status_code"]), json.loads(row["response_json"])

    def save_idempotency(
        self, run_id: str, endpoint: str, idempotency_key: Optional[str], payload: Any, status_code: int, response: Dict[str, Any]
    ) -> None:
        if not idempotency_key:
            return
        req_hash = _canon_digest(payload)
        now = _now_iso()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO workflow_idempotency VALUES (?,?,?,?,?,?,?)",
                    (run_id, endpoint, idempotency_key, req_hash, int(status_code), json.dumps(response, sort_keys=True), now),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
