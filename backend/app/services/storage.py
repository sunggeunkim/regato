import asyncio
import logging
import mimetypes
import shutil
from pathlib import Path
from typing import Protocol

from app.config import settings

logger = logging.getLogger(__name__)

# Bytes pulled from the object store per iteration when proxying a stream to the
# client. botocore's iter_chunks() defaults to 1 KiB, which turns a 200 MB video
# into ~200k reads, ASGI messages, and (with nginx proxy_buffering off for SSE)
# downstream writes. That per-chunk overhead, not bandwidth, is what throttles
# playback: measured 22 MB/s at 1 KiB versus ~980 MB/s at 64 KiB over loopback.
STREAM_CHUNK_SIZE = 1024 * 1024

# What S3 falls back to when an upload does not name a type. boto3 sends no
# ContentType unless asked, so without this every stored video came back out
# labelled as an anonymous pile of bytes rather than as a video.
_S3_DEFAULT_TYPE = "binary/octet-stream"


def _inline_safe(mime: str) -> bool:
    """Whether a browser handed this type will only ever *play* it.

    Some of the keys a type is derived from embed a user-chosen filename
    (project overlays, watermarks, audio tracks), and these objects are served
    on the same origin as the app. A type a browser executes script from -
    text/html, image/svg+xml - would let an approved user store a page that
    runs in another user's session, so only passive media may go out inline.
    """
    return mime.startswith(("video/", "audio/", "image/")) and mime != "image/svg+xml"


def content_type_for(key: str) -> str:
    """The MIME type an object should be served as, read from its key.

    The key is the only thing available on both sides: on upload, where the
    type has to be recorded, and on read, where an object stored before this
    existed still has to be served as something a browser will play.

    Anything that is not recognisably passive media answers as the anonymous
    default, which a browser downloads rather than renders.
    """
    guessed, _ = mimetypes.guess_type(key)
    if guessed and _inline_safe(guessed):
        return guessed
    return _S3_DEFAULT_TYPE


class StorageBackend(Protocol):
    """The single seam between the app and its object store.

    Local mode: upload/download/delete/delete_prefix are no-ops because the
    file lives at its canonical local path; stream() returns None so route
    handlers fall through to serving the local file directly.
    """

    def upload(self, local_path: Path, key: str) -> None: ...

    def download(self, key: str, local_path: Path) -> None: ...

    def delete(self, key: str) -> None: ...

    def delete_prefix(self, prefix: str) -> None: ...

    def stream(self, key: str, range_header: str | None = None): ...


class LocalStorageBackend:
    """No-op adapter for local-mode operation.

    The local file lifecycle is owned by whoever created the file; the backend
    has nothing to do. stream() returns None so route handlers fall back to
    serving the local file via FileResponse.
    """

    def upload(self, local_path: Path, key: str) -> None:
        return None

    def download(self, key: str, local_path: Path) -> None:
        return None

    def delete(self, key: str) -> None:
        return None

    def delete_prefix(self, prefix: str) -> None:
        return None

    def stream(self, key: str, range_header: str | None = None):
        return None


class S3StorageBackend:
    """Adapter wrapping a boto3 S3 client. Works against AWS S3, R2, Garage,
    MinIO, or any S3-compatible store. Errors during upload/download/delete
    are logged and swallowed — callers can't recover anyway and the local file
    is still on disk."""

    def __init__(self):
        try:
            import boto3
            from botocore.config import Config
        except ImportError:
            raise RuntimeError("boto3 is required for S3 storage")

        # Path-style addressing (`endpoint/bucket/key`) is required by Garage
        # when the endpoint is a raw IP, because virtual-hosted-style would
        # put the bucket name in the Host header (`bucket.<ip>`) which can't
        # resolve. R2 and AWS S3 also accept path-style, so this is safe.
        boto_config = Config(s3={"addressing_style": "path"})

        client_kwargs = {
            "region_name": settings.s3_region,
            "aws_access_key_id": settings.s3_access_key,
            "aws_secret_access_key": settings.s3_secret_key,
            "config": boto_config,
        }
        if settings.s3_endpoint_url:
            client_kwargs["endpoint_url"] = settings.s3_endpoint_url

        self.client = boto3.client("s3", **client_kwargs)

    def upload(self, local_path: Path, key: str) -> None:
        try:
            self.client.upload_file(
                str(local_path),
                settings.s3_bucket,
                key,
                ExtraArgs={"ContentType": content_type_for(key)},
            )
            logger.debug("Uploaded %s to S3 key %s", local_path, key)
        except Exception:
            logger.exception("Failed to upload %s to S3 key %s", local_path, key)

    def download(self, key: str, local_path: Path) -> None:
        if local_path.exists():
            return

        if not self._head(key):
            logger.debug("S3 key %s does not exist, skipping download", key)
            return

        try:
            local_path.parent.mkdir(parents=True, exist_ok=True)
            self.client.download_file(settings.s3_bucket, key, str(local_path))
            logger.debug("Downloaded S3 key %s to %s", key, local_path)
        except Exception:
            logger.exception("Failed to download S3 key %s to %s", key, local_path)

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=settings.s3_bucket, Key=key)
        except Exception:
            logger.exception("Failed to delete S3 key %s", key)

    def delete_prefix(self, prefix: str) -> None:
        try:
            paginator = self.client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
                objects = page.get("Contents", [])
                if not objects:
                    continue
                self.client.delete_objects(
                    Bucket=settings.s3_bucket,
                    Delete={"Objects": [{"Key": obj["Key"]} for obj in objects]},
                )
            logger.debug("Deleted S3 prefix %s", prefix)
        except Exception:
            logger.exception("Failed to delete S3 prefix %s", prefix)

    def stream(self, key: str, range_header: str | None = None):
        from botocore.exceptions import ClientError
        from starlette.responses import Response, StreamingResponse

        kwargs = {"Bucket": settings.s3_bucket, "Key": key}
        if range_header:
            kwargs["Range"] = range_header
        try:
            resp = self.client.get_object(**kwargs)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code")
            if code == "NoSuchKey":
                return None
            if code == "InvalidRange":
                return Response(status_code=416)
            logger.exception("Unexpected S3 error streaming key %s", key)
            return None

        headers = {
            "content-length": str(resp["ContentLength"]),
            "accept-ranges": "bytes",
            # Per-version filenames make these objects effectively immutable;
            # cap at 5 min so a same-name re-export is invisible for at most
            # that long.
            "cache-control": "private, max-age=300",
            # The type below is the only rendering decision this response
            # permits; a browser must not sniff its way past it.
            "x-content-type-options": "nosniff",
        }
        if etag := resp.get("ETag"):
            headers["etag"] = etag
        if last_modified := resp.get("LastModified"):
            headers["last-modified"] = last_modified.strftime(
                "%a, %d %b %Y %H:%M:%S GMT"
            )
        if "ContentRange" in resp:
            headers["content-range"] = resp["ContentRange"]
            status = 206
        else:
            status = 200
        # Every object stored before uploads recorded a type is sitting in the
        # bucket labelled binary/octet-stream, and re-uploading them is not
        # worth it, so a stored type that generic is treated as no answer and
        # the key is asked instead. A stored type that is not passive media is
        # treated the same way, so an unsafe label that reached the bucket by
        # any path is never served inline.
        stored_type = resp.get("ContentType")
        if not stored_type or not _inline_safe(stored_type):
            stored_type = content_type_for(key)

        return StreamingResponse(
            resp["Body"].iter_chunks(STREAM_CHUNK_SIZE),
            status_code=status,
            media_type=stored_type,
            headers=headers,
        )

    def _head(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=settings.s3_bucket, Key=key)
            return True
        except Exception:
            return False


class FakeStorageBackend:
    """In-memory test double satisfying the remote-semantics contract.

    Stores uploaded bytes in a dict keyed by object key; download() writes the
    bytes to the requested local path (creating parent dirs); stream() returns
    a StreamingResponse over the bytes or None when the key is missing.

    Lives in the production module (rather than tests/) so test code in other
    suites can use it without import gymnastics.
    """

    def __init__(self):
        self._store: dict[str, bytes] = {}

    def upload(self, local_path: Path, key: str) -> None:
        self._store[key] = Path(local_path).read_bytes()

    def download(self, key: str, local_path: Path) -> None:
        if local_path.exists():
            return
        if key not in self._store:
            return
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_bytes(self._store[key])

    def delete(self, key: str) -> None:
        self._store.pop(key, None)

    def delete_prefix(self, prefix: str) -> None:
        for key in list(self._store):
            if key.startswith(prefix):
                del self._store[key]

    def stream(self, key: str, range_header: str | None = None):
        from starlette.responses import Response, StreamingResponse

        if key not in self._store:
            return None
        body = self._store[key]

        # Keep the response-shape parity with S3StorageBackend so contract
        # tests parametrised over both adapters exercise the same headers.
        base_headers = {
            "accept-ranges": "bytes",
            "cache-control": "private, max-age=300",
            "x-content-type-options": "nosniff",
        }

        if range_header:
            # Minimal HTTP Range parser: "bytes=start-end" or "bytes=start-".
            try:
                spec = range_header.removeprefix("bytes=")
                start_str, end_str = spec.split("-", 1)
                start = int(start_str)
                end = int(end_str) if end_str else len(body) - 1
            except (ValueError, AttributeError):
                return Response(status_code=416)
            if start >= len(body) or end >= len(body) or start > end:
                return Response(status_code=416)
            slice_ = body[start : end + 1]
            return StreamingResponse(
                iter([slice_]),
                status_code=206,
                headers={
                    **base_headers,
                    "content-length": str(len(slice_)),
                    "content-range": f"bytes {start}-{end}/{len(body)}",
                },
            )
        return StreamingResponse(
            iter([body]),
            status_code=200,
            headers={
                **base_headers,
                "content-length": str(len(body)),
            },
        )


async def upload_in_thread(backend: "StorageBackend", local_path: Path, key: str) -> None:
    """Send a file to the object store without stopping the event loop.

    ``upload``/``download`` are blocking calls: they hold the thread they are on
    until every byte has moved. Called straight from a coroutine that thread is
    the event loop, so for the whole transfer the process serves no request,
    answers no SSE stream, and cannot even emit the pipeline's own progress
    events - the job looks frozen precisely while it is working hardest. A
    source video is allowed to be two gigabytes, so this is minutes, not
    milliseconds.

    The transfer goes to ``asyncio.to_thread``'s pool rather than to
    ``worker.run_in_thread``. That pool has four slots and belongs to ffmpeg and
    Whisper; a network transfer sitting in one of them would stall unrelated
    jobs' encoding for as long as the bytes take, which is the same mistake in
    a different place.
    """
    await asyncio.to_thread(backend.upload, local_path, key)


async def download_in_thread(backend: "StorageBackend", key: str, local_path: Path) -> None:
    """Fetch a file from the object store without stopping the event loop.

    The counterpart to :func:`upload_in_thread`; see there for why.
    """
    await asyncio.to_thread(backend.download, key, local_path)


async def delete_in_thread(backend: "StorageBackend", key: str) -> None:
    """Remove one object from the store without stopping the event loop.

    Deleting moves no bytes, which is why it reads as cheap and why every call
    site made it inline. It is still a request over the network and the caller
    waits for the answer: against the object store this app is deployed with -
    Garage on another machine on the LAN - that is a round trip the whole
    process sits out.
    """
    await asyncio.to_thread(backend.delete, key)


async def delete_prefix_in_thread(backend: "StorageBackend", prefix: str) -> None:
    """Remove everything filed under a prefix, off the event loop.

    This is the expensive one. It is not a single request: it pages through a
    listing of the prefix and then sends a batched delete per page, so the cost
    grows with how much is stored under it - a finished job is its source
    video, a transcript, a scene thumbnail per scene and seven objects per clip,
    which runs to hundreds. Measured against MinIO on loopback, deleting a
    200-object job froze the loop for 78 ms and a batch delete of 20 clips for
    168 ms; a store reached over a network is worse, and neither number is one
    a request should be spending with everything else stopped.
    """
    await asyncio.to_thread(backend.delete_prefix, prefix)


async def copy_in_thread(src: Path, dst: Path) -> None:
    """Duplicate a local file off the event loop.

    Same rule as :func:`upload_in_thread`, for the files that never leave the
    machine: everything copied here is a video - a rendered clip, or a source
    that is allowed to be two gigabytes - and ``shutil.copyfile`` blocks until
    the last byte lands.
    """
    await asyncio.to_thread(shutil.copyfile, src, dst)


async def rmtree_in_thread(path: Path) -> None:
    """Remove a directory and everything in it, off the event loop.

    The local half of :func:`delete_prefix_in_thread`, and unbounded for the
    same reason: a job's directory holds its source video and every file every
    render of every clip wrote. Removing it is one system call per file, so the
    time it takes is a property of the job rather than a constant, and a
    directory nobody thought would be large is exactly the one that is.

    A path that is not there is not an error - the caller wants it gone, and it
    is. That is the *only* failure this forgives: ``ignore_errors=True`` would
    swallow a permission refusal or a busy mount partway through the walk too,
    and the callers act on success - the job delete has already committed the
    row's removal, and retry makes the directory fresh right after - so a
    silent partial removal surfaces as orphaned files or a baffling
    ``FileExistsError`` somewhere else. Catching ``FileNotFoundError`` inside
    the thread rather than testing ``exists()`` first keeps the stat off the
    loop and two concurrent deletes of the same job both succeed instead of one
    tripping over the other mid-walk.
    """

    def _rmtree_if_there() -> None:
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            pass

    await asyncio.to_thread(_rmtree_if_there)


# Singleton for the StorageBackend protocol. Lazy-initialised on first call
# to get_storage_backend(); reused thereafter. Tests reset this to None to
# exercise both branches.
_backend_instance: "StorageBackend | None" = None


def get_storage_backend() -> "StorageBackend":
    """Return the configured storage backend, constructing it once and caching
    it. The single decision site for which adapter to use — call sites never
    branch on `settings.storage_backend` directly."""
    global _backend_instance
    if _backend_instance is None:
        if settings.storage_backend == "s3":
            _backend_instance = S3StorageBackend()
        else:
            _backend_instance = LocalStorageBackend()
    return _backend_instance
