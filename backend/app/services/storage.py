from pathlib import Path

from app.config import settings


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
            self.client = boto3.client(
                "s3",
                region_name=settings.s3_region,
                aws_access_key_id=settings.s3_access_key,
                aws_secret_access_key=settings.s3_secret_key,
            )
        except ImportError:
            raise RuntimeError("boto3 is required for S3 storage")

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
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.s3_bucket, "Key": str(path)},
            ExpiresIn=3600,
        )


def get_storage():
    if settings.storage_backend == "s3":
        return S3Storage()
    return LocalStorage()
