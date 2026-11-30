# Spike A and C: PDF parser and OCR bake-off

Phase 1 spikes (docs/ROADMAP.md) that decide ADR-010 (parser) and ADR-011 (OCR) by measurement.
Kept out of `services/ai` so the heavy ML dependencies don't leak into the service. Results and
decisions: [docs/phases/PHASE_1_FOUNDATION.md](../../docs/phases/PHASE_1_FOUNDATION.md) and
[docs/BENCHMARKS.md](../../docs/BENCHMARKS.md).

| Path                               | What                                                                                                |
| ---------------------------------- | --------------------------------------------------------------------------------------------------- |
| `gt_lines.py`                      | Ground-truth helper: dumps a page's text lines, builds ground truth from a labelled spec            |
| `make_subsets.py`                  | Quality inputs (one PDF per ground-truth page) and speed inputs (20 consecutive pages per book)     |
| `adapters/run_*.py`                | One adapter per parser, writing a common JSON format (`adapters/common.py`)                         |
| `envs/marker`, `envs/unstructured` | Separate environments: their torch/transformers pins differ from Docling's                          |
| `run_all.sh`                       | Runs every parser, one at a time, on every input                                                    |
| `score.py`                         | Text accuracy, reading order, header/footer leakage, headings, tables, provenance; speed and memory |
| `ocr_bench.py`                     | OCR engines on scanned and handwritten pages                                                        |

Ground truth lives in `evals/golden/parsing/` (open-licensed books, committed) and
`evals/private/parsing/` (your books, gitignored). Source PDFs are downloaded per
`evals/golden/SOURCES.md` into `evals/fixtures/golden/`.

```bash
uv sync && (cd envs/marker && uv sync) && (cd envs/unstructured && uv sync)
```

```bash
./run_all.sh spike-output/run2
```

```bash
uv run python score.py spike-output/run2 --private
```

```bash
uv run python ocr_bench.py spike-output/ocr.json
```

Needs Homebrew `poppler` and `tesseract`, and Ollama with `qwen3-vl:4b` for the OCR bench.
