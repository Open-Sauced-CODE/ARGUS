"""Turn pytest JUnit XML reports into GitHub Actions error annotations.

Annotations appear on the workflow run and pull request without opening the job log, so anyone who can see the
repository can see which tests failed and why.

    python tools/ci/junit_annotations.py report1.xml [report2.xml ...]

Reads only the reports given (our own pytest output). Prints one `::error` command per failing test (GitHub keeps
at most 10 per step, so the first 10 are annotated and the rest are counted), a plain-text summary, and, when
GITHUB_STEP_SUMMARY is set, a Markdown table for the run summary page. Always exits 0: the test step has already
failed the job.
"""

from __future__ import annotations

import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MAX_ANNOTATIONS = 10
MAX_DETAIL_CHARS = 1800


def _escape_data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(text: str) -> str:
    return _escape_data(text).replace(":", "%3A").replace(",", "%2C")


def _test_file(classname: str) -> str:
    """tests.e2e.test_x.TestY -> tests/e2e/test_x.py (best effort; pytest's default JUnit family omits file)."""
    parts = classname.split(".")
    for end in range(len(parts), 0, -1):
        candidate = Path(*parts[:end]).with_suffix(".py")
        if candidate.is_file():
            return candidate.as_posix()
    return ""


def failures(report: Path) -> list[dict]:
    root = ET.parse(report).getroot()
    found = []
    for case in root.iter("testcase"):
        for kind in ("failure", "error"):
            node = case.find(kind)
            if node is None:
                continue
            classname = case.get("classname", "")
            text = (node.text or "").strip()
            found.append({
                "kind": kind,
                "test": f"{classname}::{case.get('name', '')}",
                "file": _test_file(classname),
                "message": (node.get("message") or "").strip(),
                # The end of a traceback carries the assertion and the failing line.
                "detail": text[-MAX_DETAIL_CHARS:],
            })
    return found


def main(argv: list[str]) -> int:
    reports = [Path(p) for p in argv if Path(p).is_file()]
    found = [f for r in reports for f in failures(r)]
    if not found:
        print(f"No failing tests in {len(reports)} report(s).")
        return 0

    for f in found[:MAX_ANNOTATIONS]:
        props = f"title={_escape_property(f['kind'] + ': ' + f['test'])}"
        if f["file"]:
            props = f"file={_escape_property(f['file'])}," + props
        body = f"{f['message']}\n\n{f['detail']}".strip()
        print(f"::error {props}::{_escape_data(body)}")
    if len(found) > MAX_ANNOTATIONS:
        print(f"::warning title=More failures::{len(found) - MAX_ANNOTATIONS} more failing tests are listed in the job log.")

    print(f"\n{len(found)} failing test(s):")
    for f in found:
        print(f"  {f['kind']:7} {f['test']}\n          {f['message'][:300]}")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        rows = "\n".join(
            f"| {f['kind']} | `{f['test']}` | {f['message'][:200].replace('|', '/').replace(chr(10), ' ')} |" for f in found
        )
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### Failing tests\n\n| Kind | Test | Message |\n|---|---|---|\n{rows}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
