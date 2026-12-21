"""Ingestion: code, docs, logs, transcripts, triples and documents into governed memory."""

from unimem.ingest import core as _core
from unimem.ingest.catalog import (  # noqa: E402
    INGEST_STAGES,
    IngestJob,
    create_ingest_job,
    get_document,
    get_ingest_job,
    list_documents,
    list_ingest_jobs,
    record_document,
    update_ingest_job,
)
from unimem.ingest.core import (  # noqa: E402
    Chunk,
    IngestionPipeline,
    IngestionResult,
    ingest_code_repository,
    ingest_fact_triples,
    ingest_failure_transcript,
    ingest_json_logs,
    ingest_markdown_documentation,
    ingest_multimodal_document,
    ingest_text_relations,
    preview_ingest,
)
from unimem.ingest.pipeline import (  # noqa: E402
    AliasCanonicalizer,
    FileLoader,
    LimitGuard,
    LLMContextualizer,
    Loader,
    MemorySubmitter,
    Pipeline,
    PreviewReport,
    Submitter,
    TextChunker,
    Transform,
    create_default_pipeline,
)


# Historically these ingestion primitives were defined directly in the package
# facade. Preserve attribute access while proprietary builds compile core.py.
def __getattr__(name: str) -> object:
    return getattr(_core, name)


def __dir__():
    return sorted(set(globals()) | set(dir(_core)))


__all__ = [
    "Chunk",
    "IngestionResult",
    "IngestionPipeline",
    "Pipeline",
    "Loader",
    "Transform",
    "Submitter",
    "FileLoader",
    "MemorySubmitter",
    "TextChunker",
    "LLMContextualizer",
    "AliasCanonicalizer",
    "LimitGuard",
    "PreviewReport",
    "create_default_pipeline",
    "ingest_code_repository",
    "ingest_markdown_documentation",
    "ingest_json_logs",
    "ingest_failure_transcript",
    "ingest_fact_triples",
    "ingest_text_relations",
    "ingest_multimodal_document",
    "preview_ingest",
    "INGEST_STAGES",
    "IngestJob",
    "create_ingest_job",
    "update_ingest_job",
    "get_ingest_job",
    "list_ingest_jobs",
    "list_documents",
    "get_document",
    "record_document",
]
