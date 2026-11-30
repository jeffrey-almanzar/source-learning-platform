"""Shared output format for every parser adapter (stdlib only: imported from each spike env).

Each adapter writes one JSON file per (parser, document variant):

    {"parser": str, "doc": str, "variant": str, "seconds": float, "peak_rss_mb": float,
     "pages": [{"index": int, "items": [{"kind": str, "text": str,
                                          "bbox": [x0, y0, x1, y1] | null,
                                          "rows": [[str, ...], ...] | null}]}]}

`index` is the position in the subset PDF; the scorer maps it back to the source page.
`kind` is normalised to: heading, body, list_item, caption, table, footnote, quote, equation,
furniture (running header/footer, page number), picture, other.
"""

from __future__ import annotations

import json
import resource
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

Item = dict[str, Any]
Pages = list[list[Item]]


def item(kind: str, text: str, bbox: list[float] | None = None, rows: list[list[str]] | None = None) -> Item:
    return {"kind": kind, "text": text.strip(), "bbox": bbox, "rows": rows}


def run(parser: str, convert: Callable[[Path], Pages]) -> None:
    """CLI: `python adapter.py SUBSETS_JSON OUT_DIR [FILTER]`.

    Warms the parser up once (model loading is not counted), then converts every input: quality
    inputs page by page, speed inputs as one consecutive block.
    """
    manifest_path, out_dir = Path(sys.argv[1]), Path(sys.argv[2])
    only = sys.argv[3] if len(sys.argv) > 3 else None
    out_dir.mkdir(parents=True, exist_ok=True)
    base = manifest_path.parent.parent
    entries = [
        e for e in json.loads(manifest_path.read_text()) if not only or only in f"{e['doc']}.{e['variant']}"
    ]
    if not entries:
        return
    convert((base / entries[0]["pdfs"][0]).resolve())  # warm-up
    for entry in entries:
        name = f"{entry['doc']}.{entry['variant']}.{entry['kind']}"
        started = time.perf_counter()
        pages: Pages = []
        for pdf in entry["pdfs"]:
            pages.extend(convert((base / pdf).resolve()))
        seconds = time.perf_counter() - started
        # ru_maxrss is bytes on macOS, kilobytes on Linux.
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        rss_mb = rss / 1024 / 1024 if sys.platform == "darwin" else rss / 1024
        result = {
            "parser": parser,
            "doc": entry["doc"],
            "variant": entry["variant"],
            "kind": entry["kind"],
            "source_pages": entry["pages"],
            "seconds": round(seconds, 2),
            "seconds_per_page": round(seconds / max(1, len(entry["pages"])), 2),
            "peak_rss_mb": round(rss_mb),
            "pages": [{"index": i, "items": items} for i, items in enumerate(pages)],
        }
        (out_dir / f"{parser}.{name}.json").write_text(json.dumps(result, indent=1, ensure_ascii=False))
        print(
            f"{parser:14} {name:52} {seconds:7.1f}s  {result['seconds_per_page']:5.2f}s/page"
            f"  rss {result['peak_rss_mb']} MB"
        )
