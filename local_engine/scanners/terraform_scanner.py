"""Pure-Python Terraform (.tf / .tf.json / .tfvars) scanner mapped to ARGUS Rego schemas & Attack Graph rows."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from local_engine.graph.inmemory_session import LocalCartographySession
from local_engine.paths import find_opa_binary, get_policy_dir

try:
    import hcl2  # type: ignore

    HCL2_AVAILABLE = True
except Exception:
    hcl2 = None
    HCL2_AVAILABLE = False

try:
    from ml.real_data.rego_runner import evaluate as opa_evaluate

    REGO_RUNNER_AVAILABLE = True
except Exception:
    opa_evaluate = None
    REGO_RUNNER_AVAILABLE = False


_PUBLIC_ACL_VALUES = {"public-read", "public-read-write", "authenticated-read"}


def _extract_hcl_snippet(text: str, rtype: str, rname: str, keyword: str = "resource") -> str:
    """Extract the exact resource/data HCL block from source text by brace balancing."""
    pattern = re.compile(
        rf'{re.escape(keyword)}\s+"{re.escape(rtype)}"\s+"{re.escape(rname)}"\s*\{{'
    )
    m = pattern.search(text)
    if not m:
        return f'{keyword} "{rtype}" "{rname}" {{ ... }}'
    start = m.start()
    depth = 0
    end = len(text)
    for idx in range(m.end() - 1, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = idx + 1
                break
    return text[start:end].strip()


def _strip_quotes(s: str) -> str:
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1]
    return s


def _clean_hcl_obj(obj: Any) -> Any:
    """Recursively normalize python-hcl2 v8 output (strip literal quotes and __is_block__)."""
    if isinstance(obj, dict):
        return {
            _strip_quotes(str(k)): _clean_hcl_obj(v)
            for k, v in obj.items()
            if k != "__is_block__"
        }
    if isinstance(obj, list):
        return [_clean_hcl_obj(v) for v in obj]
    if isinstance(obj, str):
        return _strip_quotes(obj)
    return obj


def _unwrap_str(
    val: Any,
    default: str = "",
    tf_vars: Optional[Dict[str, str]] = None,
    tf_locals: Optional[Dict[str, str]] = None,
) -> str:
    if isinstance(val, list):
        val = val[0] if val else default
    if val is None:
        return default
    s = _strip_quotes(str(val)).strip()

    if tf_vars:
        # Handle composite interpolations like "${var.env}-citizen-kyc"
        def _repl(match: re.Match[str]) -> str:
            vname = match.group(1).strip()
            return tf_vars.get(vname, match.group(0))

        s = re.sub(r"\$\{var\.([A-Za-z0-9_-]+)\}", _repl, s)

    if tf_locals:
        def _repl_local(match: re.Match[str]) -> str:
            lname = match.group(1).strip()
            return tf_locals.get(lname, match.group(0))

        s = re.sub(r"\$\{local\.([A-Za-z0-9_-]+)\}", _repl_local, s)

    inner = s[2:-1].strip() if (s.startswith("${") and s.endswith("}")) else s
    if tf_vars and inner.startswith("var."):
        vname = inner[4:].strip()
        if vname in tf_vars:
            return tf_vars[vname]
    if tf_locals and inner.startswith("local."):
        lname = inner[6:].strip()
        if lname in tf_locals:
            return tf_locals[lname]
    return s


def _is_unresolved_expr(s: str) -> bool:
    t = s.strip()
    return "${" in t or t.startswith("var.") or t.startswith("local.")


def _az_to_region(az: str, default_region: str) -> str:
    s = (az or "").strip()
    if not s:
        return default_region
    m = re.match(r"^([a-z]{2}-[a-z-]+-\d+)[a-z]$", s)
    if m:
        return m.group(1)
    if re.match(r"^[a-z]{2}-[a-z-]+-\d+$", s):
        return s
    return default_region


def _unwrap_bool(val: Any, default: bool = False, tf_vars: Optional[Dict[str, str]] = None) -> bool:
    if isinstance(val, list):
        val = val[0] if val else default
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        resolved = _unwrap_str(val, str(default).lower(), tf_vars).strip().lower()
        if resolved in ("true", "1", "yes"):
            return True
        if resolved in ("false", "0", "no"):
            return False
        return default
    return bool(val) if val is not None else default


def _safe_int(val: Any, default: int, tf_vars: Optional[Dict[str, str]] = None) -> int:
    if isinstance(val, list):
        val = val[0] if val else default
    if val is None:
        return default
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return int(val)
    try:
        resolved = _unwrap_str(val, str(default), tf_vars)
        return int(float(resolved))
    except Exception:
        return default


def _as_list(val: Any) -> List[Any]:
    if val is None:
        return []
    return list(val) if isinstance(val, list) else [val]


def _resolve_bucket_ref(
    raw_ref: Any,
    by_tf_name: Dict[str, str],
    *,
    by_dir_tf_name: Optional[Dict[Tuple[str, str], str]] = None,
    by_scope_tf_name: Optional[Dict[Tuple[str, str], str]] = None,
    scope_prefix: str = "",
    source_dir: str = "",
    tf_vars: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    s = _unwrap_str(raw_ref, "", tf_vars).strip()
    if s.startswith("${") and s.endswith("}"):
        s = s[2:-1].strip()
    if not s:
        return None
    m = re.search(r"aws_s3_bucket\.([A-Za-z0-9_-]+)(?:\[[^\]]+\])?\.", s)
    if m:
        rname = m.group(1)
        if scope_prefix and by_scope_tf_name and (scope_prefix, rname) in by_scope_tf_name:
            return by_scope_tf_name[(scope_prefix, rname)]
        if by_dir_tf_name and (source_dir, rname) in by_dir_tf_name:
            return by_dir_tf_name[(source_dir, rname)]
        return by_tf_name.get(rname, rname)
    return s


def _convert_data_policy_doc(attrs: Dict[str, Any], tf_vars: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Convert HCL `data "aws_iam_policy_document"` block into IAM JSON document format."""
    stmts: List[Dict[str, Any]] = []
    for raw_st in _as_list(attrs.get("statement")):
        if not isinstance(raw_st, dict):
            continue
        effect = _unwrap_str(raw_st.get("effect"), "Allow", tf_vars) or "Allow"
        actions = [
            _unwrap_str(a, "", tf_vars)
            for a in (_as_list(raw_st.get("actions")) + _as_list(raw_st.get("action")))
            if _unwrap_str(a, "", tf_vars)
        ]
        resources = [
            _unwrap_str(r, "", tf_vars)
            for r in (_as_list(raw_st.get("resources")) + _as_list(raw_st.get("resource")))
            if _unwrap_str(r, "", tf_vars)
        ]
        stmt_obj: Dict[str, Any] = {
            "Sid": _unwrap_str(raw_st.get("sid"), "", tf_vars) or None,
            "Effect": effect,
            "Action": actions,
            "Resource": resources,
        }
        principals_dict: Dict[str, List[str]] = {}
        for pr in _as_list(raw_st.get("principals")):
            if not isinstance(pr, dict):
                continue
            ptype = _unwrap_str(pr.get("type"), "AWS", tf_vars) or "AWS"
            pids = [_unwrap_str(x, "", tf_vars) for x in _as_list(pr.get("identifiers")) if _unwrap_str(x, "", tf_vars)]
            if pids:
                principals_dict.setdefault(ptype, []).extend(pids)
        if principals_dict:
            stmt_obj["Principal"] = principals_dict
        stmts.append(stmt_obj)
    return {"Version": "2012-10-17", "Statement": stmts}


def _parse_policy_json(
    raw_policy: Any,
    *,
    data_docs: Optional[Dict[str, Dict[str, Any]]] = None,
    tf_vars: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    if isinstance(raw_policy, dict):
        return _clean_hcl_obj(raw_policy)
    s = _unwrap_str(raw_policy, "", tf_vars).strip()
    if not s:
        return {}

    # Resolve data.aws_iam_policy_document.<name>.json references
    inner_expr = s[2:-1].strip() if (s.startswith("${") and s.endswith("}")) else s
    m_doc = re.search(r"data\.aws_iam_policy_document\.([A-Za-z0-9_-]+)\.json", inner_expr)
    if m_doc and data_docs and m_doc.group(1) in data_docs:
        return data_docs[m_doc.group(1)]

    if s.startswith("${jsonencode(") and s.endswith(")}"):
        inner = s[len("${jsonencode(") : -2].strip()
        if HCL2_AVAILABLE and hcl2 is not None:
            try:
                parsed_inner = _clean_hcl_obj(hcl2.loads(f"doc = {inner}"))
                doc = parsed_inner.get("doc")
                if isinstance(doc, dict):
                    return doc
            except Exception:
                pass
        try:
            return json.loads(inner)
        except Exception:
            pass
    try:
        return json.loads(s)
    except Exception:
        return {}


def _iter_typed_blocks(block: Any) -> List[Tuple[str, str, Dict[str, Any]]]:
    out: List[Tuple[str, str, Dict[str, Any]]] = []
    if isinstance(block, dict):
        for rtype, instances in block.items():
            if isinstance(instances, dict):
                for rname, attrs in instances.items():
                    if isinstance(attrs, dict):
                        out.append((rtype, rname, attrs))
    elif isinstance(block, list):
        for item in block:
            if not isinstance(item, dict):
                continue
            for rtype, instances in item.items():
                if isinstance(instances, dict):
                    for rname, attrs in instances.items():
                        if isinstance(attrs, dict):
                            out.append((rtype, rname, attrs))
    return out


def _parse_tfvars_file(path: Path) -> Dict[str, str]:
    """Parse *.tfvars and *.tfvars.json into flat string variable overrides."""
    text = path.read_text(encoding="utf-8", errors="replace")
    parsed: Dict[str, Any] = {}
    if path.suffix == ".json" or path.name.endswith(".tfvars.json"):
        try:
            raw = json.loads(text)
            if isinstance(raw, dict):
                parsed = raw
        except Exception:
            parsed = {}
    elif HCL2_AVAILABLE and hcl2 is not None:
        try:
            parsed = _clean_hcl_obj(hcl2.loads(text))
        except Exception:
            parsed = {}
    else:
        for line in text.splitlines():
            m = re.match(r'^\s*([A-Za-z0-9_-]+)\s*=\s*"([^"]*)"', line)
            if m:
                parsed[m.group(1)] = m.group(2)

    out: Dict[str, str] = {}
    for k, v in parsed.items():
        if isinstance(v, list) and len(v) == 1:
            v = v[0]
        if isinstance(v, bool):
            out[str(k)] = "true" if v else "false"
        elif isinstance(v, (str, int, float)):
            out[str(k)] = _strip_quotes(str(v))
    return out


def _parse_tf_file(
    path: Path,
    warnings: Optional[List[str]] = None,
) -> Tuple[
    List[Tuple[str, str, Dict[str, Any]]],
    List[Tuple[str, str, Dict[str, Any]]],
    Dict[str, str],
    Dict[str, str],
    Optional[str],
    str,
]:
    text = path.read_text(encoding="utf-8", errors="replace")
    parsed: Dict[str, Any] = {}
    if path.suffix == ".json" or path.name.endswith(".tf.json"):
        try:
            parsed = json.loads(text)
        except Exception as exc:
            parsed = {}
            if warnings is not None:
                warnings.append(f"Could not parse {path.name} as JSON ({exc}); its resources were skipped.")
    elif HCL2_AVAILABLE and hcl2 is not None:
        try:
            parsed = _clean_hcl_obj(hcl2.loads(text))
        except Exception as exc:
            parsed = {}
            if warnings is not None:
                first = str(exc).strip().splitlines()[0][:200] if str(exc).strip() else type(exc).__name__
                warnings.append(f"Could not parse {path.name} as HCL ({first}); its resources were skipped.")
    elif warnings is not None:
        warnings.append(f"python-hcl2 is not installed; {path.name} could not be parsed.")
    if not isinstance(parsed, dict):
        parsed = {}

    tf_vars: Dict[str, str] = {}
    var_block = parsed.get("variable", [])
    var_dicts = [var_block] if isinstance(var_block, dict) else (var_block if isinstance(var_block, list) else [])
    for item in var_dicts:
        if not isinstance(item, dict):
            continue
        for vname, vattrs in item.items():
            if isinstance(vattrs, dict) and "default" in vattrs and vattrs["default"] is not None:
                val = vattrs["default"]
                if isinstance(val, list) and val:
                    val = val[0]
                if isinstance(val, bool):
                    tf_vars[str(vname)] = "true" if val else "false"
                elif isinstance(val, (str, int, float)):
                    tf_vars[str(vname)] = _strip_quotes(str(val))

    tf_locals: Dict[str, str] = {}
    loc_block = parsed.get("locals", [])
    loc_dicts = [loc_block] if isinstance(loc_block, dict) else (loc_block if isinstance(loc_block, list) else [])
    for item in loc_dicts:
        if not isinstance(item, dict):
            continue
        for lname, lval in item.items():
            if isinstance(lval, list) and len(lval) == 1:
                lval = lval[0]
            if isinstance(lval, bool):
                tf_locals[str(lname)] = "true" if lval else "false"
            elif isinstance(lval, (str, int, float)):
                tf_locals[str(lname)] = _strip_quotes(str(lval))

    provider_region: Optional[str] = None
    prov_block = parsed.get("provider", [])
    prov_dicts = [prov_block] if isinstance(prov_block, dict) else (prov_block if isinstance(prov_block, list) else [])
    for item in prov_dicts:
        if not isinstance(item, dict):
            continue
        aws_cfg = item.get("aws")
        for cfg in _as_list(aws_cfg):
            if isinstance(cfg, dict) and not cfg.get("alias") and cfg.get("region"):
                provider_region = _strip_quotes(str(cfg["region"]))
                break

    resources = _iter_typed_blocks(parsed.get("resource", []))
    data_blocks = _iter_typed_blocks(parsed.get("data", []))
    return resources, data_blocks, tf_vars, tf_locals, provider_region, text


def _fallback_eval(resource: Dict[str, Any]) -> Tuple[set[str], set[str]]:
    """Deterministic Python mirror used ONLY when opa binary is absent on host."""
    deny: set[str] = set()
    warn: set[str] = set()
    rtype = resource.get("resource_type")

    if rtype == "AWSS3Bucket":
        if resource.get("default_encryption") is not True:
            deny.add("dpdp.rule6a")
            deny.add("cis.s3_default_encryption")
        elif resource.get("encryption_algorithm") not in {"AES256", "aws:kms", "aws:kms:dsse"}:
            deny.add("dpdp.rule6a")
            deny.add("cis.s3_default_encryption")

        if not all(
            resource.get(k) is True
            for k in (
                "block_public_acls",
                "block_public_policy",
                "ignore_public_acls",
                "restrict_public_buckets",
            )
        ):
            deny.add("dpdp.rule6_public_exposure")
            deny.add("cis.s3_public_access_block")

        if resource.get("personal_data") is True and resource.get("versioning_status") != "Enabled":
            deny.add("dpdp.rule6_versioning")
        if resource.get("logging_enabled") is not True:
            deny.add("dpdp.rule6_logging")
        if resource.get("personal_data") is True and resource.get("has_lifecycle_expiration") is not True:
            deny.add("dpdp.rule8_lifecycle")
        approved = resource.get("approved_regions") or []
        if resource.get("personal_data") is True and approved and resource.get("region") not in approved:
            warn.add("dpdp.rule15_region")

    elif rtype == "AWSIpPermissionInbound":
        if resource.get("ip_range") in {"0.0.0.0/0", "::/0"}:
            proto = str(resource.get("protocol", ""))
            fp = int(resource.get("fromport", 0))
            tp = int(resource.get("toport", 65535))
            sensitive = {22, 3389, 3306, 5432, 1433, 27017, 6379}
            if proto == "-1" or any(fp <= p <= tp for p in sensitive):
                deny.add("dpdp.rule6_sg_open_ingress")
                deny.add("cis.sg_open_ingress")

    elif rtype == "AWSPolicyStatement":
        if str(resource.get("effect", "")).lower() == "allow":
            acts = [str(x) for x in _as_list(resource.get("action"))]
            res = [str(x) for x in _as_list(resource.get("resource"))]
            if "*" in acts and "*" in res:
                deny.add("cis.iam_no_full_admin")

    elif rtype == "AWSRDSInstance":
        if resource.get("storage_encrypted") is not True:
            deny.add("dpdp.rule6a_rds")

    elif rtype == "AWSAccount":
        if resource.get("account_mfa_enabled") is not True:
            deny.add("dpdp.rule6_account_mfa")
        if resource.get("cloudtrail_enabled") is False:
            deny.add("dpdp.rule7_detection")
        if resource.get("guardduty_enabled") is False:
            deny.add("dpdp.rule7_detection")

    return deny, warn


def _tfvars_sort_key(path: Path) -> Tuple[int, str]:
    name = path.name.lower()
    if name.endswith(".auto.tfvars") or name.endswith(".auto.tfvars.json"):
        return (2, str(path))
    if name in ("terraform.tfvars", "terraform.tfvars.json"):
        return (1, str(path))
    return (0, str(path))


# ---------------------------------------------------------------------------
# Resource rows (contract 1.1) and shared helpers used by every scanner
# ---------------------------------------------------------------------------

# DataClassification values that mean "this resource holds personal data" for the DPDP rules.
PERSONAL_DATA_CLASSES = frozenset({"personal", "pii", "sensitive"})
# DataClassification values that make a resource a crown jewel on the attack map.
CROWN_JEWEL_DATA_CLASSES = frozenset({"personal", "sensitive", "confidential", "pii", "restricted"})
CROWN_JEWEL_TAG_KEYS = ("argus:crown-jewel", "argus:crown_jewel")


def normalize_tags(raw: Any) -> Dict[str, str]:
    """Return tags as a flat {str: str} dict from a Terraform map or an AWS TagSet list."""
    if isinstance(raw, list):
        if raw and all(isinstance(t, dict) and "Key" in t for t in raw):
            return {str(t["Key"]): "" if t.get("Value") is None else str(t.get("Value")) for t in raw}
        raw = raw[0] if raw and isinstance(raw[0], dict) else {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, str] = {}
    for k, v in raw.items():
        if v is None or isinstance(v, (dict, list)):
            continue
        out[_strip_quotes(str(k))] = ("true" if v else "false") if isinstance(v, bool) else _strip_quotes(str(v))
    return out


def data_class_from_tags(tags: Dict[str, str]) -> Optional[str]:
    """Lower-cased DataClassification tag value (key match ignores case, '-', '_' and ':')."""
    for k, v in (tags or {}).items():
        if re.sub(r"[^a-z]", "", str(k).lower()) == "dataclassification" and str(v).strip():
            return str(v).strip().lower()
    return None


def is_crown_jewel_tagged(tags: Dict[str, str], data_class: Optional[str] = None) -> bool:
    """True when tags mark a resource as a crown jewel (DataClassification or argus:crown-jewel=true)."""
    dc = data_class if data_class is not None else data_class_from_tags(tags)
    if dc in CROWN_JEWEL_DATA_CLASSES:
        return True
    lowered = {str(k).lower(): str(v).strip().lower() for k, v in (tags or {}).items()}
    return any(lowered.get(k) == "true" for k in CROWN_JEWEL_TAG_KEYS)


def make_resource_row(
    *,
    resource_id: str,
    name: str,
    rtype: str,
    source: str,
    account_id: Optional[str] = None,
    region: Optional[str] = None,
    tags: Optional[Dict[str, str]] = None,
    source_file: Optional[str] = None,
    address: Optional[str] = None,
    node_id: Optional[str] = None,
    entry_node: Optional[str] = None,
    entry_reason: Optional[str] = None,
    details: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build one ResourceRow (contract 1.1).

    Extra keys beyond the contract: `node_id` (attack-graph node for this resource, if any),
    `entry_node` / `entry_reason` (graph node that becomes an entry point because this resource
    is reachable from the internet, e.g. the instance-profile role of a public EC2 instance) and
    `details` (small, non-sensitive config facts such as public IP or function URL auth type).
    """
    tag_map = dict(tags or {})
    return {
        "resource_id": str(resource_id),
        "name": str(name),
        "type": rtype,
        "account_id": account_id,
        "region": region,
        "source": source,
        "tags": tag_map,
        "data_class": data_class_from_tags(tag_map),
        "source_file": source_file,
        "address": address,
        "node_id": node_id,
        "entry_node": entry_node,
        "entry_reason": entry_reason,
        "details": dict(details or {}),
    }


def evaluate_rego_items(
    eval_items: List[Tuple[Dict[str, Any], Dict[str, Any]]], *, use_opa: bool = True
) -> Tuple[List[Tuple[set[str], set[str]]], bool, Optional[str], Optional[str]]:
    """Evaluate Rego inputs with OPA (ml.real_data.rego_runner) or the deterministic fallback.

    Returns (verdicts aligned with eval_items, opa_used, opa_bin, warning-or-None).
    """
    opa_bin = find_opa_binary() if use_opa else None
    rego_inputs = [item[0] for item in eval_items]
    warning: Optional[str] = None
    if rego_inputs and opa_bin and REGO_RUNNER_AVAILABLE and opa_evaluate is not None:
        try:
            results = opa_evaluate(rego_inputs, policy_dir=get_policy_dir(), opa=opa_bin)
            return [(set(r.deny), set(r.warn)) for r in results], True, opa_bin, None
        except Exception as exc:
            warning = f"OPA policy evaluation failed ({str(exc)[:200]}); used the built-in rule mirror instead."
    elif rego_inputs and use_opa and not opa_bin:
        warning = "OPA binary not found; findings come from the built-in rule mirror, not the Rego policies."
    return [_fallback_eval(item) for item in rego_inputs], False, opa_bin, warning


def _ref_key(raw: Any, rtype: str, tf_vars: Dict[str, str], tf_locals: Dict[str, str]) -> Tuple[Optional[str], str]:
    """(terraform name referenced as `<rtype>.<name>`, resolved literal string)."""
    s = _unwrap_str(raw, "", tf_vars, tf_locals).strip()
    m = re.search(rf"(?<![A-Za-z0-9_]){re.escape(rtype)}\.([A-Za-z0-9_-]+)", s)
    return (m.group(1) if m else None), s


def _sf(path: Optional[Path]) -> Optional[str]:
    return str(path) if path is not None else None


# ---------------------------------------------------------------------------
# Shared analysis path for HCL directories and Terraform plan JSON
# ---------------------------------------------------------------------------

Block = Tuple[Optional[Path], str, str, Dict[str, Any], str, str]


def _parse_module_calls(
    path: Path,
) -> List[Tuple[str, Dict[str, Any]]]:
    """Extract `module "<name>" { ... }` blocks from one .tf / .tf.json file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    parsed: Dict[str, Any] = {}
    if path.suffix == ".json" or path.name.endswith(".tf.json"):
        try:
            parsed = json.loads(text)
        except Exception:
            return []
    elif HCL2_AVAILABLE and hcl2 is not None:
        try:
            parsed = _clean_hcl_obj(hcl2.loads(text))
        except Exception:
            return []
    if not isinstance(parsed, dict):
        return []
    mod_block = parsed.get("module", [])
    mod_dicts = [mod_block] if isinstance(mod_block, dict) else (mod_block if isinstance(mod_block, list) else [])
    out: List[Tuple[str, Dict[str, Any]]] = []
    for item in mod_dicts:
        if not isinstance(item, dict):
            continue
        for mname, mattrs in item.items():
            if isinstance(mattrs, dict):
                out.append((str(mname), mattrs))
    return out


def _analyze_blocks(
    all_blocks: List[Block],
    raw_data_blocks: List[Tuple[Optional[Path], str, str, Dict[str, Any]]],
    tf_vars: Dict[str, str],
    tf_locals: Dict[str, str],
    *,
    default_region: str,
    approved: List[str],
    use_opa: bool,
    fallback_source_file: Optional[str],
    finding_prefix: str = "F-TF",
    block_scopes: Optional[Dict[int, Tuple[Dict[str, str], Dict[str, str]]]] = None,
) -> Dict[str, Any]:
    """Map Terraform resource blocks to Rego inputs, attack-graph rows and resource rows.

    `all_blocks` items are (path, type, name, attrs, hcl_snippet, address). `path` may be None when
    the block came from a plan without a matching .tf file on disk.
    """
    scan_warnings: List[str] = []
    scopes = block_scopes or {}

    def _scope(attrs_obj: Any) -> Tuple[Dict[str, str], Dict[str, str]]:
        return scopes.get(id(attrs_obj), (tf_vars, tf_locals))

    # Build data "aws_iam_policy_document" map once tf_vars are complete
    data_policy_docs: Dict[str, Dict[str, Any]] = {}
    for _path, dtype, dname, attrs in raw_data_blocks:
        if dtype == "aws_iam_policy_document":
            d_vars, _ = _scope(attrs)
            doc_val = _convert_data_policy_doc(attrs, tf_vars=d_vars)
            data_policy_docs[dname] = doc_val
            if _path is not None:
                data_policy_docs[f"{_path.parent}:{dname}"] = doc_val

    buckets: Dict[str, Dict[str, Any]] = {}
    bucket_by_tf_name: Dict[str, str] = {}
    bucket_by_dir_tf_name: Dict[Tuple[str, str], str] = {}
    bucket_by_scope_tf_name: Dict[Tuple[str, str], str] = {}
    sgs: Dict[str, Dict[str, Any]] = {}
    users: Dict[str, Dict[str, Any]] = {}
    roles: Dict[str, Dict[str, Any]] = {}
    policies: Dict[str, Dict[str, Any]] = {}
    profiles: Dict[str, Dict[str, Any]] = {}
    instances: List[Dict[str, Any]] = []
    lambdas: Dict[str, Dict[str, Any]] = {}
    lambda_urls: List[Dict[str, Any]] = []
    keys: List[Dict[str, Any]] = []
    trusts: List[Dict[str, Any]] = []
    statements_graph: List[Dict[str, Any]] = []
    rds_instances: List[Dict[str, Any]] = []
    cloudtrail_enabled: Optional[bool] = None
    cloudtrail_address: Optional[str] = None
    cloudtrail_file: Optional[str] = None
    # address -> {"name", "node_id", "region", ...} for resource rows
    row_info: Dict[str, Dict[str, Any]] = {}

    def _scope_prefix(addr: str) -> str:
        parts = addr.split(".")
        # Preserve module.<name>.* prefix so separate module instantiations do not collide
        if len(parts) >= 4 and parts[0] == "module":
            return ".".join(parts[:-2])
        return ""

    # Pass 1: primary entities (buckets, SGs, IAM users/roles/policies, RDS, CloudTrail, compute)
    for path, rtype, rname, attrs, snippet, address in all_blocks:
        b_vars, b_locals = _scope(attrs)
        sprefix = _scope_prefix(address)
        scoped_rkey = f"{sprefix}:{rname}" if sprefix else rname
        if rtype == "aws_s3_bucket":
            bname = _unwrap_str(attrs.get("bucket") or attrs.get("bucket_prefix"), rname, b_vars, b_locals)
            if not bname or _is_unresolved_expr(bname):
                bname = rname
            tags = normalize_tags(attrs.get("tags"))
            tags = {k: _unwrap_str(v, v, b_vars, b_locals) for k, v in tags.items()}
            data_class = data_class_from_tags(tags)
            personal_data = (
                str(tags.get("contains_personal_data", "")).lower() == "true"
                or data_class in PERSONAL_DATA_CLASSES
                or any(k in bname.lower() for k in ("pii", "kyc", "patient", "health", "citizen", "customer", "user"))
            )
            region = _unwrap_str(attrs.get("region"), default_region, b_vars, b_locals)
            if not region or _is_unresolved_expr(region):
                region = default_region
            inline_acl = _unwrap_str(attrs.get("acl"), "", b_vars, b_locals).lower()
            buckets[bname] = {
                "tf_name": rname,
                "address": address,
                "name": bname,
                "arn": f"arn:aws:s3:::{bname}",
                "region": region,
                "approved_regions": approved,
                "personal_data": personal_data,
                "default_encryption": False,
                "encryption_algorithm": "none",
                "block_public_acls": False,
                "block_public_policy": False,
                "ignore_public_acls": False,
                "restrict_public_buckets": False,
                "public_acl": inline_acl in _PUBLIC_ACL_VALUES,
                "acl_hcl": "",
                "versioning_status": "Suspended",
                "logging_enabled": False,
                "has_lifecycle_expiration": False,
                "tags": tags,
                "source_file": _sf(path),
                "hcl_before": snippet,
            }
            bucket_by_tf_name[rname] = bname
            bucket_by_dir_tf_name[(str(path.parent) if path else "", rname)] = bname
            if sprefix:
                bucket_by_scope_tf_name[(sprefix, rname)] = bname
            row_info[address] = {"name": bname, "node_id": f"arn:aws:s3:::{bname}", "region": region}

            # Inline versioning / logging / SSE (Terraform AWS provider v3 style)
            if attrs.get("versioning"):
                v_list = _as_list(attrs.get("versioning"))
                if v_list and isinstance(v_list[0], dict) and _unwrap_bool(v_list[0].get("enabled"), False, b_vars):
                    buckets[bname]["versioning_status"] = "Enabled"
            if attrs.get("logging"):
                buckets[bname]["logging_enabled"] = True
            if attrs.get("server_side_encryption_configuration"):
                buckets[bname]["default_encryption"] = True
                buckets[bname]["encryption_algorithm"] = "AES256"
            if attrs.get("lifecycle_rule"):
                buckets[bname]["has_lifecycle_expiration"] = True

        elif rtype == "aws_security_group":
            sgname = _unwrap_str(attrs.get("name"), rname, tf_vars, tf_locals)
            if not sgname or _is_unresolved_expr(sgname):
                sgname = rname
            sgid = f"sg-{rname}"
            vpc_ref = _unwrap_str(attrs.get("vpc_id"), "vpc-main", tf_vars, tf_locals)
            if not vpc_ref or _is_unresolved_expr(vpc_ref):
                vpc_ref = "vpc-main"
            sgs[rname] = {
                "sgid": sgid,
                "sgname": sgname,
                "address": address,
                "vpc_id": vpc_ref,
                "ingress": _as_list(attrs.get("ingress")),
                "source_file": _sf(path),
                "hcl_before": snippet,
            }
            row_info[address] = {"name": sgname, "node_id": sgid}

        elif rtype == "aws_iam_user":
            uname = _unwrap_str(attrs.get("name"), rname, b_vars, b_locals)
            if not uname or _is_unresolved_expr(uname):
                uname = rname
            uarn = f"arn:aws:iam::local:user/{uname}"
            u_rec = {"id": uarn, "name": uname, "labels": ["AWSPrincipal", "AWSUser"]}
            users[scoped_rkey] = u_rec
            users.setdefault(rname, u_rec)
            row_info[address] = {"name": uname, "node_id": uarn}

        elif rtype == "aws_iam_role":
            role_name = _unwrap_str(attrs.get("name"), rname, b_vars, b_locals)
            if not role_name or _is_unresolved_expr(role_name):
                role_name = rname
            rarn = f"arn:aws:iam::local:role/{role_name}"
            r_rec = {"id": rarn, "name": role_name, "labels": ["AWSPrincipal", "AWSRole"]}
            roles[scoped_rkey] = r_rec
            roles.setdefault(rname, r_rec)
            row_info[address] = {"name": role_name, "node_id": rarn}
            assume_doc = _parse_policy_json(
                attrs.get("assume_role_policy"), data_docs=data_policy_docs, tf_vars=b_vars
            )
            for stmt in _as_list(assume_doc.get("Statement")):
                if not isinstance(stmt, dict):
                    continue
                princ = stmt.get("Principal")
                if isinstance(princ, dict):
                    aws_p = _as_list(princ.get("AWS"))
                    for p_ref in aws_p:
                        p_str = _unwrap_str(p_ref, "", b_vars, b_locals)
                        if p_str:
                            trusts.append({"rid": rarn, "pid": p_str})
            # Support inline_policy nested blocks on aws_iam_role
            for ip_idx, ip_blk in enumerate(_as_list(attrs.get("inline_policy"))):
                if not isinstance(ip_blk, dict):
                    continue
                ip_name = _unwrap_str(ip_blk.get("name"), f"{role_name}-inline-{ip_idx}", b_vars, b_locals)
                ip_doc = _parse_policy_json(ip_blk.get("policy"), data_docs=data_policy_docs, tf_vars=b_vars)
                polid = f"arn:aws:iam::local:inline-policy/{role_name}/{ip_name}"
                for sidx, stmt in enumerate(_as_list(ip_doc.get("Statement"))):
                    if not isinstance(stmt, dict):
                        continue
                    statements_graph.append(
                        {
                            "pid": rarn,
                            "polid": polid,
                            "polname": ip_name,
                            "stmt_id": f"{polid}#stmt{sidx}",
                            "stmt_sid": stmt.get("Sid") or f"stmt{sidx}",
                            "effect": stmt.get("Effect", "Allow"),
                            "action": _as_list(stmt.get("Action")),
                            "resource": _as_list(stmt.get("Resource")),
                            "source_file": _sf(path),
                            "hcl_before": snippet,
                            "address": address,
                        }
                    )

        elif rtype == "aws_iam_policy":
            pname = _unwrap_str(attrs.get("name"), rname, b_vars, b_locals)
            if not pname or _is_unresolved_expr(pname):
                pname = rname
            parn = f"arn:aws:iam::local:policy/{pname}"
            doc = _parse_policy_json(attrs.get("policy"), data_docs=data_policy_docs, tf_vars=b_vars)
            p_rec = {
                "polid": parn,
                "polname": pname,
                "doc": doc,
                "address": address,
                "source_file": _sf(path),
                "hcl_before": snippet,
            }
            policies[scoped_rkey] = p_rec
            policies.setdefault(rname, p_rec)
            row_info[address] = {"name": pname, "node_id": parn}

        elif rtype == "aws_db_instance":
            db_id = _unwrap_str(attrs.get("identifier"), rname, tf_vars, tf_locals)
            if not db_id or _is_unresolved_expr(db_id):
                db_id = rname
            az_raw = _unwrap_str(attrs.get("availability_zone"), "", tf_vars, tf_locals)
            rds_region = _az_to_region(az_raw, default_region)
            rds_instances.append(
                {
                    "resource_type": "AWSRDSInstance",
                    "id": db_id,
                    "name": db_id,
                    "storage_encrypted": _unwrap_bool(attrs.get("storage_encrypted"), False, tf_vars),
                    "region": rds_region,
                    "approved_regions": approved,
                    "personal_data": True,
                    "source_file": _sf(path),
                    "hcl_before": snippet,
                    "address": address,
                }
            )
            row_info[address] = {"name": db_id, "region": rds_region}

        elif rtype == "aws_cloudtrail":
            cloudtrail_enabled = _unwrap_bool(attrs.get("enable_logging"), True, tf_vars)
            cloudtrail_address = address
            cloudtrail_file = _sf(path)

        elif rtype == "aws_iam_instance_profile":
            pname = _unwrap_str(attrs.get("name"), rname, tf_vars, tf_locals)
            if not pname or _is_unresolved_expr(pname):
                pname = rname
            profiles[rname] = {"name": pname, "role_raw": attrs.get("role"), "address": address}
            row_info[address] = {"name": pname}

        elif rtype == "aws_instance":
            instances.append({"rname": rname, "attrs": attrs, "address": address, "path": path})

        elif rtype == "aws_lambda_function":
            fname = _unwrap_str(attrs.get("function_name"), rname, tf_vars, tf_locals)
            if not fname or _is_unresolved_expr(fname):
                fname = rname
            lambdas[rname] = {"name": fname, "role_raw": attrs.get("role"), "address": address, "url_auth": None}
            row_info[address] = {"name": fname}

        elif rtype == "aws_lambda_function_url":
            lambda_urls.append({"attrs": attrs, "address": address})

    # Helper lookup tables by resource name as well as TF identifier
    role_by_name = {v["name"]: v for v in roles.values()}
    user_by_name = {v["name"]: v for v in users.values()}
    policy_by_name = {v["polname"]: v for v in policies.values()}

    def _role_id(raw_ref: Any, *, b_vars: Dict[str, str], b_locals: Dict[str, str], sprefix: str = "") -> Optional[str]:
        key, lit = _ref_key(raw_ref, "aws_iam_role", b_vars, b_locals)
        if key and sprefix and f"{sprefix}:{key}" in roles:
            return roles[f"{sprefix}:{key}"]["id"]
        if key and key in roles:
            return roles[key]["id"]
        if lit in role_by_name:
            return role_by_name[lit]["id"]
        if ":role/" in lit:
            tail = lit.rsplit("/", 1)[-1]
            if tail in role_by_name:
                return role_by_name[tail]["id"]
        return None

    def _resolve_stmt_resources(
        raw_res: Any,
        *,
        b_vars: Dict[str, str],
        b_locals: Dict[str, str],
        sprefix: str,
        src_dir: str,
    ) -> List[str]:
        out: List[str] = []
        for item in _as_list(raw_res):
            s = _unwrap_str(item, "", b_vars, b_locals)
            if "aws_s3_bucket." in s:
                def _repl_bucket_arn(m: re.Match[str]) -> str:
                    r_tf = m.group(1)
                    resolved_b = (
                        (bucket_by_scope_tf_name.get((sprefix, r_tf)) if sprefix else None)
                        or bucket_by_dir_tf_name.get((src_dir, r_tf))
                        or bucket_by_tf_name.get(r_tf)
                    )
                    return f"arn:aws:s3:::{resolved_b}" if resolved_b else m.group(0)

                s = re.sub(r"\$\{aws_s3_bucket\.([A-Za-z0-9_-]+)\.arn\}", _repl_bucket_arn, s)
                s = re.sub(r"\baws_s3_bucket\.([A-Za-z0-9_-]+)\.arn\b", _repl_bucket_arn, s)
            out.append(s)
        return out

    # Pass 2: companion resources (v4 S3 blocks, ACLs, IAM keys, inline policies, attachments)
    for path, rtype, rname, attrs, snippet, address in all_blocks:
        b_vars, b_locals = _scope(attrs)
        sprefix = _scope_prefix(address)
        src_dir = str(path.parent) if path else ""
        if rtype == "aws_s3_bucket_public_access_block":
            bname = _resolve_bucket_ref(
                attrs.get("bucket"),
                bucket_by_tf_name,
                by_dir_tf_name=bucket_by_dir_tf_name,
                by_scope_tf_name=bucket_by_scope_tf_name,
                scope_prefix=sprefix,
                source_dir=src_dir,
                tf_vars=b_vars,
            )
            if bname and bname in buckets:
                buckets[bname]["block_public_acls"] = _unwrap_bool(attrs.get("block_public_acls"), False, b_vars)
                buckets[bname]["block_public_policy"] = _unwrap_bool(attrs.get("block_public_policy"), False, b_vars)
                buckets[bname]["ignore_public_acls"] = _unwrap_bool(attrs.get("ignore_public_acls"), False, b_vars)
                buckets[bname]["restrict_public_buckets"] = _unwrap_bool(attrs.get("restrict_public_buckets"), False, b_vars)
                buckets[bname]["hcl_before"] = snippet
                buckets[bname]["source_file"] = _sf(path)

        elif rtype == "aws_s3_bucket_acl":
            bname = _resolve_bucket_ref(
                attrs.get("bucket"),
                bucket_by_tf_name,
                by_dir_tf_name=bucket_by_dir_tf_name,
                by_scope_tf_name=bucket_by_scope_tf_name,
                scope_prefix=sprefix,
                source_dir=src_dir,
                tf_vars=b_vars,
            )
            acl_val = _unwrap_str(attrs.get("acl"), "", b_vars).lower()
            acp_txt = json.dumps(attrs.get("access_control_policy") or {})
            is_public_grant = (
                "AllUsers" in acp_txt or "AuthenticatedUsers" in acp_txt or acl_val in _PUBLIC_ACL_VALUES
            )
            if bname and bname in buckets and is_public_grant:
                buckets[bname]["public_acl"] = True
                buckets[bname]["acl_hcl"] = snippet

        elif rtype == "aws_s3_bucket_server_side_encryption_configuration":
            bname = _resolve_bucket_ref(
                attrs.get("bucket"),
                bucket_by_tf_name,
                by_dir_tf_name=bucket_by_dir_tf_name,
                by_scope_tf_name=bucket_by_scope_tf_name,
                scope_prefix=sprefix,
                source_dir=src_dir,
                tf_vars=b_vars,
            )
            if bname and bname in buckets:
                buckets[bname]["default_encryption"] = True
                alg = "AES256"
                for rule in _as_list(attrs.get("rule")):
                    if isinstance(rule, dict):
                        for d in _as_list(rule.get("apply_server_side_encryption_by_default")):
                            if isinstance(d, dict) and d.get("sse_algorithm"):
                                alg = _unwrap_str(d.get("sse_algorithm"), "AES256", b_vars)
                buckets[bname]["encryption_algorithm"] = alg

        elif rtype == "aws_s3_bucket_versioning":
            bname = _resolve_bucket_ref(
                attrs.get("bucket"),
                bucket_by_tf_name,
                by_dir_tf_name=bucket_by_dir_tf_name,
                by_scope_tf_name=bucket_by_scope_tf_name,
                scope_prefix=sprefix,
                source_dir=src_dir,
                tf_vars=b_vars,
            )
            if bname and bname in buckets:
                for cfg in _as_list(attrs.get("versioning_configuration")):
                    if isinstance(cfg, dict) and cfg.get("status"):
                        buckets[bname]["versioning_status"] = _unwrap_str(cfg.get("status"), "Suspended", b_vars)

        elif rtype == "aws_s3_bucket_logging":
            bname = _resolve_bucket_ref(
                attrs.get("bucket"),
                bucket_by_tf_name,
                by_dir_tf_name=bucket_by_dir_tf_name,
                by_scope_tf_name=bucket_by_scope_tf_name,
                scope_prefix=sprefix,
                source_dir=src_dir,
                tf_vars=b_vars,
            )
            if bname and bname in buckets:
                buckets[bname]["logging_enabled"] = bool(attrs.get("target_bucket"))

        elif rtype == "aws_s3_bucket_lifecycle_configuration":
            bname = _resolve_bucket_ref(
                attrs.get("bucket"),
                bucket_by_tf_name,
                by_dir_tf_name=bucket_by_dir_tf_name,
                by_scope_tf_name=bucket_by_scope_tf_name,
                scope_prefix=sprefix,
                source_dir=src_dir,
                tf_vars=b_vars,
            )
            if bname and bname in buckets:
                for rule in _as_list(attrs.get("rule")):
                    if isinstance(rule, dict) and str(_unwrap_str(rule.get("status"), "Enabled", b_vars)).lower() == "enabled":
                        if rule.get("expiration"):
                            buckets[bname]["has_lifecycle_expiration"] = True

        elif rtype == "aws_s3_bucket_policy":
            bname = _resolve_bucket_ref(
                attrs.get("bucket"),
                bucket_by_tf_name,
                by_dir_tf_name=bucket_by_dir_tf_name,
                by_scope_tf_name=bucket_by_scope_tf_name,
                scope_prefix=sprefix,
                source_dir=src_dir,
                tf_vars=b_vars,
            )
            pdoc = _parse_policy_json(attrs.get("policy"), data_docs=data_policy_docs, tf_vars=b_vars)
            for stmt in _as_list(pdoc.get("Statement")):
                if not isinstance(stmt, dict):
                    continue
                if str(stmt.get("Effect", "")).lower() != "allow":
                    continue
                princ = stmt.get("Principal")
                princ_txt = json.dumps(princ or "")
                is_star = (
                    princ == "*"
                    or (isinstance(princ, dict) and "*" in _as_list(princ.get("AWS")))
                )
                is_external_or_cond = bool(stmt.get("Condition")) or bool(re.search(r":\d{12}:", princ_txt))
                if is_star and not stmt.get("Condition") and bname and bname in buckets:
                    buckets[bname]["policy_hcl"] = snippet
                elif (is_star or is_external_or_cond) and bname and bname in buckets:
                    buckets[bname]["external_policy_hcl"] = snippet

        elif rtype == "aws_vpc_security_group_ingress_rule":
            sg_ref = _unwrap_str(attrs.get("security_group_id"), rname, tf_vars, tf_locals)
            sm = re.search(r"aws_security_group\.([A-Za-z0-9_-]+)(?:\[[^\]]+\])?\.", sg_ref)
            sg_key = sm.group(1) if sm and sm.group(1) in sgs else rname
            if sg_key not in sgs:
                sgs[sg_key] = {
                    "sgid": f"sg-{sg_key}",
                    "sgname": sg_key,
                    "address": address,
                    "vpc_id": "vpc-main",
                    "ingress": [],
                    "source_file": _sf(path),
                    "hcl_before": snippet,
                }
            cidr4 = _unwrap_str(attrs.get("cidr_ipv4"), "", tf_vars, tf_locals)
            cidr6 = _unwrap_str(attrs.get("cidr_ipv6"), "", tf_vars, tf_locals)
            sgs[sg_key]["ingress"].append(
                {
                    "cidr_blocks": [cidr4] if cidr4 else [],
                    "ipv6_cidr_blocks": [cidr6] if cidr6 else [],
                    "from_port": _safe_int(attrs.get("from_port"), 0, tf_vars),
                    "to_port": _safe_int(attrs.get("to_port"), 65535, tf_vars),
                    "protocol": _unwrap_str(attrs.get("ip_protocol"), "-1", tf_vars, tf_locals),
                }
            )
            row_info[address] = {"name": sgs[sg_key]["sgname"], "node_id": sgs[sg_key]["sgid"]}

        elif rtype == "aws_iam_access_key":
            user_ref = _unwrap_str(attrs.get("user"), "", tf_vars, tf_locals)
            m = re.search(r"aws_iam_user\.([A-Za-z0-9_-]+)(?:\[[^\]]+\])?\.", user_ref)
            uid = (
                users[m.group(1)]["id"]
                if (m and m.group(1) in users)
                else (
                    user_by_name[user_ref]["id"]
                    if user_ref in user_by_name
                    else (f"arn:aws:iam::local:user/{user_ref}" if user_ref else None)
                )
            )
            if uid:
                kid = f"AKIA-{rname.upper()[:12]}"
                status = _unwrap_str(attrs.get("status"), "Active", tf_vars, tf_locals)
                keys.append({"uid": uid, "kid": kid, "status": status})
                row_info[address] = {
                    "name": kid,
                    "node_id": f"KEY:{kid}" if str(status).lower() == "active" else None,
                }

        elif rtype == "aws_iam_role_policy" or rtype == "aws_iam_user_policy":
            pname = _unwrap_str(attrs.get("name") or attrs.get("name_prefix"), rname, b_vars, b_locals) or rname
            doc = _parse_policy_json(attrs.get("policy"), data_docs=data_policy_docs, tf_vars=b_vars)
            pid = None
            if rtype == "aws_iam_role_policy":
                pid = _role_id(attrs.get("role"), b_vars=b_vars, b_locals=b_locals, sprefix=sprefix)
            else:
                u_ref = _unwrap_str(attrs.get("user"), "", b_vars, b_locals)
                um = re.search(r"aws_iam_user\.([A-Za-z0-9_-]+)(?:\[[^\]]+\])?\.", u_ref)
                if um and sprefix and f"{sprefix}:{um.group(1)}" in users:
                    pid = users[f"{sprefix}:{um.group(1)}"]["id"]
                elif um and um.group(1) in users:
                    pid = users[um.group(1)]["id"]
                elif u_ref in user_by_name:
                    pid = user_by_name[u_ref]["id"]

            polid = f"arn:aws:iam::local:inline-policy/{rname}"
            row_info[address] = {"name": pname, "node_id": polid}
            for idx, stmt in enumerate(_as_list(doc.get("Statement"))):
                if not isinstance(stmt, dict):
                    continue
                statements_graph.append(
                    {
                        "pid": pid,
                        "polid": polid,
                        "polname": pname,
                        "stmt_id": f"{polid}#stmt{idx}",
                        "stmt_sid": stmt.get("Sid") or f"stmt{idx}",
                        "effect": stmt.get("Effect", "Allow"),
                        "action": _as_list(stmt.get("Action")),
                        "resource": _resolve_stmt_resources(stmt.get("Resource"), b_vars=b_vars, b_locals=b_locals, sprefix=sprefix, src_dir=src_dir),
                        "source_file": _sf(path),
                        "hcl_before": snippet,
                        "address": address,
                    }
                )

        elif rtype in ("aws_iam_role_policy_attachment", "aws_iam_user_policy_attachment", "aws_iam_policy_attachment"):
            pol_ref = _unwrap_str(attrs.get("policy_arn"), "", b_vars, b_locals)
            pm = re.search(r"aws_iam_policy\.([A-Za-z0-9_-]+)(?:\[[^\]]+\])?\.", pol_ref)
            pol = (
                (policies.get(f"{sprefix}:{pm.group(1)}") if (pm and sprefix) else None)
                or (policies.get(pm.group(1)) if pm else None)
            )
            if pol is None and ":policy/" in pol_ref and not pol_ref.startswith("arn:aws:iam::aws:"):
                pol = policy_by_name.get(pol_ref.rsplit("/", 1)[-1])
            target_pids: List[str] = []
            if rtype == "aws_iam_role_policy_attachment":
                r_refs = [attrs.get("role")]
                u_refs: List[Any] = []
            elif rtype == "aws_iam_user_policy_attachment":
                r_refs = []
                u_refs = [attrs.get("user")]
            else:
                r_refs = _as_list(attrs.get("roles"))
                u_refs = _as_list(attrs.get("users"))

            for raw_r in r_refs:
                rid = _role_id(raw_r, b_vars=b_vars, b_locals=b_locals, sprefix=sprefix)
                if rid:
                    target_pids.append(rid)

            for raw_u in u_refs:
                u_ref = _unwrap_str(raw_u, "", b_vars, b_locals)
                um = re.search(r"aws_iam_user\.([A-Za-z0-9_-]+)(?:\[[^\]]+\])?\.", u_ref)
                if um and sprefix and f"{sprefix}:{um.group(1)}" in users:
                    target_pids.append(users[f"{sprefix}:{um.group(1)}"]["id"])
                elif um and um.group(1) in users:
                    target_pids.append(users[um.group(1)]["id"])
                elif u_ref in user_by_name:
                    target_pids.append(user_by_name[u_ref]["id"])

            for pid in target_pids:
                if pol:
                    for idx, stmt in enumerate(_as_list(pol["doc"].get("Statement"))):
                        if not isinstance(stmt, dict):
                            continue
                        statements_graph.append(
                            {
                                "pid": pid,
                                "polid": pol["polid"],
                                "polname": pol["polname"],
                                "stmt_id": f"{pol['polid']}#stmt{idx}",
                                "stmt_sid": stmt.get("Sid") or f"stmt{idx}",
                                "effect": stmt.get("Effect", "Allow"),
                                "action": _as_list(stmt.get("Action")),
                                "resource": _resolve_stmt_resources(stmt.get("Resource"), b_vars=b_vars, b_locals=b_locals, sprefix=sprefix, src_dir=src_dir),
                                "source_file": pol["source_file"],
                                "hcl_before": pol["hcl_before"],
                                "address": pol["address"],
                            }
                        )
                elif pol_ref.endswith("/AdministratorAccess"):
                    statements_graph.append(
                        {
                            "pid": pid,
                            "polid": pol_ref,
                            "polname": "AdministratorAccess",
                            "stmt_id": f"{pol_ref}#stmt0",
                            "stmt_sid": "AdminManaged",
                            "effect": "Allow",
                            "action": ["*"],
                            "resource": ["*"],
                            "source_file": _sf(path),
                            "hcl_before": snippet,
                            "address": address,
                        }
                    )

        elif rtype == "aws_lambda_function_url":
            pass  # resolved below, once every function is known

    # Ensure public ACLs override PAB status regardless of resource order
    for b in buckets.values():
        if b.get("public_acl"):
            b["block_public_acls"] = False
            b["ignore_public_acls"] = False
            if b.get("acl_hcl") and b["acl_hcl"] not in b["hcl_before"]:
                b["hcl_before"] = f"{b['hcl_before']}\n\n{b['acl_hcl']}".strip()
        if b.get("policy_hcl") and b["policy_hcl"] not in b["hcl_before"]:
            b["hcl_before"] = f"{b['hcl_before']}\n\n{b['policy_hcl']}".strip()
        if b.get("external_policy_hcl") and b["external_policy_hcl"] not in b["hcl_before"]:
            b["hcl_before"] = f"{b['hcl_before']}\n\n{b['external_policy_hcl']}".strip()

    # Also capture unattached IAM policies for Rego auditing
    attached_pol_ids = {s["polid"] for s in statements_graph}
    for pol in policies.values():
        if pol["polid"] not in attached_pol_ids:
            for idx, stmt in enumerate(_as_list(pol["doc"].get("Statement"))):
                if not isinstance(stmt, dict):
                    continue
                statements_graph.append(
                    {
                        "pid": None,
                        "polid": pol["polid"],
                        "polname": pol["polname"],
                        "stmt_id": f"{pol['polid']}#stmt{idx}",
                        "stmt_sid": stmt.get("Sid") or f"stmt{idx}",
                        "effect": stmt.get("Effect", "Allow"),
                        "action": _as_list(stmt.get("Action")),
                        "resource": _as_list(stmt.get("Resource")),
                        "source_file": pol["source_file"],
                        "hcl_before": pol["hcl_before"],
                        "address": pol["address"],
                    }
                )

    # Build Rego evaluation records + LocalCartographySession
    eval_items: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for b in buckets.values():
        rego_res = {
            "resource_type": "AWSS3Bucket",
            "name": b["name"],
            "arn": b["arn"],
            "region": b["region"],
            "approved_regions": b["approved_regions"],
            "personal_data": b["personal_data"],
            "default_encryption": b["default_encryption"],
            "encryption_algorithm": b["encryption_algorithm"],
            "block_public_acls": b["block_public_acls"],
            "block_public_policy": b["block_public_policy"],
            "ignore_public_acls": b["ignore_public_acls"],
            "restrict_public_buckets": b["restrict_public_buckets"],
            "versioning_status": b["versioning_status"],
            "logging_enabled": b["logging_enabled"],
            "has_lifecycle_expiration": b["has_lifecycle_expiration"],
        }
        eval_items.append(
            (
                rego_res,
                {
                    "id": b["arn"],
                    "name": b["name"],
                    "source_file": b["source_file"],
                    "hcl_before": b["hcl_before"],
                    "address": b["address"],
                    "region": b["region"],
                },
            )
        )

    net_rules_graph: List[Dict[str, Any]] = []
    sg_vpcs_graph: List[Dict[str, Any]] = []
    world_open_sgids: set[str] = set()
    for sg in sgs.values():
        sg_vpcs_graph.append({"sgid": sg["sgid"], "vpcid": sg["vpc_id"]})
        for idx, ing in enumerate(sg["ingress"]):
            if not isinstance(ing, dict):
                continue
            cidrs = _as_list(ing.get("cidr_blocks")) + _as_list(ing.get("ipv6_cidr_blocks"))
            fp = _safe_int(ing.get("from_port"), 0, tf_vars)
            tp = _safe_int(ing.get("to_port"), 65535, tf_vars)
            proto = _unwrap_str(ing.get("protocol"), "-1", tf_vars)
            for cidr_raw in cidrs:
                cidr = _unwrap_str(cidr_raw, "", tf_vars)
                if not cidr:
                    continue
                rule_id = f"{sg['sgid']}:in:{idx}:{cidr}"
                rego_res = {
                    "resource_type": "AWSIpPermissionInbound",
                    "ip_range": str(cidr),
                    "protocol": proto,
                    "fromport": fp,
                    "toport": tp,
                }
                eval_items.append(
                    (
                        rego_res,
                        {
                            "id": sg["sgid"],
                            "name": sg["sgname"],
                            "source_file": sg["source_file"],
                            "hcl_before": sg["hcl_before"],
                            "address": sg["address"],
                            "region": default_region,
                        },
                    )
                )
                if str(cidr) in ("0.0.0.0/0", "::/0"):
                    net_rules_graph.append(
                        {
                            "rgid": str(cidr),
                            "rgrange": str(cidr),
                            "ruleid": rule_id,
                            "fp": fp,
                            "tp": tp,
                            "proto": proto,
                            "sgid": sg["sgid"],
                            "sgname": sg["sgname"],
                        }
                    )
                    if str(proto).strip().lower() not in ("icmp", "icmpv6", "1", "58"):
                        world_open_sgids.add(sg["sgid"])

    for st in statements_graph:
        rego_res = {
            "resource_type": "AWSPolicyStatement",
            "effect": st["effect"],
            "action": st["action"],
            "resource": st["resource"],
        }
        eval_items.append(
            (
                rego_res,
                {
                    "id": st["stmt_id"],
                    "name": st["polname"],
                    "source_file": st["source_file"],
                    "hcl_before": st["hcl_before"],
                    "address": st.get("address"),
                    "region": None,
                },
            )
        )

    for rds in rds_instances:
        eval_items.append(
            (
                {k: v for k, v in rds.items() if k not in ("source_file", "hcl_before", "id", "name", "address")},
                {
                    "id": rds["id"],
                    "name": rds["name"],
                    "source_file": rds["source_file"],
                    "hcl_before": rds["hcl_before"],
                    "address": rds["address"],
                    "region": rds["region"],
                },
            )
        )

    if cloudtrail_enabled is not None:
        eval_items.append(
            (
                {
                    "resource_type": "AWSAccount",
                    "account_mfa_enabled": True,
                    "cloudtrail_enabled": cloudtrail_enabled,
                },
                {
                    "id": "aws-account-local",
                    "name": "aws-account-local",
                    "source_file": cloudtrail_file or fallback_source_file,
                    "hcl_before": f"cloudtrail_enabled = {str(cloudtrail_enabled).lower()}",
                    "address": cloudtrail_address,
                    "region": default_region,
                },
            )
        )

    # Compute exposure: EC2 instances (public IP + world-open SG -> instance-profile role) and
    # Lambda function URLs with authorization_type NONE (-> execution role).
    sg_by_id = {sg["sgid"]: sg for sg in sgs.values()}
    profile_by_name = {p["name"]: p for p in profiles.values()}
    for inst in instances:
        attrs = inst["attrs"]
        public_ip = _unwrap_bool(attrs.get("associate_public_ip_address"), False, tf_vars)
        sg_ids: List[str] = []
        for raw_sg in _as_list(attrs.get("vpc_security_group_ids")) + _as_list(attrs.get("security_groups")):
            key, lit = _ref_key(raw_sg, "aws_security_group", tf_vars, tf_locals)
            if key and key in sgs:
                sg_ids.append(sgs[key]["sgid"])
            elif lit in sg_by_id:
                sg_ids.append(lit)
            else:
                by_name = next((s["sgid"] for s in sgs.values() if s["sgname"] == lit), None)
                if by_name:
                    sg_ids.append(by_name)
                elif lit:
                    sg_ids.append(lit)
        prof_key, prof_lit = _ref_key(attrs.get("iam_instance_profile"), "aws_iam_instance_profile", tf_vars, tf_locals)
        prof = profiles.get(prof_key) if prof_key else profile_by_name.get(prof_lit)
        role_id = _role_id(prof["role_raw"], b_vars=tf_vars, b_locals=tf_locals) if prof else None
        open_sgs = [s for s in sg_ids if s in world_open_sgids]
        exposed = bool(public_ip and open_sgs)
        row_info[inst["address"]] = {
            "name": _unwrap_str((normalize_tags(attrs.get("tags")) or {}).get("Name"), inst["rname"], tf_vars, tf_locals),
            "entry_node": role_id if (exposed and role_id) else None,
            "entry_reason": (
                f"EC2 instance {inst['address']} has a public IP and security group(s) {', '.join(open_sgs)} open to the internet"
                if exposed
                else None
            ),
            "details": {
                "public_ip": public_ip,
                "security_groups": sg_ids,
                "instance_profile": prof["name"] if prof else (prof_lit or None),
                "role_node": role_id,
                "internet_exposed": exposed,
            },
        }

    lambda_by_name = {v["name"]: v for v in lambdas.values()}
    for url in lambda_urls:
        attrs = url["attrs"]
        key, lit = _ref_key(attrs.get("function_name"), "aws_lambda_function", tf_vars, tf_locals)
        fn = lambdas.get(key) if key else lambda_by_name.get(lit)
        auth = _unwrap_str(attrs.get("authorization_type"), "AWS_IAM", tf_vars, tf_locals).upper()
        if fn is not None:
            fn["url_auth"] = auth
        row_info[url["address"]] = {"name": fn["name"] if fn else (lit or url["address"]), "details": {"authorization_type": auth}}
    for fn in lambdas.values():
        role_id = _role_id(fn["role_raw"], b_vars=tf_vars, b_locals=tf_locals)
        public = fn["url_auth"] == "NONE"
        info = row_info.setdefault(fn["address"], {"name": fn["name"]})
        info["details"] = {"function_url_auth_type": fn["url_auth"], "role_node": role_id, "internet_exposed": public}
        if public and role_id:
            info["entry_node"] = role_id
            info["entry_reason"] = f"Lambda {fn['name']} has a public function URL (authorization_type NONE)"

    verdicts, opa_used, opa_bin, eval_warning = evaluate_rego_items(eval_items, use_opa=use_opa)
    if eval_warning:
        scan_warnings.append(eval_warning)

    raw_findings: List[Dict[str, Any]] = []
    seen_keys = set()
    for idx, (rego_res, meta) in enumerate(eval_items):
        deny_set, warn_set = verdicts[idx]
        for rule_id in sorted(deny_set | warn_set):
            key = (meta["id"], rule_id)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            fid = f"{finding_prefix}-{len(raw_findings) + 1:03d}"
            raw_findings.append(
                {
                    "finding_id": fid,
                    "rule_id": rule_id,
                    "resource_id": meta["id"],
                    "resource_name": meta["name"],
                    "resource_type": rego_res["resource_type"],
                    "is_warning": rule_id in warn_set and rule_id not in deny_set,
                    "source_file": meta["source_file"],
                    "hcl_before": meta["hcl_before"],
                    "attributes": dict(rego_res),
                    "resource_address": meta.get("address"),
                    "source": "iac",
                    "account_id": None,
                    "region": meta.get("region"),
                }
            )

    session = LocalCartographySession(
        principals=list(users.values()) + list(roles.values()),
        keys=keys,
        trusts=trusts,
        buckets=[
            {"id": b["arn"], "name": b["name"], "props": {"contains_personal_data": b["personal_data"]}}
            for b in buckets.values()
        ],
        bucket_tags=[],
        statements=[s for s in statements_graph if s.get("pid")],
        net_rules=net_rules_graph,
        sg_vpcs=sg_vpcs_graph,
    )

    resources: List[Dict[str, Any]] = []
    for path, rtype, rname, attrs, _snippet, address in all_blocks:
        b_vars, b_locals = _scope(attrs)
        info = row_info.get(address, {})
        tags = normalize_tags(attrs.get("tags"))
        tags = {k: _unwrap_str(v, v, b_vars, b_locals) for k, v in tags.items()}
        resources.append(
            make_resource_row(
                resource_id=address,
                name=info.get("name") or rname,
                rtype=rtype,
                source="iac",
                account_id=None,
                region=info.get("region") or default_region,
                tags=tags,
                source_file=_sf(path),
                address=address,
                node_id=info.get("node_id"),
                entry_node=info.get("entry_node"),
                entry_reason=info.get("entry_reason"),
                details=info.get("details"),
            )
        )

    return {
        "opa_used": opa_used,
        "opa_bin": opa_bin,
        "raw_findings": raw_findings,
        "session": session,
        "resources": resources,
        "scan_warnings": scan_warnings,
        "resource_counts": {
            "buckets": len(buckets),
            "security_groups": len(sgs),
            "iam_principals": len(users) + len(roles),
            "iam_statements": len(statements_graph),
            "rds_instances": len(rds_instances),
            "ec2_instances": len(instances),
            "lambda_functions": len(lambdas),
        },
    }


def scan_terraform_directory(
    directory: str | Path,
    *,
    approved_regions: Optional[List[str]] = None,
    use_opa: bool = True,
) -> Dict[str, Any]:
    """Scan local .tf / .tf.json / .tfvars files, evaluate via Rego, and return raw findings + LocalCartographySession."""
    root = Path(directory).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Terraform directory does not exist: {root}")

    tf_files = sorted(
        p
        for p in root.rglob("*")
        if p.is_file()
        and (p.suffix == ".tf" or p.name.endswith(".tf.json"))
        and ".terraform" not in p.parts
        and ".git" not in p.parts
    )
    if not tf_files:
        raise ValueError(f"No .tf or .tf.json files found under {root}")

    tfvars_files = sorted(
        (
            p
            for p in root.rglob("*")
            if p.is_file()
            and (p.suffix == ".tfvars" or p.name.endswith(".tfvars.json"))
            and ".terraform" not in p.parts
            and ".git" not in p.parts
        ),
        key=_tfvars_sort_key,
    )

    approved = approved_regions or ["ap-south-1", "ap-south-2"]
    default_region = approved[0]
    parse_warnings: List[str] = []
    from local_engine.coverage import COMPLETE as _COV_COMPLETE, UNREADABLE as _COV_UNREADABLE, CoverageRecorder

    cov = CoverageRecorder("terraform", root=str(root))

    # Collect parsed resources, data blocks, variable defaults, locals, module calls, and provider region
    import copy as _copy

    parsed_files: Dict[Path, Tuple[List[Any], List[Any], Dict[str, str], Dict[str, str], Optional[str], str, List[Tuple[str, Dict[str, Any]]]]] = {}
    dir_vars: Dict[Path, Dict[str, str]] = {}
    dir_locals: Dict[Path, Dict[str, str]] = {}
    tf_vars: Dict[str, str] = {}
    tf_locals: Dict[str, str] = {}
    provider_region: Optional[str] = None
    module_target_dirs: set[Path] = set()

    for path in tf_files:
        before = len(parse_warnings)
        blocks, data_blocks, file_vars, file_locals, prov_reg, text = _parse_tf_file(path, parse_warnings)
        if len(parse_warnings) > before:
            cov.file(str(path), _COV_UNREADABLE, parse_warnings[-1][:200])
        else:
            cov.file(str(path), _COV_COMPLETE)
        mods = _parse_module_calls(path)
        parsed_files[path] = (blocks, data_blocks, file_vars, file_locals, prov_reg, text, mods)
        dir_vars.setdefault(path.parent, {}).update(file_vars)
        dir_locals.setdefault(path.parent, {}).update(file_locals)
        tf_vars.update(file_vars)
        tf_locals.update(file_locals)
        if prov_reg and not provider_region:
            provider_region = prov_reg
        for _mname, mattrs in mods:
            src = _unwrap_str(mattrs.get("source"), "", file_vars, file_locals)
            if src.startswith("./") or src.startswith("../"):
                cand = (path.parent / src).resolve()
                if cand.is_dir() and cand.is_relative_to(root):
                    module_target_dirs.add(cand)

    # Apply *.tfvars / *.tfvars.json overrides per directory (falling back to global for root)
    for vf in tfvars_files:
        vf_vals = _parse_tfvars_file(vf)
        dir_vars.setdefault(vf.parent, {}).update(vf_vals)
        tf_vars.update(vf_vals)

    # Detect duplicate (rtype, rname) across non-module directories so addresses stay unique
    addr_dirs: Dict[str, set[Path]] = {}
    for path, (blocks, *_rest) in parsed_files.items():
        if path.parent in module_target_dirs:
            continue
        for rtype, rname, _attrs in blocks:
            addr_dirs.setdefault(f"{rtype}.{rname}", set()).add(path.parent)
    colliding_addrs = {a for a, dirs in addr_dirs.items() if len(dirs) > 1}

    all_blocks: List[Block] = []
    raw_data_blocks: List[Tuple[Optional[Path], str, str, Dict[str, Any]]] = []
    block_scopes: Dict[int, Tuple[Dict[str, str], Dict[str, str]]] = {}

    for path, (blocks, data_blocks, _fv, _fl, _pr, text, mods) in parsed_files.items():
        if path.parent in module_target_dirs:
            continue
        d_vars = {**tf_vars, **dir_vars.get(path.parent, {})}
        d_locals = {**tf_locals, **dir_locals.get(path.parent, {})}
        rel_dir = path.parent.relative_to(root).as_posix() if path.parent != root else ""
        dir_slug = re.sub(r"[^A-Za-z0-9_]", "_", rel_dir).strip("_")
        for rtype, rname, attrs in blocks:
            snippet = _extract_hcl_snippet(text, rtype, rname, keyword="resource")
            base_addr = f"{rtype}.{rname}"
            addr = f"module.{dir_slug}.{base_addr}" if (base_addr in colliding_addrs and dir_slug) else base_addr
            all_blocks.append((path, rtype, rname, attrs, snippet, addr))
            block_scopes[id(attrs)] = (d_vars, d_locals)
        for dtype, dname, attrs in data_blocks:
            raw_data_blocks.append((path, dtype, dname, attrs))
            block_scopes[id(attrs)] = (d_vars, d_locals)

        # Expand local module calls (`source = "./..."` or `"../..."`)
        for mname, mattrs in mods:
            src = _unwrap_str(mattrs.get("source"), "", d_vars, d_locals)
            if not (src.startswith("./") or src.startswith("../")):
                continue
            mod_dir = (path.parent / src).resolve()
            if mod_dir not in module_target_dirs:
                continue
            m_vars = {**tf_vars, **dir_vars.get(mod_dir, {})}
            m_locals = {**tf_locals, **dir_locals.get(mod_dir, {})}
            for k, v in mattrs.items():
                if k in ("source", "version", "providers", "depends_on", "count", "for_each"):
                    continue
                if isinstance(v, bool):
                    m_vars[str(k)] = "true" if v else "false"
                elif isinstance(v, (str, int, float)):
                    m_vars[str(k)] = _unwrap_str(v, str(v), d_vars, d_locals)
            mod_prefix = f"module.{dir_slug}_{mname}" if (dir_slug and len(addr_dirs) > 0 and len({p.parent for p in parsed_files if p.parent not in module_target_dirs}) > 1) else f"module.{mname}"
            for mpath in sorted(parsed_files):
                if mpath.parent != mod_dir:
                    continue
                mblocks, mdata, _mfv, _mfl, _mpr, mtext, _mmods = parsed_files[mpath]
                for rtype, rname, mattrs_orig in mblocks:
                    mattrs_copy = _copy.deepcopy(mattrs_orig)
                    snippet = _extract_hcl_snippet(mtext, rtype, rname, keyword="resource")
                    addr = f"{mod_prefix}.{rtype}.{rname}"
                    all_blocks.append((mpath, rtype, rname, mattrs_copy, snippet, addr))
                    block_scopes[id(mattrs_copy)] = (m_vars, m_locals)
                for dtype, dname, dattrs_orig in mdata:
                    dattrs_copy = _copy.deepcopy(dattrs_orig)
                    raw_data_blocks.append((mpath, dtype, dname, dattrs_copy))
                    block_scopes[id(dattrs_copy)] = (m_vars, m_locals)

    if provider_region:
        resolved_prov = _unwrap_str(provider_region, "", tf_vars, tf_locals)
        if resolved_prov and not _is_unresolved_expr(resolved_prov):
            default_region = resolved_prov

    analysis = _analyze_blocks(
        all_blocks,
        raw_data_blocks,
        tf_vars,
        tf_locals,
        default_region=default_region,
        approved=approved,
        use_opa=use_opa,
        fallback_source_file=str(tf_files[0]),
        finding_prefix="F-TF",
        block_scopes=block_scopes,
    )

    return {
        "source_type": "terraform",
        "target": str(root),
        "files_scanned": [str(p) for p in tf_files],
        "tfvars_loaded": [str(p) for p in tfvars_files],
        "opa_used": analysis["opa_used"],
        "opa_bin": analysis["opa_bin"],
        "raw_findings": analysis["raw_findings"],
        "session": analysis["session"],
        "resources": analysis["resources"],
        "scan_warnings": parse_warnings + analysis["scan_warnings"],
        "resource_counts": analysis["resource_counts"],
        "coverage": cov.to_dict(),
    }
