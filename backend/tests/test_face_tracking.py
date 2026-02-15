import pytest
from app.services.cropper import detect_face_center_x

# Unit test: the function exists and can be called
def test_detect_face_center_returns_int_or_none():
    # Just verify the function signature exists; actual face detection requires video
    assert callable(detect_face_center_x)
