import hashlib
import json
import subprocess
from pathlib import Path

import pytest

import lock_linux_cpu as generator


APPROVED_BYTES = b"previous approved lock\n"
INTENDED_TEXT = "# Résolved Linux wheels\npackage==1.0 --hash=sha256:1234\n"
TORCH_URL = "https://download-r2.pytorch.org/whl/cpu/torch-fixture.whl"
PYPI_URL = "https://files.pythonhosted.org/zeta-1.0-py3-none-any.whl"
WHEEL_BYTES = b"fixture wheel bytes"
WHEEL_HASH = hashlib.sha256(WHEEL_BYTES).hexdigest()


@pytest.mark.parametrize("existing", [True, False], ids=["replacement", "initial"])
def test_publish_complete_lock(tmp_path, existing):
    lock = tmp_path / "requirements.linux-cpu.lock"
    if existing:
        lock.write_bytes(APPROVED_BYTES)

    generator.publish_lock(lock, INTENDED_TEXT)

    assert lock.read_bytes() == INTENDED_TEXT.encode("utf-8")
    assert list(tmp_path.iterdir()) == [lock]


@pytest.fixture
def disposable_generator(tmp_path, monkeypatch):
    lock = tmp_path / "requirements.linux-cpu.lock"
    lock.write_bytes(APPROVED_BYTES)
    (tmp_path / "requirements.runtime.in").write_text(
        f"zeta==1.0\ntorch @ {TORCH_URL}#sha256={WHEEL_HASH}\n", encoding="utf-8"
    )
    monkeypatch.setattr(generator, "ROOT", tmp_path)

    def resolve(args, **kwargs):
        resolution = Path(args[args.index("--output-file") + 1])
        assert resolution.read_bytes() == APPROVED_BYTES
        assert args[-2:] == ["--upgrade-package", "zeta"]
        resolution.write_text(
            f"zeta==1.0 --hash=sha256:{WHEEL_HASH}\n"
            f"torch @ {TORCH_URL} --hash=sha256:{WHEEL_HASH}\n",
            encoding="utf-8",
        )

    def fetch(url, *options):
        if not options:
            assert url == "https://pypi.org/pypi/zeta/1.0/json"
            return json.dumps({"urls": [{
                "filename": "zeta-1.0-py3-none-any.whl",
                "digests": {"sha256": WHEEL_HASH},
                "yanked": False,
                "url": PYPI_URL,
            }]}).encode()
        assert url in {PYPI_URL, TORCH_URL} and options[0] == "--output"
        Path(options[1]).write_bytes(WHEEL_BYTES)

    monkeypatch.setattr(generator.subprocess, "run", resolve)
    monkeypatch.setattr(generator, "fetch", fetch)
    return lock


def test_generator_publishes_verified_sorted_lock(disposable_generator):
    generator.generate(["zeta"])

    expected = (
        generator.HEADER
        + f"torch @ {TORCH_URL} --hash=sha256:{WHEEL_HASH}\n"
        + f"zeta==1.0 --hash=sha256:{WHEEL_HASH}\n"
    )
    assert disposable_generator.read_bytes() == expected.encode("utf-8")
    assert not list(disposable_generator.parent.glob("*.tmp"))


@pytest.mark.parametrize("fault", ["resolver", "metadata", "wheel", "download", "checksum"])
def test_generator_keeps_lock_on_prepublication_failure(disposable_generator, monkeypatch, fault):
    fetch = generator.fetch

    def fail_fetch(url, *options):
        if not options:
            if fault == "metadata":
                return b"{malformed"
            if fault == "wheel":
                return b'{"urls": []}'
        elif fault == "download":
            Path(options[1]).write_bytes(b"partial download")
            raise subprocess.CalledProcessError(28, "curl")
        elif fault == "checksum":
            Path(options[1]).write_bytes(b"wrong digest")
            return
        return fetch(url, *options)

    errors = {
        "resolver": (subprocess.CalledProcessError, "uv"),
        "metadata": (json.JSONDecodeError, "Expecting property name"),
        "wheel": (ValueError, "No approved Linux wheel"),
        "download": (subprocess.CalledProcessError, "curl"),
        "checksum": (ValueError, "Wheel checksum mismatch"),
    }
    if fault == "resolver":
        def fail_resolve(*args, **kwargs):
            raise subprocess.CalledProcessError(1, "uv")

        monkeypatch.setattr(generator.subprocess, "run", fail_resolve)
    monkeypatch.setattr(generator, "fetch", fail_fetch)
    error_type, message = errors[fault]

    with pytest.raises(error_type, match=message):
        generator.generate(["zeta"])

    assert disposable_generator.read_bytes() == APPROVED_BYTES
    assert not list(disposable_generator.parent.glob("*.tmp"))


def fail_stream(monkeypatch, phase, error):
    open_temporary = generator.NamedTemporaryFile

    class FaultyStream:
        def __init__(self, *args, **kwargs):
            self.stream = open_temporary(*args, **kwargs)

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __exit__(self, *exc):
            self.stream.__exit__(*exc)
            if phase == "close":
                raise error

        def __getattr__(self, name):
            return getattr(self.stream, name)

        def write(self, content):
            if phase == "write":
                self.stream.write(content[:64])
                raise error
            return self.stream.write(content)

        def flush(self):
            if phase == "flush":
                raise error
            self.stream.flush()

    monkeypatch.setattr(generator, "NamedTemporaryFile", FaultyStream)


def test_generator_partial_write_preserves_previous_bytes(disposable_generator, monkeypatch):
    error = OSError("injected write failure after 64 characters")
    fail_stream(monkeypatch, "write", error)

    with pytest.raises(OSError) as raised:
        generator.generate(["zeta"])

    assert raised.value is error
    assert disposable_generator.read_bytes() == APPROVED_BYTES
    assert not list(disposable_generator.parent.glob("*.tmp"))


@pytest.mark.parametrize("phase", ["flush", "sync", "close"])
def test_publish_failure_before_replace_preserves_lock(tmp_path, monkeypatch, phase):
    lock = tmp_path / "requirements.linux-cpu.lock"
    lock.write_bytes(APPROVED_BYTES)
    error = OSError(f"injected {phase} failure")

    def forbidden_replace(*args):
        pytest.fail("replacement must not run after a pre-replacement error")

    def fail_sync(*args):
        raise error

    monkeypatch.setattr(generator.os, "replace", forbidden_replace)
    if phase == "sync":
        monkeypatch.setattr(generator.os, "fsync", fail_sync)
    else:
        fail_stream(monkeypatch, phase, error)

    with pytest.raises(OSError) as raised:
        generator.publish_lock(lock, INTENDED_TEXT)

    assert raised.value is error
    assert lock.read_bytes() == APPROVED_BYTES
    assert list(tmp_path.iterdir()) == [lock]


def test_failure_without_lock_preserves_unrelated_temp_file(tmp_path, monkeypatch):
    lock = tmp_path / "requirements.linux-cpu.lock"
    unrelated = tmp_path / f".{lock.name}.unrelated.tmp"
    unrelated.write_bytes(b"unrelated data")
    fail_stream(monkeypatch, "write", OSError("injected write failure"))

    with pytest.raises(OSError, match="injected write failure"):
        generator.publish_lock(lock, INTENDED_TEXT)

    assert not lock.exists()
    assert list(tmp_path.iterdir()) == [unrelated]
    assert unrelated.read_bytes() == b"unrelated data"


@pytest.mark.parametrize("cleanup_fails", [False, True], ids=["cleaned", "cleanup-error"])
def test_replace_failure_preserves_original_error(tmp_path, monkeypatch, cleanup_fails):
    lock = tmp_path / "requirements.linux-cpu.lock"
    lock.write_bytes(APPROVED_BYTES)
    error = PermissionError(13, "simulated Windows sharing violation")
    staging_paths = []

    def fail_replace(staging, destination):
        assert staging.parent == lock.parent and destination == lock
        assert staging.read_bytes() == INTENDED_TEXT.encode("utf-8")
        staging_paths.append(staging)
        raise error

    original_unlink = Path.unlink

    def fail_unlink(path, **kwargs):
        if path in staging_paths:
            raise PermissionError("simulated cleanup error")
        return original_unlink(path, **kwargs)

    monkeypatch.setattr(generator.os, "replace", fail_replace)
    if cleanup_fails:
        monkeypatch.setattr(Path, "unlink", fail_unlink)

    with pytest.raises(PermissionError) as raised:
        generator.publish_lock(lock, INTENDED_TEXT)

    assert raised.value is error
    assert lock.read_bytes() == APPROVED_BYTES
    assert len(staging_paths) == 1
    if cleanup_fails:
        assert "simulated cleanup error" in error.__notes__[0]
        assert staging_paths[0].read_bytes() == INTENDED_TEXT.encode("utf-8")
        original_unlink(staging_paths[0])
    assert list(tmp_path.iterdir()) == [lock]
