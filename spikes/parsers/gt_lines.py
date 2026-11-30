"""Ground-truth helper for the parser bake-off (docs/EVALUATION.md §2).

1. `dump`:  print a page's text lines (from the PDF text layer) with ids, position and font size,
            so a person can label them.
2. `build`: turn a hand-written label spec (YAML-like JSON: ordered regions, each a label and the
            line ids it contains) into the ground-truth page JSON used by the metrics.

Usage:
    uv run python gt_lines.py dump PDF PAGE_INDEX
    uv run python gt_lines.py build SPEC.json OUT.json

The text layer is exact for born-digital pages; for scanned pages the spec may override a line's
text with a hand-corrected version (`"fix": {"L12": "corrected text"}`), or, with
`"manual": true`, give each region's hand-typed `text` directly.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pymupdf

LABELS = {
    "heading",
    "body",
    "list_item",
    "caption",
    "table",
    "sidebar",
    "footnote",
    "quote",
    "equation",
    "furniture",  # running header/footer, page number
    "figure_text",  # text inside a figure image or diagram: excluded from body text
}


def page_lines(pdf: Path, page_index: int) -> list[dict[str, Any]]:
    doc = pymupdf.open(pdf)
    page = doc[page_index]
    lines: list[dict[str, Any]] = []
    data = page.get_text("dict", sort=False)
    for block in data["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            if not text:
                continue
            size = max(span["size"] for span in line["spans"])
            bold = any(span["flags"] & 16 for span in line["spans"])
            x0, y0, x1, y1 = line["bbox"]
            lines.append(
                {
                    "id": f"L{len(lines)}",
                    "text": text,
                    "bbox": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)],
                    "size": round(size, 1),
                    "bold": bold,
                }
            )
    return lines


def dump(pdf: Path, page_index: int) -> None:
    for line in page_lines(pdf, page_index):
        x0, y0, _, _ = line["bbox"]
        flag = "B" if line["bold"] else " "
        print(f"{line['id']:>5} y{y0:6.0f} x{x0:5.0f} s{line['size']:4.1f}{flag} {line['text'][:110]}")


def build(spec_path: Path, out_path: Path) -> None:
    spec = json.loads(spec_path.read_text())
    root = spec_path.parent
    pdf = (root / spec["pdf"]).resolve()
    if spec.get("manual"):
        # Scanned pages: the OCR text layer is unreliable, so regions carry hand-typed text.
        write(out_path, spec, [dict(r) for r in spec["regions"]])
        return
    lines = {line["id"]: line for line in page_lines(pdf, spec["page_index"])}
    fixes: dict[str, str] = spec.get("fix", {})
    used: set[str] = set()
    regions = []
    for region in spec["regions"]:
        label = region["label"]
        if label not in LABELS:
            raise SystemExit(f"unknown label {label!r}")
        ids = expand(region["lines"])
        missing = [i for i in ids if i not in lines]
        if missing:
            raise SystemExit(f"{spec_path}: unknown line ids {missing}")
        used.update(ids)
        text = join_lines([fixes.get(i, lines[i]["text"]) for i in ids])
        entry: dict[str, Any] = {"label": label, "text": text}
        if "level" in region:
            entry["level"] = region["level"]
        if "rows" in region:
            entry["rows"] = region["rows"]
        regions.append(entry)
    unlabelled = [i for i in lines if i not in used]
    if unlabelled:
        raise SystemExit(f"{spec_path}: lines not labelled: {unlabelled}")
    write(out_path, spec, regions)


def write(out_path: Path, spec: dict[str, Any], regions: list[dict[str, Any]]) -> None:
    for region in regions:
        if region["label"] not in LABELS:
            raise SystemExit(f"unknown label {region['label']!r}")
    out = {
        "doc": spec["doc"],
        "page_index": spec["page_index"],
        "page_types": spec["page_types"],
        "regions": regions,
    }
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")


def expand(ids: list[str] | str) -> list[str]:
    """Accepts ["L1", "L4-L7"] style ranges."""
    if isinstance(ids, str):
        ids = [ids]
    out: list[str] = []
    for item in ids:
        if "-" in item:
            a, b = item.split("-")
            out.extend(f"L{n}" for n in range(int(a[1:]), int(b[1:]) + 1))
        else:
            out.append(item)
    return out


def join_lines(parts: list[str]) -> str:
    """Join text lines, repairing end-of-line hyphenation ("mar-" + "keting")."""
    text = ""
    for part in parts:
        if text.endswith("-") and part[:1].islower():
            text = text[:-1] + part
        elif text:
            text += " " + part
        else:
            text = part
    return text


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "dump":
        dump(Path(sys.argv[2]), int(sys.argv[3]))
    elif cmd == "build":
        build(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        raise SystemExit(__doc__)
