"""Build the bake-off inputs: one small PDF per document containing only the ground-truth pages.

For scanned documents a second, image-only variant is written (the page images re-encoded as a
PDF with no text layer), so every parser has to do its own OCR instead of reusing the library's.

Usage: uv run python make_subsets.py   (writes spike-output/subsets/ and subsets.json)
"""

from __future__ import annotations

import json
from pathlib import Path

import pypdfium2 as pdfium

HERE = Path(__file__).parent
REPO = HERE.parent.parent
OUT = HERE / "spike-output" / "subsets"
GT_DIRS = [REPO / "evals/golden/parsing/gt", REPO / "evals/private/parsing/gt"]


def private_sources() -> dict[str, Path]:
    """Your own books: ids -> files in data/private/, mapped in data/private/sources.json
    (gitignored), so not even their titles reach the repository (ADR-024)."""
    mapping = REPO / "data/private/sources.json"
    if not mapping.exists():
        return {}
    return {doc: REPO / "data/private" / name for doc, name in json.loads(mapping.read_text()).items()}


SOURCES = {
    "principles-of-marketing": REPO / "evals/fixtures/golden/principles-of-marketing.pdf",
    "principles-of-advertising-1920": REPO / "evals/fixtures/golden/principles-of-advertising-1920.pdf",
    **private_sources(),
}
#: Documents whose pages are scans: also get an image-only variant.
SCANNED = {"principles-of-advertising-1920"}
RASTER_DPI = 300


def ground_truth_pages() -> dict[str, list[int]]:
    pages: dict[str, list[int]] = {}
    for gt_dir in GT_DIRS:
        for f in sorted(gt_dir.glob("*.json")):
            gt = json.loads(f.read_text())
            pages.setdefault(gt["doc"], []).append(gt["page_index"])
    return {doc: sorted(p) for doc, p in pages.items()}


#: Consecutive pages for the speed and memory measurement (a realistic slice of each book).
SPEED_RANGES = {
    "principles-of-marketing": range(60, 80),
    "principles-of-advertising-1920": range(40, 60),
    "private-book-1": range(30, 50),
}


def write_pdf(src: pdfium.PdfDocument, pages: list[int], path: Path, image_only: bool) -> None:
    if image_only:
        images = [src[i].render(scale=RASTER_DPI / 72).to_pil().convert("RGB") for i in pages]
        images[0].save(path, save_all=True, append_images=images[1:], resolution=RASTER_DPI)
    else:
        sub = pdfium.PdfDocument.new()
        sub.import_pages(src, pages)
        sub.save(path)


def main() -> None:
    """Quality inputs: one PDF per ground-truth page, so no parser can join paragraphs across
    pages that aren't adjacent in the book. Speed inputs: 20 consecutive pages per document."""
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = []
    for doc, pages in ground_truth_pages().items():
        if doc not in SOURCES:
            print(f"skipping {doc}: no source file (private books are mapped in data/private/sources.json)")
            continue
        src = pdfium.PdfDocument(SOURCES[doc])
        variants = ["original", "image-only"] if doc in SCANNED else ["original"]
        for variant in variants:
            image_only = variant == "image-only"
            files = []
            for page in pages:
                path = OUT / f"{doc}.{variant}.p{page:03d}.pdf"
                write_pdf(src, [page], path, image_only)
                files.append(str(path.relative_to(HERE)))
            manifest.append(
                {"doc": doc, "variant": variant, "kind": "quality", "pdfs": files, "pages": pages}
            )
            speed_pages = list(SPEED_RANGES[doc])
            speed_path = OUT / f"{doc}.{variant}.speed.pdf"
            write_pdf(src, speed_pages, speed_path, image_only)
            manifest.append(
                {
                    "doc": doc,
                    "variant": variant,
                    "kind": "speed",
                    "pdfs": [str(speed_path.relative_to(HERE))],
                    "pages": speed_pages,
                }
            )
    (OUT.parent / "subsets.json").write_text(json.dumps(manifest, indent=2) + "\n")
    for m in manifest:
        print(f"{m['doc']:32} {m['variant']:10} {m['kind']:8} pages={len(m['pages'])}")


if __name__ == "__main__":
    main()
