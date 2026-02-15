import pytest
from app.services.queue_manager import get_queue

def test_queue_exists():
    q = get_queue()
    assert q is not None
