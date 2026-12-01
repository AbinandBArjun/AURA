FROM python:3.12.16-slim-bookworm@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d

ARG TARGETPLATFORM
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.linux-cpu.lock ./
RUN test "$TARGETPLATFORM" = linux/amd64 \
    && python -m pip --isolated install --disable-pip-version-check --no-cache-dir \
        --index-url https://pypi.org/simple --only-binary=:all: --require-hashes \
        -r requirements.linux-cpu.lock \
    && python -m pip check

COPY app/ ./app/
COPY tests/embedding_model_manifest.json evaluation/portable_benchmark/reranker_manifest.json ./model-manifests/
COPY alembic.ini ./
COPY migrations/ ./migrations/
RUN groupadd --gid 10001 aura \
    && useradd --uid 10001 --gid 10001 --home-dir /home/aura --no-create-home aura \
    && install -d -o aura -g aura -m 0750 \
        /home/aura /home/aura/.cache/huggingface /home/aura/.cache/tiktoken \
        /app/app/storage/uploads /home/aura/model-assets /tmp/aura

ENV HOME=/home/aura \
    HF_HOME=/home/aura/.cache/huggingface \
    TIKTOKEN_CACHE_DIR=/home/aura/.cache/tiktoken \
    TMPDIR=/tmp/aura

USER 10001:10001
RUN --network=none DATABASE_URL=sqlite:// HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 python -c \
    "import fastapi, uvicorn, sqlalchemy, psycopg, alembic, qdrant_client, pymupdf, tiktoken, torch, sentence_transformers, langgraph; from app.main import app; assert psycopg.pq.__impl__ == 'binary'; assert torch.version.cuda is None and torch.version.hip is None" \
    && python -m alembic heads

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
