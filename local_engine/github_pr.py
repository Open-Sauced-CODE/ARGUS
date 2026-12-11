"""Isolated Git commit preparation, GitHub draft PR publisher, reconciliation, and source re-verification."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

from local_engine.remediation import (
    GIT_TIMEOUT,
    PUSH_TIMEOUT,
    git_apply_check,
    github_compare_url,
    github_repo_from_remote,
)

DEFAULT_GITHUB_API = "https://api.github.com"


def _run(
    args: List[str],
    *,
    cwd: Optional[Path] = None,
    input_bytes: Optional[bytes] = None,
    env: Optional[Dict[str, str]] = None,
    timeout: int = GIT_TIMEOUT,
) -> subprocess.CompletedProcess:
    full_env = dict(os.environ)
    full_env["GIT_TERMINAL_PROMPT"] = "0"
    if env:
        full_env.update(env)
    kwargs: Dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        input=input_bytes,
        capture_output=True,
        env=full_env,
        timeout=timeout,
        check=False,
        **kwargs,
    )


def _git(
    root: Path,
    *args: str,
    input_bytes: Optional[bytes] = None,
    env: Optional[Dict[str, str]] = None,
    timeout: int = GIT_TIMEOUT,
) -> subprocess.CompletedProcess:
    git_bin = shutil.which("git")
    if not git_bin:
        raise RuntimeError("git is not installed or not on PATH.")
    return _run([git_bin, "-C", str(root), *args], input_bytes=input_bytes, env=env, timeout=timeout)


def _out(cp: subprocess.CompletedProcess) -> str:
    return (cp.stdout or b"").decode("utf-8", "replace").strip()


def _err(cp: subprocess.CompletedProcess) -> str:
    return ((cp.stderr or b"").decode("utf-8", "replace") or (cp.stdout or b"").decode("utf-8", "replace")).strip()


def resolve_github_token(explicit_token: Optional[str] = None) -> Tuple[Optional[str], str]:
    """Resolve a GitHub token from explicit arg, env vars, or Git Credential Manager.

    Never returns or logs the token in audit records or API responses.
    """
    if explicit_token and explicit_token.strip():
        return explicit_token.strip(), "explicit"
    for var in ("ARGUS_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        val = os.environ.get(var, "").strip()
        if val:
            return val, f"env:{var}"
    if os.environ.get("ARGUS_DISABLE_GIT_CREDENTIAL", "").strip() == "1":
        return None, "none"
    git_bin = shutil.which("git")
    if not git_bin:
        return None, "none"
    try:
        cp = _run(
            [git_bin, "credential", "fill"],
            input_bytes=b"protocol=https\nhost=github.com\n\n",
            timeout=5,
        )
        if cp.returncode == 0:
            kv = {}
            for line in (cp.stdout or b"").decode("utf-8", "replace").splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    kv[k.strip()] = v.strip()
            if kv.get("password"):
                return kv["password"], "git_credential_manager"
    except Exception:
        pass
    return None, "none"


def inspect_repo_revision(repo_root: Path, *, remote: str = "origin") -> Dict[str, Any]:
    """Read immutable commit SHA, current branch, remote URL, and tracked .tf files."""
    root = Path(repo_root).resolve()
    head_cp = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    if head_cp.returncode != 0:
        raise RuntimeError(f"Repository at {root} has no valid HEAD commit: {_err(head_cp)}")
    head_sha = _out(head_cp)

    sym_cp = _git(root, "symbolic-ref", "-q", "--short", "HEAD")
    branch = _out(sym_cp) if sym_cp.returncode == 0 and _out(sym_cp) else None

    remote_url = None
    ru_cp = _git(root, "remote", "get-url", remote)
    if ru_cp.returncode == 0:
        remote_url = _out(ru_cp) or None
    parsed_repo = github_repo_from_remote(remote_url or "")

    ls_cp = _git(root, "ls-tree", "-r", "--name-only", head_sha)
    tracked_tf: List[str] = []
    if ls_cp.returncode == 0:
        tracked_tf = sorted(p for p in _out(ls_cp).splitlines() if p.endswith(".tf"))

    return {
        "repo_root": str(root),
        "head_sha": head_sha,
        "branch": branch,
        "remote": remote,
        "remote_url": remote_url,
        "repo_owner": parsed_repo[0] if parsed_repo else None,
        "repo_name": parsed_repo[1] if parsed_repo else None,
        "tracked_tf_files": tracked_tf,
    }


def resolve_base_commit(
    repo_root: Path,
    base_branch: Optional[str] = None,
    *,
    remote: str = "origin",
    remote_only: bool = False,
    remote_location: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve the base SHA from the live remote or the local branch, without changing refs."""
    root = Path(repo_root).resolve()
    info = inspect_repo_revision(root, remote=remote)
    target_branch = (base_branch or info.get("branch") or "").strip()
    if not target_branch:
        dh = _git(root, "symbolic-ref", "-q", "--short", f"refs/remotes/{remote}/HEAD")
        if dh.returncode == 0 and _out(dh):
            target_branch = _out(dh).split("/", 1)[-1]
        else:
            target_branch = "main"

    if remote_only:
        if not info.get("remote_url"):
            raise RuntimeError("Connect a GitHub repository before opening a draft pull request.")
        ref = f"refs/heads/{target_branch}"
        try:
            cp = _git(root, "ls-remote", "--exit-code", "--heads", "--", remote_location or remote, ref,
                      timeout=GIT_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"Timed out reading GitHub base branch {target_branch!r}. Check the connection and retry.") from exc
        match = re.fullmatch(r"([0-9a-f]{40,64})\s+" + re.escape(ref), _out(cp))
        if cp.returncode != 0 or not match:
            raise RuntimeError(f"Could not read GitHub base branch {target_branch!r}. Check the branch, connection, and Git credentials.")
        return {**info, "base_branch": target_branch, "base_sha": match[1]}

    refs_order = (f"refs/heads/{target_branch}", f"refs/remotes/{remote}/{target_branch}", "HEAD")
    base_sha = None
    for ref in refs_order:
        cp = _git(root, "rev-parse", "--verify", f"{ref}^{{commit}}")
        if cp.returncode == 0 and _out(cp):
            base_sha = _out(cp)
            break
    if not base_sha:
        raise RuntimeError(f"Could not resolve base branch {target_branch!r} in {root}")

    return {
        **info,
        "base_branch": target_branch,
        "base_sha": base_sha,
    }


def read_publish_base(repo_root: Path, base_branch: str, *, api_base: Optional[str] = None) -> Dict[str, Any]:
    """Check the branch in the same repository that would receive the PR branch."""
    push_url = _git(repo_root, "remote", "get-url", "--push", "origin")
    fetch_url = _git(repo_root, "remote", "get-url", "origin")
    fetch_repo = github_repo_from_remote(_out(fetch_url))
    push_repo = github_repo_from_remote(_out(push_url))
    if not api_base and (
        not fetch_repo or not push_repo or tuple(map(str.lower, fetch_repo)) != tuple(map(str.lower, push_repo))
    ):
        raise RuntimeError("The GitHub fetch and push destinations must point to the same repository.")
    # An injected API used with a local bare Git repository may use a separate push URL.
    remote_location = _out(push_url) if api_base and push_url.returncode == 0 else None
    return resolve_base_commit(repo_root, base_branch, remote_only=True, remote_location=remote_location)


def _patch_files_from_diff(patch_text: str) -> List[str]:
    """Extract all b/<path> filenames from a unified diff."""
    files: List[str] = []
    for line in patch_text.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"^diff --git a/(.+?) b/(.+)$", line)
            if m:
                files.append(m.group(2))
        elif line.startswith("+++ b/"):
            p = line[6:].strip()
            if p not in files:
                files.append(p)
    return sorted(set(files))


def strip_patch_header(patch_text: str) -> str:
    """Return the unified diff starting from the first `diff --git` line."""
    idx = patch_text.find("diff --git ")
    if idx >= 0:
        return patch_text[idx:]
    return patch_text


def prepare_isolated_commit(
    repo_root: Path,
    *,
    base_sha: str,
    patch_text: str,
    expected_files: List[str],
    branch: str,
    commit_message: str,
) -> Dict[str, Any]:
    """Create a commit on `branch` from `base_sha` using a temporary git index.

    Never touches the user's checkout, working tree, index, or unrelated branches.
    Rejects edits to untracked files, non-.tf files, or files outside `expected_files`.
    """
    root = Path(repo_root).resolve()
    raw_diff = strip_patch_header(patch_text)
    if not raw_diff.strip():
        return {"ok": False, "error": "Empty diff cannot be committed."}

    diff_files = _patch_files_from_diff(raw_diff)
    expected_sorted = sorted(set(expected_files))
    if not expected_sorted:
        return {"ok": False, "error": "No approved tracked files specified."}
    if diff_files != expected_sorted:
        return {
            "ok": False,
            "error": f"Diff files {diff_files} do not match approved file list {expected_sorted}.",
        }
    for rel in expected_sorted:
        if not rel.endswith(".tf") or ".." in Path(rel).parts or Path(rel).is_absolute():
            return {"ok": False, "error": f"Refusing out-of-scope file path in patch: {rel}"}
        ls = _git(root, "ls-tree", "-r", "--name-only", base_sha, "--", rel)
        if ls.returncode != 0 or _out(ls) != rel:
            return {"ok": False, "error": f"{rel} is not a tracked file at base commit {base_sha[:12]}."}

    if _git(root, "check-ref-format", "--branch", branch).returncode != 0:
        return {"ok": False, "error": f"Invalid branch name {branch!r}."}

    tmpdir = tempfile.mkdtemp(prefix="argus-wf-pr-")
    try:
        env = {"GIT_INDEX_FILE": str(Path(tmpdir) / "index")}
        rt = _git(root, "read-tree", base_sha, env=env)
        if rt.returncode != 0:
            return {"ok": False, "error": f"git read-tree failed: {_err(rt)}"}
        ok, msg = git_apply_check(raw_diff, root, cached=True, env=env)
        if not ok:
            return {"ok": False, "error": f"Patch does not apply cleanly to base {base_sha[:12]}: {msg}"}
        ap = _git(root, "apply", "--cached", "-", input_bytes=raw_diff.encode("utf-8"), env=env)
        if ap.returncode != 0:
            return {"ok": False, "error": f"git apply --cached failed: {_err(ap)}"}
        wt = _git(root, "write-tree", env=env)
        if wt.returncode != 0:
            return {"ok": False, "error": f"git write-tree failed: {_err(wt)}"}
        tree = _out(wt)

        dt = _git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", base_sha, tree)
        if dt.returncode != 0:
            return {"ok": False, "error": f"git diff-tree failed: {_err(dt)}"}
        actual_changed = sorted(line.strip() for line in _out(dt).splitlines() if line.strip())
        if actual_changed != expected_sorted:
            return {
                "ok": False,
                "error": f"Changed tree files {actual_changed} do not match approved set {expected_sorted}.",
            }

        # Collision check on existing local branch
        existing_cp = _git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
        if existing_cp.returncode == 0 and _out(existing_cp):
            existing_sha = _out(existing_cp)
            existing_tree = _out(_git(root, "rev-parse", f"{existing_sha}^{{tree}}"))
            existing_parent = _out(_git(root, "rev-parse", f"{existing_sha}^@"))
            if existing_tree == tree and existing_parent == base_sha:
                return {
                    "ok": True,
                    "branch": branch,
                    "commit": existing_sha,
                    "tree": tree,
                    "base_sha": base_sha,
                    "files": actual_changed,
                    "reused": True,
                }
            return {
                "ok": False,
                "error": (
                    f"Branch {branch!r} already exists at commit {existing_sha[:12]} "
                    f"with different content or parent; refusing to overwrite or force-push."
                ),
            }

        ident_env: Dict[str, str] = {}
        if _git(root, "config", "user.name").returncode != 0 or _git(root, "config", "user.email").returncode != 0:
            ident_env = {
                "GIT_AUTHOR_NAME": "ARGUS Remediation",
                "GIT_AUTHOR_EMAIL": "argus@localhost",
                "GIT_COMMITTER_NAME": "ARGUS Remediation",
                "GIT_COMMITTER_EMAIL": "argus@localhost",
            }
        ct = _git(
            root,
            "commit-tree",
            tree,
            "-p",
            base_sha,
            "-F",
            "-",
            input_bytes=(commit_message.rstrip("\n") + "\n").encode("utf-8"),
            env=ident_env,
        )
        if ct.returncode != 0:
            return {"ok": False, "error": f"git commit-tree failed: {_err(ct)}"}
        commit_sha = _out(ct)

        br = _git(root, "branch", branch, commit_sha)
        if br.returncode != 0:
            return {"ok": False, "error": f"git branch failed: {_err(br)}"}
        return {
            "ok": True,
            "branch": branch,
            "commit": commit_sha,
            "tree": tree,
            "base_sha": base_sha,
            "files": actual_changed,
            "reused": False,
        }
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _gh_api_request(
    method: str,
    url: str,
    *,
    token: Optional[str],
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 30,
) -> Tuple[int, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ARGUS-Workflow-Publisher/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw) if raw.strip() else {"message": str(exc)}
        except Exception:
            body = {"message": raw or str(exc)}
        return exc.code, body


def _reconcile_existing_pr(
    api_base: str,
    owner: str,
    repo: str,
    branch: str,
    base_branch: str,
    token: Optional[str],
) -> Optional[Dict[str, Any]]:
    url = (
        f"{api_base.rstrip('/')}/repos/{quote(owner)}/{quote(repo)}/pulls"
        f"?head={quote(f'{owner}:{branch}')}&base={quote(base_branch)}&state=all"
    )
    status, data = _gh_api_request("GET", url, token=token, timeout=20)
    if status == 200 and isinstance(data, list) and data:
        # Prefer open PR first
        open_prs = [p for p in data if p.get("state") == "open"]
        return open_prs[0] if open_prs else data[0]
    return None


def _verify_remote_pr(
    api_base: str,
    owner: str,
    repo: str,
    pr_number: int,
    *,
    expected_branch: str,
    expected_base: str,
    expected_commit: str,
    expected_files: List[str],
    token: Optional[str],
) -> Tuple[bool, Dict[str, Any], Optional[str]]:
    pr_url = f"{api_base.rstrip('/')}/repos/{quote(owner)}/{quote(repo)}/pulls/{int(pr_number)}"
    code, pr_data = _gh_api_request("GET", pr_url, token=token, timeout=20)
    if code != 200 or not isinstance(pr_data, dict):
        return False, {}, f"Failed to read back PR #{pr_number} (HTTP {code})"

    files_url = f"{pr_url}/files"
    fcode, files_data = _gh_api_request("GET", files_url, token=token, timeout=20)
    if fcode == 200 and isinstance(files_data, list):
        remote_files = sorted(str(f.get("filename")) for f in files_data if f.get("filename"))
    else:
        remote_files = []

    is_draft = bool(pr_data.get("draft"))
    head_ref = (pr_data.get("head") or {}).get("ref")
    head_sha = (pr_data.get("head") or {}).get("sha")
    base_ref = (pr_data.get("base") or {}).get("ref")

    problems: List[str] = []
    if not is_draft:
        problems.append("PR is not marked draft=true")
    if base_ref != expected_base:
        problems.append(f"PR base is {base_ref!r}, expected {expected_base!r}")
    if head_ref != expected_branch:
        problems.append(f"PR head ref is {head_ref!r}, expected {expected_branch!r}")
    if head_sha != expected_commit:
        problems.append(f"PR head SHA is {head_sha!r}, expected {expected_commit!r}")
    if fcode != 200:
        problems.append(f"Failed to verify PR changed files (HTTP {fcode})")
    elif remote_files != sorted(set(expected_files)):
        problems.append(f"PR changed files {remote_files} != approved {sorted(set(expected_files))}")

    receipt = {
        "pr_number": pr_data.get("number"),
        "pr_url": pr_data.get("html_url"),
        "state": pr_data.get("state"),
        "draft": is_draft,
        "head_ref": head_ref,
        "head_sha": head_sha,
        "base_ref": base_ref,
        "changed_files": remote_files,
        "verified_remote": not problems,
    }
    if problems:
        return False, receipt, "; ".join(problems)
    return True, receipt, None


def push_and_open_draft_pr(
    repo_root: Path,
    *,
    branch: str,
    commit: str,
    base_branch: str,
    base_sha: str,
    title: str,
    body: str,
    expected_files: List[str],
    remote: str = "origin",
    api_base: Optional[str] = None,
    token: Optional[str] = None,
    push: bool = True,
    create_pr: bool = True,
    expected_owner: Optional[str] = None,
    expected_repo: Optional[str] = None,
) -> Dict[str, Any]:
    """Push `branch` (never force-push) and create/reconcile a real GitHub draft PR."""
    root = Path(repo_root).resolve()
    api_url = (api_base or os.environ.get("ARGUS_GITHUB_API_URL") or DEFAULT_GITHUB_API).rstrip("/")

    ru = _git(root, "remote", "get-url", remote)
    remote_url = _out(ru) if ru.returncode == 0 else None
    parsed = github_repo_from_remote(remote_url or "")

    if not push:
        return {
            "ok": True,
            "branch": branch,
            "commit": commit,
            "base_branch": base_branch,
            "base_sha": base_sha,
            "pushed": False,
            "branch_pushed": False,
            "pr_number": None,
            "pr_url": None,
            "draft": False,
            "changed_files": sorted(set(expected_files)),
            "repo_owner": parsed[0] if parsed else expected_owner,
            "repo_name": parsed[1] if parsed else expected_repo,
            "reconciled": False,
            "delivery_uncertain": False,
            "message": f"Created local fix branch {branch} (not pushed).",
            "error": None,
        }

    if not remote_url:
        return {
            "ok": False,
            "branch": branch,
            "commit": commit,
            "pushed": False,
            "branch_pushed": False,
            "error": f"No '{remote}' remote configured in {root}.",
        }

    owner = parsed[0] if parsed else expected_owner
    repo = parsed[1] if parsed else expected_repo
    if expected_owner and owner and owner.lower() != expected_owner.lower():
        return {
            "ok": False,
            "branch": branch,
            "commit": commit,
            "pushed": False,
            "branch_pushed": False,
            "error": f"Repository owner mismatch: remote has {owner!r}, expected {expected_owner!r}.",
        }
    if expected_repo and repo and repo.lower() != expected_repo.lower():
        return {
            "ok": False,
            "branch": branch,
            "commit": commit,
            "pushed": False,
            "branch_pushed": False,
            "error": f"Repository name mismatch: remote has {repo!r}, expected {expected_repo!r}.",
        }

    # Check remote branch state before pushing (never overwrite an unrelated branch)
    ls_rem = _git(root, "ls-remote", "--heads", remote, branch, timeout=PUSH_TIMEOUT)
    already_pushed = False
    if ls_rem.returncode == 0 and _out(ls_rem):
        remote_sha = _out(ls_rem).split()[0]
        if remote_sha == commit:
            already_pushed = True
        else:
            return {
                "ok": False,
                "branch": branch,
                "commit": commit,
                "pushed": False,
                "branch_pushed": False,
                "error": (
                    f"Remote branch {branch!r} already exists at {remote_sha[:12]} "
                    f"(expected {commit[:12]}); refusing to force-push."
                ),
            }

    if not already_pushed:
        ps = _git(
            root,
            "push",
            "--porcelain",
            remote,
            f"refs/heads/{branch}:refs/heads/{branch}",
            timeout=PUSH_TIMEOUT,
        )
        if ps.returncode != 0:
            return {
                "ok": False,
                "branch": branch,
                "commit": commit,
                "pushed": False,
                "branch_pushed": False,
                "error": f"git push to {remote} failed: {_err(ps)}",
            }

    compare_url = github_compare_url(remote_url, base_branch, branch)
    if not create_pr:
        return {
            "ok": True,
            "branch": branch,
            "commit": commit,
            "base_branch": base_branch,
            "base_sha": base_sha,
            "pushed": True,
            "branch_pushed": True,
            "pr_number": None,
            "pr_url": None,
            "compare_url": compare_url,
            "draft": False,
            "changed_files": sorted(set(expected_files)),
            "repo_owner": owner,
            "repo_name": repo,
            "reconciled": False,
            "delivery_uncertain": False,
            "message": f"Branch {branch} pushed to {remote}.",
            "error": None,
        }

    if not owner or not repo:
        return {
            "ok": False,
            "branch": branch,
            "commit": commit,
            "base_branch": base_branch,
            "base_sha": base_sha,
            "pushed": True,
            "branch_pushed": True,
            "compare_url": compare_url,
            "delivery_uncertain": False,
            "error": "Branch pushed, but remote URL is not a recognized GitHub owner/repo for PR creation.",
        }

    tok, tok_src = resolve_github_token(token)
    if not tok and api_url == DEFAULT_GITHUB_API:
        # Fallback to gh CLI with --draft if installed
        gh_bin = shutil.which("gh")
        if gh_bin:
            auth = _run([gh_bin, "auth", "status"], cwd=root, timeout=15)
            if auth.returncode == 0:
                cp = _run(
                    [
                        gh_bin,
                        "pr",
                        "create",
                        "--draft",
                        "--head",
                        branch,
                        "--base",
                        base_branch,
                        "--title",
                        title,
                        "--body",
                        body,
                    ],
                    cwd=root,
                    timeout=90,
                )
                if cp.returncode == 0:
                    urls = re.findall(r"https://\S+", _out(cp))
                    pr_url = urls[-1] if urls else None
                    pr_num: Optional[int] = None
                    if pr_url:
                        m_num = re.search(r"/pull/(\d+)", pr_url)
                        if m_num:
                            pr_num = int(m_num.group(1))
                    # Read back PR details via gh CLI to verify draft=true, head, base, and changed files
                    view_ref = str(pr_num) if pr_num else branch
                    vp = _run(
                        [
                            gh_bin,
                            "pr",
                            "view",
                            view_ref,
                            "--json",
                            "number,url,state,isDraft,headRefName,headRefOid,baseRefName,files",
                        ],
                        cwd=root,
                        timeout=30,
                    )
                    if vp.returncode != 0:
                        return {
                            "ok": False,
                            "branch": branch,
                            "commit": commit,
                            "base_branch": base_branch,
                            "base_sha": base_sha,
                            "pushed": True,
                            "branch_pushed": True,
                            "pr_number": pr_num,
                            "pr_url": pr_url,
                            "compare_url": compare_url,
                            "repo_owner": owner,
                            "repo_name": repo,
                            "delivery_uncertain": True,
                            "error": f"PR created via gh CLI ({pr_url or branch}) but read-back verification failed: {_err(vp)}",
                        }
                    vdata = json.loads(_out(vp) or "{}")
                    pr_num = int(vdata.get("number") or pr_num or 0) or None
                    pr_url = vdata.get("url") or pr_url
                    is_draft = bool(vdata.get("isDraft"))
                    head_ref = vdata.get("headRefName")
                    head_sha = vdata.get("headRefOid")
                    base_ref = vdata.get("baseRefName")
                    remote_files = sorted(str(f.get("path")) for f in (vdata.get("files") or []) if f.get("path"))
                    gh_problems: List[str] = []
                    if not is_draft:
                        gh_problems.append("PR is not marked draft=true")
                    if base_ref != base_branch:
                        gh_problems.append(f"PR base is {base_ref!r}, expected {base_branch!r}")
                    if head_ref != branch:
                        gh_problems.append(f"PR head ref is {head_ref!r}, expected {branch!r}")
                    if head_sha != commit:
                        gh_problems.append(f"PR head SHA is {head_sha!r}, expected {commit!r}")
                    if remote_files != sorted(set(expected_files)):
                        gh_problems.append(f"PR changed files {remote_files} != approved {sorted(set(expected_files))}")
                    return {
                        "ok": not gh_problems,
                        "branch": branch,
                        "commit": commit,
                        "base_branch": base_branch,
                        "base_sha": base_sha,
                        "pushed": True,
                        "branch_pushed": True,
                        "pr_number": pr_num,
                        "pr_url": pr_url,
                        "compare_url": compare_url,
                        "draft": is_draft,
                        "head_sha": head_sha or commit,
                        "base_ref": base_ref or base_branch,
                        "changed_files": remote_files or sorted(set(expected_files)),
                        "repo_owner": owner,
                        "repo_name": repo,
                        "reconciled": False,
                        "delivery_uncertain": False,
                        "message": (
                            f"Draft PR #{pr_num} opened and verified via gh CLI: {pr_url}"
                            if not gh_problems
                            else f"gh CLI PR #{pr_num} failed verification: {'; '.join(gh_problems)}"
                        ),
                        "error": "; ".join(gh_problems) if gh_problems else None,
                    }
        return {
            "ok": False,
            "branch": branch,
            "commit": commit,
            "base_branch": base_branch,
            "base_sha": base_sha,
            "pushed": True,
            "branch_pushed": True,
            "compare_url": compare_url,
            "repo_owner": owner,
            "repo_name": repo,
            "delivery_uncertain": False,
            "error": (
                "Branch pushed, but no GitHub token or authenticated gh CLI is available to open a draft PR. "
                "Set GITHUB_TOKEN / ARGUS_GITHUB_TOKEN or authenticate Git Credential Manager."
            ),
        }

    # Reconcile first: did a prior attempt already create this draft PR?
    try:
        existing = _reconcile_existing_pr(api_url, owner, repo, branch, base_branch, tok)
    except Exception:
        existing = None

    reconciled = False
    if existing and existing.get("number"):
        pr_number = int(existing["number"])
        reconciled = True
    else:
        create_url = f"{api_url}/repos/{quote(owner)}/{quote(repo)}/pulls"
        try:
            code, resp_body = _gh_api_request(
                "POST",
                create_url,
                token=tok,
                payload={
                    "title": title,
                    "head": branch,
                    "base": base_branch,
                    "body": body,
                    "draft": True,
                },
                timeout=30,
            )
        except Exception as exc:
            # Ambiguous network error/timeout: try reconciling before declaring delivery uncertain
            try:
                existing_after = _reconcile_existing_pr(api_url, owner, repo, branch, base_branch, tok)
            except Exception:
                existing_after = None
            if existing_after and existing_after.get("number"):
                pr_number = int(existing_after["number"])
                reconciled = True
            else:
                return {
                    "ok": False,
                    "branch": branch,
                    "commit": commit,
                    "base_branch": base_branch,
                    "base_sha": base_sha,
                    "pushed": True,
                    "branch_pushed": True,
                    "compare_url": compare_url,
                    "repo_owner": owner,
                    "repo_name": repo,
                    "delivery_uncertain": True,
                    "error": f"Branch pushed; PR creation timed out or failed ({type(exc).__name__}). Retry or reconcile.",
                }
        else:
            if code in (200, 201) and isinstance(resp_body, dict) and resp_body.get("number"):
                pr_number = int(resp_body["number"])
            else:
                # GitHub may return 422 if a PR already exists for this head->base
                existing_after = _reconcile_existing_pr(api_url, owner, repo, branch, base_branch, tok)
                if existing_after and existing_after.get("number"):
                    pr_number = int(existing_after["number"])
                    reconciled = True
                else:
                    msg = resp_body.get("message") if isinstance(resp_body, dict) else str(resp_body)
                    return {
                        "ok": False,
                        "branch": branch,
                        "commit": commit,
                        "base_branch": base_branch,
                        "base_sha": base_sha,
                        "pushed": True,
                        "branch_pushed": True,
                        "compare_url": compare_url,
                        "repo_owner": owner,
                        "repo_name": repo,
                        "delivery_uncertain": code >= 500,
                        "error": f"Branch pushed, but GitHub PR creation failed (HTTP {code}): {msg}",
                    }

    # Independently confirm PR state, draft flag, base, head, and changed files
    verified_ok, receipt, verify_err = _verify_remote_pr(
        api_url,
        owner,
        repo,
        pr_number,
        expected_branch=branch,
        expected_base=base_branch,
        expected_commit=commit,
        expected_files=expected_files,
        token=tok,
    )
    return {
        "ok": verified_ok,
        "branch": branch,
        "commit": commit,
        "base_branch": base_branch,
        "base_sha": base_sha,
        "pushed": True,
        "branch_pushed": True,
        "pr_number": receipt.get("pr_number") or pr_number,
        "pr_url": receipt.get("pr_url"),
        "compare_url": compare_url,
        "draft": bool(receipt.get("draft")),
        "head_sha": receipt.get("head_sha") or commit,
        "base_ref": receipt.get("base_ref") or base_branch,
        "changed_files": receipt.get("changed_files") or sorted(set(expected_files)),
        "repo_owner": owner,
        "repo_name": repo,
        "reconciled": reconciled,
        "delivery_uncertain": False,
        "token_source": tok_src,
        "message": (
            f"Draft PR #{pr_number} opened and verified on {owner}/{repo}"
            if verified_ok
            else f"PR #{pr_number} failed verification: {verify_err}"
        ),
        "error": verify_err,
    }


def verify_pr_branch_source_rescan(
    repo_source: str,
    *,
    branch: str,
    expected_commit: str,
    target_rule_id: str,
    target_resource_name: str,
    target_resource_address: Optional[str] = None,
    target_source_rel_path: Optional[str] = None,
    subpath: Optional[str] = None,
    approved_regions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Independently clone `branch` into a clean temp checkout, assert commit SHA, and re-scan."""
    from local_engine.scanners.terraform_scanner import scan_terraform_directory

    git_bin = shutil.which("git")
    if not git_bin:
        raise RuntimeError("git is required for clean-checkout source verification.")

    tmpdir = tempfile.mkdtemp(prefix="argus-verify-pr-")
    clone_dir = Path(tmpdir) / "checkout"
    try:
        cp = _run(
            [git_bin, "clone", "--depth", "1", "--branch", branch, "--", repo_source, str(clone_dir)],
            timeout=PUSH_TIMEOUT,
        )
        if cp.returncode != 0:
            return {
                "verified": False,
                "error": f"Could not clone PR branch {branch!r}: {_err(cp)}",
                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        head_cp = _git(clone_dir, "rev-parse", "HEAD")
        actual_sha = _out(head_cp) if head_cp.returncode == 0 else ""
        if expected_commit and actual_sha != expected_commit:
            return {
                "verified": False,
                "commit_sha": actual_sha,
                "expected_commit": expected_commit,
                "branch": branch,
                "error": f"Checked-out commit {actual_sha[:12]} does not match PR head {expected_commit[:12]}.",
                "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }

        scan_dir = (clone_dir / subpath.strip("/\\")).resolve() if subpath else clone_dir.resolve()
        if not scan_dir.is_relative_to(clone_dir.resolve()):
            raise ValueError(f"Subpath {subpath!r} escapes cloned repository root.")
        scan_res = scan_terraform_directory(
            scan_dir,
            approved_regions=approved_regions or ["ap-south-1", "ap-south-2"],
            use_opa=True,
        )
        raw_findings = scan_res.get("raw_findings") or []

        def _matches_target(f: Dict[str, Any]) -> bool:
            if target_source_rel_path is not None:
                source_file = f.get("source_file")
                return bool(
                    source_file and Path(source_file).resolve() == (clone_dir / target_source_rel_path).resolve()
                    and f.get("resource_address", f.get("address")) == target_resource_address
                    and f.get("resource_name", f.get("name")) == target_resource_name
                )
            if target_resource_address and f.get("resource_address") == target_resource_address:
                return True
            if target_resource_name and f.get("resource_name") == target_resource_name:
                return True
            return False

        matching_target_rule = [
            f
            for f in raw_findings
            if _matches_target(f) and f.get("rule_id") == target_rule_id
        ]
        # Also treat cis.s3_public_access_block and dpdp.rule6_public_exposure together for PAB removal
        pab_rules = {"cis.s3_public_access_block", "dpdp.rule6_public_exposure"}
        if target_rule_id in pab_rules:
            matching_pab = [
                f for f in raw_findings if _matches_target(f) and f.get("rule_id") in pab_rules
            ]
        else:
            matching_pab = matching_target_rule

        remaining_target = [
            {"finding_id": f.get("finding_id"), "rule_id": f.get("rule_id"), "resource_name": f.get("resource_name")}
            for f in raw_findings
            if _matches_target(f)
        ]

        other_bucket_findings: Dict[str, List[str]] = {}
        for r in scan_res.get("resources") or []:
            if r.get("type") == "aws_s3_bucket" and r.get("name") != target_resource_name:
                other_bucket_findings[str(r.get("name"))] = []
        for f in raw_findings:
            rname = str(f.get("resource_name") or "")
            if rname in other_bucket_findings:
                other_bucket_findings[rname].append(str(f.get("rule_id")))

        verified = len(matching_pab) == 0
        if target_source_rel_path is not None:
            verified = verified and bool(scan_res.get("opa_used")) and any(
                _matches_target(resource) for resource in scan_res.get("resources") or []
            )
        return {
            "verified": verified,
            "commit_sha": actual_sha,
            "branch": branch,
            "targeted_rule_id": target_rule_id,
            "targeted_resource": target_resource_name,
            "targeted_finding_removed": verified,
            "remaining_pab_findings_for_target": len(matching_pab),
            "remaining_findings_for_target": remaining_target,
            "other_buckets_findings": other_bucket_findings,
            "total_findings": len(raw_findings),
            "resources_scanned": len(scan_res.get("resources") or []),
            "opa_used": bool(scan_res.get("opa_used")),
            "coverage": scan_res.get("coverage"),
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "error": None if verified else (
                f"Source scan could not verify removal of {target_rule_id} on {target_resource_name}."
                if target_source_rel_path is not None else
                f"Targeted finding {target_rule_id} still present on {target_resource_name}."
            ),
        }
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def fetch_pr_status(
    owner: str,
    repo: str,
    pr_number: int,
    *,
    api_base: Optional[str] = None,
    token: Optional[str] = None,
) -> Dict[str, Any]:
    """Query live GitHub PR state (open / draft / closed / merged) for reconciliation."""
    base = (api_base or os.environ.get("ARGUS_GITHUB_API") or DEFAULT_GITHUB_API).rstrip("/")
    tok, tok_source = resolve_github_token(token)
    url = f"{base}/repos/{quote(owner)}/{quote(repo)}/pulls/{int(pr_number)}"
    try:
        code, pr_data = _gh_api_request("GET", url, token=tok, timeout=20)
    except Exception as exc:
        return {
            "ok": False,
            "owner": owner,
            "repo": repo,
            "pr_number": int(pr_number),
            "merged": False,
            "token_source": tok_source,
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "error": f"GitHub PR status request failed: {exc}",
        }
    if code != 200 or not isinstance(pr_data, dict):
        msg = pr_data.get("message") if isinstance(pr_data, dict) else str(pr_data)
        return {
            "ok": False,
            "owner": owner,
            "repo": repo,
            "pr_number": int(pr_number),
            "http_status": code,
            "merged": False,
            "token_source": tok_source,
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "error": f"Failed to read PR #{pr_number} (HTTP {code}): {msg or 'unknown error'}",
        }

    head = pr_data.get("head") or {}
    base_obj = pr_data.get("base") or {}
    merged_by_obj = pr_data.get("merged_by") or {}
    merged = bool(pr_data.get("merged")) or bool(pr_data.get("merged_at"))
    return {
        "ok": True,
        "owner": owner,
        "repo": repo,
        "pr_number": int(pr_data.get("number") or pr_number),
        "pr_url": pr_data.get("html_url"),
        "state": pr_data.get("state") or ("closed" if merged else "open"),
        "draft": bool(pr_data.get("draft")),
        "merged": merged,
        "merge_commit_sha": pr_data.get("merge_commit_sha"),
        "merged_at": pr_data.get("merged_at"),
        "merged_by": merged_by_obj.get("login"),
        "head_sha": head.get("sha"),
        "head_ref": head.get("ref"),
        "base_ref": base_obj.get("ref"),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "error": None,
    }

