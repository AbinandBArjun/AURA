from sentence_transformers import SentenceTransformer

from app.core.config import settings
from app.core.model_assets import EMBEDDING_ID, verified_model


class EmbeddingService:
    MODEL_NAME = EMBEDDING_ID
    VECTOR_SIZE = 384

    def __init__(self, model_name: str | None = None, *, model=None):
        name = settings.embedding_model if model_name is None else model_name
        if model is not None:
            self.model = model
        elif settings.model_assets_dir is not None:
            path = verified_model(settings.model_assets_dir, "embedding", name)
            self.model = SentenceTransformer(
                str(path), device="cpu", local_files_only=True, trust_remote_code=False,
                token=False, model_kwargs={"use_safetensors": True},
            )
        else:
            self.model = SentenceTransformer(name)
        if self.model.get_embedding_dimension() != self.VECTOR_SIZE:
            raise ValueError(f"Embedding model must produce {self.VECTOR_SIZE} dimensions")

    def embed_text(self, text: str) -> list[float]:
        if not text or not text.strip():
            raise ValueError("Text cannot be empty.")

        vector = self.model.encode(
            text,
            normalize_embeddings=True,
        )

        return vector.tolist()

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        if any(not text or not text.strip() for text in texts):
            raise ValueError("Texts cannot contain empty values.")

        vectors = self.model.encode(
            texts,
            normalize_embeddings=True,
            batch_size=32,
            show_progress_bar=False,
        )

        return vectors.tolist()
