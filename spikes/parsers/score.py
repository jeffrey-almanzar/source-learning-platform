"""Score parser outputs against the ground truth (docs/EVALUATION.md §2).

Usage: uv run python score.py RUN_DIR [--private]   → prints tables, writes RUN_DIR/scores.json

Metrics per page (body = every region except furniture and text inside figures):
- text_accuracy:   1 − word-level edit distance / max(len) between ground-truth and predicted body
- order_tau:       Kendall's tau between the ground-truth order of body regions and where each is
                   found in the predicted body (regions of ≥ 6 words found with score ≥ 80)
- furniture_leak:  share of running headers/footers/page numbers that ended up in the body
- heading_f1:      headings predicted as headings (fuzzy match ≥ 85)
- table_cell_f1:   cell-level F1 between ground-truth rows and the best-matching predicted table
- provenance:      share of predicted text items with a bounding box
Aggregates are means over pages, grouped by page group.
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Any

from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein
from scipy.stats import kendalltau

HERE = Path(__file__).parent
REPO = HERE.parent.parent
GT_DIRS = {"public": REPO / "evals/golden/parsing/gt", "private": REPO / "evals/private/parsing/gt"}
BODY_EXCLUDE = {"furniture", "figure_text"}
PRED_EXCLUDE = {"furniture", "picture"}


def norm_words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"<br\s*/?>", " ", text)
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.findall(r"[a-z0-9$%']+", text.lower())


def norm(text: str) -> str:
    return " ".join(norm_words(text))


def page_group(gt: dict[str, Any], variant: str) -> str:
    types = set(gt["page_types"])
    if "handwriting_photo" in types:
        return "handwriting"
    if "index" in types:
        # Back-of-book index: parsed into term -> pages data, never into lesson text, so its
        # multi-column reading order is reported apart from prose pages.
        return "index page"
    if "scanned" in types:
        return f"scan ({variant})"
    if gt["doc"].startswith("private"):
        return "your book (born-digital)"
    return "textbook (born-digital)"


def score_page(gt: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, float | None]:
    gt_body = [r for r in gt["regions"] if r["label"] not in BODY_EXCLUDE]
    gt_furn = [r for r in gt["regions"] if r["label"] == "furniture"]
    pred_body = [i for i in items if i["kind"] not in PRED_EXCLUDE and i["text"]]

    gt_words = [w for r in gt_body for w in norm_words(r["text"])]
    pred_words = [w for i in pred_body for w in norm_words(i["text"])]
    dist = Levenshtein.distance(gt_words, pred_words)
    text_accuracy = max(0.0, 1 - dist / max(1, len(gt_words), len(pred_words)))

    pred_text = " ".join(pred_words)
    positions = []
    for region in gt_body:
        target = norm(region["text"])
        if len(target.split()) < 6:
            continue
        probe = " ".join(target.split()[:40])
        match = fuzz.partial_ratio_alignment(probe, pred_text)
        if match.score >= 80:
            positions.append(match.dest_start)
    order_tau = None
    if len(positions) >= 3:
        order_tau = float(kendalltau(range(len(positions)), positions).statistic)
    elif len(positions) == 2:
        order_tau = 1.0 if positions[0] <= positions[1] else -1.0

    leaks = []
    for region in gt_furn:
        words = norm_words(region["text"])
        if not words:
            continue
        if len(words) == 1 and re.fullmatch(r"[0-9ivxlc]+", words[0]):
            # A page number leaks if the body starts or ends with it.
            edge = pred_words[:2] + pred_words[-2:]
            leaks.append(words[0] in edge)
        else:
            leaks.append(fuzz.partial_ratio(" ".join(words), pred_text) >= 90)
    furniture_leak = mean(leaks) if leaks else None

    gt_heads = [norm(r["text"]) for r in gt["regions"] if r["label"] == "heading"]
    pred_heads = [norm(i["text"]) for i in items if i["kind"] == "heading" and i["text"]]
    heading_f1 = None
    if gt_heads or pred_heads:
        tp = sum(1 for h in gt_heads if any(fuzz.ratio(h, p) >= 85 for p in pred_heads))
        precision = tp / len(pred_heads) if pred_heads else 0.0
        recall = tp / len(gt_heads) if gt_heads else 0.0
        heading_f1 = 0.0 if tp == 0 else 2 * precision * recall / (precision + recall)

    table_f1 = None
    gt_tables = [r for r in gt["regions"] if r["label"] == "table" and r.get("rows")]
    if gt_tables:
        pred_tables = [i.get("rows") or [] for i in items if i["kind"] == "table"]
        scores = []
        for table in gt_tables:
            gt_cells = Counter(norm(c) for row in table["rows"] for c in row if norm(c))
            best = 0.0
            for rows in pred_tables:
                pred_cells = Counter(norm(c) for row in rows for c in row if norm(c))
                tp = sum((gt_cells & pred_cells).values())
                if tp:
                    p, r = tp / sum(pred_cells.values()), tp / sum(gt_cells.values())
                    best = max(best, 2 * p * r / (p + r))
            scores.append(best)
        table_f1 = mean(scores)

    text_items = [i for i in items if i["text"]]
    provenance = mean(1.0 if i.get("bbox") else 0.0 for i in text_items) if text_items else None
    return {
        "text_accuracy": round(text_accuracy, 3),
        "order_tau": None if order_tau is None else round(order_tau, 3),
        "furniture_leak": None if furniture_leak is None else round(furniture_leak, 3),
        "heading_f1": None if heading_f1 is None else round(heading_f1, 3),
        "table_cell_f1": None if table_f1 is None else round(table_f1, 3),
        "provenance": None if provenance is None else round(provenance, 3),
    }


def load_gt(include_private: bool) -> dict[tuple[str, int], dict[str, Any]]:
    out = {}
    for name, gt_dir in GT_DIRS.items():
        if name == "private" and not include_private:
            continue
        for f in gt_dir.glob("*.json"):
            gt = json.loads(f.read_text())
            out[(gt["doc"], gt["page_index"])] = gt
    return out


def main() -> None:
    run_dir = Path(sys.argv[1])
    include_private = "--private" in sys.argv
    gts = load_gt(include_private)
    rows: list[dict[str, Any]] = []
    speed: dict[str, list[tuple[str, float, int]]] = {}
    for f in sorted(run_dir.glob("*.json")):
        if f.name == "scores.json":
            continue
        out = json.loads(f.read_text())
        if out.get("kind") == "speed":
            speed.setdefault(out["parser"], []).append(
                (f"{out['doc']}.{out['variant']}", out["seconds_per_page"], out["peak_rss_mb"])
            )
            continue
        for page in out["pages"]:
            source_page = out["source_pages"][page["index"]]
            gt = gts.get((out["doc"], source_page))
            if gt is None:
                continue
            metrics = score_page(gt, page["items"])
            rows.append(
                {
                    "parser": out["parser"],
                    "doc": out["doc"],
                    "page": source_page,
                    "group": page_group(gt, out["variant"]),
                    **metrics,
                }
            )

    metrics = ["text_accuracy", "order_tau", "furniture_leak", "heading_f1", "table_cell_f1", "provenance"]
    summary: dict[str, dict[str, dict[str, float | int | None]]] = {}
    for row in rows:
        for key in (row["group"], "ALL"):
            bucket = summary.setdefault(row["parser"], {}).setdefault(key, {})
            for m in metrics:
                bucket.setdefault(m, []).append(row[m])  # type: ignore[union-attr]
            bucket.setdefault("pages", []).append(1)  # type: ignore[union-attr]
    for groups in summary.values():
        for bucket in groups.values():
            for m, values in list(bucket.items()):
                vals = [v for v in values if v is not None]  # type: ignore[union-attr]
                bucket[m] = len(vals) if m == "pages" else (round(mean(vals), 3) if vals else None)

    groups = sorted({r["group"] for r in rows}) + ["ALL"]
    for group in groups:
        print(f"\n## {group}")
        print(f"{'parser':14}" + "".join(f"{m:>15}" for m in metrics) + f"{'pages':>7}")
        for parser in sorted(summary):
            b = summary[parser].get(group)
            if not b:
                continue
            cells = "".join(f"{'-' if b[m] is None else b[m]:>15}" for m in metrics)
            print(f"{parser:14}{cells}{b['pages']:>7}")
    print("\n## speed (s/page) and peak RSS (MB)")
    for parser, entries in sorted(speed.items()):
        print(parser, "  ".join(f"{n}: {s}s {r}MB" for n, s, r in entries))
    (run_dir / "scores.json").write_text(
        json.dumps({"pages": rows, "summary": summary, "speed": speed}, indent=1)
    )


if __name__ == "__main__":
    main()
