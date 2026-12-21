"""Document ingestion stage."""

from agents.ingestion.config import IngestionConfig
from agents.ingestion.pipeline import EXTRACTION_VERSION, IngestionResult, ingest_document
from agents.ingestion.schemas import DocumentClassification, DocumentType, ExtractedFact
from agents.ingestion.verify import Verification, VerifiedFact, reconcile

__all__ = [
    "EXTRACTION_VERSION",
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
