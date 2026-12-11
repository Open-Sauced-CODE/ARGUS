"""ARGUS remediation output: real Terraform patches, safe pull-request branches and AWS CLI fixes.

Contract (docs/DEPLOYMENT_AND_ONBOARDING_PLAN.md section 8, "Approvals"):

* ``build_unified_patch(finding)`` returns a real unified diff (``@@`` hunks, ``a/``/``b/`` paths) that
  ``git apply`` accepts against the current file content. Values ARGUS cannot know (an allowed CIDR, an
  access-log bucket, a retention period) become named Terraform variables with a ``variable`` block; no
  invented constants.
* ``export_patch_file(finding)`` writes ``<exports>/<finding_id>.patch``.
* ``open_pull_request(finding)`` commits the patch on ``argus/fix-<finding_id>`` with git plumbing (a
  temporary index, ``commit-tree``, ``branch``), so the user's checkout, index and working tree are never
  touched, then pushes to ``origin`` and opens a PR with ``gh`` when it is installed and logged in.
* ``aws_cli_fix(finding)`` lists AWS CLI commands for live (ClickOps) findings.

Only the standard library is used. Every git call is an argument list (no shell) with a timeout.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

GIT_TIMEOUT = 60
PUSH_TIMEOUT = 180

# --------------------------------------------------------------------------------------------------
# Rule families
# --------------------------------------------------------------------------------------------------

S3_ENCRYPTION_RULES = {"dpdp.rule6a", "cis.s3_default_encryption", "dpdp.rule6_encryption"}
S3_PUBLIC_RULES = {"dpdp.rule6_public_exposure", "cis.s3_public_access_block"}
S3_VERSIONING_RULES = {"dpdp.rule6_versioning"}
S3_LOGGING_RULES = {"dpdp.rule6_logging"}
S3_LIFECYCLE_RULES = {"dpdp.rule8_lifecycle", "dpdp.rule8_retention"}
SG_RULES = {"dpdp.rule6_sg_open_ingress", "cis.sg_open_ingress"}
RDS_RULES = {"dpdp.rule6a_rds"}
DETECTION_RULES = {"dpdp.rule7_detection", "dpdp.rule7_logging"}
IAM_ADMIN_RULES = {"cis.iam_no_full_admin"}
MFA_RULES = {"dpdp.rule6_account_mfa"}
REGION_RULES = {"dpdp.rule15_region", "dpdp.rule15_residency"}

S3_RULES = S3_ENCRYPTION_RULES | S3_PUBLIC_RULES | S3_VERSIONING_RULES | S3_LOGGING_RULES | S3_LIFECYCLE_RULES

SUPPORTED_PATCH_RULES = sorted(S3_RULES | SG_RULES | RDS_RULES | DETECTION_RULES)

_UNSUPPORTED_PATCH_REASONS = {
    **{r: "A least-privilege rewrite of a wildcard IAM policy needs the real list of actions the principal "
          "uses; ARGUS cannot infer it, so no automatic patch is generated. Review the policy manually "
          "(IAM Access Analyzer policy generation can propose one from CloudTrail)." for r in IAM_ADMIN_RULES},
    **{r: "Root-account MFA is configured in the AWS console, not in Terraform." for r in MFA_RULES},
    **{r: "Moving personal data to an approved region is a data migration, not a configuration patch."
       for r in REGION_RULES},
}

APPROVED_SSE_ALGORITHMS = ("AES256", "aws:kms", "aws:kms:dsse")
PUBLIC_ACCESS_FLAGS = ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")
OPEN_CIDRS = ("0.0.0.0/0", "::/0")

_S3_COMPANIONS = {
    "sse": "aws_s3_bucket_server_side_encryption_configuration",
    "pab": "aws_s3_bucket_public_access_block",
    "versioning": "aws_s3_bucket_versioning",
    "logging": "aws_s3_bucket_logging",
    "lifecycle": "aws_s3_bucket_lifecycle_configuration",
}


class RemediationError(Exception):
    """A patch cannot be produced; the message is shown to the user."""


# --------------------------------------------------------------------------------------------------
# Small HCL text model (line based, preserves every byte of untouched lines)
# --------------------------------------------------------------------------------------------------

_LINE_RE = re.compile(r"[^\n]*\n|[^\n]+$")
_BLOCK_HEADER_RE = re.compile(
    r'^\s*(resource|data)\s+"([^"]+)"\s+"([^"]+)"\s*\{|^\s*(variable|output|module)\s+"([^"]+)"\s*\{'
)
_IDENT_RE = re.compile(r"[^A-Za-z0-9_]")


def _split_lines(text: str) -> List[Tuple[str, str]]:
    """Split into (content, terminator) pairs; terminator is '\\r\\n', '\\n' or '' (last line)."""
    out: List[Tuple[str, str]] = []
    for raw in _LINE_RE.findall(text):
        if raw.endswith("\r\n"):
            out.append((raw[:-2], "\r\n"))
        elif raw.endswith("\n"):
            out.append((raw[:-1], "\n"))
        else:
            out.append((raw, ""))
    return out


def _dominant_eol(lines: List[Tuple[str, str]]) -> str:
    crlf = sum(1 for _, t in lines if t == "\r\n")
    lf = sum(1 for _, t in lines if t == "\n")
    return "\r\n" if crlf > lf else "\n"


@dataclass
class _ScanState:
    block_comment: bool = False
    heredoc: Optional[str] = None


def _brace_delta(line: str, state: _ScanState, openers: str = "{", closers: str = "}") -> int:
    """Net open-minus-close bracket count on one line, outside strings/comments/heredocs."""
    if state.heredoc is not None:
        if line.strip() == state.heredoc:
            state.heredoc = None
        return 0
    depth = 0
    i = 0
    n = len(line)
    in_str = False
    while i < n:
        ch = line[i]
        if state.block_comment:
            if line.startswith("*/", i):
                state.block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
        elif ch == "#" or line.startswith("//", i):
            break
        elif line.startswith("/*", i):
            state.block_comment = True
            i += 2
            continue
        elif line.startswith("<<", i):
            m = re.match(r"<<-?([A-Za-z_][A-Za-z0-9_]*)", line[i:])
            if m:
                state.heredoc = m.group(1)
                break
        elif ch in openers:
            depth += 1
        elif ch in closers:
            depth -= 1
        i += 1
    return depth


def _depths(contents: List[str]) -> Tuple[List[int], List[int]]:
    """Brace depth at the start and at the end of each line."""
    before: List[int] = []
    after: List[int] = []
    state = _ScanState()
    depth = 0
    for c in contents:
        before.append(depth)
        depth += _brace_delta(c, state)
        after.append(depth)
    return before, after


@dataclass
class _Block:
    kind: str  # resource | data | variable | output | module
    type: str  # resource type ("" for variable/output/module)
    name: str
    path: Path
    start: int  # header line index
    end: int  # closing brace line index

    @property
    def address(self) -> str:
        return f"{self.type}.{self.name}" if self.kind == "resource" else f"{self.kind}.{self.name}"


@dataclass
class _TfFile:
    path: Path
    rel: str  # path used in a/ b/ headers
    lines: List[Tuple[str, str]]
    eol: str

    @property
    def contents(self) -> List[str]:
        return [c for c, _ in self.lines]

    def text(self) -> str:
        return "".join(c + t for c, t in self.lines)


def _close_line(after: List[int], start: int, level: int) -> int:
    """First line >= start whose end depth drops back to `level` (the block's closing brace)."""
    for j in range(start, len(after)):
        if after[j] <= level:
            return j
    return len(after) - 1


def _parse_blocks(tf: _TfFile) -> List[_Block]:
    contents = tf.contents
    before, after = _depths(contents)
    blocks: List[_Block] = []
    i = 0
    n = len(contents)
    while i < n:
        m = _BLOCK_HEADER_RE.match(contents[i]) if before[i] == 0 else None
        if not m:
            i += 1
            continue
        if m.group(1):
            kind, rtype, name = m.group(1), m.group(2), m.group(3)
        else:
            kind, rtype, name = m.group(4), "", m.group(5)
        end = _close_line(after, i, 0)
        blocks.append(_Block(kind, rtype, name, tf.path, i, end))
        i = end + 1
    return blocks


def _attr_line(tf: _TfFile, block: _Block, attr: str, rel_depth: int = 1,
               lo: Optional[int] = None, hi: Optional[int] = None) -> Optional[int]:
    """Index of the line assigning `attr` at `rel_depth` inside block (or inside [lo, hi))."""
    contents = tf.contents
    before, _ = _depths(contents)
    base = before[block.start]
    lo = block.start + 1 if lo is None else lo
    hi = block.end if hi is None else hi
    pat = re.compile(rf"^\s*{re.escape(attr)}\s*=")
    for idx in range(lo, hi):
        if before[idx] - base == rel_depth and pat.match(contents[idx]):
            return idx
    return None


def _sub_blocks(tf: _TfFile, block: _Block, name: str, rel_depth: int = 1) -> List[Tuple[int, int]]:
    """(start, end) line ranges of nested blocks `name { ... }` opened at rel_depth inside block."""
    contents = tf.contents
    before, after = _depths(contents)
    base = before[block.start]
    pat = re.compile(rf"^\s*{re.escape(name)}\s*\{{")
    out: List[Tuple[int, int]] = []
    idx = block.start + 1
    while idx < block.end:
        if before[idx] - base == rel_depth and pat.match(contents[idx]):
            end = _close_line(after, idx, base + rel_depth)
            out.append((idx, end))
            idx = end + 1
            continue
        idx += 1
    return out


def _attr_value_span(tf: _TfFile, idx: int) -> int:
    """Last line index of a (possibly multi-line) attribute value starting on line idx."""
    contents = tf.contents
    rhs = contents[idx].split("=", 1)[1] if "=" in contents[idx] else ""
    state = _ScanState()
    balance = _brace_delta(rhs, state, "[({", "])}")
    j = idx
    while balance > 0 and j + 1 < len(contents):
        j += 1
        balance += _brace_delta(contents[j], state, "[({", "])}")
    return j


def _split_comment(line: str) -> Tuple[str, str]:
    """(code, trailing comment) for one line; comment markers inside strings are ignored."""
    in_str = False
    i = 0
    while i < len(line):
        ch = line[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "#" or line.startswith("//", i):
            code = line[:i].rstrip()
            return code, line[len(code):]
        i += 1
    return line, ""


def _attr_rhs(tf: _TfFile, idx: int) -> str:
    end = _attr_value_span(tf, idx)
    parts = [tf.contents[idx].split("=", 1)[1]] + tf.contents[idx + 1:end + 1]
    return " ".join(_split_comment(p)[0].strip() for p in parts).strip()


def _indent_of(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _inner_indent(tf: _TfFile, start: int, end: int) -> str:
    contents = tf.contents
    for idx in range(start + 1, end):
        if contents[idx].strip():
            return _indent_of(contents[idx])
    return _indent_of(contents[start]) + "  "


def _replace_attr(tf: _TfFile, idx: int, value: str) -> None:
    """Replace the value of the attribute on line idx (keeps the `name   = ` prefix and alignment)."""
    line = tf.lines[idx][0]
    m = re.match(r"^(\s*[A-Za-z0-9_\-\"]+\s*=\s*)", line)
    if not m:
        raise RemediationError(f"Cannot rewrite line {idx + 1} of {tf.rel}.")
    end = _attr_value_span(tf, idx)
    comment = _split_comment(line)[1] if end == idx else ""
    term = tf.lines[end][1]
    tf.lines[idx:end + 1] = [(m.group(1) + value + comment, term)]


def _aligned(indent: str, key: str, value: str, neighbour: Optional[str]) -> str:
    """`key = value`, padding `=` to the neighbouring attribute's column when that fits."""
    pad = 1
    if neighbour is not None:
        m = re.match(r"^(\s*)([A-Za-z0-9_]+)(\s*)=", neighbour)
        if m and m.group(1) == indent:
            col = len(m.group(2)) + len(m.group(3))
            if col > len(key):
                pad = col - len(key)
    return f"{indent}{key}{' ' * pad}= {value}"


def _insert_lines(tf: _TfFile, at: int, new_lines: List[str]) -> None:
    tf.lines[at:at] = [(c, tf.eol) for c in new_lines]


def _insert_attr(tf: _TfFile, start: int, end: int, key: str, value: str) -> None:
    """Insert `key = value` just before the closing brace of the block spanning [start, end]."""
    contents = tf.contents
    indent = _inner_indent(tf, start, end)
    neighbour = None
    for idx in range(end - 1, start, -1):
        if contents[idx].strip():
            neighbour = contents[idx]
            break
    if start == end:
        raise RemediationError(f"Cannot insert into one-line block on line {start + 1} of {tf.rel}.")
    _insert_lines(tf, end, [_aligned(indent, key, value, neighbour)])


def _append_text(tf: _TfFile, block_text: str) -> None:
    """Append HCL text (LF separated) at the end of the file, one blank line before it."""
    if tf.lines and tf.lines[-1][1] == "":
        content, _ = tf.lines[-1]
        tf.lines[-1] = (content, tf.eol)
    if tf.lines and tf.lines[-1][0].strip():
        tf.lines.append(("", tf.eol))
    for c in block_text.rstrip("\n").split("\n"):
        tf.lines.append((c, tf.eol))


# --------------------------------------------------------------------------------------------------
# Workspace: the module directory around source_file
# --------------------------------------------------------------------------------------------------

FileLoader = Callable[[Path], Optional[str]]


@dataclass
class _Workspace:
    directory: Path
    rel_base: Path  # paths in the patch are relative to this directory
    loader: FileLoader
    lister: Callable[[Path], List[Path]]
    files: Dict[Path, _TfFile] = field(default_factory=dict)
    originals: Dict[Path, List[Tuple[str, str]]] = field(default_factory=dict)
    variables: List[Dict[str, str]] = field(default_factory=list)

    def file(self, path: Path) -> _TfFile:
        key = Path(path)
        if key not in self.files:
            text = self.loader(key)
            if text is None:
                raise RemediationError(f"Cannot read {key}.")
            lines = _split_lines(text)
            rel = os.path.relpath(str(key), str(self.rel_base)).replace("\\", "/")
            self.files[key] = _TfFile(key, rel, lines, _dominant_eol(lines))
            self.originals[key] = list(lines)
        return self.files[key]

    def all_files(self) -> List[_TfFile]:
        out = []
        for p in self.lister(self.directory):
            try:
                out.append(self.file(p))
            except RemediationError:
                continue
        return out

    def blocks(self) -> List[Tuple[_TfFile, _Block]]:
        return [(tf, b) for tf in self.all_files() for b in _parse_blocks(tf)]

    def find(self, rtype: str, name: str) -> Optional[Tuple[_TfFile, _Block]]:
        for tf, b in self.blocks():
            if b.kind == "resource" and b.type == rtype and b.name == name:
                return tf, b
        return None

    def var_defaults(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for tf, b in self.blocks():
            if b.kind != "variable":
                continue
            idx = _attr_line(tf, b, "default")
            if idx is not None:
                rhs = _attr_rhs(tf, idx)
                m = re.fullmatch(r'"([^"]*)"', rhs)
                out[b.name] = m.group(1) if m else rhs
        return out

    def declared_variables(self) -> set:
        return {b.name for _, b in self.blocks() if b.kind == "variable"}

    def require_variable(self, name: str, vtype: str, description: str) -> str:
        if not any(v["name"] == name for v in self.variables):
            self.variables.append({"name": name, "type": vtype, "description": description})
        return f"var.{name}"


def _fs_lister(directory: Path) -> List[Path]:
    try:
        return sorted(p for p in directory.iterdir() if p.is_file() and p.suffix == ".tf")
    except OSError:
        return []


def _fs_loader(path: Path) -> Optional[str]:
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


# --------------------------------------------------------------------------------------------------
# Target resolution
# --------------------------------------------------------------------------------------------------

def _label(raw: str) -> str:
    s = _IDENT_RE.sub("_", str(raw or "")).strip("_")
    if not s:
        s = "resource"
    if s[0].isdigit():
        s = f"r_{s}"
    return s


def _address_parts(addr: Optional[str]) -> Optional[Tuple[str, str]]:
    if not addr:
        return None
    parts = [p for p in re.split(r"\.(?![^\[]*\])", str(addr)) if p]
    # strip module prefixes: module.<name>.<type>.<name>
    while len(parts) >= 2 and parts[0] == "module":
        parts = parts[2:]
    if len(parts) < 2:
        return None
    rtype, rname = parts[0], re.sub(r"\[.*\]$", "", parts[1])
    if not rtype.startswith("aws_"):
        return None
    return rtype, rname


def _header_of(hcl: Optional[str]) -> Optional[Tuple[str, str]]:
    m = re.search(r'resource\s+"([^"]+)"\s+"([^"]+)"', hcl or "")
    return (m.group(1), m.group(2)) if m else None


_BUCKET_REF_RE = re.compile(r"aws_s3_bucket\.([A-Za-z0-9_-]+)(\[[^\]]+\])?\.(id|bucket)\b")


def _bucket_label_from_rhs(rhs: str, ws: _Workspace, bucket_name: Optional[str],
                           var_defaults: Dict[str, str]) -> Optional[str]:
    m = _BUCKET_REF_RE.search(rhs)
    if m:
        return m.group(1)
    lit = re.fullmatch(r'"([^"]*)"', rhs.strip())
    value = lit.group(1) if lit else None
    vm = re.fullmatch(r"var\.([A-Za-z0-9_-]+)", rhs.strip())
    if vm:
        value = var_defaults.get(vm.group(1))
    if value and bucket_name and value == bucket_name:
        return "__by_name__"
    return None


def _resolve_bucket(ws: _Workspace, finding: Dict[str, Any], source: Path) -> Tuple[_TfFile, _Block]:
    bucket_name = str(finding.get("resource_name") or "")
    var_defaults = ws.var_defaults()

    candidates: List[str] = []
    addr = _address_parts(finding.get("resource_address"))
    if addr and addr[0] == "aws_s3_bucket":
        candidates.append(addr[1])
    hdr = _header_of(finding.get("hcl_before"))
    if hdr:
        if hdr[0] == "aws_s3_bucket":
            candidates.append(hdr[1])
        elif hdr[0].startswith("aws_s3_bucket_"):
            m = _BUCKET_REF_RE.search(finding.get("hcl_before") or "")
            if m:
                candidates.append(m.group(1))
    for label in candidates:
        hit = ws.find("aws_s3_bucket", label)
        if hit:
            return hit

    # Fall back to matching the bucket name (literal, variable default, or label) in the module.
    by_label = None
    for tf, b in ws.blocks():
        if b.kind != "resource" or b.type != "aws_s3_bucket":
            continue
        idx = _attr_line(tf, b, "bucket")
        if idx is not None:
            rhs = _attr_rhs(tf, idx)
            lit = re.fullmatch(r'"([^"]*)"', rhs)
            vm = re.fullmatch(r"var\.([A-Za-z0-9_-]+)", rhs)
            value = lit.group(1) if lit else (var_defaults.get(vm.group(1)) if vm else None)
            if value and value == bucket_name:
                return tf, b
        if b.name == bucket_name:
            by_label = (tf, b)
    if by_label:
        return by_label
    raise RemediationError(
        f"Could not locate the aws_s3_bucket resource for '{bucket_name}' in {source.parent}."
    )


def _find_companion(ws: _Workspace, ctype: str, bucket: _Block, bucket_name: str) -> Optional[Tuple[_TfFile, _Block]]:
    var_defaults = ws.var_defaults()
    for tf, b in ws.blocks():
        if b.kind != "resource" or b.type != ctype:
            continue
        idx = _attr_line(tf, b, "bucket")
        if idx is None:
            continue
        label = _bucket_label_from_rhs(_attr_rhs(tf, idx), ws, bucket_name, var_defaults)
        if label == bucket.name or label == "__by_name__":
            return tf, b
    return None


# --------------------------------------------------------------------------------------------------
# Rule handlers
# --------------------------------------------------------------------------------------------------

def _ops(finding: Dict[str, Any]) -> List[Dict[str, Any]]:
    pir = finding.get("patch_ir") or {}
    return [op for op in (pir.get("ops") or []) if isinstance(op, dict)]


def _new_companion_label(ws: _Workspace, ctype: str, bucket_label: str) -> str:
    label = bucket_label
    n = 1
    while ws.find(ctype, label):
        n += 1
        label = f"{bucket_label}_argus{'' if n == 2 else n - 1}"
    return label


def _s3_bucket_guard(tf: _TfFile, bucket: _Block) -> None:
    for meta in ("count", "for_each"):
        if _attr_line(tf, bucket, meta) is not None:
            raise RemediationError(
                f"aws_s3_bucket.{bucket.name} uses {meta}; ARGUS cannot target the right instance "
                "automatically. Add the companion resource by hand."
            )


def _fix_s3(ws: _Workspace, finding: Dict[str, Any], source: Path, rule_id: str) -> Tuple[_TfFile, str]:
    tf, bucket = _resolve_bucket(ws, finding, source)
    _s3_bucket_guard(tf, bucket)
    bname = str(finding.get("resource_name") or bucket.name)
    ref = f"aws_s3_bucket.{bucket.name}.id"
    ops = _ops(finding)

    if rule_id in S3_ENCRYPTION_RULES:
        alg = "aws:kms"
        for op in ops:
            if op.get("attr") == "encryption_algorithm" and op.get("value") in APPROVED_SSE_ALGORITHMS:
                alg = str(op["value"])
        hit = _find_companion(ws, _S3_COMPANIONS["sse"], bucket, bname)
        if hit:
            ctf, cb = hit
            idx = None
            for d in (3, 2, 4):
                idx = _attr_line(ctf, cb, "sse_algorithm", rel_depth=d)
                if idx is not None:
                    break
            if idx is None:
                raise RemediationError(f"{cb.address} has no sse_algorithm to update; edit it manually.")
            if _attr_rhs(ctf, idx).strip('"') == alg:
                raise RemediationError(f"{cb.address} already uses {alg}; nothing to change.")
            _replace_attr(ctf, idx, f'"{alg}"')
            return ctf, f"set sse_algorithm = \"{alg}\" in {cb.address}"
        label = _new_companion_label(ws, _S3_COMPANIONS["sse"], bucket.name)
        key_line = "    bucket_key_enabled = true\n" if alg.startswith("aws:kms") else ""
        _append_text(tf, (
            f'resource "{_S3_COMPANIONS["sse"]}" "{label}" {{\n'
            f"  bucket = {ref}\n\n"
            "  rule {\n"
            "    apply_server_side_encryption_by_default {\n"
            f'      sse_algorithm = "{alg}"\n'
            "    }\n"
            f"{key_line}"
            "  }\n"
            "}\n"
        ))
        return tf, f"add {_S3_COMPANIONS['sse']}.{label} ({alg})"

    if rule_id in S3_PUBLIC_RULES:
        hit = _find_companion(ws, _S3_COMPANIONS["pab"], bucket, bname)
        if hit:
            ctf, cb = hit
            changed = []
            for flag in PUBLIC_ACCESS_FLAGS:
                cb2 = ctf_block(ctf, cb)
                idx = _attr_line(ctf, cb2, flag)
                if idx is None:
                    _insert_attr(ctf, cb2.start, cb2.end, flag, "true")
                    changed.append(flag)
                elif _attr_rhs(ctf, idx) != "true":
                    _replace_attr(ctf, idx, "true")
                    changed.append(flag)
            if not changed:
                raise RemediationError(f"{cb.address} already blocks all public access; nothing to change.")
            return ctf, f"set {', '.join(changed)} = true in {cb.address}"
        label = _new_companion_label(ws, _S3_COMPANIONS["pab"], bucket.name)
        _append_text(tf, (
            f'resource "{_S3_COMPANIONS["pab"]}" "{label}" {{\n'
            f"  bucket = {ref}\n\n"
            "  block_public_acls       = true\n"
            "  block_public_policy     = true\n"
            "  ignore_public_acls      = true\n"
            "  restrict_public_buckets = true\n"
            "}\n"
        ))
        return tf, f"add {_S3_COMPANIONS['pab']}.{label}"

    if rule_id in S3_VERSIONING_RULES:
        # Legacy inline `versioning { enabled = ... }` (AWS provider v3) is edited in place.
        inline = _sub_blocks(tf, bucket, "versioning")
        if inline:
            s, e = inline[0]
            idx = _attr_line(tf, bucket, "enabled", rel_depth=2, lo=s + 1, hi=e)
            if idx is not None:
                _replace_attr(tf, idx, "true")
            else:
                _insert_attr(tf, s, e, "enabled", "true")
            return tf, f"set versioning.enabled = true in aws_s3_bucket.{bucket.name}"
        hit = _find_companion(ws, _S3_COMPANIONS["versioning"], bucket, bname)
        if hit:
            ctf, cb = hit
            idx = _attr_line(ctf, cb, "status", rel_depth=2)
            if idx is not None:
                _replace_attr(ctf, idx, '"Enabled"')
            else:
                subs = _sub_blocks(ctf, cb, "versioning_configuration")
                if not subs:
                    raise RemediationError(f"{cb.address} has no versioning_configuration block; edit it manually.")
                _insert_attr(ctf, subs[0][0], subs[0][1], "status", '"Enabled"')
            return ctf, f"set status = \"Enabled\" in {cb.address}"
        label = _new_companion_label(ws, _S3_COMPANIONS["versioning"], bucket.name)
        _append_text(tf, (
            f'resource "{_S3_COMPANIONS["versioning"]}" "{label}" {{\n'
            f"  bucket = {ref}\n\n"
            "  versioning_configuration {\n"
            '    status = "Enabled"\n'
            "  }\n"
            "}\n"
        ))
        return tf, f"add {_S3_COMPANIONS['versioning']}.{label}"

    if rule_id in S3_LOGGING_RULES:
        log_var = ws.require_variable(
            "argus_access_log_bucket", "string",
            "Name of the existing S3 bucket that receives server access logs (DPDP Rule 6 logging). "
            "Set this to your central log bucket; ARGUS cannot know it.",
        )
        prefix = f'"s3-access-logs/{bname}/"'
        hit = _find_companion(ws, _S3_COMPANIONS["logging"], bucket, bname)
        if hit:
            ctf, cb = hit
            idx = _attr_line(ctf, cb, "target_bucket")
            if idx is not None:
                if _attr_rhs(ctf, idx) not in ('""', "null"):
                    raise RemediationError(f"{cb.address} already sets target_bucket; nothing to change.")
                _replace_attr(ctf, idx, log_var)
            else:
                _insert_attr(ctf, cb.start, cb.end, "target_bucket", log_var)
                cb2 = ctf_block(ctf, cb)
                if _attr_line(ctf, cb2, "target_prefix") is None:
                    _insert_attr(ctf, cb2.start, cb2.end, "target_prefix", prefix)
            return ctf, f"set target_bucket in {cb.address}"
        label = _new_companion_label(ws, _S3_COMPANIONS["logging"], bucket.name)
        _append_text(tf, (
            f'resource "{_S3_COMPANIONS["logging"]}" "{label}" {{\n'
            f"  bucket = {ref}\n\n"
            f"  target_bucket = {log_var}\n"
            f"  target_prefix = {prefix}\n"
            "}\n"
        ))
        return tf, f"add {_S3_COMPANIONS['logging']}.{label}"

    if rule_id in S3_LIFECYCLE_RULES:
        days_var = ws.require_variable(
            f"argus_{_label(bucket.name)}_retention_days", "number",
            f"Days after which objects in bucket {bname} expire (DPDP Rule 8 erasure once the purpose is served). "
            "Set this to your documented retention period; ARGUS cannot know it.",
        )
        rule_text = [
            "rule {",
            '  id     = "argus-dpdp-retention"',
            '  status = "Enabled"',
            "",
            "  filter {}",
            "",
            "  expiration {",
            f"    days = {days_var}",
            "  }",
            "}",
        ]
        hit = _find_companion(ws, _S3_COMPANIONS["lifecycle"], bucket, bname)
        if hit:
            ctf, cb = hit
            if "argus-dpdp-retention" in "\n".join(ctf.contents[cb.start:cb.end + 1]):
                raise RemediationError(f"{cb.address} already has the argus-dpdp-retention rule.")
            indent = _inner_indent(ctf, cb.start, cb.end)
            _insert_lines(ctf, cb.end, [""] + [(indent + r) if r else "" for r in rule_text])
            return ctf, f"add an expiration rule to {cb.address}"
        label = _new_companion_label(ws, _S3_COMPANIONS["lifecycle"], bucket.name)
        body = "\n".join(("  " + r) if r else "" for r in rule_text)
        _append_text(tf, (
            f'resource "{_S3_COMPANIONS["lifecycle"]}" "{label}" {{\n'
            f"  bucket = {ref}\n\n"
            f"{body}\n"
            "}\n"
        ))
        return tf, f"add {_S3_COMPANIONS['lifecycle']}.{label}"

    raise RemediationError(f"No S3 handler for {rule_id}.")


def ctf_block(tf: _TfFile, old: _Block) -> _Block:
    """Re-locate a block after edits (line numbers may have shifted)."""
    for b in _parse_blocks(tf):
        if b.kind == old.kind and b.type == old.type and b.name == old.name:
            return b
    raise RemediationError(f"Lost track of {old.address} while editing {tf.rel}.")


def _literal_list(rhs: str) -> Optional[List[str]]:
    rhs = rhs.strip()
    if not (rhs.startswith("[") and rhs.endswith("]")):
        return None
    inner = rhs[1:-1]
    items = re.findall(r'"([^"]*)"', inner)
    rest = re.sub(r'"[^"]*"', "", inner)
    if rest.replace(",", "").strip():
        return None
    return items


def _fix_sg(ws: _Workspace, finding: Dict[str, Any], source: Path) -> Tuple[_TfFile, str]:
    sg_name = str(finding.get("resource_name") or "")
    labels: List[str] = []
    addr = _address_parts(finding.get("resource_address"))
    if addr:
        labels.append(addr[1])
    hdr = _header_of(finding.get("hcl_before"))
    if hdr:
        labels.append(hdr[1])
    var_defaults = ws.var_defaults()

    sg_blocks: List[Tuple[_TfFile, _Block]] = []
    for tf, b in ws.blocks():
        if b.kind != "resource" or b.type != "aws_security_group":
            continue
        idx = _attr_line(tf, b, "name")
        value = None
        if idx is not None:
            rhs = _attr_rhs(tf, idx)
            lit = re.fullmatch(r'"([^"]*)"', rhs)
            vm = re.fullmatch(r"var\.([A-Za-z0-9_-]+)", rhs)
            value = lit.group(1) if lit else (var_defaults.get(vm.group(1)) if vm else None)
        if b.name in labels or (sg_name and (value == sg_name or b.name == sg_name)):
            sg_blocks.append((tf, b))
    sg_labels = {b.name for _, b in sg_blocks} | set(labels) | ({sg_name} if sg_name else set())

    targets: List[Tuple[_TfFile, _Block]] = list(sg_blocks)
    for tf, b in ws.blocks():
        if b.kind != "resource" or b.type not in ("aws_vpc_security_group_ingress_rule", "aws_security_group_rule"):
            continue
        idx = _attr_line(tf, b, "security_group_id")
        ref_label = None
        if idx is not None:
            m = re.search(r"aws_security_group\.([A-Za-z0-9_-]+)", _attr_rhs(tf, idx))
            ref_label = m.group(1) if m else None
        if b.name in sg_labels or (ref_label and ref_label in sg_labels):
            targets.append((tf, b))
    if not targets:
        raise RemediationError(f"Could not locate security group '{sg_name}' in {source.parent}.")

    edits: List[str] = []
    primary: Optional[_TfFile] = None
    for tf, b0 in targets:
        b = ctf_block(tf, b0)
        var_base = f"argus_{_label(b.name)}_allowed_ingress"
        if b.type == "aws_vpc_security_group_ingress_rule":
            for attr, suffix, desc in (("cidr_ipv4", "cidr", "IPv4"), ("cidr_ipv6", "cidr_ipv6", "IPv6")):
                idx = _attr_line(tf, b, attr)
                if idx is not None and _attr_rhs(tf, idx).strip('"') in OPEN_CIDRS:
                    v = ws.require_variable(
                        f"{var_base}_{suffix}", "string",
                        f"Trusted {desc} CIDR allowed by {b.address} (replaces the open-to-internet range). "
                        "Set it to your office/VPN range; ARGUS cannot know it.",
                    )
                    _replace_attr(tf, idx, v)
                    edits.append(f"{b.address}.{attr}")
                    primary = primary or tf
            continue
        if b.type == "aws_security_group_rule":
            tidx = _attr_line(tf, b, "type")
            if tidx is None or _attr_rhs(tf, tidx).strip('"') != "ingress":
                continue
        # Edit one open range at a time and re-parse, so line numbers never go stale.
        for _ in range(64):
            b = ctf_block(tf, b0)
            if b.type == "aws_security_group_rule":
                ranges = [(b.start + 1, b.end, 1)]
            else:
                ranges = [(s + 1, e, 2) for s, e in _sub_blocks(tf, b, "ingress")]
            hit_line = None
            for lo, hi, depth in ranges:
                for attr in ("cidr_blocks", "ipv6_cidr_blocks"):
                    idx = _attr_line(tf, b, attr, rel_depth=depth, lo=lo, hi=hi)
                    if idx is None:
                        continue
                    rhs = _attr_rhs(tf, idx)
                    items = _literal_list(rhs)
                    if items is None:
                        if any(c in rhs for c in OPEN_CIDRS):
                            raise RemediationError(f"{b.address} builds {attr} from an expression; rewrite it by hand.")
                        continue
                    if any(c in OPEN_CIDRS for c in items):
                        hit_line = (idx, attr, items)
                        break
                if hit_line:
                    break
            if not hit_line:
                break
            idx, attr, items = hit_line
            kept = [c for c in items if c not in OPEN_CIDRS]
            kept_txt = ", ".join(f'"{c}"' for c in kept)
            if attr == "cidr_blocks":
                v = ws.require_variable(
                    f"{var_base}_cidrs", "list(string)",
                    f"Trusted IPv4 CIDR ranges allowed into {b.address} (replaces 0.0.0.0/0). "
                    "Set them to your office/VPN ranges; ARGUS cannot know them.",
                )
                new_val = f"concat([{kept_txt}], {v})" if kept else v
            else:
                new_val = f"[{kept_txt}]"
            _replace_attr(tf, idx, new_val)
            edits.append(f"{b.address}.{attr}")
            primary = primary or tf
    if not edits or primary is None:
        raise RemediationError(f"No literal open ingress range (0.0.0.0/0 or ::/0) found for '{sg_name}'.")
    return primary, "restrict " + ", ".join(edits)


def _fix_rds(ws: _Workspace, finding: Dict[str, Any], source: Path) -> Tuple[_TfFile, str]:
    db_id = str(finding.get("resource_name") or "")
    labels = []
    addr = _address_parts(finding.get("resource_address"))
    if addr and addr[0] == "aws_db_instance":
        labels.append(addr[1])
    hdr = _header_of(finding.get("hcl_before"))
    if hdr and hdr[0] == "aws_db_instance":
        labels.append(hdr[1])
    var_defaults = ws.var_defaults()
    hit = None
    for tf, b in ws.blocks():
        if b.kind != "resource" or b.type != "aws_db_instance":
            continue
        idx = _attr_line(tf, b, "identifier")
        value = None
        if idx is not None:
            rhs = _attr_rhs(tf, idx)
            lit = re.fullmatch(r'"([^"]*)"', rhs)
            vm = re.fullmatch(r"var\.([A-Za-z0-9_-]+)", rhs)
            value = lit.group(1) if lit else (var_defaults.get(vm.group(1)) if vm else None)
        if b.name in labels or value == db_id or b.name == db_id:
            hit = (tf, b)
            break
    if not hit:
        raise RemediationError(f"Could not locate aws_db_instance '{db_id}' in {source.parent}.")
    tf, b = hit
    idx = _attr_line(tf, b, "storage_encrypted")
    if idx is not None:
        if _attr_rhs(tf, idx) == "true":
            raise RemediationError(f"{b.address} already sets storage_encrypted = true.")
        indent = _indent_of(tf.contents[idx])
        _replace_attr(tf, idx, "true")
        _insert_lines(tf, idx, [
            f"{indent}# ARGUS: enabling storage encryption replaces an existing instance. Restore it from an",
            f"{indent}# encrypted snapshot copy (or plan a maintenance window) before applying.",
        ])
    else:
        _insert_attr(tf, b.start, b.end, "storage_encrypted", "true")
    return tf, f"set storage_encrypted = true in {b.address}"


def _fix_detection(ws: _Workspace, finding: Dict[str, Any], source: Path) -> Tuple[_TfFile, str]:
    edits: List[str] = []
    primary: Optional[_TfFile] = None
    for tf in ws.all_files():
        for b0 in _parse_blocks(tf):
            if b0.kind != "resource":
                continue
            if b0.type == "aws_cloudtrail":
                b = ctf_block(tf, b0)
                idx = _attr_line(tf, b, "enable_logging")
                if idx is None or _attr_rhs(tf, idx) != "false":
                    continue
                _replace_attr(tf, idx, "true")
                b = ctf_block(tf, b0)
                vidx = _attr_line(tf, b, "enable_log_file_validation")
                if vidx is None:
                    _insert_attr(tf, b.start, b.end, "enable_log_file_validation", "true")
                elif _attr_rhs(tf, vidx) != "true":
                    _replace_attr(tf, vidx, "true")
                edits.append(f"{b.address} logging + log file validation")
                primary = primary or tf
            elif b0.type == "aws_guardduty_detector":
                b = ctf_block(tf, b0)
                idx = _attr_line(tf, b, "enable")
                if idx is not None and _attr_rhs(tf, idx) == "false":
                    _replace_attr(tf, idx, "true")
                    edits.append(f"{b.address}.enable")
                    primary = primary or tf
    if not edits or primary is None:
        raise RemediationError(
            "No aws_cloudtrail with enable_logging = false (or aws_guardduty_detector with enable = false) "
            f"found in {source.parent}."
        )
    return primary, "enable " + ", ".join(edits)


# --------------------------------------------------------------------------------------------------
# Diff rendering
# --------------------------------------------------------------------------------------------------

def _render_variables(ws: _Workspace, tf: _TfFile) -> None:
    declared = ws.declared_variables()
    for v in ws.variables:
        if v["name"] in declared:
            continue
        desc = v["description"].replace("\\", "\\\\").replace('"', '\\"')
        _append_text(tf, (
            f'variable "{v["name"]}" {{\n'
            f'  description = "{desc}"\n'
            f"  type        = {v['type']}\n"
            "}\n"
        ))


def _file_diff(rel: str, before: List[Tuple[str, str]], after: List[Tuple[str, str]]) -> str:
    a = [c + t for c, t in before]
    b = [c + t for c, t in after]
    out = [f"diff --git a/{rel} b/{rel}\n"]
    for line in difflib.unified_diff(a, b, fromfile=f"a/{rel}", tofile=f"b/{rel}", n=3, lineterm="\n"):
        if line.startswith(("---", "+++", "@@")):
            out.append(line.rstrip("\r\n") + "\n")
            continue
        if not line.endswith("\n"):
            out.append(line + "\n\\ No newline at end of file\n")
        else:
            out.append(line)
    return "".join(out) if len(out) > 1 else ""


def _to_lf(lines: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    return [(c, "\n" if t else "") for c, t in lines]


# --------------------------------------------------------------------------------------------------
# git helpers
# --------------------------------------------------------------------------------------------------

def _git_bin() -> Optional[str]:
    return shutil.which("git")


def _run(args: List[str], *, cwd: Optional[Path] = None, input_bytes: Optional[bytes] = None,
         env: Optional[Dict[str, str]] = None, timeout: int = GIT_TIMEOUT) -> subprocess.CompletedProcess:
    full_env = dict(os.environ)
    full_env.setdefault("GIT_TERMINAL_PROMPT", "0")
    if env:
        full_env.update(env)
    kwargs: Dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        args, cwd=str(cwd) if cwd else None, input=input_bytes, capture_output=True,
        env=full_env, timeout=timeout, check=False, **kwargs,
    )


def _git(root: Path, *args: str, input_bytes: Optional[bytes] = None, env: Optional[Dict[str, str]] = None,
         timeout: int = GIT_TIMEOUT) -> subprocess.CompletedProcess:
    git = _git_bin()
    if not git:
        raise RemediationError("git is not installed or not on PATH.")
    return _run([git, "-C", str(root), *args], input_bytes=input_bytes, env=env, timeout=timeout)


def _out(cp: subprocess.CompletedProcess) -> str:
    return (cp.stdout or b"").decode("utf-8", "replace").strip()


def _err(cp: subprocess.CompletedProcess) -> str:
    return ((cp.stderr or b"").decode("utf-8", "replace") or (cp.stdout or b"").decode("utf-8", "replace")).strip()


def find_git_root(path: Path) -> Optional[Path]:
    """Top level of the git work tree containing `path` (None when not in a repo or git is missing)."""
    if not _git_bin():
        return None
    start = path if path.is_dir() else path.parent
    try:
        cp = _git(start, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.SubprocessError, RemediationError):
        return None
    if cp.returncode != 0 or not _out(cp):
        return None
    try:
        return Path(_out(cp)).resolve()
    except OSError:
        return Path(_out(cp))


def git_apply_check(patch: str, cwd: Path, *, cached: bool = False,
                    env: Optional[Dict[str, str]] = None) -> Tuple[bool, str]:
    """Run `git apply --check` for `patch` in `cwd` (works outside repositories too)."""
    if not _git_bin():
        return False, "git is not installed"
    args = ["apply", "--check"] + (["--cached"] if cached else []) + ["-"]
    try:
        cp = _git(cwd, *args, input_bytes=patch.encode("utf-8"), env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    return cp.returncode == 0, _err(cp)


# --------------------------------------------------------------------------------------------------
# build_unified_patch
# --------------------------------------------------------------------------------------------------

def _is_escalated(finding: Dict[str, Any]) -> bool:
    if finding.get("escalated") or str(finding.get("auto_apply_status") or "").upper() == "ESCALATED":
        return True
    return any(op.get("op") == "escalate" for op in _ops(finding))


def _source_path(finding: Dict[str, Any]) -> Path:
    raw = finding.get("source_file")
    if not raw or not isinstance(raw, str) or "://" in raw:
        raise RemediationError(
            "This finding has no Terraform source file (live AWS or sample finding); use the AWS CLI fix instead."
        )
    p = Path(raw).expanduser()
    try:
        p = p.resolve()
    except OSError:
        pass
    if p.suffix != ".tf":
        raise RemediationError(f"Source {p.name} is not a Terraform .tf file; ARGUS only patches HCL sources.")
    if not p.is_file():
        raise RemediationError(f"Terraform source file not found: {p}")
    return p


def _apply_rule(ws: _Workspace, finding: Dict[str, Any], source: Path) -> Tuple[_TfFile, str]:
    rule_id = str(finding.get("rule_id") or "")
    if rule_id in S3_RULES:
        return _fix_s3(ws, finding, source, rule_id)
    if rule_id in SG_RULES:
        return _fix_sg(ws, finding, source)
    if rule_id in RDS_RULES:
        return _fix_rds(ws, finding, source)
    if rule_id in DETECTION_RULES:
        return _fix_detection(ws, finding, source)
    if rule_id in _UNSUPPORTED_PATCH_REASONS:
        raise RemediationError(_UNSUPPORTED_PATCH_REASONS[rule_id])
    raise RemediationError(f"ARGUS has no Terraform patch generator for rule {rule_id or '(unknown)'}.")


def _build(finding: Dict[str, Any], source: Path, rel_base: Path, loader: FileLoader,
           lister: Callable[[Path], List[Path]]) -> Tuple[_Workspace, Dict[Path, str], str]:
    ws = _Workspace(directory=source.parent, rel_base=rel_base, loader=loader, lister=lister)
    ws.file(source)
    primary, summary = _apply_rule(ws, finding, source)
    if ws.variables:
        _render_variables(ws, primary)
    changed = {path: tf.rel for path, tf in ws.files.items() if tf.lines != ws.originals[path]}
    return ws, changed, summary


def _patch_text(ws: _Workspace, changed: Dict[Path, str], *, lf: bool) -> str:
    parts = []
    for path in sorted(changed, key=lambda p: changed[p]):
        before, after = ws.originals[path], ws.files[path].lines
        if lf:
            before, after = _to_lf(before), _to_lf(after)
        parts.append(_file_diff(changed[path], before, after))
    return "".join(parts)


def _header(finding: Dict[str, Any], summary: str) -> str:
    fid = finding.get("finding_id", "finding")
    rule = finding.get("rule_id", "")
    lines = [
        f"ARGUS remediation patch {fid}",
        f"Rule: {rule}",
        f"Change: {summary}",
    ]
    return "\n".join(lines) + "\n\n"


def build_unified_patch(finding: Dict[str, Any], *, allow_escalated: bool = False, verify: bool = True) -> Dict[str, Any]:
    """Build a real unified diff for an IaC finding.

    Returns ``{"ok", "patch", "files", "repo_root", "error"}`` plus ``"summary"``, ``"variables"`` and
    ``"applies_cleanly"`` (``None`` when not verified). Escalated findings return ``ok=False`` unless
    ``allow_escalated=True`` (a draft for the architect).
    """
    result: Dict[str, Any] = {
        "ok": False, "patch": "", "files": [], "repo_root": None, "error": None,
        "summary": "", "variables": [], "applies_cleanly": None,
    }
    try:
        source = _source_path(finding)
        if _is_escalated(finding) and not allow_escalated:
            reasons = [str(op.get("reason")) for op in _ops(finding) if op.get("op") == "escalate" and op.get("reason")]
            why = "; ".join(reasons) or str(finding.get("reason") or "requires architect review")
            raise RemediationError(
                f"Finding is escalated for architect review ({why}); ARGUS does not export an automatic patch for it."
            )
        root = find_git_root(source)
        rel_base = root if root is not None else source.parent
        ws, changed, summary = _build(finding, source, rel_base, _fs_loader, _fs_lister)
        if not changed:
            raise RemediationError("Nothing to change: the Terraform already satisfies this rule.")
        patch = _patch_text(ws, changed, lf=False)
        applies: Optional[bool] = None
        if verify and _git_bin():
            check_dir = root if root is not None else source.parent
            ok, _msg = git_apply_check(patch, check_dir)
            if not ok:
                # With core.autocrlf the working tree is normalised to LF before applying.
                lf_patch = _patch_text(ws, changed, lf=True)
                if lf_patch != patch and git_apply_check(lf_patch, check_dir)[0]:
                    patch, ok = lf_patch, True
            applies = ok
        result.update(
            ok=True,
            patch=_header(finding, summary) + patch,
            files=sorted(changed.values()),
            repo_root=str(root) if root is not None else None,
            summary=summary,
            variables=[dict(v) for v in ws.variables if v["name"] not in _declared_before(ws)],
            applies_cleanly=applies,
        )
    except RemediationError as exc:
        result["error"] = str(exc)
    except Exception as exc:  # never crash the API on odd HCL
        result["error"] = f"Patch generation failed: {exc}"
    return result


def _declared_before(ws: _Workspace) -> set:
    names = set()
    for path, lines in ws.originals.items():
        tf = _TfFile(path, "", list(lines), "\n")
        names |= {b.name for b in _parse_blocks(tf) if b.kind == "variable"}
    return names


# --------------------------------------------------------------------------------------------------
# export_patch_file
# --------------------------------------------------------------------------------------------------

def _safe_id(raw: Any) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]", "-", str(raw or "finding")).strip(".-")
    return s or "finding"


def export_patch_file(finding: Dict[str, Any], exports_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Write ``<exports>/<finding_id>.patch``; returns ``{"ok","patch_path","content","applies_cleanly","error"}``."""
    built = build_unified_patch(finding)
    if not built["ok"]:
        return {"ok": False, "patch_path": None, "content": "", "applies_cleanly": False, "error": built["error"],
                "files": [], "repo_root": None}
    if exports_dir is None:
        from local_engine.paths import get_exports_dir
        exports_dir = get_exports_dir()
    out_dir = Path(exports_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{_safe_id(finding.get('finding_id'))}.patch"
    path.write_bytes(built["patch"].encode("utf-8"))
    return {
        "ok": True,
        "patch_path": str(path),
        "content": built["patch"],
        "applies_cleanly": bool(built["applies_cleanly"]),
        "error": None,
        "files": built["files"],
        "repo_root": built["repo_root"],
        "summary": built["summary"],
        "variables": built["variables"],
    }


# --------------------------------------------------------------------------------------------------
# open_pull_request
# --------------------------------------------------------------------------------------------------

def github_repo_from_remote(remote_url: str) -> Optional[Tuple[str, str]]:
    """(owner, repo) for a github.com remote URL (https, ssh or scp-style), else None."""
    url = (remote_url or "").strip()
    patterns = (
        r"^https?://(?:[^@/]+@)?github\.com(?::443)?/([^/]+)/([^/]+?)(?:\.git)?/?$",
        r"^ssh://(?:[^@/]+@)?github\.com(?::\d+)?/([^/]+)/([^/]+?)(?:\.git)?/?$",
        r"^(?:[^@/]+@)?github\.com:([^/]+)/([^/]+?)(?:\.git)?/?$",
        r"^git://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$",
    )
    for pat in patterns:
        m = re.match(pat, url, re.IGNORECASE)
        if m:
            return m.group(1), m.group(2)
    return None


def github_compare_url(remote_url: str, base: str, branch: str) -> Optional[str]:
    repo = github_repo_from_remote(remote_url)
    if not repo:
        return None
    owner, name = repo
    return f"https://github.com/{owner}/{name}/compare/{quote(base, safe='/')}...{quote(branch, safe='/')}?expand=1"


def _pr_result(**kw: Any) -> Dict[str, Any]:
    base = {"ok": False, "branch": None, "commit": None, "pushed": False, "pr_url": None,
            "compare_url": None, "message": "", "error": None}
    base.update(kw)
    return base


def _gh_create_pr(root: Path, branch: str, base: str, title: str, body: str, *, draft: bool = True) -> Tuple[Optional[str], str]:
    gh = shutil.which("gh")
    if not gh:
        return None, "GitHub CLI (gh) is not installed"
    try:
        auth = _run([gh, "auth", "status"], cwd=root, timeout=30)
        if auth.returncode != 0:
            return None, "GitHub CLI is not logged in (run `gh auth login`)"
        cmd = [gh, "pr", "create", "--head", branch, "--base", base, "--title", title, "--body", body]
        if draft:
            cmd.append("--draft")
        cp = _run(cmd, cwd=root, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"gh failed: {exc}"
    if cp.returncode != 0:
        return None, f"gh pr create failed: {_err(cp)}"
    urls = re.findall(r"https://\S+", _out(cp))
    return (urls[-1] if urls else None), "pull request opened with gh"


def open_pull_request(finding: Dict[str, Any], *, base_branch: Optional[str] = None, push: bool = True,
                      create_pr: bool = True, remote: str = "origin", draft: bool = True) -> Dict[str, Any]:
    """Commit the finding's patch on ``argus/fix-<finding_id>`` and push it; never touches the checkout.

    The commit is built with a temporary index (``read-tree`` / ``apply --cached`` / ``write-tree`` /
    ``commit-tree``), so the user's branch, index and working tree stay exactly as they were. On any
    failure the half-made branch is deleted.
    """
    if not _git_bin():
        return _pr_result(error="git is not installed or not on PATH.")
    try:
        source = _source_path(finding)
    except RemediationError as exc:
        return _pr_result(error=str(exc))
    if _is_escalated(finding):
        return _pr_result(error="Finding is escalated for architect review; ARGUS does not open a PR for it.")
    root = find_git_root(source)
    if root is None:
        return _pr_result(error=f"{source.parent} is not inside a git repository.")

    created_branch: Optional[str] = None
    tmpdir: Optional[str] = None
    try:
        head = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
        if head.returncode != 0:
            return _pr_result(error="The repository has no commits yet.")
        head_sha = _out(head)
        sym = _git(root, "symbolic-ref", "-q", "--short", "HEAD")
        orig_branch = _out(sym) if sym.returncode == 0 else None

        remote_url = None
        if push:
            ru = _git(root, "remote", "get-url", remote)
            if ru.returncode != 0:
                return _pr_result(error=f"No '{remote}' remote is configured; cannot push the fix branch.")
            remote_url = _out(ru)
        else:
            ru = _git(root, "remote", "get-url", remote)
            remote_url = _out(ru) if ru.returncode == 0 else None

        # Build the patch against the committed (HEAD) content.
        def head_loader(p: Path) -> Optional[str]:
            rel = os.path.relpath(str(p), str(root)).replace("\\", "/")
            cp = _git(root, "show", f"HEAD:{rel}")
            if cp.returncode != 0:
                return None
            try:
                return cp.stdout.decode("utf-8")
            except UnicodeDecodeError:
                return None

        def head_lister(d: Path) -> List[Path]:
            rel = os.path.relpath(str(d), str(root)).replace("\\", "/")
            spec = "" if rel == "." else rel.rstrip("/") + "/"
            cp = _git(root, "ls-tree", "--name-only", "HEAD", spec) if spec else _git(root, "ls-tree", "--name-only", "HEAD")
            if cp.returncode != 0:
                return []
            names = [n for n in _out(cp).splitlines() if n.endswith(".tf")]
            return sorted(root / n for n in names)

        rel_source = os.path.relpath(str(source), str(root)).replace("\\", "/")
        tracked = _git(root, "ls-files", "--error-unmatch", "--", rel_source)
        if tracked.returncode != 0:
            return _pr_result(error=f"{rel_source} is not committed to git; commit it before opening a PR.")

        try:
            ws, changed, summary = _build(finding, source, root, head_loader, head_lister)
        except RemediationError as exc:
            return _pr_result(error=str(exc))
        if not changed:
            return _pr_result(error="Nothing to change: the committed Terraform already satisfies this rule.")
        files = sorted(changed.values())

        status = _git(root, "status", "--porcelain=v1", "--untracked-files=all", "--", *files)
        if status.returncode != 0:
            return _pr_result(error=f"git status failed: {_err(status)}")
        if _out(status):
            return _pr_result(
                error="Refusing to open a PR: these files have uncommitted changes: "
                      + ", ".join(files) + ". Commit or discard them first."
            )

        patch = _patch_text(ws, changed, lf=False)

        tmpdir = tempfile.mkdtemp(prefix="argus-pr-")
        env = {"GIT_INDEX_FILE": str(Path(tmpdir) / "index")}
        rt = _git(root, "read-tree", head_sha, env=env)
        if rt.returncode != 0:
            return _pr_result(error=f"git read-tree failed: {_err(rt)}")
        ok, msg = git_apply_check(patch, root, cached=True, env=env)
        if not ok:
            return _pr_result(error=f"Patch does not apply to HEAD: {msg}")
        ap = _git(root, "apply", "--cached", "-", input_bytes=patch.encode("utf-8"), env=env)
        if ap.returncode != 0:
            return _pr_result(error=f"git apply failed: {_err(ap)}")
        wt = _git(root, "write-tree", env=env)
        if wt.returncode != 0:
            return _pr_result(error=f"git write-tree failed: {_err(wt)}")
        tree = _out(wt)

        fid = str(finding.get("finding_id") or "finding")
        rule = str(finding.get("rule_id") or "")
        target = str(finding.get("resource_address") or finding.get("resource_name") or "resource")
        title = f"ARGUS: fix {rule} on {target}"
        var_lines = [f"- var.{v['name']}: {v['description']}" for v in ws.variables
                     if v["name"] not in _declared_before(ws)]
        body_lines = [
            f"Automated remediation proposed by ARGUS for finding {fid}.",
            "",
            f"Rule: {rule}",
            f"Resource: {target}",
            f"Change: {summary}",
            f"Files: {', '.join(files)}",
        ]
        if var_lines:
            body_lines += ["", "New Terraform variables to set before `terraform apply`:"] + var_lines
        body_lines += ["", "Review the plan (`terraform plan`) before merging."]
        body = "\n".join(body_lines)

        ident_env: Dict[str, str] = {}
        if _git(root, "config", "user.name").returncode != 0 or _git(root, "config", "user.email").returncode != 0:
            ident_env = {"GIT_AUTHOR_NAME": "ARGUS Remediation", "GIT_AUTHOR_EMAIL": "argus@localhost",
                         "GIT_COMMITTER_NAME": "ARGUS Remediation", "GIT_COMMITTER_EMAIL": "argus@localhost"}
        ct = _git(root, "commit-tree", tree, "-p", head_sha, "-F", "-",
                  input_bytes=(title + "\n\n" + body + "\n").encode("utf-8"), env=ident_env)
        if ct.returncode != 0:
            return _pr_result(error=f"git commit-tree failed: {_err(ct)}")
        commit = _out(ct)

        base_name = f"argus/fix-{_safe_id(fid)}"
        branch = base_name
        n = 1
        while _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode == 0:
            n += 1
            branch = f"{base_name}-{n}"
        if _git(root, "check-ref-format", "--branch", branch).returncode != 0:
            return _pr_result(error=f"Invalid branch name {branch}.")
        br = _git(root, "branch", branch, commit)
        if br.returncode != 0:
            return _pr_result(error=f"git branch failed: {_err(br)}")
        created_branch = branch

        pushed = False
        if push:
            ps = _git(root, "push", "--porcelain", remote, f"refs/heads/{branch}:refs/heads/{branch}",
                      timeout=PUSH_TIMEOUT)
            if ps.returncode != 0:
                raise RemediationError(f"git push to {remote} failed: {_err(ps)}")
            pushed = True

        base = base_branch or orig_branch
        if not base:
            dh = _git(root, "symbolic-ref", "-q", "--short", f"refs/remotes/{remote}/HEAD")
            base = _out(dh).split("/", 1)[-1] if dh.returncode == 0 and _out(dh) else "main"

        pr_url = None
        pr_note = ""
        if pushed and create_pr:
            pr_url, pr_note = _gh_create_pr(root, branch, base, title, body, draft=draft)
        compare_url = github_compare_url(remote_url or "", base, branch) if pushed else None

        if pushed:
            message = f"Pushed {branch} to {remote}."
            if pr_url:
                message += f" Pull request: {pr_url}"
            elif compare_url:
                message += f" Open the pull request: {compare_url}" + (f" ({pr_note})" if pr_note else "")
            elif pr_note and create_pr:
                message += f" {pr_note}; open the pull request from your git host."
        else:
            message = f"Created local branch {branch} (not pushed)."
        message += f" Your checkout{(' (' + orig_branch + ')') if orig_branch else ''} was not modified."
        created_branch = None  # success: keep the branch
        return _pr_result(ok=True, branch=branch, commit=commit, pushed=pushed, pr_url=pr_url,
                          compare_url=compare_url, draft=bool(pr_url and draft), message=message)
    except RemediationError as exc:
        return _pr_result(error=str(exc))
    except (OSError, subprocess.SubprocessError) as exc:
        return _pr_result(error=f"git failed: {exc}")
    finally:
        if created_branch:
            try:
                _git(root, "branch", "-D", created_branch)
            except Exception:
                pass
        if tmpdir:
            shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------------------------------
# aws_cli_fix
# --------------------------------------------------------------------------------------------------

def _live_context(finding: Dict[str, Any]) -> Dict[str, Optional[str]]:
    """account/region/service/id parsed from `aws://<account>/<region>/<service>/<id>` source paths."""
    ctx: Dict[str, Optional[str]] = {"account": None, "region": None, "service": None, "id": None}
    src = str(finding.get("source_file") or "")
    if src.startswith("aws://"):
        parts = src[len("aws://"):].split("/")
        if parts:
            ctx["account"] = parts[0] or None
        if len(parts) >= 2 and parts[1] == "iam":
            ctx["service"] = "iam"
            ctx["id"] = "/".join(parts[2:]) or None
        elif len(parts) >= 3:
            ctx["region"] = parts[1] or None
            ctx["service"] = parts[2] or None
            ctx["id"] = "/".join(parts[3:]) or None
    ctx["account"] = str(finding.get("account_id") or ctx["account"] or "") or None
    ctx["region"] = str(finding.get("region") or ctx["region"] or "") or None
    return ctx


def _is_live(finding: Dict[str, Any]) -> bool:
    if finding.get("source") == "live":
        return True
    return str(finding.get("source_file") or "").startswith("aws://")


def _hcl_json(finding: Dict[str, Any]) -> Dict[str, Any]:
    try:
        data = json.loads(finding.get("hcl_before") or "")
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def _q(value: str) -> str:
    """Quote a value for a POSIX shell / PowerShell argument when it contains special characters."""
    if re.fullmatch(r"[A-Za-z0-9_.:/@=,+-]+", value or ""):
        return value
    return "'" + (value or "").replace("'", "'\"'\"'") + "'"


def aws_cli_fix(finding: Dict[str, Any]) -> Dict[str, Any]:
    """AWS CLI commands a human can run to fix a live finding: ``{"commands", "notes", "supported"}``."""
    rule = str(finding.get("rule_id") or "")
    if not _is_live(finding):
        return {"commands": [], "supported": False,
                "notes": "This finding comes from Terraform; apply the exported patch or PR instead of changing AWS "
                         "by hand, otherwise the next `terraform apply` reverts the fix."}
    ctx = _live_context(finding)
    data = _hcl_json(finding)
    region = ctx["region"]
    reg = f" --region {region}" if region else ""
    name = str(finding.get("resource_name") or "")
    cmds: List[str] = []
    notes = ""

    if rule in S3_RULES:
        bucket = name or (ctx["id"] or "<bucket-name>")
        b = _q(bucket)
        if rule in S3_PUBLIC_RULES:
            cmds.append(f"aws s3api put-public-access-block --bucket {b} --public-access-block-configuration "
                        "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true")
            notes = "Blocks every form of public access on the bucket. Check that no website or public download relies on it."
        elif rule in S3_ENCRYPTION_RULES:
            cmds.append(f"aws s3api put-bucket-encryption --bucket {b} --server-side-encryption-configuration "
                        "'Rules=[{ApplyServerSideEncryptionByDefault={SSEAlgorithm=aws:kms},BucketKeyEnabled=true}]'")
            notes = ("Sets default SSE-KMS with the AWS-managed aws/s3 key. Add KMSMasterKeyID=<your-kms-key-arn> to "
                     "use a customer-managed key. Existing objects stay as they are until rewritten.")
        elif rule in S3_VERSIONING_RULES:
            cmds.append(f"aws s3api put-bucket-versioning --bucket {b} --versioning-configuration Status=Enabled")
            notes = "Versioning cannot be fully disabled afterwards (only suspended)."
        elif rule in S3_LOGGING_RULES:
            cmds.append(f"aws s3api put-bucket-logging --bucket {b} --bucket-logging-status "
                        f"'LoggingEnabled={{TargetBucket=<your-log-bucket>,TargetPrefix=s3-access-logs/{bucket}/}}'")
            notes = ("Replace <your-log-bucket> with your central access-log bucket; it must allow the S3 logging "
                     "service principal (logging.s3.amazonaws.com) to write.")
        elif rule in S3_LIFECYCLE_RULES:
            doc = ('{"Rules":[{"ID":"argus-dpdp-retention","Status":"Enabled","Filter":{},'
                   '"Expiration":{"Days":<retention-days>}}]}')
            cmds.append(f"aws s3api put-bucket-lifecycle-configuration --bucket {b} --lifecycle-configuration '{doc}'")
            notes = ("Replace <retention-days> with your documented retention period. This call REPLACES any existing "
                     "lifecycle rules; merge them first (aws s3api get-bucket-lifecycle-configuration --bucket "
                     f"{b}). In PowerShell save the JSON to a file and pass file://lifecycle.json.")
        return {"commands": cmds, "notes": notes, "supported": True}

    if rule in SG_RULES:
        sg_id = ctx["id"] if (ctx["id"] or "").startswith("sg-") else None
        group = f"--group-id {sg_id}" if sg_id else "--group-id <security-group-id>"
        cidr = str(data.get("ip_range") or "0.0.0.0/0")
        proto = str(data.get("protocol") or "-1")
        fp, tp = data.get("fromport"), data.get("toport")
        perm = f"IpProtocol={proto}"
        if proto not in ("-1", "all") and fp is not None and tp is not None:
            perm += f",FromPort={fp},ToPort={tp}"
        if ":" in cidr:
            open_rng, new_rng = f"Ipv6Ranges=[{{CidrIpv6={cidr}}}]", "Ipv6Ranges=[{CidrIpv6=<your-allowed-ipv6-cidr>}]"
        else:
            open_rng, new_rng = f"IpRanges=[{{CidrIp={cidr}}}]", "IpRanges=[{CidrIp=<your-allowed-cidr>}]"
        if not sg_id:
            cmds.append(f"aws ec2 describe-security-groups --filters Name=group-name,Values={_q(name)} "
                        f"--query 'SecurityGroups[].GroupId' --output text{reg}")
        cmds.append(f"aws ec2 authorize-security-group-ingress {group} --ip-permissions '{perm},{new_rng}'{reg}")
        cmds.append(f"aws ec2 revoke-security-group-ingress {group} --ip-permissions '{perm},{open_rng}'{reg}")
        notes = ("First allow your trusted range (replace <your-allowed-cidr>, e.g. your VPN), then revoke the "
                 "open-to-internet rule. Prefer SSM Session Manager over open SSH/RDP.")
        if not sg_id:
            notes += f" Use the group id printed by the first command for security group {name}."
        return {"commands": cmds, "notes": notes, "supported": True}

    if rule in RDS_RULES:
        db = _q(name or ctx["id"] or "<db-instance-id>")
        raw_db = name or ctx["id"] or "db"
        snap = _q(f"{raw_db}-argus-unencrypted")
        enc_snap = _q(f"{raw_db}-argus-encrypted")
        new_db = _q(f"{raw_db}-encrypted")
        cmds += [
            f"aws rds create-db-snapshot --db-instance-identifier {db} --db-snapshot-identifier {snap}{reg}",
            f"aws rds wait db-snapshot-available --db-snapshot-identifier {snap}{reg}",
            f"aws rds copy-db-snapshot --source-db-snapshot-identifier {snap} --target-db-snapshot-identifier "
            f"{enc_snap} --kms-key-id alias/aws/rds{reg}",
            f"aws rds wait db-snapshot-available --db-snapshot-identifier {enc_snap}{reg}",
            f"aws rds restore-db-instance-from-db-snapshot --db-instance-identifier {new_db} "
            f"--db-snapshot-identifier {enc_snap}{reg}",
        ]
        notes = ("RDS cannot encrypt an existing instance in place. These commands copy a snapshot with encryption "
                 "(AWS-managed alias/aws/rds key; use your own KMS key ARN if required) and restore a new encrypted "
                 "instance. Restore the same subnet group / security groups / parameter group, switch the "
                 "application endpoint during a maintenance window, then delete the unencrypted instance.")
        return {"commands": cmds, "notes": notes, "supported": True}

    if rule in DETECTION_RULES:
        trails = data.get("cloudtrail_trails") if isinstance(data.get("cloudtrail_trails"), list) else []
        stopped = [t for t in trails if isinstance(t, dict) and t.get("name") and t.get("is_logging") is False]
        for t in stopped:
            t_reg = f" --region {t.get('home_region')}" if t.get("home_region") else reg
            cmds.append(f"aws cloudtrail start-logging --name {_q(str(t['name']))}{t_reg}")
            cmds.append(f"aws cloudtrail update-trail --name {_q(str(t['name']))} --enable-log-file-validation{t_reg}")
        has_trail_data = "cloudtrail_trails" in data
        if has_trail_data and not trails:
            cmds.append("aws cloudtrail create-trail --name argus-dpdp-trail --s3-bucket-name <your-cloudtrail-log-bucket> "
                        f"--is-multi-region-trail --enable-log-file-validation{reg}")
            cmds.append(f"aws cloudtrail start-logging --name argus-dpdp-trail{reg}")
        if data.get("guardduty_enabled") is False:
            cmds.append(f"aws guardduty create-detector --enable{reg}")
        if not cmds:
            cmds.append(f"aws cloudtrail describe-trails --include-shadow-trails{reg}")
            cmds.append(f"aws cloudtrail start-logging --name <trail-name>{reg}")
            cmds.append(f"aws guardduty create-detector --enable{reg}")
            notes = "ARGUS could not tell which trail is stopped; list trails first and start the one you use."
        else:
            notes = ("Restores breach-detection readiness (DPDP Rule 7). A new trail needs an S3 bucket whose policy "
                     "allows CloudTrail to write; GuardDuty is regional, enable it in every region you use.")
        return {"commands": cmds, "notes": notes, "supported": True}

    if rule in IAM_ADMIN_RULES:
        account = ctx["account"] or "<account-id>"
        if data.get("PolicyArn") and data.get("Role"):
            cmds.append(f"aws iam detach-role-policy --role-name {_q(str(data['Role']))} --policy-arn {_q(str(data['PolicyArn']))}")
            notes = ("Detaches AdministratorAccess. Attach a least-privilege policy first (IAM Access Analyzer can "
                     "generate one from CloudTrail activity) so the workload keeps working.")
        elif ctx["service"] == "iam" and ctx["id"] and "/" not in ctx["id"]:
            arn = f"arn:aws:iam::{account}:policy/{ctx['id']}"
            cmds.append(f"aws iam list-entities-for-policy --policy-arn {_q(arn)}")
            cmds.append(f"aws iam create-policy-version --policy-arn {_q(arn)} "
                        "--policy-document file://<least-privilege-policy.json> --set-as-default")
            notes = ("Replace the wildcard statement with the actions/resources the principal really needs, "
                     "written to <least-privilege-policy.json>. If the policy has a path, adjust the ARN.")
        else:
            cmds.append("aws iam list-role-policies --role-name <role-name>")
            cmds.append(f"aws iam put-role-policy --role-name <role-name> --policy-name {_q(name or '<policy-name>')} "
                        "--policy-document file://<least-privilege-policy.json>")
            notes = "Inline wildcard policy: rewrite it with only the actions the role needs."
        return {"commands": cmds, "notes": notes, "supported": True}

    if "access_key" in rule or "key_rotation" in rule or "accesskey" in rule.replace("_", ""):
        user = _q(name or "<user-name>")
        key_id = str(data.get("AccessKeyId") or data.get("kid") or "<access-key-id>")
        cmds += [
            f"aws iam create-access-key --user-name {user}",
            f"aws iam update-access-key --user-name {user} --access-key-id {key_id} --status Inactive",
            f"aws iam delete-access-key --user-name {user} --access-key-id {key_id}",
        ]
        notes = ("Create the replacement key and roll it out before deactivating the old one; delete it only after "
                 "confirming nothing still uses it (aws iam get-access-key-last-used).")
        return {"commands": cmds, "notes": notes, "supported": True}

    if rule in MFA_RULES:
        return {"commands": [], "supported": False,
                "notes": "Root-account MFA can only be enabled by signing in as root in the AWS console "
                         "(Security credentials > Assign MFA device)."}
    if rule in REGION_RULES:
        return {"commands": [], "supported": False,
                "notes": "Data outside the approved region must be migrated (e.g. S3 replication or a new bucket in "
                         "ap-south-1 plus copy), which is not a single CLI fix."}
    return {"commands": [], "supported": False, "notes": f"No AWS CLI fix is defined for rule {rule or '(unknown)'}."}


__all__ = [
    "build_unified_patch",
    "export_patch_file",
    "open_pull_request",
    "aws_cli_fix",
    "github_compare_url",
    "github_repo_from_remote",
    "find_git_root",
    "git_apply_check",
    "SUPPORTED_PATCH_RULES",
]
