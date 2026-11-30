"""Phase 2 exit check: do stored block boxes land on the right passage?

For a sample of blocks of a source's published version, reads the PDF's own text layer inside
each stored box (pdfium) and measures how many of the block's words are there. On text-layer
pages this is an objective version of "open the citation, is the highlight on the passage?".
OCR blocks (no text layer to compare with) are reported separately for a visual check.

Usage: uv run python scripts/check_citations.py SOURCE_ID [--n 50] [--seed 7]
Prints aggregates only (no book text), so results from private books can be shared.
"""

import argparse
import asyncio
import random
import re
import tempfile
from pathlib import Path
from typing import Any

import psycopg
import pypdfium2 as pdfium

from lp_ai.config import get_settings
from lp_ai.infra.storage import Storage

PASS = 0.9


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def recall(block_text: str, page_text: str) -> float:
    want = words(block_text)
    have = set(words(page_text))
    return sum(w in have for w in want) / max(1, len(want))


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("source_id")
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    settings = get_settings()
    storage = Storage(settings)
    async with await psycopg.AsyncConnection.connect(str(settings.database_url)) as conn:
        cur = await conn.execute(
            "SELECT storage_key, active_job_id FROM sources WHERE id = %s", (args.source_id,)
        )
        row = await cur.fetchone()
        if not row or not row[1]:
            raise SystemExit("source not found or not processed")
        key, job_id = row
        cur = await conn.execute(
            "SELECT id, kind::text, text, bboxes, ocr FROM source_blocks WHERE job_id = %s AND kind <> 'figure'",
            (job_id,),
        )
        blocks: list[tuple[int, str, str, Any, bool]] = await cur.fetchall()
        cur = await conn.execute(
            "SELECT count(*), count(DISTINCT ordinal) FROM source_blocks WHERE job_id = %s",
            (job_id,),
        )
        total, distinct = await cur.fetchone() or (0, 0)

    rng = random.Random(args.seed)
    sample = rng.sample(blocks, min(args.n, len(blocks)))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "book.pdf"
        storage.download(key, path)
        pdf = pdfium.PdfDocument(path)
        scores, ocr_ids, failures = [], [], []
        for block_id, kind, text, bboxes, ocr in sample:
            if ocr:
                ocr_ids.append(block_id)
                continue
            inside = []
            for box in bboxes:
                page = pdf[box["page"]]
                height = page.get_height()
                tp = page.get_textpage()
                # Boxes are top-left origin; pdfium wants bottom-left. 2 pt margin for line spacing.
                inside.append(
                    tp.get_text_bounded(
                        box["x0"] - 2, height - box["y1"] - 2, box["x1"] + 2, height - box["y0"] + 2
                    )
                )
                tp.close()
            score = recall(text, " ".join(inside))
            scores.append(score)
            if score < PASS:
                failures.append((block_id, kind, round(score, 2), len(words(text))))
    checked = len(scores)
    passed = sum(s >= PASS for s in scores)
    print(
        f"blocks in published version: {total} (distinct ordinals: {distinct}, duplicates: {total - distinct})"
    )
    print(
        f"sampled {len(sample)}: {checked} with a text layer, {len(ocr_ids)} from OCR (check visually: {ocr_ids[:10]})"
    )
    print(
        f"box contains the block's words (recall >= {PASS}): {passed}/{checked} = {passed / max(1, checked):.0%}"
    )
    print(f"mean recall: {sum(scores) / max(1, checked):.3f}")
    for f in failures:
        print(f"  below threshold: block {f[0]} ({f[1]}, {f[3]} words): recall {f[2]}")


if __name__ == "__main__":
    asyncio.run(main())
