"""Document ingestion stage."""

from agents.ingestion.config import IngestionConfig
from agents.ingestion.pipeline import IngestionResult, ingest_document
from agents.ingestion.schemas import DocumentClassification, DocumentType, ExtractedFact
from agents.ingestion.verify import Verification, VerifiedFact, reconcile

__all__ = [
    "DocumentClassification",
    "DocumentType",
    "ExtractedFact",
    "IngestionConfig",
    "IngestionResult",
    "Verification",
    "VerifiedFact",
    "ingest_document",
    "reconcile",
]
