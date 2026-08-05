import asyncio
import hashlib
import logging
import mimetypes
import os
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from app.config import settings
from app.services import http_cache

logger = logging.getLogger(__name__)

# Bytes pulled from the object store per iteration when proxying a stream to the
# client. botocore's iter_chunks() defaults to 1 KiB, which turns a 200 MB video
# into ~200k reads, ASGI messages, and (with nginx proxy_buffering off for SSE)
# downstream writes. That per-chunk overhead, not bandwidth, is what throttles
# playback: measured 22 MB/s at 1 KiB versus ~980 MB/s at 64 KiB over loopback.
STREAM_CHUNK_SIZE = 1024 * 1024


def media_type_for(name: str) -> str | None:
    """What an object of this name holds, or None when the name does not say.

    An object store keeps whatever content type it was handed at upload, and
    hands it straight back on every later read - so a stored file's type is
    settled once, here, rather than guessed again by each route that serves it.
    Everything this app stores is a video, a picture or a JSON document, and all
    three are named by their suffix.
    """
    return mimetypes.guess_type(name)[0]


def _content_type_args(key: str) -> dict:
    media_type = media_type_for(key)
    return {"ContentType": media_type} if media_type else {}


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

    def delete_prefixes(self, root: str, prefixes: Sequence[str]) -> None: ...

    def stream(
        self,
        key: str,
        range_header: str | None = None,
        if_none_match: str | None = None,
    ): ...

    def head(self, key: str) -> bool: ...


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

    def delete_prefixes(self, root: str, prefixes: Sequence[str]) -> None:
        return None

    def stream(
        self,
        key: str,
        range_header: str | None = None,
        if_none_match: str | None = None,
    ):
        return None

    def head(self, key: str) -> bool:
        return False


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
                str(local_path), settings.s3_bucket, key, ExtraArgs=_content_type_args(key)
            )
            logger.debug("Uploaded %s to S3 key %s", local_path, key)
        except Exception:
            logger.exception("Failed to upload %s to S3 key %s", local_path, key)

    def download(self, key: str, local_path: Path) -> None:
        if local_path.exists():
            return

        # One round trip. Fetching an object used to be three: a `head` to find
        # out whether the key is there at all, and then `download_file`, which
        # heads again on its own account to learn the size before it decides how
        # many ranged GETs to split the body into. A GET already answers both
        # questions - a missing key raises, and the body is the body - so the
        # ask that says "is this here" is the ask that brings it back.
        #
        # Giving up the split GETs is the price, and it is not one: the parts go
        # out from ten threads that all contend for the interpreter while they
        # copy bytes, so on a 200 MB source video a single stream was faster as
        # well as fewer requests (229.71 ms and 27 requests against 139.84 ms
        # and 1, against MinIO on loopback), and it holds one chunk rather than
        # ten eight-megabyte part buffers (125.3 MB of peak process memory
        # against 60.8 MB). The largest object here is a 2 GB source video and
        # the store is on the same network, where one TCP stream saturates the
        # link.
        from botocore.exceptions import ClientError

        try:
            resp = self.client.get_object(Bucket=settings.s3_bucket, Key=key)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code")
            if code in ("NoSuchKey", "404", "NoSuchBucket"):
                logger.debug("S3 key %s does not exist, skipping download", key)
            else:
                logger.exception("Failed to download S3 key %s to %s", key, local_path)
            return
        except Exception:
            logger.exception("Failed to download S3 key %s to %s", key, local_path)
            return

        # The body lands under a name of its own and is renamed into place, so
        # nothing ever reads a half-written file: a reader sees either the file
        # that was there before or the whole of this one. Two callers fetching
        # the same object at once each get their own name, which is what keeps
        # the rename the only thing they race on.
        try:
            local_path.parent.mkdir(parents=True, exist_ok=True)
            fd, part_name = tempfile.mkstemp(
                dir=local_path.parent, prefix=f"{local_path.name}.", suffix=".part"
            )
            part = Path(part_name)
            try:
                with os.fdopen(fd, "wb") as f:
                    for chunk in resp["Body"].iter_chunks(STREAM_CHUNK_SIZE):
                        f.write(chunk)
                os.replace(part, local_path)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
            logger.debug("Downloaded S3 key %s to %s", key, local_path)
        except Exception:
            logger.exception("Failed to download S3 key %s to %s", key, local_path)
        finally:
            resp["Body"].close()

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=settings.s3_bucket, Key=key)
        except Exception:
            logger.exception("Failed to delete S3 key %s", key)

    def delete_prefix(self, prefix: str) -> None:
        self.delete_prefixes(prefix, [prefix])

    def delete_prefixes(self, root: str, prefixes: Sequence[str]) -> None:
        wanted = tuple(dict.fromkeys(prefixes))
        if not wanted:
            return
        try:
            paginator = self.client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=root):
                doomed = [
                    {"Key": obj["Key"]}
                    for obj in page.get("Contents", [])
                    if obj["Key"].startswith(wanted)
                ]
                if not doomed:
                    continue
                self.client.delete_objects(
                    Bucket=settings.s3_bucket,
                    Delete={"Objects": doomed},
                )
            logger.debug("Deleted %d S3 prefixes under %s", len(wanted), root)
        except Exception:
            logger.exception("Failed to delete S3 prefixes under %s", root)

    def stream(
        self,
        key: str,
        range_header: str | None = None,
        if_none_match: str | None = None,
    ):
        from botocore.exceptions import ClientError
        from starlette.responses import Response, StreamingResponse

        kwargs = {"Bucket": settings.s3_bucket, "Key": key}
        if range_header:
            kwargs["Range"] = range_header
        if if_none_match:
            # The client's validator is handed to the store rather than checked
            # here, because the store is the only thing that knows the object's
            # own tag: asking it first would be a HEAD and then a GET, where
            # this is the one round trip either way. A store that does not
            # implement the condition simply answers with the object, which is
            # what it did before.
            kwargs["IfNoneMatch"] = http_cache.strong_form(if_none_match)
        try:
            resp = self.client.get_object(**kwargs)
        except ClientError as e:
            metadata = e.response.get("ResponseMetadata", {})
            if metadata.get("HTTPStatusCode") == 304:
                stored = metadata.get("HTTPHeaders", {}).get("etag")
                return http_cache.not_modified(stored or if_none_match)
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
            # Keep the copy and revalidate before every use, the same answer the
            # local half of these routes gives. The `max-age=300` this used to
            # say was reaching for the fact that most of these objects never
            # change, and it was wrong about the ones that do: a clip's files
            # are rewritten in place, so a clip re-captioned in the editor went
            # on playing the old video for up to five minutes. Revalidating
            # costs a round trip with no body and cannot serve a stale version.
            "cache-control": http_cache.CACHE_CONTROL,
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
        return StreamingResponse(
            resp["Body"].iter_chunks(STREAM_CHUNK_SIZE),
            status_code=status,
            media_type=resp.get("ContentType"),
            headers=headers,
        )

    def head(self, key: str) -> bool:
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
        self.delete_prefixes(prefix, [prefix])

    def delete_prefixes(self, root: str, prefixes: Sequence[str]) -> None:
        wanted = tuple(dict.fromkeys(prefixes))
        if not wanted:
            return
        for key in list(self._store):
            if key.startswith(root) and key.startswith(wanted):
                del self._store[key]

    def head(self, key: str) -> bool:
        return key in self._store

    def stream(
        self,
        key: str,
        range_header: str | None = None,
        if_none_match: str | None = None,
    ):
        from starlette.responses import Response, StreamingResponse

        if key not in self._store:
            return None
        body = self._store[key]

        # The stored object's own tag, the way S3 derives one: the content's
        # MD5, quoted. The condition is answered here for the same reason the
        # real adapter lets the store answer it - a test that drove the batch
        # through a stand-in with no condition at all would pin nothing.
        etag = '"' + hashlib.md5(body, usedforsecurity=False).hexdigest() + '"'
        if if_none_match and http_cache.is_unchanged(if_none_match, etag):
            return http_cache.not_modified(etag)

        # Keep the response-shape parity with S3StorageBackend so contract
        # tests parametrised over both adapters exercise the same headers.
        base_headers = {
            "accept-ranges": "bytes",
            "etag": etag,
            "cache-control": http_cache.CACHE_CONTROL,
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


def _have_object(backend: "StorageBackend", key: str, local_path: Path) -> bool:
    return local_path.exists() or backend.head(key)


async def have_object_in_thread(
    backend: "StorageBackend", key: str, local_path: Path
) -> bool:
    """Whether this file can be served, without moving any of its bytes.

    The app's way of asking that used to be ``download_in_thread`` followed by
    ``local_path.exists()``, which answers the question by fetching the whole
    object - a caller that only wants a yes or a no pays for every byte of a
    clip video to hear it. ``head`` is one request that carries no body, and in
    local mode it is not even that: the file at its canonical path *is* the
    object, so the local check answers first and ``LocalStorageBackend.head``
    says no for the same reason ``stream`` returns ``None``.

    The local path is checked first for the remote case too, because a file
    already on this machine needs no round trip at all - the same short-circuit
    ``download`` itself makes.

    Off the loop for the same reason as every other method here: the answer
    comes from the far end and the caller waits for it.
    """
    return await asyncio.to_thread(_have_object, backend, key, local_path)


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


async def delete_prefixes_in_thread(
    backend: "StorageBackend", root: str, prefixes: Sequence[str]
) -> None:
    """Remove everything filed under any of several prefixes, in one sweep.

    A prefix sweep is a paged listing plus a batched delete per page, and the
    listing is charged per sweep rather than per object - so removing twenty
    clips of one job as twenty sweeps pays for twenty listings of the same
    directory and twenty delete requests of nine keys each. Every clip of a job
    files its objects under the job's own clips prefix, so the whole selection
    is one listing of ``root`` and one batched delete per page. Measured on a
    20-clip job of 181 objects against MinIO on loopback: 40 requests and
    164.9 ms against 2 and 59.6 ms, and the gap widens with the round trip.

    ``root`` bounds the listing and every prefix must sit under it - passing a
    root the prefixes do not share would either list far more than the caller
    means (``jobs/``, the whole bucket) or miss what it does. A caller with
    clips from two jobs makes two calls, one per job.
    """
    await asyncio.to_thread(backend.delete_prefixes, root, prefixes)


async def stream_in_thread(
    backend: "StorageBackend",
    key: str,
    range_header: str | None = None,
    if_none_match: str | None = None,
):
    """Open a stored object for the client, off the event loop.

    ``stream`` reads as free because it hands back a response rather than a
    file: the bytes leave later, one chunk at a time, and Starlette already
    iterates those chunks in a worker thread. What it does before that is a
    ``GET`` to the object store, and the caller waits for the headers to come
    back - one round trip, on whatever thread called it.

    That thread is the event loop for all six callers, and this is the busiest
    of the store's methods: a video player fires one range request per seek and
    the scene picker one thumbnail request per cell in its grid. Measured
    against MinIO on loopback, a grid of 60 thumbnails froze the loop for
    2.8 ms a request and 217 ms in total, with nothing else served in between;
    over the LAN this app's store actually sits on, that is worse.

    The chunks themselves are not this function's business - once the response
    is built, Starlette owns the draining.

    ``if_none_match`` is the client's copy, offered to the store: when it names
    the version the store holds, the answer is an empty 304 and no bytes move at
    all. That is the object-store half of what the local half of these routes
    has been doing since the validator arrived - without it, a page of clip
    posters, a picker grid of scene thumbnails and a re-watched clip video were
    all pulled back out of the store in full on every view.
    """
    return await asyncio.to_thread(backend.stream, key, range_header, if_none_match)


async def copy_in_thread(src: Path, dst: Path) -> None:
    """Duplicate a local file off the event loop.

    Same rule as :func:`upload_in_thread`, for the files that never leave the
    machine: everything copied here is a video - a rendered clip, or a source
    that is allowed to be two gigabytes - and ``shutil.copyfile`` blocks until
    the last byte lands.
    """
    await asyncio.to_thread(shutil.copyfile, src, dst)


async def move_in_thread(src: Path, dst: Path) -> None:
    """Rename a local file off the event loop.

    The cheap half of :func:`copy_in_thread`, and the right one whenever the
    source is a working file the caller is finished with: a rename costs one
    system call and leaves one file where a copy costs the whole video twice -
    once in time and once, for ever, on disk.

    ``os.replace`` is atomic within a filesystem and raises across one, which is
    why the cross-device case falls back to ``shutil.move``; every caller here
    is moving a file within a job's own clips directory, so the fallback is a
    safety net rather than a path anything takes.
    """

    def _move() -> None:
        try:
            os.replace(src, dst)
        except OSError:
            shutil.move(str(src), str(dst))

    await asyncio.to_thread(_move)


async def rmtree_in_thread(path: Path) -> None:
    """Remove a directory and everything in it, off the event loop.

    The local half of :func:`delete_prefix_in_thread`, and unbounded for the
    same reason: a job's directory holds its source video and every file every
    render of every clip wrote. Removing it is one system call per file, so the
    time it takes is a property of the job rather than a constant, and a
    directory nobody thought would be large is exactly the one that is.

    A path that is not there is not an error - the caller wants it gone.
    """
    await asyncio.to_thread(shutil.rmtree, path, True)


def _unlink_prefixed(directory: Path, prefixes: tuple[str, ...]) -> None:
    """Remove every file in ``directory`` whose name starts with one of them."""
    try:
        entries = list(os.scandir(directory))
    except FileNotFoundError:
        return
    for entry in entries:
        if not entry.name.startswith(prefixes):
            continue
        if not entry.is_file():
            continue
        try:
            os.unlink(entry.path)
        except OSError:
            logger.debug("Could not remove %s", entry.path)


async def unlink_prefixed_in_thread(directory: Path, prefixes: Sequence[str]) -> None:
    """The local half of :func:`delete_prefixes_in_thread`, off the event loop.

    A clip's files all begin with the clip's own name, so removing a selection
    of clips is a question about one directory rather than one per clip - and
    that directory holds every file every render of every clip of the job
    wrote, which is where the cost is. Reading it once and unlinking what
    matches is one directory scan for the whole batch instead of one glob per
    clip, and it happens off the loop for the reason every removal here does:
    the number of entries is a property of the job, not a constant.

    A directory that is not there is not an error - the caller wants those
    files gone, and in local mode a job's directory may already have been
    removed wholesale.
    """
    wanted = tuple(dict.fromkeys(prefixes))
    if not wanted:
        return
    await asyncio.to_thread(_unlink_prefixed, directory, wanted)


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
