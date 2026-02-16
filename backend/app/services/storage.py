import logging
import time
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

    def get_url(self, path: Path) -> str:
        return str(path)


class S3Storage:
    def __init__(self):
        try:
            import boto3
        except ImportError:
            raise RuntimeError("boto3 is required for S3 storage")

        client_kwargs = {
            "region_name": settings.s3_region,
            "aws_access_key_id": settings.s3_access_key,
            "aws_secret_access_key": settings.s3_secret_key,
        }
        if settings.s3_endpoint_url:
            client_kwargs["endpoint_url"] = settings.s3_endpoint_url

        self.client = boto3.client("s3", **client_kwargs)
        self._presigned_cache: dict[str, tuple[str, float]] = {}
        self._presigned_ttl = 3000  # Cache for 50 min (URLs expire in 1 hr)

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

    def get_url(self, path: Path) -> str:
        return self.get_presigned_url(str(path))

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

    def get_presigned_url(self, key: str) -> str:
        """Generate a presigned URL with time-based caching."""
        now = time.time()
        cached = self._presigned_cache.get(key)
        if cached and (now - cached[1]) < self._presigned_ttl:
            return cached[0]

        url = self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.s3_bucket, "Key": key},
            ExpiresIn=3600,
        )
        self._presigned_cache[key] = (url, now)
        return url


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


def r2_presigned_url(key: str) -> str | None:
    """Get a presigned URL for an R2 object. Returns None if R2 is disabled."""
    if not is_r2_enabled():
        return None
    try:
        return _get_s3().get_presigned_url(key)
    except Exception:
        logger.exception("Failed to generate presigned URL for R2 key %s", key)
        return None
