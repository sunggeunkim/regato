"""The storage backend singleton must be reset between tests so that one
test's cached backend doesn't bleed into the next. The two tests below run in
order (pytest preserves file order); without the autouse cleanup fixture the
second test sees the singleton that step 1 cached and the isinstance check
fails. With the fixture, both pass.
"""
import boto3
import pytest
from moto import mock_aws

from app.config import settings
from app.services.storage import (
    LocalStorageBackend,
    S3StorageBackend,
    get_storage_backend,
)


def test_step_1_caches_s3_backend_under_s3_settings(monkeypatch):
    """Trigger singleton creation under s3 settings. This pollutes the
    module-level cache; the autouse fixture must clear it before the next
    test runs."""
    monkeypatch.setattr(settings, "storage_backend", "s3")
    monkeypatch.setattr(settings, "s3_bucket", "leak-test")
    monkeypatch.setattr(settings, "s3_region", "us-east-1")
    monkeypatch.setattr(settings, "s3_access_key", "x")
    monkeypatch.setattr(settings, "s3_secret_key", "x")
    monkeypatch.setattr(settings, "s3_endpoint_url", "")

    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="leak-test")
        backend = get_storage_backend()
        assert isinstance(backend, S3StorageBackend)


def test_step_2_subsequent_test_sees_local_backend(monkeypatch):
    """Following step 1, a test running under local settings must see a fresh
    LocalStorageBackend — not the S3 singleton cached by step 1. The autouse
    reset fixture is what makes this work."""
    monkeypatch.setattr(settings, "storage_backend", "local")

    backend = get_storage_backend()

    assert isinstance(backend, LocalStorageBackend)
