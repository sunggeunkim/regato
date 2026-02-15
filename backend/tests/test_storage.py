import pytest
from pathlib import Path
from app.services.storage import LocalStorage, get_storage

def test_local_storage_save_and_load(tmp_path):
    storage = LocalStorage()
    test_path = tmp_path / "test.txt"
    storage.save(b"hello world", test_path)
    assert storage.exists(test_path)
    data = storage.load(test_path)
    assert data == b"hello world"

def test_local_storage_delete(tmp_path):
    storage = LocalStorage()
    test_path = tmp_path / "test2.txt"
    storage.save(b"data", test_path)
    storage.delete(test_path)
    assert not storage.exists(test_path)

def test_local_storage_not_exists():
    storage = LocalStorage()
    assert not storage.exists(Path("/nonexistent/file"))

def test_get_storage_default():
    storage = get_storage()
    assert isinstance(storage, LocalStorage)
