"""Stage registry: stage name -> implementation. Must cover every stage of every job type in
packages/contracts/pipeline.json that is built so far (checked by tests/test_pipeline_registry.py)."""

from lp_ai.pipeline.runner import StageFn
from lp_ai.pipeline.stages import (
    embed,
    extract,
    finalize_source,
    merge_in_book,
    parse,
    probe,
    segment,
)

STAGES: dict[str, StageFn] = {
    "probe": probe.run,
    "parse": parse.run,
    "segment": segment.run,
    "embed": embed.run,
    "extract": extract.run,
    "merge_in_book": merge_in_book.run,
    "finalize_source": finalize_source.run,
}
