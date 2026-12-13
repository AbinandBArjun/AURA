import hashlib
import re
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

UPLOAD_DIR = (
    Path(__file__).resolve().parents[1]
    / "storage"
    / "uploads"
)

MAX_FILE_SIZE = 20 * 1024 * 1024  # 20 MB


def calculate_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def new_storage_key() -> str:
    return f"{uuid4().hex}.pdf"


def publish_pdf(storage_key: str, content: bytes) -> None:
    """Publish validated bytes from an exclusive temporary file on the same volume."""
    destination = UPLOAD_DIR / storage_key
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=UPLOAD_DIR, suffix=".upload", delete=False) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
        temporary_path.replace(destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


class UnsafeStorageKeyError(ValueError):
    pass


def validate_pdf_path(storage_key: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}\.pdf", storage_key):
        raise UnsafeStorageKeyError("Invalid storage key.")
    root = UPLOAD_DIR.resolve()
    if root != UPLOAD_DIR.absolute():
        raise UnsafeStorageKeyError("Invalid upload root.")
    path = root / storage_key
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if (
        not stat.S_ISREG(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or path.resolve().parent != root
    ):
        raise UnsafeStorageKeyError("Invalid storage path.")
    return path


def delete_pdf(storage_key: str) -> None:
    path = validate_pdf_path(storage_key)
    path.unlink(missing_ok=True)
