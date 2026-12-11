"""Customer-local, metadata-only advisory evidence for AWS inventory.

Only the closed vocabulary below reaches SQLite. All revisions are retained until
their declared retention deadline. Independent producers can disagree.
"""

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from local_engine.review import digest


CLASSIFICATIONS = {"public", "internal", "personal", "pii", "sensitive", "confidential", "restricted"}
SENSITIVE = CLASSIFICATIONS - {"public", "internal"}
SOURCES = {
    "owner_catalog": ("classification", CLASSIFICATIONS),
    "macie": ("classification", {"personal", "pii", "sensitive"}),
    "owner_access": ("intent", {"private", "approved_external", "approved_public", "unknown"}),
    "access_analyzer": ("access", {"public", "external", "internal", "unknown"}),
    "owner_retention": ("purpose", {"legal_hold", "backup", "standby", "scheduled_use", "review_requested"}),
    "cloudtrail": ("event", {"bucket_policy_changed", "public_access_block_changed"}),
    "guardduty": ("event", {"unusual_access", "credential_alert"}),
    "firewall": ("event", {"flow_alert"}),
}
BUCKET_SOURCES = {"macie", "owner_access", "access_analyzer", "cloudtrail"}
FIELDS = {"source", "record_id", "revision", "observed_at", "expires_at", "retain_until",
          "account_id", "region", "resource_id", "value", "inspection_scope"}
ID = re.compile(r"[a-zA-Z0-9_.:-]{1,128}")


def timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("A timezone-aware ISO 8601 timestamp is required")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError
        return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        raise ValueError("A timezone-aware ISO 8601 timestamp is required") from None


def now_utc():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def asset_key(row):
    facts = row.get("details") or {}
    return digest([row.get("account_id"), row.get("region"), row["type"], row["resource_id"],
                   facts.get("creation_time") or row.get("scope_scan")])


def validate(batch, inventory, now):
    if not isinstance(batch, list) or not 1 <= len(batch) <= 500:
        raise ValueError("Import between 1 and 500 metadata records")
    assets = {(r["account_id"], r["region"], r["resource_id"]): r for r in inventory if r.get("source") == "live"}
    normalized = []
    for record in batch:
        if not isinstance(record, dict) or set(record) != FIELDS:
            raise ValueError("Each record must contain exactly the documented metadata fields")
        if any(not isinstance(record[k], str) for k in FIELDS - {"revision"}):
            raise ValueError("Metadata fields must be strings")
        source, value = record["source"], record["value"]
        if source not in SOURCES or value not in SOURCES[source][1]:
            raise ValueError("Unsupported source or value")
        if not ID.fullmatch(record["record_id"]):
            raise ValueError("Expected an opaque source record ID")
        if type(record["revision"]) is not int or not 1 <= record["revision"] <= 2**31-1:
            raise ValueError("Revision must be a positive 32-bit integer")
        row = assets.get((record["account_id"], record["region"], record["resource_id"]))
        if not row or (source in BUCKET_SOURCES and row["type"] != "aws_s3_bucket"):
            raise ValueError("Observation target is outside the current supported inventory")
        scope = record["inspection_scope"]
        if scope not in {"asset_metadata", "sample", "owner_attestation", "event"}:
            raise ValueError("Unsupported inspection scope")
        allowed_scope = {"owner_catalog": {"owner_attestation", "asset_metadata"},
                         "macie": {"sample"}, "owner_access": {"owner_attestation"},
                         "owner_retention": {"owner_attestation"}, "access_analyzer": {"asset_metadata"}}
        if scope not in allowed_scope.get(source, {"event"}):
            raise ValueError("Inspection scope is incompatible with the source")
        observed, expires, retain = (timestamp(record[k]) for k in ("observed_at", "expires_at", "retain_until"))
        if observed > now or not observed < expires <= retain or retain <= now:
            raise ValueError("Invalid observation, expiry or retention window")
        item = dict(record, observed_at=observed, expires_at=expires, retain_until=retain)
        normalized.append((asset_key(row), item))
    return normalized


class AdvisoryStore:
    def __init__(self, path):
        self.path = str(path)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS advisory_observations (
                workspace TEXT NOT NULL, asset TEXT NOT NULL, source TEXT NOT NULL,
                record_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL,
                received TEXT NOT NULL, retain_until TEXT NOT NULL,
                PRIMARY KEY (workspace, asset, source, record_id, revision))""")
            conn.execute("""CREATE TABLE IF NOT EXISTS advisory_followups (
                workspace TEXT NOT NULL, asset TEXT NOT NULL, source TEXT NOT NULL,
                record_id TEXT NOT NULL, revision INTEGER NOT NULL, requested TEXT NOT NULL,
                retain_until TEXT NOT NULL, scan_id TEXT, checked_at TEXT,
                PRIMARY KEY (workspace, asset, source, record_id))""")
            conn.execute("""CREATE INDEX IF NOT EXISTS advisory_expiry ON advisory_observations(retain_until)""")

    def import_records(self, workspace, inventory, batch):
        now = now_utc()
        records = validate(batch, inventory, now)
        inserted = 0
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM advisory_observations WHERE retain_until <= ?", (now,))
            for asset, row in records:
                # Scope producer keys to the asset. Never store a supplied record ID verbatim.
                record_id = digest(row["record_id"])
                key = (workspace, asset, row["source"], record_id, row["revision"])
                body = json.dumps(dict(row, record_id=record_id), sort_keys=True)
                incompatible = conn.execute("""SELECT 1 FROM advisory_observations WHERE
                    workspace=? AND asset=? AND source=? AND record_id=? AND
                    ((revision < ? AND retain_until > ?) OR (revision > ? AND retain_until < ?))""",
                    (*key[:4], row["revision"], row["retain_until"], row["revision"], row["retain_until"])).fetchone()
                if incompatible:
                    raise ValueError("A later revision must cover the retention window of prior revisions")
                prior = conn.execute("""SELECT payload FROM advisory_observations WHERE
                    workspace=? AND asset=? AND source=? AND record_id=? AND revision=?""", key).fetchone()
                if prior:
                    if prior[0] != body:
                        raise ValueError("A previously received revision has different metadata")
                    continue
                conn.execute("INSERT INTO advisory_observations VALUES (?,?,?,?,?,?,?,?)",
                             (*key, body, now, row["retain_until"]))
                if SOURCES[row["source"]][0] == "event":
                    conn.execute("""INSERT INTO advisory_followups
                        (workspace,asset,source,record_id,revision,requested,retain_until) VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(workspace,asset,source,record_id) DO UPDATE SET
                        revision=excluded.revision, requested=excluded.requested, retain_until=excluded.retain_until,
                        scan_id=NULL, checked_at=NULL WHERE excluded.revision > advisory_followups.revision""",
                        (*key, now, row["retain_until"]))
                inserted += 1
        return {"inserted": inserted, "duplicates": len(batch) - inserted}

    def reconcile(self, workspace, inventory, scan_id, scan_started):
        """Link follow-ups to a later covered config read. The threat itself still needs an analyst."""
        now = now_utc()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("DELETE FROM advisory_followups WHERE retain_until <= ?", (now,))
            for row in inventory:
                facts = row.get("details") or {}
                if row.get("type") != "aws_s3_bucket":
                    continue
                for source in ("cloudtrail", "guardduty", "firewall"):
                    if facts.get("policy_is_public") is None or facts.get("bucket_public_access_block") is None:
                        continue
                    conn.execute("""UPDATE advisory_followups SET scan_id=?, checked_at=?
                        WHERE workspace=? AND asset=? AND source=? AND requested < ? AND scan_id IS NULL""",
                        (scan_id, now, workspace, asset_key(row), source, scan_started))

    def latest(self, workspace):
        now = now_utc()
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("DELETE FROM advisory_observations WHERE retain_until <= ?", (now,))
            conn.execute("DELETE FROM advisory_followups WHERE retain_until <= ?", (now,))
            followups = {(a, s, i): scan for a, s, i, scan in conn.execute(
                "SELECT asset,source,record_id,scan_id FROM advisory_followups WHERE workspace=?", (workspace,))}
            rows = conn.execute("""SELECT asset, payload, received FROM
                (SELECT *, ROW_NUMBER() OVER (PARTITION BY asset, source, record_id ORDER BY revision DESC) AS rn
                 FROM advisory_observations WHERE workspace=?) WHERE rn=1
                 ORDER BY asset, source, record_id""", (workspace,)).fetchall()
        by_asset = {}
        for asset, body, received in rows:
            item = json.loads(body)
            item.update(received_at=received, stale=item["expires_at"] <= now)
            key = (asset, item["source"], item["record_id"])
            if key in followups:
                item["reread_scan_id"] = followups[key]
                item["followup"] = "configuration_reread" if followups[key] else "awaiting_rescan"
            by_asset.setdefault(asset, []).append(item)
        return by_asset


def assess_assets(inventory, evidence):
    rows = []
    for asset in inventory:
        if asset.get("source") != "live":
            continue
        facts = asset.get("details") or {}
        key = asset_key(asset)
        observations = evidence.get(key, [])
        if asset["type"] not in {"aws_s3_bucket", "aws_ebs_volume", "aws_eip", "aws_db_snapshot",
                                 "aws_db_cluster_snapshot"} and not observations:
            continue
        current = [r for r in observations if not r["stale"]]
        def values(family):
            return {r["value"] for r in current if SOURCES[r["source"]][0] == family}

        classes = values("classification")
        if asset.get("data_class") in CLASSIFICATIONS:
            classes.add(asset["data_class"])
        access, intents, purposes = values("access"), values("intent"), values("purpose")
        exposure = facts.get("effective_exposure", "unknown")
        actions = []
        if "legal_hold" in purposes:
            actions.append("Preserve asset under legal hold")
        elif purposes & {"backup", "standby", "scheduled_use"}:
            actions.append("Preserve for documented business use")
        if not actions and asset["type"] in {"aws_ebs_volume", "aws_eip"}:
            state = facts.get("attachment_state")
            actions.append({"unattached": "Ask owner to review unused asset",
                            "attached": "Currently attached"}.get(state, "Check attachment evidence"))
        if len(intents) > 1 or len(classes) > 1:
            actions.append("Resolve conflicting evidence")
        if exposure == "public" or access & {"public", "external"}:
            expected = "approved_public" if exposure == "public" or "public" in access else "approved_external"
            if intents == {expected}:
                actions.append("Review approved sharing and required access")
            elif intents == {"private"} and classes & SENSITIVE:
                actions.append("Review excessive access to sensitive data")
            else:
                actions.append("Confirm sharing with the data owner")
        if values("event"):
            actions.append("Investigate signal and reread current configuration")
        if not actions:
            actions.append("Review access evidence" if classes else "Obtain classification evidence")
        rows.append({"asset_key": key, "resource_id": asset["resource_id"], "account_id": asset["account_id"],
                     "region": asset["region"], "type": asset["type"], "classifications": sorted(classes),
                     "exposure": exposure, "intent": sorted(intents), "recommendation": actions[0],
                     "review_actions": actions,
                     "tag_class": asset.get("data_class"), "facts": {k: facts[k] for k in
                     ("creation_time", "attachment_state", "detached_since", "encryption_algorithm",
                      "logging_enabled", "effective_exposure_note", "unreadable_controls", "encrypted",
                      "snapshot_type", "source_database", "snapshot_shared") if k in facts},
                     "observations": observations})
    return rows
