import pytest
from app.services.scene_detector import detect_scenes

def test_detect_scenes_function_exists():
    assert callable(detect_scenes)

def test_detect_scenes_raises_for_missing_file():
    # When file doesn't exist, should raise FileNotFoundError
    from pathlib import Path
    with pytest.raises(FileNotFoundError):
        detect_scenes(Path("/nonexistent.mp4"))

def test_detect_scenes_rejects_invalid_method(tmp_path):
    # Create a dummy file so we get past the existence check
    dummy = tmp_path / "test.mp4"
    dummy.write_bytes(b"dummy")
    with pytest.raises(ValueError, match="method must be"):
        detect_scenes(dummy, method="invalid")
