from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_serializer


PDF_EXTRACTION_FAILURE = "PDF extraction failed."
DOCUMENT_INDEXING_FAILURE = "Document extraction succeeded, but vector indexing failed."


class DocumentResponse(BaseModel):
    id: int
    workspace_id: int
    filename: str
    size_bytes: int
    status: str
    extraction_error: str | None = None
    checksum_sha256: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

    @field_serializer("extraction_error")
    def public_extraction_error(self, value: str | None) -> str | None:
        if value is None:
            return None
        return DOCUMENT_INDEXING_FAILURE if self.status == "index_failed" else PDF_EXTRACTION_FAILURE
