import logging
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)


class LocalStorage:
    def save(self, data: bytes, path: Path) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return str(path)

    def load(self, path: Path) -> bytes:
        return path.read_bytes()

    def delete(self, path: Path) -> None:
        if path.exists():
            path.unlink()

    def exists(self, path: Path) -> bool:
        return path.exists()


class S3Storage:
    def __init__(self):
        try:
            import boto3
            from botocore.config import Config
        except ImportError:
            raise RuntimeError("boto3 is required for S3 storage")

        # Path-style addressing (`endpoint/bucket/key`) is required by Garage when
        # the endpoint is a raw IP, because virtual-hosted-style would put the
        # bucket name in the Host header (`bucket.<ip>`) which can't resolve. R2
        # and AWS S3 also accept path-style, so this is safe across backends.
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

    def save(self, data: bytes, path: Path) -> str:
        key = str(path)
        self.client.put_object(Bucket=settings.s3_bucket, Key=key, Body=data)
        return key

    def load(self, path: Path) -> bytes:
        response = self.client.get_object(Bucket=settings.s3_bucket, Key=str(path))
        return response["Body"].read()

    def delete(self, path: Path) -> None:
        self.client.delete_object(Bucket=settings.s3_bucket, Key=str(path))

    def exists(self, path: Path) -> bool:
        try:
            self.client.head_object(Bucket=settings.s3_bucket, Key=str(path))
            return True
        except Exception:
            return False

    def upload_file(self, local_path: Path, key: str) -> None:
        """Upload a local file to S3/R2."""
        self.client.upload_file(str(local_path), settings.s3_bucket, key)

    def download_file(self, key: str, local_path: Path) -> None:
        """Download from S3/R2 to a local path."""
        local_path.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(settings.s3_bucket, key, str(local_path))

    def delete_prefix(self, prefix: str) -> None:
        """Delete all objects under a prefix."""
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
            objects = page.get("Contents", [])
            if not objects:
                continue
            delete_keys = [{"Key": obj["Key"]} for obj in objects]
            self.client.delete_objects(
                Bucket=settings.s3_bucket,
                Delete={"Objects": delete_keys},
            )


def get_storage():
    if settings.storage_backend == "s3":
        return S3Storage()
    return LocalStorage()


# Singleton for R2/S3 storage (lazy-initialized)
_s3_instance: S3Storage | None = None


def _get_s3() -> S3Storage:
    global _s3_instance
    if _s3_instance is None:
        _s3_instance = S3Storage()
    return _s3_instance


def is_r2_enabled() -> bool:
    """Check if R2/S3 storage is enabled."""
    return settings.storage_backend == "s3"


def r2_upload(local_path: Path, key: str) -> None:
    """Upload a local file to R2. No-op if R2 is disabled."""
    if not is_r2_enabled():
        return
    try:
        _get_s3().upload_file(local_path, key)
        logger.debug("Uploaded %s to R2 key %s", local_path, key)
    except Exception:
        logger.exception("Failed to upload %s to R2 key %s", local_path, key)


def r2_download_if_missing(key: str, local_path: Path) -> None:
    """Download from R2 if the local file doesn't exist. No-op if R2 is disabled."""
    if not is_r2_enabled():
        return
    if local_path.exists():
        return

    s3 = _get_s3()

    # Check if file exists in R2 before attempting download
    if not s3.exists(Path(key)):
        logger.debug("R2 key %s does not exist, skipping download", key)
        return

    try:
        s3.download_file(key, local_path)
        logger.debug("Downloaded R2 key %s to %s", key, local_path)
    except Exception:
        logger.exception("Failed to download R2 key %s to %s", key, local_path)


def r2_delete(key: str) -> None:
    """Delete a single object from R2. No-op if R2 is disabled."""
    if not is_r2_enabled():
        return
    try:
        _get_s3().client.delete_object(Bucket=settings.s3_bucket, Key=key)
    except Exception:
        logger.exception("Failed to delete R2 key %s", key)


def r2_delete_prefix(prefix: str) -> None:
    """Delete all objects under a prefix from R2. No-op if R2 is disabled."""
    if not is_r2_enabled():
        return
    try:
        _get_s3().delete_prefix(prefix)
        logger.debug("Deleted R2 prefix %s", prefix)
    except Exception:
        logger.exception("Failed to delete R2 prefix %s", prefix)


def r2_stream(key: str, range_header: str | None = None):
    """Stream an S3 object as a Response (forwarding Range for 206), or None if disabled/missing."""
    from botocore.exceptions import ClientError
    from starlette.responses import Response, StreamingResponse

    if not is_r2_enabled():
        return None
    s3 = _get_s3()
    kwargs = {"Bucket": settings.s3_bucket, "Key": key}
    if range_header:
        kwargs["Range"] = range_header
    try:
        resp = s3.client.get_object(**kwargs)
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code")
        if code == "NoSuchKey":
            return None
        if code == "InvalidRange":
            return Response(status_code=416)
        logger.exception("Unexpected S3 error streaming key %s", key)
        return None
    body = resp["Body"]
    headers = {
        "content-length": str(resp["ContentLength"]),
        "accept-ranges": "bytes",
        # Per-version filenames make these objects effectively immutable; cap
        # at 5 min so a same-name re-export is invisible for at most that long.
        "cache-control": "private, max-age=300",
    }
    if etag := resp.get("ETag"):
        headers["etag"] = etag
    if last_modified := resp.get("LastModified"):
        headers["last-modified"] = last_modified.strftime("%a, %d %b %Y %H:%M:%S GMT")
    if "ContentRange" in resp:
        headers["content-range"] = resp["ContentRange"]
        status = 206
    else:
        status = 200
    return StreamingResponse(
        body.iter_chunks(),
        status_code=status,
        media_type=resp.get("ContentType"),
        headers=headers,
    )
