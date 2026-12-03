"""Typed pipeline failures. The `code` is stored on the stage and job and shown to users."""


class PipelineError(Exception):
    """A failure with a stable, user-explainable code.

    retryable=False means retrying cannot help (bad input): the job fails immediately instead of
    burning BullMQ attempts. Unknown exceptions are treated as retryable (transient by default).
    """

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class StageCancelled(Exception):
    """Raised at a checkpoint when the user cancelled the job."""


# Input problems: permanent.
SOURCE_ENCRYPTED = "SOURCE_ENCRYPTED"  # needs a password to open (ADR-024: never cracked)
SOURCE_CORRUPT = "SOURCE_CORRUPT"  # not a readable PDF
SOURCE_TOO_LARGE = "SOURCE_TOO_LARGE"  # over the page limit
SOURCE_MISSING = "SOURCE_MISSING"
NO_TEXT = "NO_TEXT"  # no page produced usable text, even with OCR
CHECKSUM_CONFLICT = "CHECKSUM_CONFLICT"  # the uploaded bytes match another of the user's sources
EXTRACTION_EMPTY = "EXTRACTION_EMPTY"  # the model found nothing citable in the whole source
# Model output problems: a retry re-runs only the units that failed (the rest are cached).
EXTRACTION_FAILED = "EXTRACTION_FAILED"
# Infrastructure problems: usually transient.
STORAGE_ERROR = "STORAGE_ERROR"
MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
INTERNAL_ERROR = "INTERNAL_ERROR"


def classify(exc: BaseException) -> PipelineError:
    if isinstance(exc, PipelineError):
        return exc
    name = type(exc).__name__
    if name in {"ClientError", "EndpointConnectionError", "ReadTimeoutError"}:
        return PipelineError(STORAGE_ERROR, f"{name}: {exc}", retryable=True)
    if name == "LLMUnavailable":
        return PipelineError(MODEL_UNAVAILABLE, f"{name}: {exc}", retryable=True)
    return PipelineError(INTERNAL_ERROR, f"{name}: {exc}", retryable=True)
