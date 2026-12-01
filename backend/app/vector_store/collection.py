"""The AURA dense collection contract shared by startup and readiness."""

from qdrant_client import models


COLLECTION_NAME = "aura_document_chunks"
VECTOR_SIZE = 384
PAYLOAD_INDEXES = {
    "workspace_id": models.PayloadSchemaType.INTEGER,
    "retrievable": models.PayloadSchemaType.BOOL,
    "document_id": models.PayloadSchemaType.INTEGER,
}


class IncompatibleCollection(ValueError):
    pass


def missing_indexes(info: models.CollectionInfo) -> list[str]:
    vectors = info.config.params.vectors
    if (
        not isinstance(vectors, models.VectorParams)
        or vectors.size != VECTOR_SIZE
        or vectors.distance != models.Distance.COSINE
        or vectors.multivector_config is not None
        or vectors.datatype not in (None, models.Datatype.FLOAT32)
    ):
        raise IncompatibleCollection("Expected one unnamed 384-dimensional cosine vector")

    missing = []
    for field, expected in PAYLOAD_INDEXES.items():
        index = info.payload_schema.get(field)
        if index is None:
            missing.append(field)
        elif index.data_type != expected or getattr(index.params, "lookup", None) is False:
            raise IncompatibleCollection(f"Incompatible payload index: {field}")
    return missing
