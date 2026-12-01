from hashlib import sha256
import json
import math
import os
from pathlib import Path
import socket
import stat
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import tiktoken
import yaml

from app.chunking import local_tokenizer
from app.chunking.text_chunker import TextChunker
from app.core import model_assets as assets
from app.core import prepare_model_assets as provisioning
from app.core.config import Settings
from app.embeddings import embedding_service as embeddings
from app.llm import ollama_client
from app.retrieval import cross_encoder_reranker as rerankers


def test_production_uses_approved_benchmark_manifests():
    embedding = assets.load_manifest("embedding")
    reranker = assets.load_manifest("reranker")
    assert (embedding.repo_id, embedding.revision, len(embedding.files)) == (
        assets.EMBEDDING_ID, "1110a243fdf4706b3f48f1d95db1a4f5529b4d41", 10,
    )
    assert (reranker.repo_id, reranker.revision, len(reranker.files)) == (
        assets.RERANKER_ID, "233902d25c440f23af6f7d6e94d2946bac0bee0a", 6,
    )


@pytest.mark.parametrize(("change", "message"), [
    ({"repo_id": "wrong/model"}, "identity or revision"),
    ({"revision": "0" * 40}, "identity or revision"),
    ({"files": {"../model": "0" * 64}}, "Unsafe"),
    ({"files": {"model.safetensors": "not-a-digest"}}, "checksum"),
    ({"files": {"model.safetensors": "0" * 64}}, "manifest digest"),
])
def test_manifest_rejects_unapproved_content(tmp_path, monkeypatch, change, message):
    source = Path(assets.__file__).resolve().parents[2] / "tests/embedding_model_manifest.json"
    manifest = json.loads(source.read_text(encoding="utf-8"))
    manifest.update(change)
    directory = tmp_path / "model-manifests"
    directory.mkdir()
    (directory / source.name).write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(assets, "__file__", str(tmp_path / "app/core/model_assets.py"))
    with pytest.raises(ValueError, match=message):
        assets.load_manifest("embedding")


@pytest.fixture
def source_bundle(tmp_path, monkeypatch):
    def source_bytes(kind):
        return kind.encode()

    specs = {
        kind: assets.ModelSpec(repo_id, "0" * 40, {"model.safetensors": sha256(source_bytes(kind)).hexdigest()})
        for kind, repo_id in (("embedding", assets.EMBEDDING_ID), ("reranker", assets.RERANKER_ID))
    }
    tokenizer = b"YQ== 0\n"
    root = tmp_path / "source"
    bundle = root / assets.BUNDLE_NAME
    for kind, spec in specs.items():
        directory = bundle / kind
        directory.mkdir(parents=True)
        (directory / "model.safetensors").write_bytes(source_bytes(kind))
    directory = bundle / "tokenizer"
    directory.mkdir()
    (directory / assets.TOKENIZER_FILENAME).write_bytes(tokenizer)
    token_files = {assets.TOKENIZER_FILENAME: sha256(tokenizer).hexdigest()}
    for module in (assets, provisioning):
        monkeypatch.setattr(module, "load_manifest", specs.__getitem__)
    for module in (local_tokenizer, provisioning):
        monkeypatch.setattr(module, "TOKENIZER_FILES", token_files)
    return root


def test_prepare_verifies_reuses_and_never_overwrites(tmp_path, source_bundle, monkeypatch):
    target = tmp_path / "target"
    target.mkdir()
    destination = provisioning.prepare(target, source=source_bundle)
    assert destination == provisioning.verify_bundle(target)
    populate = Mock(side_effect=AssertionError("valid or invalid destination is never replaced"))
    monkeypatch.setattr(provisioning, "_populate", populate)
    assert provisioning.prepare(target, download=True) == destination
    bad = destination / "embedding/model.safetensors"
    bad.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        provisioning.prepare(target, source=source_bundle)
    assert bad.read_bytes() == b"corrupt"
    assert list(target.iterdir()) == [destination]
    populate.assert_not_called()


@pytest.mark.parametrize("failure", ["missing", "corrupt", "unexpected", "incomplete"])
def test_verify_rejects_unapproved_asset_set(source_bundle, failure):
    bundle = source_bundle / assets.BUNDLE_NAME
    file = bundle / "embedding/model.safetensors"
    if failure == "missing":
        file.unlink()
    elif failure == "corrupt":
        file.write_bytes(b"wrong")
    elif failure == "unexpected":
        file.with_name("pytorch_model.bin").touch()
    else:
        directory = bundle / "tokenizer"
        (directory / assets.TOKENIZER_FILENAME).unlink()
        directory.rmdir()
    with pytest.raises(ValueError, match="asset|bundle"):
        provisioning.verify_bundle(source_bundle)


@pytest.mark.parametrize("mode,tag,expected", [
    (stat.S_IFREG, None, False),
    (stat.S_IFLNK, None, True),
    (stat.S_IFDIR, 0xA0000003, True),
])
def test_link_detection_uses_lstat_without_newer_pathlib_methods(mode, tag, expected):
    path = SimpleNamespace(lstat=lambda: SimpleNamespace(st_mode=mode, st_reparse_tag=tag))
    assert assets.is_link(path) is expected


def test_verify_rejects_bundle_symlink(tmp_path, source_bundle):
    target = tmp_path / "target"
    target.mkdir()
    try:
        (target / assets.BUNDLE_NAME).symlink_to(source_bundle / assets.BUNDLE_NAME, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Directory symlinks unavailable")
    with pytest.raises(ValueError, match="invalid model asset directory"):
        provisioning.verify_bundle(target)


@pytest.mark.parametrize("failure", ["download", "publish"])
def test_failure_does_not_publish_or_leave_staging(tmp_path, source_bundle, monkeypatch, failure):
    target = tmp_path / "target"
    target.mkdir()

    def interrupted(url, destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"partial")
        raise OSError("interrupted")

    def cannot_publish(self, destination):
        raise OSError("interrupted")

    with pytest.raises(OSError, match="interrupted"):
        if failure == "download":
            monkeypatch.setattr(provisioning, "_download", interrupted)
            provisioning.prepare(target, download=True)
        else:
            monkeypatch.setattr(Path, "rename", cannot_publish)
            provisioning.prepare(target, source=source_bundle)
    assert list(target.iterdir()) == []
    provisioning.verify_bundle(source_bundle)


def test_concurrent_prepare_fails_closed(tmp_path, source_bundle, monkeypatch):
    target = tmp_path / "target"
    target.mkdir()
    populate = provisioning._populate

    def overlapping(bundle, source):
        with pytest.raises(ValueError, match="locked"):
            provisioning.prepare(target, source=source)
        populate(bundle, source)

    monkeypatch.setattr(provisioning, "_populate", overlapping)
    assert provisioning.prepare(target, source=source_bundle) == provisioning.verify_bundle(target)


@pytest.fixture
def embedding_factory(monkeypatch):
    factory = Mock()
    factory.return_value.get_embedding_dimension.return_value = 384
    factory.return_value.encode.return_value.tolist.return_value = [1.0] + [0.0] * 383
    monkeypatch.setattr(embeddings, "SentenceTransformer", factory)
    return factory


@pytest.mark.parametrize(("configured", "explicit", "expected"), [
    (assets.EMBEDDING_ID, None, assets.EMBEDDING_ID),
    ("fixture/configured", None, "fixture/configured"),
    ("fixture/configured", "fixture/explicit", "fixture/explicit"),
])
def test_embedding_host_precedence_and_encoding(monkeypatch, embedding_factory, configured, explicit, expected):
    monkeypatch.setattr(embeddings, "settings", Settings(_env_file=None, embedding_model=configured, model_assets_dir=None))
    service = embeddings.EmbeddingService(explicit)
    embedding_factory.assert_called_once_with(expected)
    assert service.embed_text("example") == [1.0] + [0.0] * 383
    service.model.encode.assert_called_once_with("example", normalize_embeddings=True)


def test_embedding_verified_options_and_conflicts(monkeypatch, embedding_factory, source_bundle):
    monkeypatch.setattr(embeddings, "settings", Settings(
        _env_file=None, embedding_model=assets.EMBEDDING_ID, model_assets_dir=source_bundle,
    ))
    service = embeddings.EmbeddingService()
    embedding_factory.assert_called_once_with(
        str(source_bundle / assets.BUNDLE_NAME / "embedding"), device="cpu",
        local_files_only=True, trust_remote_code=False, token=False, model_kwargs={"use_safetensors": True},
    )
    with pytest.raises(ValueError, match="requires"):
        embeddings.EmbeddingService("fixture/unapproved")
    assert embeddings.EmbeddingService("ignored", model=service.model).model is service.model
    service.model.get_embedding_dimension.return_value = 768
    with pytest.raises(ValueError, match="384 dimensions"):
        embeddings.EmbeddingService(model=service.model)
    assert embedding_factory.call_count == 1


def test_reranker_verified_is_lazy_with_injection(monkeypatch, source_bundle):
    monkeypatch.setattr(rerankers, "settings", Settings(_env_file=None, model_assets_dir=source_bundle))
    factory = Mock()
    factory.return_value.predict.return_value = [0.5, 0.5, 0.8]
    monkeypatch.setattr(rerankers, "CrossEncoder", factory)
    reranker = rerankers.CrossEncoderReranker()
    factory.assert_not_called()
    rows = [{"text": name} for name in ("first", "second", "third")]
    assert [x["text"] for x in reranker.rerank("query", rows)] == ["third", "first", "second"]
    factory.assert_called_once_with(
        str(source_bundle / assets.BUNDLE_NAME / "reranker"), max_length=512, device="cpu",
        local_files_only=True, trust_remote_code=False, token=False, model_kwargs={"use_safetensors": True},
    )
    factory.return_value.predict.assert_called_once_with(
        [("query", name["text"]) for name in rows], batch_size=16, show_progress_bar=False,
    )
    injected = rerankers.CrossEncoderReranker(model_name="ignored", model=reranker.model)
    assert injected._get_model() is reranker.model
    with pytest.raises(ValueError, match="requires"):
        rerankers.CrossEncoderReranker(model_name="fixture/unapproved")._get_model()
    assert factory.call_count == 1


@pytest.mark.parametrize("failure", ["missing", "corrupt", "wrong_encoding"])
def test_tokenizer_has_no_fallback(monkeypatch, source_bundle, failure):
    monkeypatch.setattr("app.chunking.text_chunker.settings", Settings(_env_file=None, model_assets_dir=source_bundle))
    fallback = Mock(side_effect=AssertionError("unexpected tiktoken fallback"))
    monkeypatch.setattr(tiktoken, "get_encoding", fallback)
    tokenizer = source_bundle / assets.BUNDLE_NAME / "tokenizer" / assets.TOKENIZER_FILENAME
    if failure == "missing":
        tokenizer.unlink()
    elif failure == "corrupt":
        tokenizer.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="asset|SHA-256|requires"):
        TextChunker(encoding_name="other" if failure == "wrong_encoding" else "cl100k_base")
    fallback.assert_not_called()


def test_ollama_defaults_and_container_settings(monkeypatch):
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    monkeypatch.setattr(ollama_client, "settings", Settings(_env_file=None))
    host = ollama_client.OllamaClient()
    assert (host.base_url, host.model, host.timeout) == ("http://localhost:11434", "qwen2.5:3b", 120.0)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434/")
    monkeypatch.setenv("OLLAMA_MODEL", "fixture:model")
    monkeypatch.setattr(ollama_client, "settings", Settings(_env_file=None))
    container = ollama_client.OllamaClient()
    assert (container.base_url, container.model) == ("http://host.docker.internal:11434", "fixture:model")


def test_compose_model_preparation_is_opt_in_and_isolated():
    path = Path(__file__).resolve().parents[2] / "compose.app.yml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    services = config["services"]
    prep, api = services["model-prep"], services["api"]
    assert prep["profiles"] == ["model-prep"]
    assert prep["command"] == ["--verify"]
    assert prep["networks"] == ["model-prep"]
    assert "environment" not in prep and "env_file" not in prep
    assert prep["volumes"] == ["model_assets:/home/aura/model-assets"]
    assert "model_assets:/home/aura/model-assets:ro" in api["volumes"]
    assert config["volumes"]["model_assets"] is None
    assert api["environment"]["MODEL_ASSETS_DIR"] == "/home/aura/model-assets"
    assert api["environment"]["HF_HUB_OFFLINE"] == api["environment"]["TRANSFORMERS_OFFLINE"] == "1"
    assert all("model-prep" not in item.get("depends_on", []) for item in services.values())
    assert {name for name, item in services.items() if item.get("ports")} == {"frontend"}


@pytest.mark.real_embedding_model
def test_real_verified_application_models(monkeypatch):
    root = os.environ.get("AURA_TEST_APP_MODEL_ASSETS")
    if not root:
        pytest.skip("Set AURA_TEST_APP_MODEL_ASSETS to a verified application bundle root")
    root = Path(root)
    bundle = provisioning.verify_bundle(root)
    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(bundle / "tokenizer"))
    for module in ("app.embeddings.embedding_service.settings", "app.retrieval.cross_encoder_reranker.settings",
                   "app.chunking.text_chunker.settings"):
        monkeypatch.setattr(module, Settings(_env_file=None, model_assets_dir=root, embedding_model=assets.EMBEDDING_ID))

    def deny_network(*args, **kwargs):
        pytest.fail("Unexpected network operation while loading verified assets")

    monkeypatch.setattr(socket, "getaddrinfo", deny_network)
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket.socket, "connect_ex", deny_network)
    vector = embeddings.EmbeddingService().embed_text("Retrieval augmented generation")
    assert len(vector) == 384 and all(math.isfinite(value) for value in vector)
    assert math.sqrt(sum(value * value for value in vector)) == pytest.approx(1.0, abs=1e-6)
    results = rerankers.CrossEncoderReranker().rerank("vector search", [
        {"text": "Vector search ranks semantic neighbors."}, {"text": "Tea is an infusion."},
    ])
    assert "semantic" in results[0]["text"] and all(math.isfinite(item["score"]) for item in results)
    offline = TextChunker().encoding
    reference = tiktoken.get_encoding("cl100k_base")
    for text in ("hello world", "naïve 123 4567\n", "世界 🌍", "first\n\n second"):
        assert offline.encode(text) == reference.encode(text)
    assert offline.encode("<|endoftext|>", allowed_special="all") == [100257]
    with pytest.raises(ValueError):
        offline.encode("<|endoftext|>")
