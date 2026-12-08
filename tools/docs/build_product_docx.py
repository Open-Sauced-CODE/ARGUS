#!/usr/bin/env python3
"""Build docs/Product_and_Technical_Documentation.docx from the Markdown documentation.

The Word document is generated; never edit it by hand. Change the Markdown files listed in SECTIONS, then run:

    python tools/docs/build_product_docx.py
    python tools/docs/build_product_docx.py --refresh-with-word        # Windows with Microsoft Word installed:
                                                                      # fills in table-of-contents page numbers
    python tools/docs/build_product_docx.py --refresh-with-word --pdf out.pdf   # also export a PDF for review

Requirements: tools/docs/requirements.txt (python-docx, matplotlib).

Without --refresh-with-word the table of contents lists the section titles; Word fills in page numbers when it
updates the field (it asks on open, or right-click the table and choose "Update Field").

The build fails if a source file or heading named in SECTIONS no longer exists, so the document cannot silently
drift from the docs it is built from.
"""
from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Circle, FancyArrowPatch, FancyBboxPatch  # noqa: E402
from matplotlib.path import Path as MplPath  # noqa: E402

from docx import Document  # noqa: E402
from docx.enum.table import WD_TABLE_ALIGNMENT  # noqa: E402
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_TAB_ALIGNMENT  # noqa: E402
from docx.opc.constants import RELATIONSHIP_TYPE as RT  # noqa: E402
from docx.oxml import OxmlElement  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from docx.shared import Cm, Pt, RGBColor, Twips  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "docs" / "Product_and_Technical_Documentation.docx"

TITLE = "ARGUS"
SUBTITLE = "Product and Technical Documentation"
DOC_VERSION = "1.0"
REVISIONS = [
    # (version, date, change, author)
    ("1.0", "2026-12-08",
     "First complete documentation set: product, architecture, API, security, testing, deployment, limitations, "
     "model-management proposal summary, readiness assessment and roadmap. Generated from the repository docs.",
     "ARGUS team"),
]
COPYRIGHT = "Copyright (c) 2026 ARGUS Authors. Proprietary; see LICENSE."

# ARGUS palette (scripts/make_assets.py), adapted for print on white.
INK = "1F2328"
NIGHT = "0D1117"
PANEL = "161B22"
TEAL = "2DD4BF"
TEAL_DARK = "0F766E"
AMBER = "F59E0B"
MUTED = "57606A"
RULE = "D0D7DE"
ZEBRA = "F6F8FA"
BODY_FONT = "Calibri"
CODE_FONT = "Consolas"

PAGE_W_CM, PAGE_H_CM, MARGIN_CM = 21.0, 29.7, 2.2  # A4
TEXT_W_CM = PAGE_W_CM - 2 * MARGIN_CM


# --------------------------------------------------------------------------------------------- sources
@dataclass(frozen=True)
class Src:
    """A piece of a Markdown file.

    heading=None  -> the whole file except its title line;
    heading=""    -> the preamble: text between the title and the first second-level heading;
    heading="X"   -> the section under heading X (numbering such as "3.1" is ignored when matching).
    as_heading    -> insert this as a sub-heading before the content (its sub-headings move one level down).
    """

    path: str
    heading: str | None = None
    as_heading: str | None = None


PO = "docs/product/PRODUCT_OVERVIEW.md"
SA = "docs/architecture/SYSTEM_ARCHITECTURE.md"
API = "docs/api/API_REFERENCE.md"
IM = "docs/api/INTEGRATION_MATRIX.md"
UG = "docs/guides/USER_GUIDE.md"
DEP = "docs/deployment/DEPLOYMENT.md"
AI = "docs/ai/MODEL_MANAGEMENT_PROPOSAL.md"

SECTIONS: list[tuple[str, list[Src]]] = [
    ("Executive summary", [Src("docs/product/EXECUTIVE_SUMMARY.md")]),
    ("Product overview", [Src(PO, "What ARGUS is"),
                          Src(PO, "What ARGUS does not do", "What ARGUS does not do")]),
    ("Business objectives", [Src(PO, "Business objectives")]),
    ("Target users", [Src(PO, "Target users")]),
    ("Product functionality", [Src(PO, "Functionality"),
                               Src("docs/engineering/FEATURE_MATRIX.md", None, "Feature status")]),
    ("Complete user journeys", [Src(PO, "User journeys"),
                                Src(UG, "Screens", "Screens and finding states")]),
    ("System architecture", [Src(SA, ""),
                             Src(SA, "Components", "Components"),
                             Src(SA, "Request flow (local agent)", "Request flow (local agent)"),
                             Src(SA, "Finding lifecycle", "Finding lifecycle")]),
    ("Technology stack", [Src(SA, "Technology stack")]),
    ("Frontend implementation", [Src(SA, "Frontend")]),
    ("Backend implementation", [Src(SA, "Backend"),
                                Src(API, "Overview", "Runtime modes, conventions and errors")]),
    ("Database architecture", [Src(SA, "Data model (SQLite, local agent)")]),
    ("API integrations", [Src(IM),
                          Src(API, "Access control", "Access control"),
                          Src(API, "Routes", "Route reference"),
                          Src(API, "Lifecycle and statuses", "Lifecycle and statuses"),
                          Src(API, "Inconsistencies found while writing this reference",
                              "API inconsistencies: fixed and open")]),
    ("Security architecture", [Src("docs/security/SECURITY_REVIEW.md")]),
    ("Testing and verification", [Src("docs/testing/TESTING.md")]),
    ("Installation instructions", [Src(UG, "Installing"),
                                   Src(DEP, "Local agent", "Local agent in detail")]),
    ("Deployment instructions", [Src(DEP, ""),
                                 Src(DEP, "Runtime modes", "Runtime modes"),
                                 Src(DEP, "Connecting AWS (customer side)", "Connecting AWS (customer side)"),
                                 Src(DEP, "Hosted preview", "Hosted preview"),
                                 Src(DEP, "Research services (not part of the product)",
                                     "Research services (not part of the product)"),
                                 Src(DEP, "Release checklist", "Release checklist")]),
    ("Troubleshooting", [Src(UG, "Troubleshooting")]),
    ("Current limitations", [Src("docs/engineering/KNOWN_ISSUES.md")]),
    ("AI model management proposal summary", [Src(AI, ""),
                                              Src(AI, "Recommendation in one page", "Recommendation"),
                                              Src(AI, "Current problems", "Current problems"),
                                              Src(AI, "Open decisions requiring the owner's approval",
                                                  "Open decisions requiring the owner's approval")]),
    ("Production readiness assessment", [Src("docs/release/PRODUCTION_READINESS_REPORT.md")]),
    ("Future development roadmap", [Src("docs/product/ROADMAP.md")]),
]

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
NUMBERING_RE = re.compile(r"^\d+(\.\d+)*\.?\s+")
FENCE_RE = re.compile(r"^(\s*)(```+|~~~+)\s*([\w+-]*)\s*$")


def _norm(title: str) -> str:
    return NUMBERING_RE.sub("", title.strip()).strip().lower()


def _heading_index(lines: list[str]) -> list[tuple[int, int, str]]:
    """(line number, level, text) for every heading outside fenced code."""
    out, fence = [], None
    for i, line in enumerate(lines):
        m = FENCE_RE.match(line)
        if m:
            marker = m.group(2)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence is None:
            h = HEADING_RE.match(line)
            if h:
                out.append((i, len(h.group(1)), h.group(2)))
    return out


def extract(src: Src) -> tuple[list[str], int]:
    """Return the lines for a source and the heading level its content sits under."""
    path = ROOT / src.path
    if not path.is_file():
        raise SystemExit(f"build_product_docx: missing source file {src.path}")
    lines = path.read_text(encoding="utf-8").splitlines()
    heads = _heading_index(lines)
    title_line = heads[0][0] if heads and heads[0][1] == 1 else -1
    if src.heading is None:
        return lines[title_line + 1:], 1
    if src.heading == "":
        nxt = next((i for i, lvl, _ in heads if lvl <= 2 and i > title_line), len(lines))
        return lines[title_line + 1:nxt], 1
    want = _norm(src.heading)
    for k, (i, lvl, text) in enumerate(heads):
        if _norm(text) == want:
            end = next((j for j, l2, _ in heads[k + 1:] if l2 <= lvl), len(lines))
            return lines[i + 1:end], lvl
    raise SystemExit(f"build_product_docx: heading {src.heading!r} not found in {src.path}")


# --------------------------------------------------------------------------------------------- markdown blocks
LIST_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
IMAGE_RE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)\)\s*$")
HR_RE = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")


def split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells, cur, in_code = [], [], False
    for ch in s:
        if ch == "`":
            in_code = not in_code
        if ch == "|" and not in_code:
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    cells.append("".join(cur).strip())
    return cells


def parse_blocks(lines: list[str]) -> list[tuple]:
    blocks: list[tuple] = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if not line.strip() or HR_RE.match(line):
            i += 1
            continue
        fm = FENCE_RE.match(line)
        if fm:
            indent, marker, lang = len(fm.group(1)), fm.group(2), fm.group(3)
            body, i = [], i + 1
            while i < n and not (lines[i].strip().startswith(marker[0] * 3) and FENCE_RE.match(lines[i])):
                body.append(lines[i][indent:] if lines[i][:indent].strip() == "" else lines[i])
                i += 1
            i += 1
            blocks.append(("code", lang.lower(), "\n".join(body)))
            continue
        hm = HEADING_RE.match(line)
        if hm:
            blocks.append(("heading", len(hm.group(1)), hm.group(2)))
            i += 1
            continue
        im = IMAGE_RE.match(line.strip())
        if im:
            blocks.append(("image", im.group(1), im.group(2)))
            i += 1
            continue
        if line.lstrip().startswith("|"):
            rows = []
            while i < n and lines[i].lstrip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            if len(rows) >= 2 and all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in rows[1] if c):
                blocks.append(("table", rows[0], rows[2:]))
            else:
                blocks.append(("table", rows[0], rows[1:]))
            continue
        if LIST_RE.match(line):
            items, stack = [], []
            while i < n:
                cur = lines[i]
                lm = LIST_RE.match(cur)
                if lm:
                    ind = len(lm.group(1).expandtabs(4))
                    while stack and ind < stack[-1]:
                        stack.pop()
                    if not stack or ind > stack[-1]:
                        stack.append(ind)
                    marker = lm.group(2)
                    ordered = marker[0].isdigit()
                    items.append([len(stack) - 1, ordered, marker.rstrip(".)") if ordered else "", lm.group(3)])
                    i += 1
                elif cur.strip() and (cur.startswith(" ") or cur.startswith("\t")) and items \
                        and not FENCE_RE.match(cur):
                    items[-1][3] += " " + cur.strip()
                    i += 1
                elif FENCE_RE.match(cur) and items:
                    break
                else:
                    break
            blocks.append(("list", items))
            continue
        if line.lstrip().startswith(">"):
            quote = []
            while i < n and lines[i].lstrip().startswith(">"):
                quote.append(lines[i].lstrip()[1:].strip())
                i += 1
            blocks.append(("quote", " ".join(quote)))
            continue
        para = []
        while i < n and lines[i].strip() and not (
                FENCE_RE.match(lines[i]) or HEADING_RE.match(lines[i]) or LIST_RE.match(lines[i])
                or lines[i].lstrip().startswith("|") or IMAGE_RE.match(lines[i].strip())
                or lines[i].lstrip().startswith(">")):
            para.append(lines[i].strip())
            i += 1
        blocks.append(("para", " ".join(para)))
    return blocks


# --------------------------------------------------------------------------------------------- diagrams
def _wrap(label: str, width: int) -> str:
    """Wrap a diagram label, breaking before a parenthesised remark when the label is too long."""
    if len(label) > width and " (" in label:
        head, tail = label.split(" (", 1)
        return "\n".join(textwrap.wrap(head, width) + textwrap.wrap("(" + tail, width))
    return "\n".join(textwrap.wrap(label, width))


def _camel(name: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)


def _save(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def render_sequence(src: str) -> tuple[bytes, float]:
    """Draw a Mermaid sequenceDiagram (participants and messages only). Returns (PNG, width in inches).

    The figure is drawn at its printed size, so font sizes are the sizes on the page.
    """
    parts: list[tuple[str, str]] = []
    msgs: list[tuple[str, str, str, bool]] = []
    for raw in src.splitlines()[1:]:
        s = raw.strip()
        pm = re.match(r"participant\s+(\S+)(?:\s+as\s+(.+))?$", s)
        if pm:
            parts.append((pm.group(1), (pm.group(2) or pm.group(1)).strip()))
            continue
        mm = re.match(r"(\S+?)\s*(-->>|->>|-->|->)\s*(\S+?)\s*:\s*(.*)$", s)
        if mm:
            msgs.append((mm.group(1), mm.group(3), mm.group(4), mm.group(2).startswith("--")))
    unit, gap, step, box_w, box_h = 0.5, 2.3, 0.62, 2.0, 0.66  # inches per unit; layout in units
    xs = {pid: i * gap for i, (pid, _) in enumerate(parts)}
    top = 0.0
    bottom = -(len(msgs) + 1) * step - 0.3
    x0, x1 = -box_w / 2 - 0.15, (len(parts) - 1) * gap + box_w / 2 + 0.15
    y0, y1 = bottom - box_h / 2 - 0.15, top + box_h / 2 + 0.15
    fig = plt.figure(figsize=((x1 - x0) * unit, (y1 - y0) * unit), dpi=220)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.axis("off")
    for pid, label in parts:
        x = xs[pid]
        ax.plot([x, x], [top, bottom], color="#" + RULE, lw=1.0, ls=(0, (4, 3)), zorder=1)
        for y in (top, bottom):
            ax.add_patch(FancyBboxPatch((x - box_w / 2, y - box_h / 2), box_w, box_h,
                                        boxstyle="round,pad=0.02,rounding_size=0.12",
                                        fc="#" + PANEL, ec="#" + TEAL, lw=1.2, zorder=3))
            ax.text(x, y, "\n".join(textwrap.wrap(label, 14)), color="white", ha="center", va="center",
                    fontsize=8.5, fontweight="bold", zorder=4)
    label_box = dict(fc="white", ec="none", pad=0.6)
    for k, (a, b, text, dashed) in enumerate(msgs):
        y = top - (k + 1) * step - 0.2
        xa, xb = xs[a], xs[b]
        color = "#" + (MUTED if dashed else TEAL_DARK)
        if a == b:
            ax.add_patch(FancyArrowPatch((xa, y + 0.12), (xa, y - 0.16), connectionstyle="arc3,rad=-1.6",
                                         arrowstyle="-|>", mutation_scale=9, color=color, lw=1.1, zorder=2))
            ax.text(xa + 0.38, y - 0.02, text, fontsize=8, color="#" + INK, ha="left", va="center", zorder=5,
                    bbox=label_box)
            continue
        ax.add_patch(FancyArrowPatch((xa, y), (xb, y), arrowstyle="-|>", mutation_scale=10, color=color, lw=1.1,
                                     ls="--" if dashed else "-", zorder=2))
        ax.text(min(xa, xb) + 0.12, y + 0.05, text, fontsize=8, color="#" + INK, ha="left", va="bottom", zorder=5,
                bbox=label_box)
    return _save(fig), (x1 - x0) * unit


def render_state(src: str) -> tuple[bytes, float]:
    """Draw a Mermaid stateDiagram (transitions only), top to bottom. Returns (PNG, width in inches)."""
    edges: list[tuple[str, str, str]] = []
    for raw in src.splitlines()[1:]:
        m = re.match(r"\s*(\[\*\]|\w+)\s*-->\s*(\[\*\]|\w+)\s*(?::\s*(.*))?$", raw)
        if m:
            a = "__start" if m.group(1) == "[*]" else m.group(1)
            b = "__end" if m.group(2) == "[*]" else m.group(2)
            edges.append((a, b, (m.group(3) or "").strip()))
    order: list[str] = []
    for a, b, _ in edges:
        for s in (a, b):
            if s not in order:
                order.append(s)
    rank = {s: 0 for s in order}
    for _ in range(len(order)):
        for a, b, _ in edges:
            if a != b and b != "__start" and rank[a] + 1 > rank[b]:
                rank[b] = rank[a] + 1
    by_rank: dict[int, list[str]] = {}
    for s in order:
        by_rank.setdefault(rank[s], []).append(s)

    unit, bw, bh, dx, dy = 0.42, 2.7, 0.72, 3.9, 1.9  # inches per unit; layout in units
    pos = {}
    for r, names in by_rank.items():
        for k, s in enumerate(names):
            pos[s] = ((k - (len(names) - 1) / 2) * dx, -r * dy)
    max_r = max(by_rank)
    half_w = max(abs(x) for x, _ in pos.values()) + bw / 2
    x0, x1 = -half_w - 0.4, half_w + 1.3
    y0, y1 = -max_r * dy - 0.5, 0.5
    fig = plt.figure(figsize=((x1 - x0) * unit, (y1 - y0) * unit), dpi=220)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.axis("off")

    patches = {}
    for s, (x, y) in pos.items():
        if s == "__start":
            p = Circle((x, y), 0.15, fc="#" + NIGHT, ec="#" + NIGHT, zorder=3)
        elif s == "__end":
            ax.add_patch(Circle((x, y), 0.11, fc="#" + NIGHT, zorder=4))
            p = Circle((x, y), 0.2, fc="white", ec="#" + NIGHT, lw=1.3, zorder=3)
        else:
            final = any(b == "__end" for a, b, _ in edges if a == s)
            p = FancyBboxPatch((x - bw / 2, y - bh / 2), bw, bh, boxstyle="round,pad=0.02,rounding_size=0.14",
                               fc="#" + (TEAL if final else PANEL), ec="#" + TEAL, lw=1.3, zorder=3)
            ax.text(x, y, _camel(s), ha="center", va="center", fontsize=9, fontweight="bold",
                    color="#" + (NIGHT if final else "FFFFFF"), zorder=4)
        ax.add_patch(p)
        patches[s] = p

    # A label shared by several transitions into the same state is written once, beside that state.
    shared: dict[tuple[str, str], int] = {}
    for a, b, lab in edges:
        if lab and a != b:
            shared[(b, lab)] = shared.get((b, lab), 0) + 1
    done_shared = set()
    style = dict(fontsize=8, color="#" + INK, zorder=6, bbox=dict(fc="white", ec="none", pad=0.8))
    arrow = dict(arrowstyle="-|>", mutation_scale=10, color="#" + TEAL_DARK, lw=1.2, zorder=2)
    for a, b, lab in edges:
        (xa, ya), (xb, yb) = pos[a], pos[b]
        if a == b:
            ax.add_patch(FancyArrowPatch((xa + bw / 2, ya + 0.15), (xa + bw / 2, ya - 0.15),
                                         connectionstyle="arc3,rad=-2.4", arrowstyle="-|>", mutation_scale=9,
                                         color="#" + MUTED, lw=1.1, zorder=2))
            ax.text(xa + bw / 2 + 0.5, ya, _wrap(lab, 26), ha="left", va="center", **style)
            continue
        skipped = [s for s in order if rank[a] < rank[s] < rank[b]]
        blocked = abs(xa - xb) < 1e-6 and any(abs(pos[s][0] - xa) < bw / 2 + 0.1 for s in skipped)
        if blocked:
            # Bracket around the outside of every state on the skipped ranks.
            xr = max(pos[s][0] for s in skipped) + bw / 2 + 0.45
            path = MplPath([(xa + bw / 2, ya), (xr, ya), (xr, yb), (xb + bw / 2 + 0.02, yb)],
                           [MplPath.MOVETO, MplPath.LINETO, MplPath.LINETO, MplPath.LINETO])
            ax.add_patch(FancyArrowPatch(path=path, **arrow))
        else:
            ax.add_patch(FancyArrowPatch((xa, ya), (xb, yb), patchA=patches[a], patchB=patches[b], **arrow))
        if not lab:
            continue
        if shared.get((b, lab), 0) > 1:
            if (b, lab) not in done_shared:
                done_shared.add((b, lab))
                ax.text(xb - bw / 2 - 0.25, yb, _wrap(lab, 22), ha="right", va="center", **style)
            continue
        mx, my = (xa + xb) / 2, (ya + yb) / 2
        if abs(xa - xb) < 1e-6:
            fan = sum(1 for a2, b2, l2 in edges if a2 == a and b2 != a and l2 and shared.get((b2, l2), 0) <= 1)
            if fan > 1:
                ax.text(mx, my, _wrap(lab, 14), ha="center", va="center", **style)
            else:
                ax.text(mx + 0.12, my, _wrap(lab, 24), ha="left", va="center", **style)
        elif xb < xa:
            ax.text(mx - 0.08, my + 0.02, _wrap(lab, 14), ha="right", va="bottom", **style)
        else:
            ax.text(mx + 0.08, my + 0.02, _wrap(lab, 14), ha="left", va="bottom", **style)
    return _save(fig), (x1 - x0) * unit


MERMAID_RENDERERS = {"sequencediagram": render_sequence, "statediagram-v2": render_state,
                     "statediagram": render_state}


# --------------------------------------------------------------------------------------------- docx helpers
def _set_cell_shading(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def _shade_run(run, fill: str) -> None:
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    run._r.get_or_add_rPr().append(shd)


def _para_border(paragraph, side: str, color: str, size: int = 6, space: int = 4) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    borders = p_pr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        p_pr.append(borders)
    el = OxmlElement(f"w:{side}")
    el.set(qn("w:val"), "single")
    el.set(qn("w:sz"), str(size))
    el.set(qn("w:space"), str(space))
    el.set(qn("w:color"), color)
    borders.append(el)


def _para_shading(paragraph, fill: str) -> None:
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    paragraph._p.get_or_add_pPr().append(shd)


def _right_tab_only(paragraph) -> None:
    """Clear the Header/Footer styles' default tab stops and set one right tab at the text margin."""
    stops = paragraph.paragraph_format.tab_stops
    for twips in (4680, 9360):
        stops.add_tab_stop(Twips(twips), WD_TAB_ALIGNMENT.CLEAR)
    stops.add_tab_stop(Cm(TEXT_W_CM), WD_TAB_ALIGNMENT.RIGHT)


def _field(paragraph, instr: str, placeholder: str = "1", size: float | None = None, color: str | None = None):
    def run_with(el):
        r = paragraph.add_run()
        if size:
            r.font.size = Pt(size)
        if color:
            r.font.color.rgb = RGBColor.from_string(color)
        r._r.append(el)
        return r

    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    run_with(begin)
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = f" {instr} "
    run_with(it)
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    run_with(sep)
    r = paragraph.add_run(placeholder)
    if size:
        r.font.size = Pt(size)
    if color:
        r.font.color.rgb = RGBColor.from_string(color)
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run_with(end)


def _add_hyperlink(paragraph, url: str, text: str, bold: bool, italic: bool, size: float | None) -> None:
    r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    r_pr = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), TEAL_DARK)
    r_pr.append(color)
    u = OxmlElement("w:u")
    u.set(qn("w:val"), "single")
    r_pr.append(u)
    if bold:
        r_pr.append(OxmlElement("w:b"))
    if italic:
        r_pr.append(OxmlElement("w:i"))
    if size:
        sz = OxmlElement("w:sz")
        sz.set(qn("w:val"), str(int(size * 2)))
        r_pr.append(sz)
    run.append(r_pr)
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    run.append(t)
    link.append(run)
    paragraph._p.append(link)


INLINE_RE = re.compile(
    r"(?P<code>`+)(?P<code_text>.+?)(?P=code)"
    r"|\[(?P<link_text>[^\]]+)\]\((?P<link_url>[^)\s]+)\)"
    r"|\*\*(?P<bold>.+?)\*\*"
    r"|(?<![\w*])\*(?!\s)(?P<italic>.+?)(?<!\s)\*(?![\w*])"
)


def _plain(text: str) -> str:
    text = re.sub(r"`+([^`]+)`+", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    return text.replace("**", "").replace("*", "")


def add_inline(paragraph, text: str, *, bold=False, italic=False, size: float | None = None,
               color: str | None = None, code_shade: str | None = "EEF2F5") -> None:
    pos = 0
    for m in INLINE_RE.finditer(text):
        if m.start() > pos:
            _run(paragraph, text[pos:m.start()], bold, italic, size, color)
        if m.group("code") is not None:
            r = _run(paragraph, m.group("code_text"), bold, italic, (size or 10.5) - 1, color or "0B4F4A")
            r.font.name = CODE_FONT
            r._r.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), CODE_FONT)
            if code_shade:
                _shade_run(r, code_shade)
        elif m.group("link_text") is not None:
            url = m.group("link_url")
            if url.startswith(("http://", "https://")):
                _add_hyperlink(paragraph, url, _plain(m.group("link_text")), bold, italic, size)
            else:
                add_inline(paragraph, m.group("link_text"), bold=bold, italic=italic, size=size, color=color,
                           code_shade=code_shade)
        elif m.group("bold") is not None:
            add_inline(paragraph, m.group("bold"), bold=True, italic=italic, size=size, color=color,
                       code_shade=code_shade)
        else:
            add_inline(paragraph, m.group("italic"), bold=bold, italic=True, size=size, color=color,
                       code_shade=code_shade)
        pos = m.end()
    if pos < len(text):
        _run(paragraph, text[pos:], bold, italic, size, color)


def _run(paragraph, text, bold, italic, size, color):
    r = paragraph.add_run(text)
    r.bold = bold or None
    r.italic = italic or None
    if size:
        r.font.size = Pt(size)
    if color:
        r.font.color.rgb = RGBColor.from_string(color)
    return r


def column_widths(header: list[str], rows: list[list[str]], total_cm: float, font_size: float) -> list[float]:
    """Share the text width by content length, but keep each column at least as wide as its longest word."""
    ncols = len(header)
    char_cm = 0.021 * font_size  # average Calibri / Consolas character at this size, plus a margin
    weights, mins = [], []
    for j in range(ncols):
        cells = [_plain(header[j])] + [_plain(r[j]) for r in rows]
        lens = [len(c) for c in cells]
        weights.append(max(3.0, min(0.55 * max(lens) + 0.45 * sum(lens) / len(lens), 60.0)))
        longest_word = max((len(w) for c in cells for w in c.split()), default=1)
        mins.append(min(4.8, max(0.9, longest_word * char_cm + 0.35)))
    if sum(mins) >= total_cm:
        return [total_cm * m / sum(mins) for m in mins]
    widths = [total_cm * w / sum(weights) for w in weights]
    for _ in range(20):
        widths = [max(w, m) for w, m in zip(widths, mins)]
        excess = sum(widths) - total_cm
        if excess <= 1e-3:
            break
        flex = [j for j in range(ncols) if widths[j] > mins[j] + 1e-6]
        room = sum(widths[j] - mins[j] for j in flex)
        for j in flex:
            widths[j] -= excess * (widths[j] - mins[j]) / room
    return widths


# --------------------------------------------------------------------------------------------- document builder
class Builder:
    def __init__(self) -> None:
        self.doc = Document()
        self.figure_no = 0
        self.table_no = 0
        self._setup_page()
        self._setup_styles()

    # ---- setup
    def _setup_page(self) -> None:
        sec = self.doc.sections[0]
        sec.page_width, sec.page_height = Cm(PAGE_W_CM), Cm(PAGE_H_CM)
        for side in ("left_margin", "right_margin"):
            setattr(sec, side, Cm(MARGIN_CM))
        sec.top_margin, sec.bottom_margin = Cm(2.4), Cm(2.2)
        sec.header_distance, sec.footer_distance = Cm(1.1), Cm(1.0)
        sec.different_first_page_header_footer = True

        hp = sec.header.paragraphs[0]
        _right_tab_only(hp)
        add_inline(hp, f"{TITLE}  ·  {SUBTITLE}", size=8.5, color=MUTED)
        add_inline(hp, f"\tVersion {DOC_VERSION}", size=8.5, color=MUTED)
        _para_border(hp, "bottom", TEAL, size=8, space=4)

        fp = sec.footer.paragraphs[0]
        _right_tab_only(fp)
        add_inline(fp, COPYRIGHT, size=8, color=MUTED)
        add_inline(fp, "\tPage ", size=8, color=MUTED)
        _field(fp, "PAGE", "1", size=8, color=MUTED)
        add_inline(fp, " of ", size=8, color=MUTED)
        _field(fp, "NUMPAGES", "1", size=8, color=MUTED)

    def _font(self, style, name: str, size: float, color: str, bold: bool | None = None,
              italic: bool | None = None) -> None:
        style.font.name = name
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color)
        if bold is not None:
            style.font.bold = bold
        if italic is not None:
            style.font.italic = italic
        r_pr = style.element.get_or_add_rPr()
        fonts = r_pr.get_or_add_rFonts()
        for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            fonts.attrib.pop(qn(attr), None)
        for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            fonts.set(qn(attr), name)
        color_el = r_pr.find(qn("w:color"))
        if color_el is not None:
            for attr in ("w:themeColor", "w:themeShade", "w:themeTint"):
                color_el.attrib.pop(qn(attr), None)

    def _setup_styles(self) -> None:
        styles = self.doc.styles
        normal = styles["Normal"]
        self._font(normal, BODY_FONT, 10.5, INK)
        normal.paragraph_format.space_after = Pt(6)
        normal.paragraph_format.line_spacing = 1.15
        specs = {
            "Heading 1": (19, TEAL_DARK, Pt(0), Pt(12)),
            "Heading 2": (14, NIGHT, Pt(16), Pt(6)),
            "Heading 3": (12, TEAL_DARK, Pt(12), Pt(4)),
            "Heading 4": (10.5, NIGHT, Pt(10), Pt(3)),
        }
        for name, (size, color, before, after) in specs.items():
            st = styles[name]
            self._font(st, BODY_FONT, size, color, bold=True, italic=False)
            pf = st.paragraph_format
            pf.space_before, pf.space_after = before, after
            pf.keep_with_next = True
            pf.line_spacing = 1.0
        for name in ("List Bullet", "List Bullet 2", "List Bullet 3"):
            st = styles[name]
            st.paragraph_format.space_after = Pt(2)
            st.paragraph_format.line_spacing = 1.1

    # ---- blocks
    def heading(self, text: str, level: int, page_break: bool = False) -> None:
        p = self.doc.add_heading(level=min(max(level, 1), 4))
        add_inline(p, text)
        if level == 1:
            _para_border(p, "bottom", TEAL, size=12, space=6)
        if page_break:
            p.paragraph_format.page_break_before = True

    def paragraph(self, text: str) -> None:
        add_inline(self.doc.add_paragraph(), text)

    def quote(self, text: str) -> None:
        p = self.doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.5)
        _para_border(p, "left", AMBER, size=18, space=8)
        add_inline(p, text, italic=True, color=MUTED)

    def bullets(self, items) -> None:
        for level, ordered, number, text in items:
            if ordered:
                p = self.doc.add_paragraph()
                indent = Cm(0.75 * (level + 1))
                p.paragraph_format.left_indent = indent
                p.paragraph_format.first_line_indent = Cm(-0.6)
                p.paragraph_format.tab_stops.add_tab_stop(indent)
                p.paragraph_format.space_after = Pt(2)
                add_inline(p, f"{number}.\t", bold=True, color=TEAL_DARK)
            else:
                style = ["List Bullet", "List Bullet 2", "List Bullet 3"][min(level, 2)]
                p = self.doc.add_paragraph(style=style)
            add_inline(p, text)

    def code(self, text: str) -> None:
        p = self.doc.add_paragraph()
        pf = p.paragraph_format
        pf.left_indent = Cm(0.2)
        pf.space_before, pf.space_after = Pt(4), Pt(8)
        pf.line_spacing = 1.0
        _para_shading(p, ZEBRA)
        _para_border(p, "left", TEAL, size=18, space=6)
        for k, line in enumerate(text.rstrip("\n").split("\n")):
            if k:
                p.runs[-1].add_break(WD_BREAK.LINE)
            r = p.add_run(line if line else " ")
            r.font.name = CODE_FONT
            r.font.size = Pt(8.5)
            r._r.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), CODE_FONT)

    def figure(self, data, caption: str, width_cm: float = TEXT_W_CM) -> None:
        self.figure_no += 1
        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.keep_with_next = True
        p.paragraph_format.space_before = Pt(6)
        p.add_run().add_picture(str(data) if isinstance(data, (str, Path)) else io.BytesIO(data), width=Cm(width_cm))
        c = self.doc.add_paragraph()
        c.alignment = WD_ALIGN_PARAGRAPH.CENTER
        add_inline(c, f"Figure {self.figure_no}. {caption}", italic=True, size=9, color=MUTED)

    def table(self, header: list[str], rows: list[list[str]], font_size: float = 8.8) -> None:
        ncols = max(len(header), *(len(r) for r in rows)) if rows else len(header)
        header = header + [""] * (ncols - len(header))
        rows = [r + [""] * (ncols - len(r)) for r in rows]
        widths = column_widths(header, rows, TEXT_W_CM, font_size)

        t = self.doc.add_table(rows=1 + len(rows), cols=ncols)
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        t.autofit = False
        tbl_pr = t._tbl.tblPr
        borders = OxmlElement("w:tblBorders")
        for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
            el = OxmlElement(f"w:{side}")
            el.set(qn("w:val"), "single")
            el.set(qn("w:sz"), "4")
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), RULE)
            borders.append(el)
        tbl_pr.append(borders)
        margins = OxmlElement("w:tblCellMar")
        for side, val in (("top", 45), ("bottom", 45), ("left", 90), ("right", 90)):
            el = OxmlElement(f"w:{side}")
            el.set(qn("w:w"), str(val))
            el.set(qn("w:type"), "dxa")
            margins.append(el)
        tbl_pr.append(margins)
        for j, w in enumerate(widths):
            t.columns[j].width = Cm(w)
        for i, row in enumerate([header] + rows):
            tr = t.rows[i]
            tr_pr = tr._tr.get_or_add_trPr()
            tr_pr.append(OxmlElement("w:cantSplit"))
            if i == 0:
                tr_pr.append(OxmlElement("w:tblHeader"))
            for j, text in enumerate(row):
                cell = tr.cells[j]
                cell.width = Cm(widths[j])
                p = cell.paragraphs[0]
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.05
                if i == 0:
                    _set_cell_shading(cell, PANEL)
                    add_inline(p, text, bold=True, size=font_size, color="FFFFFF", code_shade=None)
                else:
                    if i % 2 == 0:
                        _set_cell_shading(cell, ZEBRA)
                    add_inline(p, text.replace("<br>", " "), size=font_size)
        spacer = self.doc.add_paragraph()
        spacer.paragraph_format.space_after = Pt(4)

    def render(self, blocks, base_level: int, offset: int, src_path: Path, context: str) -> None:
        for block in blocks:
            kind = block[0]
            if kind == "heading":
                level = block[1] - base_level + offset
                context = NUMBERING_RE.sub("", block[2])
                self.heading(context, level)
            elif kind == "para":
                self.paragraph(block[1])
            elif kind == "quote":
                self.quote(block[1])
            elif kind == "list":
                self.bullets(block[1])
            elif kind == "table":
                self.table(block[1], block[2])
            elif kind == "image":
                img = (src_path.parent / block[2]).resolve()
                if not img.is_file():
                    raise SystemExit(f"build_product_docx: image {block[2]} not found (from {src_path})")
                self.figure(img, block[1] or context)
            elif kind == "code":
                lang, text = block[1], block[2]
                if lang == "mermaid":
                    first = text.strip().splitlines()[0].strip().lower() if text.strip() else ""
                    renderer = MERMAID_RENDERERS.get(first)
                    if renderer is None:
                        raise SystemExit(f"build_product_docx: no renderer for mermaid '{first}' in {src_path}")
                    png, width_in = renderer(text)
                    self.figure(png, context, width_cm=min(TEXT_W_CM, width_in * 2.54))
                else:
                    self.code(text)

    # ---- front matter
    def cover(self, meta: dict) -> None:
        d = self.doc
        for _ in range(3):
            d.add_paragraph()
        bar = d.add_paragraph()
        _para_border(bar, "top", TEAL, size=36, space=1)
        t = d.add_paragraph()
        add_inline(t, TITLE, bold=True, size=44, color=NIGHT)
        t.paragraph_format.space_after = Pt(0)
        s = d.add_paragraph()
        add_inline(s, SUBTITLE, size=22, color=TEAL_DARK)
        s.paragraph_format.space_after = Pt(18)
        lead = d.add_paragraph()
        add_inline(lead, "Local-first cloud security remediation for teams that run AWS and Terraform: attack-path "
                         "analysis, a minimal fix plan, reviewed patches, re-scan verification and DPDP evidence.",
                   size=12, color=INK)
        lead.paragraph_format.space_after = Pt(24)
        social = ROOT / "docs" / "assets" / "social_preview.png"
        if social.is_file():
            pic = d.add_paragraph()
            pic.alignment = WD_ALIGN_PARAGRAPH.CENTER
            pic.add_run().add_picture(str(social), width=Cm(TEXT_W_CM))
        d.add_paragraph()
        rows = [
            ["Document version", DOC_VERSION],
            ["Date", meta["date"]],
            ["Source", f"Branch `{meta['branch']}`, commit `{meta['commit']}`"],
            ["Status", "Release-candidate documentation, generated from the Markdown files in the repository"],
            ["Owner", "ARGUS team"],
        ]
        tbl = d.add_table(rows=len(rows), cols=2)
        tbl.autofit = False
        for i, (k, v) in enumerate(rows):
            a, b = tbl.rows[i].cells
            a.width, b.width = Cm(4.2), Cm(TEXT_W_CM - 4.2)
            add_inline(a.paragraphs[0], k, bold=True, size=9.5, color=TEAL_DARK)
            add_inline(b.paragraphs[0], v, size=9.5)
            for c in (a, b):
                c.paragraphs[0].paragraph_format.space_after = Pt(2)
        tbl.columns[0].width, tbl.columns[1].width = Cm(4.2), Cm(TEXT_W_CM - 4.2)
        foot = d.add_paragraph()
        foot.paragraph_format.space_before = Pt(30)
        add_inline(foot, COPYRIGHT, size=8.5, color=MUTED)

    def revision_history(self, meta: dict) -> None:
        self.heading("Document version and revision history", 1, page_break=True)
        self.table(["Version", "Date", "Changes", "Author"], [list(r) for r in REVISIONS])
        self.paragraph(
            f"This edition was generated from branch `{meta['branch']}` at commit `{meta['commit']}` by "
            "`tools/docs/build_product_docx.py`. The Markdown files under `docs/` are the source of truth: change "
            "them and regenerate this document rather than editing it. Statements about tests and measurements "
            "refer to the runs recorded in the production readiness assessment (section 20).")
        self.heading("Where each section comes from", 2)
        rows = []
        for n, (title, srcs) in enumerate(SECTIONS, 1):
            files = []
            for s in srcs:
                label = s.path if s.heading is None else (
                    f"{s.path} (introduction)" if s.heading == "" else f"{s.path}: {s.heading}")
                files.append(f"`{label}`" if s.heading is None else label)
            rows.append([str(n), title, "; ".join(files)])
        self.table(["#", "Section", "Source"], rows, font_size=8.2)

    def toc(self) -> None:
        p = self.doc.add_paragraph()
        p.paragraph_format.page_break_before = True
        p.paragraph_format.space_after = Pt(12)
        add_inline(p, "Contents", bold=True, size=19, color=TEAL_DARK)
        _para_border(p, "bottom", TEAL, size=12, space=6)
        first = self.doc.add_paragraph()
        begin = OxmlElement("w:fldChar")
        begin.set(qn("w:fldCharType"), "begin")
        begin.set(qn("w:dirty"), "true")
        first.add_run()._r.append(begin)
        instr = OxmlElement("w:instrText")
        instr.set(qn("xml:space"), "preserve")
        instr.text = ' TOC \\o "1-2" \\h \\z \\u '
        first.add_run()._r.append(instr)
        sep = OxmlElement("w:fldChar")
        sep.set(qn("w:fldCharType"), "separate")
        first.add_run()._r.append(sep)
        add_inline(first, "Document version and revision history", size=10.5)
        for n, (title, _) in enumerate(SECTIONS, 1):
            e = self.doc.add_paragraph()
            e.paragraph_format.space_after = Pt(3)
            add_inline(e, f"{n}. {title}", size=10.5)
        last = self.doc.add_paragraph()
        end = OxmlElement("w:fldChar")
        end.set(qn("w:fldCharType"), "end")
        last.add_run()._r.append(end)
        note = self.doc.add_paragraph()
        add_inline(note, "Page numbers are filled in when the table is updated (Word: right-click the table, "
                         "Update Field).", italic=True, size=8.5, color=MUTED)

    # ---- body
    def body(self) -> None:
        for n, (title, srcs) in enumerate(SECTIONS, 1):
            self.heading(f"{n}. {title}", 1, page_break=True)
            for src in srcs:
                lines, base = extract(src)
                offset = 2
                context = src.as_heading or (src.heading or title)
                if src.as_heading:
                    self.heading(src.as_heading, 2)
                    offset = 3
                self.render(parse_blocks(lines), base + 1, offset, ROOT / src.path, context)

    def save(self, out: Path, meta: dict) -> None:
        cp = self.doc.core_properties
        cp.title = f"{TITLE} {SUBTITLE}"
        cp.subject = "Product and technical documentation"
        cp.author = "ARGUS team"
        cp.keywords = "ARGUS, AWS, Terraform, cloud security, DPDP, remediation"
        cp.comments = f"Generated by tools/docs/build_product_docx.py from commit {meta['commit']}"
        cp.revision = 1
        out.parent.mkdir(parents=True, exist_ok=True)
        self.doc.save(str(out))


def git_meta() -> dict:
    def git(*args: str) -> str:
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                                  check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return ""

    commit = git("rev-parse", "--short", "HEAD") or "unknown"
    dirty = git("status", "--porcelain", "--untracked-files=no", "--", "docs",
                ":(exclude)docs/Product_and_Technical_Documentation.docx")
    return {
        "commit": commit + (" with uncommitted documentation changes" if dirty else ""),
        "branch": git("rev-parse", "--abbrev-ref", "HEAD") or "unknown",
        "date": git("log", "-1", "--format=%cs") or "unknown",
    }


def refresh_with_word(path: Path, pdf: Path | None) -> None:
    """Open the document in Microsoft Word (Windows), update every field and save; optionally export a PDF.

    Uses a separate hidden Word instance. On failure it closes the document it opened, then quits Word only if it
    holds no other documents.
    """
    if pdf:
        pdf.parent.mkdir(parents=True, exist_ok=True)
    export = f"$d.ExportAsFixedFormat('{pdf}', 17)" if pdf else ""
    script = f"""
$ErrorActionPreference = 'Stop'
$w = New-Object -ComObject Word.Application
$w.Visible = $false
$w.DisplayAlerts = 0
$d = $null
try {{
  $d = $w.Documents.Open('{path}', $false, $false, $false)
  foreach ($t in $d.TablesOfContents) {{ $t.Update() }}
  $null = $d.Fields.Update()
  foreach ($s in $d.Sections) {{ foreach ($f in $s.Footers) {{ $null = $f.Range.Fields.Update() }} }}
  $d.Save()
  {export}
  $d.Close($false)
  $d = $null
}} finally {{
  if ($d -ne $null) {{ try {{ $d.Close($false) }} catch {{ }} }}
  if ($w.Documents.Count -eq 0) {{ $w.Quit() }}
}}
"""
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True, timeout=600)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output .docx path")
    ap.add_argument("--refresh-with-word", action="store_true",
                    help="Windows with Microsoft Word: update fields (table of contents page numbers) and save")
    ap.add_argument("--pdf", type=Path, help="with --refresh-with-word: also export a PDF to this path")
    args = ap.parse_args(argv)

    meta = git_meta()
    b = Builder()
    b.cover(meta)
    b.revision_history(meta)
    b.toc()
    b.body()
    out = args.out.resolve()
    b.save(out, meta)
    print(f"wrote {out} ({len(SECTIONS)} sections, {b.figure_no} figures)")
    if args.refresh_with_word:
        refresh_with_word(out, args.pdf.resolve() if args.pdf else None)
        print("updated fields with Microsoft Word" + (f"; exported {args.pdf}" if args.pdf else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
