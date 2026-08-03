"""Behavior tests for transcriber._get_model()'s CPU fallback (PRD #43).

These exercise the model-construction seam: WhisperModel is monkeypatched with a
fake constructor that records its args and raises for a chosen device, so no GPU
or model download is needed. The module-level _model singleton is reset around
each test (prior art: test_singleton_isolation.py / conftest storage reset).
"""
import pytest

from app.config import settings
from app.services import transcriber


@pytest.fixture(autouse=True)
def _reset_model_singleton():
    transcriber._model = None
    transcriber._runtime = None
    yield
    transcriber._model = None
    transcriber._runtime = None


class _FakeModel:
    def __init__(self, device, compute_type):
        self.device = device
        self.compute_type = compute_type


def _fake_whisper(record, fail_on):
    """A fake WhisperModel constructor: records each call and raises when
    constructed for `fail_on` (e.g. 'cuda')."""
    def _construct(model_size, device, compute_type):
        record.append({"device": device, "compute_type": compute_type})
        if device == fail_on:
            raise RuntimeError("CUDA failed with error unknown error")
        return _FakeModel(device, compute_type)
    return _construct


def test_falls_back_to_cpu_when_cuda_init_fails(monkeypatch):
    monkeypatch.setattr(settings, "whisper_device", "cuda")
    monkeypatch.setattr(settings, "whisper_compute_type", "float16")
    calls = []
    monkeypatch.setattr(transcriber, "WhisperModel", _fake_whisper(calls, fail_on="cuda"))

    model = transcriber._get_model()

    assert model.device == "cpu"
    assert model.compute_type == "int8"
    assert [c["device"] for c in calls] == ["cuda", "cpu"]


def test_uses_gpu_without_cpu_build_when_cuda_succeeds(monkeypatch):
    monkeypatch.setattr(settings, "whisper_device", "cuda")
    monkeypatch.setattr(settings, "whisper_compute_type", "float16")
    calls = []
    monkeypatch.setattr(transcriber, "WhisperModel", _fake_whisper(calls, fail_on="never"))

    model = transcriber._get_model()

    assert model.device == "cuda"
    assert model.compute_type == "float16"
    assert [c["device"] for c in calls] == ["cuda"]


def test_cpu_failure_propagates_without_pointless_retry(monkeypatch):
    monkeypatch.setattr(settings, "whisper_device", "cpu")
    monkeypatch.setattr(settings, "whisper_compute_type", "int8")
    calls = []
    monkeypatch.setattr(transcriber, "WhisperModel", _fake_whisper(calls, fail_on="cpu"))

    with pytest.raises(RuntimeError):
        transcriber._get_model()

    # already on CPU: nothing to fall back to, so no second construction
    assert [c["device"] for c in calls] == ["cpu"]


def test_fallback_is_sticky_across_calls(monkeypatch):
    monkeypatch.setattr(settings, "whisper_device", "cuda")
    monkeypatch.setattr(settings, "whisper_compute_type", "float16")
    calls = []
    monkeypatch.setattr(transcriber, "WhisperModel", _fake_whisper(calls, fail_on="cuda"))

    first = transcriber._get_model()
    second = transcriber._get_model()

    assert first is second
    assert first.device == "cpu"
    # second call reuses the cached CPU model — no further construction attempts
    assert [c["device"] for c in calls] == ["cuda", "cpu"]


def test_fallback_logs_warning(monkeypatch, caplog):
    monkeypatch.setattr(settings, "whisper_device", "cuda")
    monkeypatch.setattr(settings, "whisper_compute_type", "float16")
    monkeypatch.setattr(transcriber, "WhisperModel", _fake_whisper([], fail_on="cuda"))

    with caplog.at_level("WARNING"):
        transcriber._get_model()

    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert warnings, "expected a WARNING log on CPU fallback"
    assert any("cpu" in r.getMessage().lower() for r in warnings)


def test_active_runtime_reports_the_fallback_not_what_was_asked_for(monkeypatch):
    """A stored transcript records the runtime for debugging, and a GPU outage
    is the case it exists to make visible. Reporting the configured device
    would be wrong in exactly that case."""
    monkeypatch.setattr(settings, "whisper_device", "cuda")
    monkeypatch.setattr(settings, "whisper_compute_type", "float16")
    monkeypatch.setattr(transcriber, "WhisperModel", _fake_whisper([], fail_on="cuda"))

    transcriber._get_model()

    assert transcriber.active_runtime() == ("cpu", "int8")


def test_active_runtime_reports_the_gpu_when_the_gpu_is_what_loaded(monkeypatch):
    monkeypatch.setattr(settings, "whisper_device", "cuda")
    monkeypatch.setattr(settings, "whisper_compute_type", "float16")
    monkeypatch.setattr(transcriber, "WhisperModel", _fake_whisper([], fail_on="never"))

    transcriber._get_model()

    assert transcriber.active_runtime() == ("cuda", "float16")


def test_active_runtime_before_anything_loads_is_what_the_next_load_will_try(monkeypatch):
    monkeypatch.setattr(settings, "whisper_device", "cuda")
    monkeypatch.setattr(settings, "whisper_compute_type", "float16")

    assert transcriber.active_runtime() == ("cuda", "float16")
