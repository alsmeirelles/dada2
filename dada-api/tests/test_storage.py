"""Storage adapter and path-safety unit tests, independent of HTTP."""

import hashlib

import pytest
from PIL import Image

from dada_api.core.config import Settings, get_settings
from dada_api.core.errors import ApiError
from dada_api.models.upload import UploadItem, UploadSession
from dada_api.services import storage
from dada_api.services.ingestion import normalize_relative_path, verify_and_promote


@pytest.mark.parametrize(
    "raw",
    [
        "/etc/passwd",
        "../secret.png",
        "a/../../b.png",
        "C:/windows/system32.png",
        "",
        "   ",
        "a//b.png",
        "bad\x00name.png",
        "line\nbreak.png",
    ],
)
def test_unsafe_relative_paths_are_refused(raw: str) -> None:
    assert normalize_relative_path(raw) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("camera-a/day-01/frame.png", "camera-a/day-01/frame.png"),
        ("camera-a\\day-01\\frame.png", "camera-a/day-01/frame.png"),
        ("  spaced/frame.png  ", "spaced/frame.png"),
    ],
)
def test_safe_relative_paths_are_normalised(raw: str, expected: str) -> None:
    assert normalize_relative_path(raw) == expected


def test_unicode_spellings_of_one_name_collapse_to_one_path() -> None:
    decomposed = "cafe\u0301/one.png"
    composed = "caf\u00e9/one.png"
    assert normalize_relative_path(decomposed) == normalize_relative_path(composed)


def test_media_storage_key_fans_out_by_digest() -> None:
    digest = "ab" + "c" * 62
    key = storage.media_storage_key("project-1", digest)
    assert key == f"project-1/ab/cc/{digest}"


def test_storage_paths_cannot_escape_their_root() -> None:
    root = get_settings().upload_parts_root
    with pytest.raises(ValueError, match="escapes its configured root"):
        storage._resolve_within(root, "..", "..", "escaped")


def test_configured_roots_are_absolute_and_distinct() -> None:
    settings = get_settings()
    assert settings.media_root.is_absolute()
    assert settings.upload_parts_root.is_absolute()
    assert settings.media_root != settings.upload_parts_root


def test_verification_recovers_promoted_file_after_interruption() -> None:
    upload = UploadSession(id="interrupted-upload", project_id="interrupted-project")
    item = UploadItem(id="image", client_file_id="f1", media_type="image/png")
    source = storage.part_path(upload.id, item.id)
    source.parent.mkdir(parents=True)
    Image.new("RGB", (8, 6)).save(source, format="PNG")
    data = source.read_bytes()
    item.size_bytes = len(data)
    item.sha256 = hashlib.sha256(data).hexdigest()
    key = storage.media_storage_key(upload.project_id, item.sha256)

    assert verify_and_promote(upload, item, key) == (8, 6)
    assert source.exists()
    # Old interrupted sessions may have moved the file before committing.
    source.unlink()
    assert verify_and_promote(upload, item, key) == (8, 6)

    storage.media_path(key).write_bytes(bytes(len(data)))
    with pytest.raises(ApiError) as error:
        verify_and_promote(upload, item, key)
    assert error.value.code == "checksum_mismatch"


def test_storage_roots_exported_by_make_ignore_dotenv_quotes(tmp_path) -> None:
    media_root = tmp_path / "media"
    parts_root = tmp_path / "parts"

    settings = Settings(
        _env_file=None,
        media_root=f'"{media_root}"',
        upload_parts_root=f'"{parts_root}"',
    )

    assert settings.media_root == media_root
    assert settings.upload_parts_root == parts_root
    assert '"' not in str(settings.media_root)
