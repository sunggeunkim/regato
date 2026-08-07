"""Tests for the StorageBackend protocol and its adapters.

The protocol has five methods (upload, download, delete, delete_prefix, stream).
The LocalStorageBackend is no-op for the first four and returns None from
stream() so route handlers fall through to serving the local file. The
S3StorageBackend wraps boto3 and is exercised via moto.
"""
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from app.config import settings


TEST_BUCKET = "test-backend-bucket"


@pytest.fixture
def s3_backend(monkeypatch):
    """Spin up an in-process S3 mock, point settings at it, yield a fresh
    S3StorageBackend wired against the mock plus a `seed(key, body)` helper
    for putting objects directly into the bucket inside a test."""
    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(settings, "s3_bucket", TEST_BUCKET)
    monkeypatch.setattr(settings, "s3_region", "us-east-1")
    monkeypatch.setattr(settings, "s3_access_key", "test-access")
    monkeypatch.setattr(settings, "s3_secret_key", "test-secret")
    monkeypatch.setattr(settings, "s3_endpoint_url", "")

    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=TEST_BUCKET)

        from app.services.storage import S3StorageBackend
        backend = S3StorageBackend()

        def seed(key: str, body: bytes) -> None:
            client.put_object(Bucket=TEST_BUCKET, Key=key, Body=body)

        def read(key: str) -> bytes:
            return client.get_object(Bucket=TEST_BUCKET, Key=key)["Body"].read()

        def exists(key: str) -> bool:
            try:
                client.head_object(Bucket=TEST_BUCKET, Key=key)
                return True
            except Exception:
                return False

        yield backend, seed, read, exists


def test_local_backend_stream_returns_none_for_route_fallthrough():
    """Routes call stream() and fall through to serving the local file when it
    returns None. LocalStorageBackend is the source of that behaviour in local
    mode."""
    from app.services.storage import LocalStorageBackend

    backend = LocalStorageBackend()

    assert backend.stream("jobs/abc/source.mp4") is None
    assert backend.stream("jobs/abc/source.mp4", range_header="bytes=0-100") is None


def test_local_backend_mutations_are_noops(tmp_path):
    """In local mode, upload/download/delete/delete_prefix are no-ops because
    the file already lives at its canonical local path. The methods must accept
    the same arguments as the S3 adapter without raising — that's the protocol."""
    from app.services.storage import LocalStorageBackend

    backend = LocalStorageBackend()
    src = tmp_path / "video.mp4"
    src.write_bytes(b"some bytes")
    dest = tmp_path / "elsewhere" / "video.mp4"

    backend.upload(src, "jobs/abc/source.mp4")
    backend.download("jobs/abc/source.mp4", dest)
    backend.delete("jobs/abc/source.mp4")
    backend.delete_prefix("jobs/abc/")

    # The source file the caller put there is untouched.
    assert src.read_bytes() == b"some bytes"
    # The "remote" download didn't materialise anything locally.
    assert not dest.exists()


def test_s3_backend_upload_puts_bytes_at_key(s3_backend, tmp_path):
    backend, _seed, read, exists = s3_backend
    src = tmp_path / "video.mp4"
    src.write_bytes(b"video bytes here")

    backend.upload(src, "jobs/abc/source.mp4")

    assert exists("jobs/abc/source.mp4")
    assert read("jobs/abc/source.mp4") == b"video bytes here"


def test_s3_backend_download_writes_bytes_and_creates_parent_dirs(s3_backend, tmp_path):
    backend, seed, _read, _exists = s3_backend
    seed("jobs/abc/source.mp4", b"downloaded video bytes")
    dest = tmp_path / "nested" / "deeper" / "source.mp4"

    backend.download("jobs/abc/source.mp4", dest)

    assert dest.exists()
    assert dest.read_bytes() == b"downloaded video bytes"


def test_s3_backend_download_is_idempotent_when_local_file_exists(s3_backend, tmp_path):
    """download() skips when the local file already exists. This matches today's
    r2_download_if_missing semantic so call sites don't need to check."""
    backend, seed, _read, _exists = s3_backend
    seed("jobs/abc/source.mp4", b"remote bytes that should NOT overwrite")
    dest = tmp_path / "source.mp4"
    dest.write_bytes(b"already-local bytes")

    backend.download("jobs/abc/source.mp4", dest)

    assert dest.read_bytes() == b"already-local bytes"


def test_s3_backend_download_silently_skips_missing_key(s3_backend, tmp_path):
    """If the key isn't in the bucket, download() must not raise and must not
    create the local file. Pipeline stages depend on this to handle 'remote
    might not have the file yet' gracefully."""
    backend, _seed, _read, _exists = s3_backend
    dest = tmp_path / "source.mp4"

    backend.download("jobs/abc/missing.mp4", dest)

    assert not dest.exists()


def test_s3_backend_delete_removes_the_key(s3_backend):
    backend, seed, _read, exists = s3_backend
    seed("jobs/abc/source.mp4", b"bytes")
    assert exists("jobs/abc/source.mp4")

    backend.delete("jobs/abc/source.mp4")

    assert not exists("jobs/abc/source.mp4")


def test_s3_backend_delete_prefix_removes_everything_under_prefix(s3_backend):
    backend, seed, _read, exists = s3_backend
    seed("jobs/abc/source.mp4", b"a")
    seed("jobs/abc/transcript.json", b"b")
    seed("jobs/abc/clips/clip_001.mp4", b"c")
    seed("jobs/other/source.mp4", b"d")  # sibling, must NOT be deleted

    backend.delete_prefix("jobs/abc/")

    assert not exists("jobs/abc/source.mp4")
    assert not exists("jobs/abc/transcript.json")
    assert not exists("jobs/abc/clips/clip_001.mp4")
    assert exists("jobs/other/source.mp4")


async def _read_body(response) -> bytes:
    chunks = []
    async for chunk in response.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    return b"".join(chunks)


@pytest.mark.asyncio
async def test_s3_backend_stream_full_object_returns_200(s3_backend):
    backend, seed, _read, _exists = s3_backend
    seed("clips/full.mp4", b"hello world video bytes")

    response = backend.stream("clips/full.mp4")

    assert response is not None
    assert response.status_code == 200
    assert await _read_body(response) == b"hello world video bytes"


@pytest.mark.asyncio
async def test_s3_backend_stream_range_returns_206_with_correct_slice(s3_backend):
    backend, seed, _read, _exists = s3_backend
    body = b"0123456789abcdefghij"  # 20 bytes
    seed("clips/range.mp4", body)

    response = backend.stream("clips/range.mp4", "bytes=10-19")

    assert response is not None
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 10-19/20"
    assert response.headers["content-length"] == "10"
    assert await _read_body(response) == b"abcdefghij"


@pytest.mark.asyncio
async def test_s3_backend_stream_pulls_large_chunks(s3_backend, monkeypatch):
    """Video playback throughput is bounded by per-chunk overhead, not bandwidth.

    botocore's iter_chunks() defaults to 1 KiB, which turns a 200 MB video into
    ~200k reads, ASGI messages, and downstream writes (nginx runs with
    proxy_buffering off for SSE, so nothing coalesces them). Pin the chunk size
    so a default can't creep back in.
    """
    from app.services import storage

    backend, seed, _read, _exists = s3_backend
    seed("clips/chunky.mp4", b"video-bytes")

    captured = []
    real_get_object = backend.client.get_object

    def spy_get_object(**kwargs):
        resp = real_get_object(**kwargs)
        body = resp["Body"]
        real_iter_chunks = body.iter_chunks

        def spy_iter_chunks(chunk_size=1024):
            captured.append(chunk_size)
            return real_iter_chunks(chunk_size)

        body.iter_chunks = spy_iter_chunks
        return resp

    monkeypatch.setattr(backend.client, "get_object", spy_get_object)

    response = backend.stream("clips/chunky.mp4")
    assert await _read_body(response) == b"video-bytes"

    assert captured == [storage.STREAM_CHUNK_SIZE]
    assert storage.STREAM_CHUNK_SIZE >= 256 * 1024


def test_s3_backend_stream_missing_key_returns_none(s3_backend):
    backend, _seed, _read, _exists = s3_backend

    assert backend.stream("does/not/exist.mp4") is None


def test_s3_backend_stream_invalid_range_returns_416(s3_backend):
    backend, seed, _read, _exists = s3_backend
    seed("clips/short.mp4", b"only-10-by")  # 10 bytes

    response = backend.stream("clips/short.mp4", "bytes=100-200")

    assert response is not None
    assert response.status_code == 416


@pytest.mark.asyncio
async def test_s3_backend_stream_open_ended_range_returns_206_to_end(s3_backend):
    """`bytes=10-` (open-ended) must return 206 from offset to end-of-file.
    Browser video players issue this shape when scrubbing."""
    backend, seed, _read, _exists = s3_backend
    body = b"0123456789abcdefghij"  # 20 bytes
    seed("clips/openrange.mp4", body)

    response = backend.stream("clips/openrange.mp4", "bytes=10-")

    assert response is not None
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 10-19/20"
    assert response.headers["content-length"] == "10"
    assert await _read_body(response) == b"abcdefghij"


@pytest.mark.asyncio
async def test_s3_backend_stream_forwards_caching_headers(s3_backend):
    backend, seed, _read, _exists = s3_backend
    seed("clips/cached.mp4", b"some bytes")

    response = backend.stream("clips/cached.mp4")

    assert response is not None
    assert response.headers.get("etag"), "ETag must be forwarded so browsers can revalidate"
    assert response.headers.get("last-modified"), "Last-Modified must be forwarded for heuristic caching"
    assert response.headers.get("accept-ranges") == "bytes"
    assert "max-age" in response.headers.get("cache-control", "")


@pytest.mark.asyncio
async def test_s3_backend_stream_forwards_content_type(s3_backend):
    backend, _seed, _read, _exists = s3_backend
    # Put directly with a ContentType the moto seed helper doesn't support.
    boto3.client("s3", region_name="us-east-1").put_object(
        Bucket=TEST_BUCKET,
        Key="clips/typed.mp4",
        Body=b"fake mp4",
        ContentType="video/mp4",
    )

    response = backend.stream("clips/typed.mp4")

    assert response is not None
    assert response.media_type == "video/mp4"


def test_s3_backend_upload_records_the_content_type(s3_backend, tmp_path):
    """boto3 sends no ContentType unless asked, so an upload that stays quiet
    leaves every video in the bucket labelled as an anonymous pile of bytes and
    a browser is handed that label when it asks for the file back."""
    backend, _seed, _read, _exists = s3_backend
    src = tmp_path / "video.mp4"
    src.write_bytes(b"video bytes here")

    backend.upload(src, "jobs/abc/clips/c1_preview.mp4")

    head = boto3.client("s3", region_name="us-east-1").head_object(
        Bucket=TEST_BUCKET, Key="jobs/abc/clips/c1_preview.mp4"
    )
    assert head["ContentType"] == "video/mp4"


@pytest.mark.asyncio
async def test_s3_backend_stream_names_the_type_for_untyped_objects(s3_backend):
    """Objects stored before uploads recorded a type are still in the bucket
    under S3's anonymous default. Re-uploading them is not worth it, so a type
    that generic is treated as no answer and the key is asked instead."""
    backend, _seed, _read, _exists = s3_backend
    boto3.client("s3", region_name="us-east-1").put_object(
        Bucket=TEST_BUCKET,
        Key="clips/legacy_preview.mp4",
        Body=b"fake mp4",
        ContentType="binary/octet-stream",
    )

    response = backend.stream("clips/legacy_preview.mp4")

    assert response is not None
    assert response.media_type == "video/mp4"


def test_content_type_for_refuses_types_a_browser_executes(tmp_path):
    """The keys for project overlays, watermarks and audio embed a user-chosen
    filename, and these objects are served on the app's own origin. A type a
    browser executes script from (text/html, image/svg+xml) would turn an
    upload named x.html into a page running in another user's session, so only
    passive media is ever named - anything else is the anonymous default,
    which a browser downloads rather than renders."""
    from app.services.storage import content_type_for

    assert content_type_for("jobs/abc/clips/c1_preview.mp4") == "video/mp4"
    assert content_type_for("projects/p1/audio/uuid_song.mp3") == "audio/mpeg"
    assert content_type_for("projects/p1/watermarks/uuid_logo.png") == "image/png"
    assert content_type_for("projects/p1/overlays/uuid_x.html") == "binary/octet-stream"
    assert content_type_for("projects/p1/overlays/uuid_x.svg") == "binary/octet-stream"
    assert content_type_for("projects/p1/overlays/uuid_x.js") == "binary/octet-stream"


def test_s3_backend_upload_never_records_an_active_type(s3_backend, tmp_path):
    backend, _seed, _read, _exists = s3_backend
    src = tmp_path / "x.html"
    src.write_bytes(b"<script>alert(1)</script>")

    backend.upload(src, "projects/p1/overlays/uuid_x.html")

    head = boto3.client("s3", region_name="us-east-1").head_object(
        Bucket=TEST_BUCKET, Key="projects/p1/overlays/uuid_x.html"
    )
    assert head["ContentType"] == "binary/octet-stream"


@pytest.mark.asyncio
async def test_s3_backend_stream_never_serves_an_active_stored_type(s3_backend):
    """Even an object that reached the bucket already labelled text/html - by
    an older upload path, or any tool writing to the bucket directly - must
    not be served inline under that label."""
    backend, _seed, _read, _exists = s3_backend
    boto3.client("s3", region_name="us-east-1").put_object(
        Bucket=TEST_BUCKET,
        Key="projects/p1/overlays/uuid_x.html",
        Body=b"<script>alert(1)</script>",
        ContentType="text/html",
    )

    response = backend.stream("projects/p1/overlays/uuid_x.html")

    assert response is not None
    assert response.media_type == "binary/octet-stream"


def test_s3_backend_stream_swallows_unexpected_errors(s3_backend, monkeypatch):
    """On any S3 client error other than NoSuchKey/InvalidRange, stream()
    returns None so routes degrade gracefully rather than 500."""
    from botocore.exceptions import ClientError

    backend, _seed, _read, _exists = s3_backend

    def boom(**_kwargs):
        raise ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "nope"}}, "GetObject"
        )

    monkeypatch.setattr(backend.client, "get_object", boom)

    assert backend.stream("anything.mp4") is None


def test_get_storage_backend_returns_local_in_local_mode(monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "local")
    from app.services.storage import get_storage_backend, LocalStorageBackend

    assert isinstance(get_storage_backend(), LocalStorageBackend)


def test_get_storage_backend_returns_s3_in_s3_mode(monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(settings, "s3_bucket", TEST_BUCKET)
    monkeypatch.setattr(settings, "s3_region", "us-east-1")
    monkeypatch.setattr(settings, "s3_access_key", "test-access")
    monkeypatch.setattr(settings, "s3_secret_key", "test-secret")
    monkeypatch.setattr(settings, "s3_endpoint_url", "")
    from app.services.storage import get_storage_backend, S3StorageBackend

    with mock_aws():
        assert isinstance(get_storage_backend(), S3StorageBackend)


def test_get_storage_backend_caches_singleton(monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "local")
    from app.services.storage import get_storage_backend

    first = get_storage_backend()
    second = get_storage_backend()

    assert first is second


# ---------------------------------------------------------------------------
# Shared contract for remote-semantics adapters (S3 + Fake).
#
# Local backend is deliberately no-op so it has its own dedicated tests above
# rather than sharing this contract.
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_backend():
    from app.services.storage import FakeStorageBackend
    yield FakeStorageBackend()


@pytest.fixture(params=["s3", "fake"])
def remote_backend(request, s3_backend, fake_backend):
    """Parametrise over S3StorageBackend (moto-backed) and FakeStorageBackend
    so they provably honour the same observable contract."""
    if request.param == "s3":
        backend, _seed, _read, _exists = s3_backend
        return backend
    return fake_backend


def test_remote_backend_upload_then_download_round_trips(remote_backend, tmp_path):
    src = tmp_path / "src.mp4"
    src.write_bytes(b"original bytes")
    dest = tmp_path / "elsewhere" / "dest.mp4"

    remote_backend.upload(src, "jobs/abc/source.mp4")
    remote_backend.download("jobs/abc/source.mp4", dest)

    assert dest.read_bytes() == b"original bytes"


def test_remote_backend_download_is_idempotent(remote_backend, tmp_path):
    src = tmp_path / "src.mp4"
    src.write_bytes(b"remote bytes")
    dest = tmp_path / "dest.mp4"
    dest.write_bytes(b"already-local")

    remote_backend.upload(src, "jobs/abc/source.mp4")
    remote_backend.download("jobs/abc/source.mp4", dest)

    assert dest.read_bytes() == b"already-local"


def test_remote_backend_delete_removes_the_key(remote_backend, tmp_path):
    src = tmp_path / "src.mp4"
    src.write_bytes(b"bytes")
    dest = tmp_path / "dest.mp4"

    remote_backend.upload(src, "jobs/abc/source.mp4")
    remote_backend.delete("jobs/abc/source.mp4")
    remote_backend.download("jobs/abc/source.mp4", dest)

    assert not dest.exists()


def test_remote_backend_delete_prefix_removes_subtree(remote_backend, tmp_path):
    a = tmp_path / "a"
    a.write_bytes(b"a")
    b = tmp_path / "b"
    b.write_bytes(b"b")
    sibling = tmp_path / "c"
    sibling.write_bytes(b"c")

    remote_backend.upload(a, "jobs/abc/source.mp4")
    remote_backend.upload(b, "jobs/abc/clips/clip_1.mp4")
    remote_backend.upload(sibling, "jobs/other/source.mp4")

    remote_backend.delete_prefix("jobs/abc/")

    out = tmp_path / "out"
    remote_backend.download("jobs/abc/source.mp4", out / "a")
    remote_backend.download("jobs/abc/clips/clip_1.mp4", out / "b")
    remote_backend.download("jobs/other/source.mp4", out / "c")

    assert not (out / "a").exists()
    assert not (out / "b").exists()
    assert (out / "c").read_bytes() == b"c"


@pytest.mark.asyncio
async def test_remote_backend_stream_returns_object(remote_backend, tmp_path):
    src = tmp_path / "src.mp4"
    src.write_bytes(b"streamable bytes")
    remote_backend.upload(src, "clips/streamable.mp4")

    response = remote_backend.stream("clips/streamable.mp4")

    assert response is not None
    assert response.status_code == 200
    assert await _read_body(response) == b"streamable bytes"


def test_remote_backend_stream_emits_shared_response_shape(remote_backend, tmp_path):
    """Both remote adapters must emit the headers route handlers rely on:
    accept-ranges (so browsers know they can issue Range requests) and a
    bounded cache-control max-age (so a same-name re-export becomes visible
    in bounded time). If the test double diverges from real-S3 shape, a
    header bug can slip through tests."""
    src = tmp_path / "src.mp4"
    src.write_bytes(b"some bytes")
    remote_backend.upload(src, "clips/shape.mp4")

    response = remote_backend.stream("clips/shape.mp4")

    assert response is not None
    assert response.headers.get("accept-ranges") == "bytes"
    assert "max-age" in response.headers.get("cache-control", "")
    assert response.headers.get("x-content-type-options") == "nosniff"


def test_remote_backend_stream_206_emits_content_range_header(remote_backend, tmp_path):
    """When a Range request hits, both adapters must emit a content-range
    header in the standard `bytes start-end/total` shape. Browsers need this
    to know where in the file the chunk lives."""
    body = b"0123456789abcdefghij"  # 20 bytes
    src = tmp_path / "src.mp4"
    src.write_bytes(body)
    remote_backend.upload(src, "clips/ranged.mp4")

    response = remote_backend.stream("clips/ranged.mp4", "bytes=10-19")

    assert response is not None
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 10-19/20"
    assert response.headers["content-length"] == "10"
    assert response.headers.get("accept-ranges") == "bytes"


def test_remote_backend_stream_missing_key_returns_none(remote_backend):
    assert remote_backend.stream("does/not/exist.mp4") is None
