import pytest
import boto3
from moto import mock_aws

from app.config import settings
from app.services import storage as storage_module


TEST_BUCKET = "test-stream-bucket"


@pytest.fixture
def mock_s3(monkeypatch):
    """Spin up an in-process S3 mock and point the storage module at it.

    Yields a callable `seed(key, body)` for putting objects into the bucket
    inside a test.
    """
    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(settings, "s3_bucket", TEST_BUCKET)
    monkeypatch.setattr(settings, "s3_region", "us-east-1")
    monkeypatch.setattr(settings, "s3_access_key", "test-access")
    monkeypatch.setattr(settings, "s3_secret_key", "test-secret")
    monkeypatch.setattr(settings, "s3_endpoint_url", "")
    monkeypatch.setattr(storage_module, "_s3_instance", None)

    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket=TEST_BUCKET)

        def seed(key: str, body: bytes) -> None:
            client.put_object(Bucket=TEST_BUCKET, Key=key, Body=body)

        yield seed


async def _read_body(response) -> bytes:
    """Drain a Starlette StreamingResponse body iterator into bytes."""
    chunks = []
    async for chunk in response.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    return b"".join(chunks)


@pytest.mark.asyncio
async def test_stream_full_object_returns_200_with_body(mock_s3):
    mock_s3("clips/full.mp4", b"hello world video bytes")

    response = storage_module.r2_stream("clips/full.mp4")

    assert response is not None
    assert response.status_code == 200
    assert await _read_body(response) == b"hello world video bytes"


@pytest.mark.asyncio
async def test_range_request_returns_206_with_correct_slice(mock_s3):
    body = b"0123456789abcdefghij"  # 20 bytes
    mock_s3("clips/range.mp4", body)

    response = storage_module.r2_stream("clips/range.mp4", "bytes=10-19")

    assert response is not None
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 10-19/20"
    assert response.headers["content-length"] == "10"
    assert await _read_body(response) == b"abcdefghij"


def test_missing_key_returns_none(mock_s3):
    # No seeding — key doesn't exist in the bucket.
    assert storage_module.r2_stream("does/not/exist.mp4") is None


def test_returns_none_when_storage_backend_is_local(monkeypatch):
    # Bypass mock_s3 entirely — flip storage off and assert no S3 call happens.
    monkeypatch.setattr(settings, "storage_backend", "local")
    assert storage_module.r2_stream("anything.mp4") is None


def test_range_past_end_of_file_returns_416(mock_s3):
    mock_s3("clips/short.mp4", b"only-10-by")  # exactly 10 bytes

    response = storage_module.r2_stream("clips/short.mp4", "bytes=100-200")

    assert response is not None
    assert response.status_code == 416


def test_other_s3_client_errors_return_none(mock_s3, monkeypatch):
    # Inject a get_object that raises a non-NoSuchKey ClientError so we cover
    # the "anything else went wrong" path without depending on moto specifics.
    from botocore.exceptions import ClientError

    def boom(**kwargs):
        raise ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "nope"}}, "GetObject"
        )

    monkeypatch.setattr(storage_module._get_s3().client, "get_object", boom)
    assert storage_module.r2_stream("anything.mp4") is None


@pytest.mark.asyncio
async def test_caching_headers_are_set(mock_s3):
    # Seed a real object so S3 has ETag and Last-Modified to forward.
    mock_s3("clips/cached.mp4", b"some-bytes")

    response = storage_module.r2_stream("clips/cached.mp4")

    assert response is not None
    assert response.headers.get("etag"), "ETag must be forwarded so browsers can revalidate"
    assert response.headers.get("last-modified"), "Last-Modified must be forwarded for heuristic caching"
    assert response.headers.get("accept-ranges") == "bytes"
    cache_control = response.headers.get("cache-control", "")
    assert "max-age" in cache_control, "max-age must be set so browsers cache video responses"


@pytest.mark.asyncio
async def test_content_type_is_forwarded_from_s3(mock_s3):
    # mock_s3 fixture's seed() doesn't set ContentType, so put_object directly
    # to control it.
    import boto3
    boto3.client("s3", region_name="us-east-1").put_object(
        Bucket=TEST_BUCKET,
        Key="clips/typed.mp4",
        Body=b"fake mp4 body",
        ContentType="video/mp4",
    )

    response = storage_module.r2_stream("clips/typed.mp4")

    assert response is not None
    assert response.media_type == "video/mp4"


@pytest.mark.asyncio
async def test_open_ended_range_returns_206_from_offset_to_end(mock_s3):
    body = b"0123456789abcdefghij"  # 20 bytes
    mock_s3("clips/openrange.mp4", body)

    response = storage_module.r2_stream("clips/openrange.mp4", "bytes=10-")

    assert response is not None
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 10-19/20"
    assert response.headers["content-length"] == "10"
    assert await _read_body(response) == b"abcdefghij"
