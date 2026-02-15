import pytest
from app.services.scene_detector import detect_scenes

def test_detect_scenes_function_exists():
    assert callable(detect_scenes)

def test_detect_scenes_returns_list():
    # When file doesn't exist, should return empty list or handle gracefully
    from pathlib import Path
    result = detect_scenes(Path("/nonexistent.mp4"))
    assert isinstance(result, list)
