"""Verify the application's approved local retrieval and tokenizer files."""

from dataclasses import dataclass
from hashlib import file_digest, sha1, sha256
import json
from pathlib import Path, PurePosixPath
import re
import stat


EMBEDDING_ID = "sentence-transformers/all-MiniLM-L6-v2"
RERANKER_ID = "cross-encoder/ms-marco-MiniLM-L-6-v2"
BUNDLE_NAME = "verified-v1"
TOKENIZER_URL = "https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken"
# tiktoken's cache key is SHA-1 of the URL. Integrity uses its upstream SHA-256.
TOKENIZER_FILENAME = sha1(TOKENIZER_URL.encode()).hexdigest()
TOKENIZER_SHA256 = "223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7"
TOKENIZER_FILES = {TOKENIZER_FILENAME: TOKENIZER_SHA256}
# Windows mount-point reparse tag. Linux's stat module omits this constant.
_WINDOWS_MOUNT_POINT = 0xA0000003


@dataclass(frozen=True)
class ModelSpec:
    repo_id: str
    revision: str
    files: dict[str, str]


# Canonical JSON digests from the approved portable benchmark identities.
_MANIFESTS = {
    "embedding": (
        "tests/embedding_model_manifest.json",
        EMBEDDING_ID,
        "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
        "a99f026a4d5eedc4c20f5b1b0a302060d7f83b0cdfc66f4e0883c8cb5a9f071b",
    ),
    "reranker": (
        "evaluation/portable_benchmark/reranker_manifest.json",
        RERANKER_ID,
        "233902d25c440f23af6f7d6e94d2946bac0bee0a",
        "39e01cfe3dd53ac822b09714817c2584c3d3f052a4a618849828924a82c8848e",
    ),
}


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate manifest key: {key}")
        result[key] = value
    return result


def load_manifest(kind: str) -> ModelSpec:
    relative, expected_id, expected_revision, expected_digest = _MANIFESTS[kind]
    backend = Path(__file__).resolve().parents[2]
    packaged = backend / "model-manifests"
    path = packaged / Path(relative).name if packaged.is_dir() else backend / relative
    manifest = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_pairs)
    if (not isinstance(manifest, dict) or manifest.get("repo_id") != expected_id
            or manifest.get("revision") != expected_revision):
        raise ValueError(f"Unapproved {kind} model identity or revision")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError(f"Missing required {kind} asset inventory")
    for name, digest in files.items():
        parts = PurePosixPath(name)
        if (not parts.parts or parts.is_absolute() or parts.as_posix() != name
                or ".." in parts.parts or "\\" in name or ":" in name or ".cache" in parts.parts):
            raise ValueError(f"Unsafe {kind} asset path: {name!r}")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"Invalid {kind} asset checksum")
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    if sha256(canonical).hexdigest() != expected_digest:
        raise ValueError(f"Unapproved {kind} manifest digest")
    return ModelSpec(expected_id, expected_revision, files)


def is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return (stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_reparse_tag", None) == _WINDOWS_MOUNT_POINT)


def require_directory(path: Path) -> None:
    if is_link(path) or not path.is_dir():
        raise ValueError(f"Missing or invalid model asset directory: {path}")


def verify_files(directory: Path, files: dict[str, str]) -> None:
    folders = {parent for name in files for parent in PurePosixPath(name).parents}
    allowed = set(files) | {folder.as_posix() for folder in folders}
    for folder in sorted(folders, key=lambda path: (len(path.parts), path.as_posix())):
        local = directory / folder
        require_directory(local)
        for entry in local.iterdir():
            if entry.relative_to(directory).as_posix() not in allowed:
                raise ValueError(f"Unexpected model asset: {entry}")
    for name, digest in files.items():
        path = directory / name
        if is_link(path) or not path.is_file():
            raise ValueError(f"Missing or invalid model asset: {path}")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Model asset SHA-256 mismatch: {path}")


def require_bundle(bundle: Path) -> None:
    require_directory(bundle)
    if {item.name for item in bundle.iterdir()} != {"embedding", "reranker", "tokenizer"}:
        raise ValueError(f"Incomplete or unexpected verified model bundle: {bundle}")


def bundle_path(root: Path) -> Path:
    require_directory(root)
    bundle = root / BUNDLE_NAME
    require_bundle(bundle)
    return bundle


def verified_model(root: Path, kind: str, name: str) -> Path:
    spec = load_manifest(kind)
    if name != spec.repo_id:
        raise ValueError(f"Verified-local {kind} requires {spec.repo_id}, received {name!r}")
    directory = bundle_path(root) / kind
    verify_files(directory, spec.files)
    return directory.resolve(strict=True)
