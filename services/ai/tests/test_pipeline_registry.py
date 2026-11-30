from lp_ai.contracts.pipeline import PIPELINES
from lp_ai.pipeline.stages import STAGES


def test_every_source_stage_has_an_implementation() -> None:
    # Curriculum and lesson stages arrive in Phases 4-5; source stages must all exist now.
    assert {s.name for s in PIPELINES["source"]} <= STAGES.keys()


def test_ml_stages_run_on_the_ml_queue() -> None:
    queues = {s.name: s.queue for s in PIPELINES["source"]}
    assert queues["parse"] == queues["embed"] == "lp-ml"  # one model in memory at a time (ADR-008)
    assert queues["probe"] == queues["segment"] == queues["finalize_source"] == "lp-io"
