"""Terraform plan scanner: evaluates `terraform show -json <planfile>` output with the HCL scanner's rules.

Why a plan: Terraform has already resolved modules, variables, `count` and `for_each`, so every
resource arrives with concrete attribute values. ARGUS never reads state files or cloud credentials
here; the plan JSON is the only input.

Mapping: each `resource_changes[]` entry (managed mode, not being deleted) becomes one resource block
`(type, name, change.after, address)` and goes through `terraform_scanner._analyze_blocks`, the same
evaluation path (Rego via `ml.real_data.rego_runner`, or the built-in mirror) that `.tf` directories use.
Values that are only known after apply (for example `aws_s3_bucket.x.id`) are replaced by the reference
Terraform records in `configuration` (`${aws_s3_bucket.x.id}`) so companion resources still link up.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from local_engine.scanners.terraform_scanner import (
    Block,
    _analyze_blocks,
    _extract_hcl_snippet,
)

PlanInput = Union[str, Path, Dict[str, Any]]

_POLICY_ATTRS = {
    "aws_iam_policy": "policy",
    "aws_iam_role_policy": "policy",
    "aws_iam_user_policy": "policy",
    "aws_s3_bucket_policy": "policy",
    "aws_iam_role": "assume_role_policy",
}


def _load_plan(plan: PlanInput) -> Tuple[Dict[str, Any], Optional[Path]]:
    if isinstance(plan, dict):
        return plan, None
    if isinstance(plan, str) and plan.lstrip().startswith("{"):
        return json.loads(plan), None
    path = Path(plan).expanduser().resolve()
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Terraform plan JSON does not exist: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{path.name} is not JSON. Export the plan with `terraform show -json tfplan > plan.json` ({exc})."
        ) from exc
    return data, path


def _config_modules(configuration: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Map module address ('' for root, 'module.a', 'module.a.module.b') -> module config."""
    out: Dict[str, Dict[str, Any]] = {}

    def walk(mod: Dict[str, Any], prefix: str, source: Optional[str]) -> None:
        if not isinstance(mod, dict):
            return
        out[prefix] = {"module": mod, "source": source}
        for name, call in (mod.get("module_calls") or {}).items():
            if isinstance(call, dict):
                child = f"{prefix}.module.{name}" if prefix else f"module.{name}"
                walk(call.get("module") or {}, child, call.get("source"))

    walk((configuration or {}).get("root_module") or {}, "", None)
    return out


def _config_expressions(modules: Dict[str, Dict[str, Any]], module_address: str, rtype: str, name: str) -> Dict[str, Any]:
    # Module instance keys (module.a[0]) are not part of configuration addresses.
    mod_key = re.sub(r"\[[^\]]*\]", "", module_address or "")
    mod = (modules.get(mod_key) or {}).get("module") or {}
    for res in mod.get("resources") or []:
        if res.get("mode", "managed") == "managed" and res.get("type") == rtype and res.get("name") == name:
            return res.get("expressions") or {}
    return {}


def _best_ref(refs: List[str]) -> Optional[str]:
    """Prefer an attribute reference (aws_x.y.attr) over the bare resource (aws_x.y)."""
    refs = [r for r in refs if isinstance(r, str) and not r.startswith(("var.", "local.", "each.", "count."))]
    if not refs:
        return None
    return max(refs, key=lambda r: (r.count("."), len(r)))


def _fill_unknowns(after: Dict[str, Any], after_unknown: Any, expressions: Dict[str, Any]) -> List[str]:
    """Replace top-level unknown-after-apply values with `${reference}` strings from configuration."""
    filled: List[str] = []
    if not isinstance(after_unknown, dict):
        return filled
    for key, unknown in after_unknown.items():
        expr = expressions.get(key) if isinstance(expressions, dict) else None
        refs = list((expr or {}).get("references") or []) if isinstance(expr, dict) else []
        if unknown is True:
            ref = _best_ref(refs)
            if ref:
                after[key] = "${" + ref + "}"
                filled.append(key)
        elif isinstance(unknown, list) and any(u is True for u in unknown):
            known = [v for v in (after.get(key) or []) if v is not None] if isinstance(after.get(key), list) else []
            # one entry per referenced resource, keeping the attribute form when present
            by_resource: Dict[str, str] = {}
            for r in refs:
                if not isinstance(r, str) or r.startswith(("var.", "local.", "each.", "count.")):
                    continue
                base = ".".join(r.split(".")[:2])
                if base not in by_resource or r.count(".") > by_resource[base].count("."):
                    by_resource[base] = r
            if by_resource:
                after[key] = known + ["${" + r + "}" for r in by_resource.values()]
                filled.append(key)
    return filled


def _hcl_value(v: Any, indent: int) -> str:
    pad = "  " * indent
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return json.dumps(v)
    if isinstance(v, str):
        if v.startswith("${") and v.endswith("}"):
            return v[2:-1]
        if v.lstrip().startswith(("{", "[")):
            try:
                return "jsonencode(" + json.dumps(json.loads(v), indent=2).replace("\n", "\n" + pad) + ")"
            except Exception:
                pass
        return json.dumps(v)
    if isinstance(v, list):
        return "[" + ", ".join(_hcl_value(x, indent) for x in v) + "]"
    if isinstance(v, dict):
        inner = "\n".join(f"{pad}  {json.dumps(str(k))} = {_hcl_value(x, indent + 1)}" for k, x in v.items())
        return "{\n" + inner + f"\n{pad}}}"
    return "null"


_SKIP_RENDER = {"tags_all", "id", "arn", "timeouts"}


def _render_block_body(attrs: Dict[str, Any], indent: int) -> List[str]:
    pad = "  " * indent
    lines: List[str] = []
    for k, v in attrs.items():
        if k in _SKIP_RENDER or v is None or v == [] or v == {}:
            continue
        if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            for item in v:  # nested blocks
                lines.append(f"{pad}{k} {{")
                lines.extend(_render_block_body(item, indent + 1))
                lines.append(f"{pad}}}")
        else:
            lines.append(f"{pad}{k} = {_hcl_value(v, indent)}")
    return lines


def render_resource_hcl(rtype: str, name: str, attrs: Dict[str, Any], address: str) -> str:
    """Readable HCL rendering of a planned resource (used when the .tf source is not on disk)."""
    body = _render_block_body(attrs, 1)
    return "\n".join([f"# {address} (rendered from the Terraform plan)", f'resource "{rtype}" "{name}" {{', *body, "}"])


def _index_tf_sources(directory: Optional[Path]) -> Dict[Tuple[str, str], Tuple[Path, str]]:
    """(type, name) -> (file, text) for resource blocks in a config directory (non-recursive into .terraform)."""
    out: Dict[Tuple[str, str], Tuple[Path, str]] = {}
    if directory is None or not directory.is_dir():
        return out
    pat = re.compile(r'resource\s+"([^"]+)"\s+"([^"]+)"\s*\{')
    for p in sorted(directory.glob("*.tf")):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for m in pat.finditer(text):
            out.setdefault((m.group(1), m.group(2)), (p, text))
    return out


def _iter_planned_values(module: Dict[str, Any]):
    for res in (module or {}).get("resources") or []:
        yield res
    for child in (module or {}).get("child_modules") or []:
        yield from _iter_planned_values(child)


def scan_terraform_plan(
    plan: PlanInput,
    approved_regions: Optional[List[str]] = None,
    *,
    use_opa: bool = True,
    config_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Scan `terraform show -json` output. Same return shape as `scan_terraform_directory`.

    `config_dir` (optional): directory holding the root module's .tf files. Defaults to the plan
    file's directory. When a resource's block is found there, findings point at that .tf file so
    patches can be generated against it; otherwise `source_file` is None and `hcl_before` is an
    HCL rendering of the planned values.
    """
    data, plan_path = _load_plan(plan)
    if not isinstance(data, dict):
        raise ValueError("Terraform plan JSON must be an object (output of `terraform show -json`).")
    scan_warnings: List[str] = []

    fmt = str(data.get("format_version") or "")
    if fmt and not fmt.startswith("1."):
        scan_warnings.append(f"Unexpected plan format_version {fmt}; results may be incomplete.")

    approved = list(approved_regions or ["ap-south-1", "ap-south-2"])
    default_region = approved[0]
    configuration = data.get("configuration") or {}
    prov = ((configuration.get("provider_config") or {}).get("aws") or {}).get("expressions") or {}
    region_const = (prov.get("region") or {}).get("constant_value") if isinstance(prov.get("region"), dict) else None
    if isinstance(region_const, str) and region_const:
        default_region = region_const

    modules = _config_modules(configuration)
    root_dir = Path(config_dir).expanduser().resolve() if config_dir else (plan_path.parent if plan_path else None)
    source_index: Dict[str, Dict[Tuple[str, str], Tuple[Path, str]]] = {"": _index_tf_sources(root_dir)}

    def _sources_for(module_address: str) -> Dict[Tuple[str, str], Tuple[Path, str]]:
        key = re.sub(r"\[[^\]]*\]", "", module_address or "")
        if key not in source_index:
            src = (modules.get(key) or {}).get("source")
            parent_key = key.rsplit(".module.", 1)[0] if ".module." in key else ""
            parent_dir = None
            if parent_key == "" and root_dir is not None:
                parent_dir = root_dir
            if parent_dir is not None and isinstance(src, str) and src.startswith(("./", "../")):
                source_index[key] = _index_tf_sources((parent_dir / src).resolve())
            else:
                source_index[key] = {}
        return source_index[key]

    changes = data.get("resource_changes")
    entries: List[Dict[str, Any]] = []
    if isinstance(changes, list):
        for rc in changes:
            if not isinstance(rc, dict) or rc.get("mode", "managed") != "managed":
                continue
            change = rc.get("change") or {}
            actions = change.get("actions") or []
            after = change.get("after")
            if actions == ["delete"] or not isinstance(after, dict):
                continue
            entries.append(
                {
                    "address": rc.get("address") or f"{rc.get('type')}.{rc.get('name')}",
                    "module_address": rc.get("module_address") or "",
                    "type": rc.get("type"),
                    "name": rc.get("name"),
                    "index": rc.get("index"),
                    "after": dict(after),
                    "after_unknown": change.get("after_unknown") or {},
                    "actions": actions,
                }
            )
    else:
        values_root = ((data.get("planned_values") or data.get("values") or {}).get("root_module")) or None
        if values_root is None:
            raise ValueError(
                "Not a Terraform plan: expected `resource_changes` (run `terraform show -json tfplan > plan.json`)."
            )
        for res in _iter_planned_values(values_root):
            if res.get("mode", "managed") != "managed" or not isinstance(res.get("values"), dict):
                continue
            addr = res.get("address") or f"{res.get('type')}.{res.get('name')}"
            entries.append(
                {
                    "address": addr,
                    "module_address": addr.rsplit("." + str(res.get("type")), 1)[0] if addr.startswith("module.") else "",
                    "type": res.get("type"),
                    "name": res.get("name"),
                    "index": res.get("index"),
                    "after": dict(res["values"]),
                    "after_unknown": {},
                    "actions": ["read"],
                }
            )

    if not entries:
        raise ValueError("The Terraform plan has no managed resources to scan.")

    # Names must be unique per type for the reference resolver; count/for_each instances get a suffix.
    name_counts: Dict[Tuple[str, str], int] = {}
    for e in entries:
        k = (str(e["type"]), str(e["name"]))
        name_counts[k] = name_counts.get(k, 0) + 1

    all_blocks: List[Block] = []
    located_files: List[str] = []
    unknown_policies: List[str] = []
    for e in entries:
        rtype, name, address = str(e["type"]), str(e["name"]), str(e["address"])
        expressions = _config_expressions(modules, e["module_address"], rtype, name)
        _fill_unknowns(e["after"], e["after_unknown"], expressions)
        pol_attr = _POLICY_ATTRS.get(rtype)
        if pol_attr and isinstance(e["after"].get(pol_attr), str) and e["after"][pol_attr].startswith("${"):
            unknown_policies.append(address)
            e["after"][pol_attr] = None
        elif pol_attr and e["after"].get(pol_attr) is None and (e["after_unknown"] or {}).get(pol_attr) is True:
            unknown_policies.append(address)

        rname = name
        if name_counts[(rtype, name)] > 1 or e["module_address"]:
            suffix = re.sub(r"[^A-Za-z0-9_-]+", "_", address).strip("_")
            rname = suffix if name_counts[(rtype, name)] > 1 else name
        src = _sources_for(e["module_address"]).get((rtype, name))
        if src is not None:
            path, text = src
            snippet = _extract_hcl_snippet(text, rtype, name, keyword="resource")
            if str(path) not in located_files:
                located_files.append(str(path))
        else:
            path = None
            snippet = render_resource_hcl(rtype, name, e["after"], address)
        all_blocks.append((path, rtype, rname, e["after"], snippet, address))

    if unknown_policies:
        scan_warnings.append(
            "Policy documents only known after apply were not evaluated: " + ", ".join(sorted(unknown_policies)[:10])
            + (" ..." if len(unknown_policies) > 10 else "")
        )
    if not located_files:
        scan_warnings.append(
            "Terraform source files for the planned resources were not found next to the plan; findings show "
            "HCL rendered from the plan and cannot be exported as patches. Pass the config directory to locate them."
        )

    analysis = _analyze_blocks(
        all_blocks,
        [],
        {},
        {},
        default_region=default_region,
        approved=approved,
        use_opa=use_opa,
        fallback_source_file=located_files[0] if located_files else None,
        finding_prefix="F-PLAN",
    )
    for f in analysis["raw_findings"]:
        f["plan_file"] = str(plan_path) if plan_path else None

    from local_engine.coverage import COMPLETE as _COV_COMPLETE, PARTIAL as _COV_PARTIAL, CoverageRecorder

    cov = CoverageRecorder("tfplan", root=str(plan_path.parent) if plan_path else None)
    plan_ok = not (fmt and not fmt.startswith("1."))
    cov.file(
        str(plan_path) if plan_path else "terraform-plan.json",
        _COV_COMPLETE if plan_ok else _COV_PARTIAL,
        None if plan_ok else f"unexpected plan format_version {fmt}",
    )
    if unknown_policies:
        cov.scope["unevaluated_policies"] = sorted(unknown_policies)

    return {
        "source_type": "tfplan",
        "target": str(plan_path) if plan_path else "terraform-plan.json (inline)",
        "files_scanned": ([str(plan_path)] if plan_path else []) + located_files,
        "terraform_version": data.get("terraform_version"),
        "format_version": data.get("format_version"),
        "opa_used": analysis["opa_used"],
        "opa_bin": analysis["opa_bin"],
        "raw_findings": analysis["raw_findings"],
        "session": analysis["session"],
        "resources": analysis["resources"],
        "scan_warnings": scan_warnings + analysis["scan_warnings"],
        "resource_counts": analysis["resource_counts"],
        "coverage": cov.to_dict(),
    }
