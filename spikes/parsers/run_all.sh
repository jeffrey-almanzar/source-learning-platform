#!/usr/bin/env bash
# Runs every parser on every subset, each in its own environment, one after another (one ML
# stack in memory at a time, as on the 16 GB target). Usage: ./run_all.sh OUT_DIR [FILTER]
set -euo pipefail
cd "$(dirname "$0")"
OUT=${1:?output dir}; FILTER=${2:-}
[ -f spike-output/subsets.json ] || uv run python make_subsets.py >/dev/null
uv run python adapters/run_pymupdf4llm.py spike-output/subsets.json "$OUT" $FILTER
uv run python adapters/run_docling.py spike-output/subsets.json "$OUT" $FILTER
(cd envs/marker && uv run python ../../adapters/run_marker.py ../../spike-output/subsets.json "../../$OUT" $FILTER)
(cd envs/unstructured && UNSTRUCTURED_DISABLE_NOTICE=1 uv run python ../../adapters/run_unstructured.py ../../spike-output/subsets.json "../../$OUT" $FILTER)
