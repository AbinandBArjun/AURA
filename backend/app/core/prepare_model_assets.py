"""Explicitly provision or verify the approved application model bundle."""

import argparse
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote
from urllib.request import urlopen

from app.core.model_assets import (
    BUNDLE_NAME, TOKENIZER_FILES, TOKENIZER_URL,
    bundle_path, is_link, load_manifest, require_bundle, require_directory, verify_files,
)


def _verify_assets(bundle: Path) -> None:
    for kind in ("embedding", "reranker"):
        verify_files(bundle / kind, load_manifest(kind).files)
    verify_files(bundle / "tokenizer", TOKENIZER_FILES)


def verify_bundle(root: Path) -> Path:
    bundle = bundle_path(root)
    _verify_assets(bundle)
    return bundle


def _download(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(url, timeout=30) as source, destination.open("xb") as target:
        remaining = 100 * 1024 * 1024  # Both pinned weight files are below 100 MiB.
        while block := source.read(1024 * 1024):
            remaining -= len(block)
            if remaining < 0:
                raise ValueError("Approved model asset exceeds the download limit")
            target.write(block)


def _populate(bundle: Path, source: Path | None) -> None:
    if source is not None:
        source = verify_bundle(source)
    for kind in ("embedding", "reranker", "tokenizer"):
        spec = load_manifest(kind) if kind != "tokenizer" else None
        files = spec.files if spec else TOKENIZER_FILES
        for name in files:
            path = bundle / kind / name
            if source is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                copyfile(source / kind / name, path)
            else:
                url = (f"https://huggingface.co/{spec.repo_id}/resolve/{spec.revision}/{quote(name)}"
                       if spec else TOKENIZER_URL)
                _download(url, path)


def prepare(root: Path, *, source: Path | None = None, download: bool = False) -> Path:
    if (source is not None) == download:
        raise ValueError("Choose exactly one approved asset source or explicit download")
    require_directory(root)
    destination = root / BUNDLE_NAME
    if destination.exists() or is_link(destination):
        return verify_bundle(root)

    # The project volume has one cooperating writer. An interrupted writer's
    # lock is retained until an operator confirms that work has stopped.
    lock = root / ".prepare.lock"
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise ValueError("Model preparation is locked; check for an active or interrupted writer") from exc
    try:
        if destination.exists() or is_link(destination):
            return verify_bundle(root)
        with TemporaryDirectory(prefix=".model-", dir=root) as temporary:
            staged = Path(temporary)
            _populate(staged, source)
            require_bundle(staged)
            _verify_assets(staged)
            staged.rename(destination)
        return destination
    finally:
        lock.rmdir()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Existing writable model volume root")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--source", type=Path, help="Root of a previously verified bundle")
    mode.add_argument("--download", action="store_true", help="Allow downloads of the approved public files")
    args = parser.parse_args(argv)
    try:
        if args.verify:
            verify_bundle(args.root)
        else:
            prepare(args.root, source=args.source, download=args.download)
    except (OSError, ValueError) as exc:
        print(f"Model assets unavailable: {exc}", file=sys.stderr)
        return 1
    print("Verified approved embedding, reranker and tokenizer assets")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
