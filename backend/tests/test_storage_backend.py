"""Tests for the StorageBackend protocol and its adapters.

The protocol has five methods (upload, download, delete, delete_prefix, stream).
The LocalStorageBackend is no-op for the first four and returns None from
stream() so route handlers fall through to serving the local file. The
S3StorageBackend wraps boto3 and is exercised via moto.
"""
import os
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


def _record_requests(backend):
    """Record the HTTP verb of every request the backend's client sends.

    boto3 emits `before-send` with the prepared request, which is the last
    place the count is honest: `download_file` fans one call out into a head
    and then one or more ranged GETs, and nothing above this hook can see that.
    """
    sent: list[str] = []

    def before_send(request, **kwargs):
        sent.append(request.method)
        return None

    backend.client.meta.events.register("before-send.s3", before_send)
    return sent


def test_s3_backend_download_is_one_request(s3_backend, tmp_path):
    """Fetching an object costs one round trip.

    It used to cost three: this adapter's own `head` to find out whether the
    key exists, and then `download_file`, which heads again on its own account
    to learn the size before choosing how many ranged GETs to make. A GET
    answers both questions at once.
    """
    backend, seed, _read, _exists = s3_backend
    seed("jobs/abc/source.mp4", b"x" * 4096)
    sent = _record_requests(backend)

    backend.download("jobs/abc/source.mp4", tmp_path / "source.mp4")

    assert sent == ["GET"]


def test_s3_backend_download_of_missing_key_is_one_request(s3_backend, tmp_path):
    """A key that is not there costs one round trip too, not a head and a get."""
    backend, _seed, _read, _exists = s3_backend
    sent = _record_requests(backend)

    backend.download("jobs/abc/missing.mp4", tmp_path / "source.mp4")

    assert sent == ["GET"]
    assert not (tmp_path / "source.mp4").exists()


def test_s3_backend_download_leaves_nothing_behind_when_the_body_fails(
    s3_backend, tmp_path, monkeypatch
):
    """A transfer that dies midway leaves neither a partial file at the
    destination nor the working file it was being written to, so a later step
    cannot mistake half an object for the whole of one."""
    backend, seed, _read, _exists = s3_backend
    seed("jobs/abc/source.mp4", b"y" * 4096)

    real_get = backend.client.get_object

    def dying_get(**kwargs):
        resp = real_get(**kwargs)

        class DyingBody:
            def iter_chunks(self, size):
                yield b"half"
                raise OSError("connection reset")

            def close(self):
                resp["Body"].close()

        return {**resp, "Body": DyingBody()}

    monkeypatch.setattr(backend.client, "get_object", dying_get)
    dest = tmp_path / "nested" / "source.mp4"

    backend.download("jobs/abc/source.mp4", dest)

    assert not dest.exists()
    assert list(dest.parent.iterdir()) == []


def test_s3_backend_download_replaces_the_destination_atomically(
    s3_backend, tmp_path, monkeypatch
):
    """The destination only ever holds a whole object.

    The body is written under a name of its own and renamed into place, so a
    reader racing the fetch sees either what was there before or all of this,
    never a truncated file - which is the shape of the JSON parse errors two
    concurrent fetches of the same transcript used to produce.
    """
    backend, seed, _read, _exists = s3_backend
    seed("jobs/abc/transcript.json", b"z" * 8192)
    dest = tmp_path / "transcript.json"
    seen: list[int] = []

    real_replace = os.replace

    def watching_replace(src, dst):
        seen.append(dest.stat().st_size if dest.exists() else -1)
        return real_replace(src, dst)

    monkeypatch.setattr("app.services.storage.os.replace", watching_replace)

    backend.download("jobs/abc/transcript.json", dest)

    # The destination did not exist at all until the rename put the whole
    # object there in one step.
    assert seen == [-1]
    assert dest.read_bytes() == b"z" * 8192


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
    # Keep the copy, but ask before every use. A bounded max-age would let a
    # browser go on playing a clip that a re-caption has since rewritten.
    assert response.headers.get("cache-control") == "private, no-cache"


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
    accept-ranges (so browsers know they can issue Range requests), a validator
    and a cache-control that keeps the copy while requiring a revalidation. If
    the test double diverges from real-S3 shape, a header bug can slip through
    tests."""
    src = tmp_path / "src.mp4"
    src.write_bytes(b"some bytes")
    remote_backend.upload(src, "clips/shape.mp4")

    response = remote_backend.stream("clips/shape.mp4")

    assert response is not None
    assert response.headers.get("accept-ranges") == "bytes"
    assert response.headers.get("etag")
    assert response.headers.get("cache-control") == "private, no-cache"


def test_remote_backend_stream_answers_304_for_the_version_the_client_holds(
    remote_backend, tmp_path
):
    """The whole point of sending a validator: offer it back and no bytes move.

    Both adapters must do it, because production runs on the S3 one and every
    route test runs on the fake. Without this the store answers with the whole
    object every time, which is a clip's video on every page view.
    """
    src = tmp_path / "src.mp4"
    src.write_bytes(b"a" * 4096)
    remote_backend.upload(src, "clips/revalidated.mp4")

    first = remote_backend.stream("clips/revalidated.mp4")
    etag = first.headers["etag"]

    again = remote_backend.stream("clips/revalidated.mp4", None, etag)

    assert again.status_code == 304
    assert again.headers["etag"] == etag
    assert again.body == b""


def test_remote_backend_stream_sends_the_object_when_the_validator_differs(
    remote_backend, tmp_path
):
    src = tmp_path / "src.mp4"
    src.write_bytes(b"current bytes")
    remote_backend.upload(src, "clips/moved.mp4")

    response = remote_backend.stream("clips/moved.mp4", None, '"an-older-version"')

    assert response.status_code == 200


def test_remote_backend_stream_matches_a_weakened_validator(remote_backend, tmp_path):
    """nginx weakens a strong ETag whenever it compresses a response, so the tag
    that comes back can be ``W/"..."`` where the store holds ``"..."``. A store
    compares strictly, so the marker has to come off before the tag is handed
    over - otherwise the revalidation silently buys nothing."""
    src = tmp_path / "src.mp4"
    src.write_bytes(b"weakly validated")
    remote_backend.upload(src, "clips/weak.mp4")

    etag = remote_backend.stream("clips/weak.mp4").headers["etag"]

    again = remote_backend.stream("clips/weak.mp4", None, f"W/{etag}")

    assert again.status_code == 304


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
