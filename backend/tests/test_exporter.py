"""Unit tests for the export command builder and the shared ffmpeg runner.

These assert the constructed argv and the runner's error handling without any
ffmpeg binary present — the command construction is the test surface.
"""

import subprocess

import pytest

from app.services import exporter, ffmpeg_utils


@pytest.fixture(autouse=True)
def _force_libx264(monkeypatch):
    # Pin the encoder so argv assertions are deterministic regardless of whether
    # the host has NVENC. (Otherwise video_encode_args_bitrate would probe ffmpeg.)
    monkeypatch.setattr(ffmpeg_utils, "_use_nvenc", False)


def _args_after(argv, flag):
    """Value following the first occurrence of ``flag`` in ``argv``."""
    return argv[argv.index(flag) + 1]


def test_build_export_command_basic_shape():
    argv = exporter.build_export_command("in.mp4", "instagram", "out.mp4")
    assert argv[:4] == ["ffmpeg", "-y", "-i", "in.mp4"]
    assert argv[-1] == "out.mp4"
    # platform preset values surface in the argv
    assert _args_after(argv, "-b:v") == "3500k"
    assert _args_after(argv, "-r") == "30"
    assert _args_after(argv, "-b:a") == "128k"
    assert _args_after(argv, "-ar") == "48000"
    assert "+faststart" in argv
    assert _args_after(argv, "-c:v") == "libx264"


def test_build_export_command_per_platform_bitrate():
    yt = exporter.build_export_command("in.mp4", "youtube", "out.mp4")
    tt = exporter.build_export_command("in.mp4", "tiktok", "out.mp4")
    assert _args_after(yt, "-b:v") == "8000k"
    assert _args_after(tt, "-b:v") == "4000k"
    # bufsize is twice the bitrate
    assert _args_after(yt, "-bufsize") == "16000k"


def test_build_export_command_default_duration_from_preset():
    argv = exporter.build_export_command("in.mp4", "instagram", "out.mp4")
    assert _args_after(argv, "-t") == "90"


def test_build_export_command_duration_override():
    argv = exporter.build_export_command("in.mp4", "instagram", "out.mp4", max_duration_override=12)
    assert _args_after(argv, "-t") == "12"


def test_build_preview_command_caps_the_bitrate():
    """The preview is the one file a browser streams without anything
    re-encoding it first, so it is encoded to a bitrate ceiling rather than to
    a quality target. Copying the master instead handed the player a file many
    times the size of the platform export of the same footage."""
    argv = exporter.build_preview_command("in.mp4", "out.mp4")
    assert _args_after(argv, "-b:v") == "4000k"
    assert _args_after(argv, "-maxrate") == "4000k"
    assert _args_after(argv, "-bufsize") == "8000k"
    # A quality target has no ceiling, which is the thing being ruled out here.
    assert "-crf" not in argv
    assert "-cq" not in argv


def test_build_preview_command_caps_frame_rate_and_is_faststart():
    argv = exporter.build_preview_command("in.mp4", "out.mp4")
    assert _args_after(argv, "-r") == "30"
    assert "+faststart" in argv


def test_build_preview_command_does_not_truncate():
    """An export is trimmed to what a platform accepts; a preview that stopped
    short of the end would read as a clip that rendered wrong."""
    argv = exporter.build_preview_command("in.mp4", "out.mp4")
    assert "-t" not in argv


def test_build_preview_command_basic_shape():
    argv = exporter.build_preview_command("in.mp4", "out.mp4")
    assert argv[:4] == ["ffmpeg", "-y", "-i", "in.mp4"]
    assert argv[-1] == "out.mp4"
    assert _args_after(argv, "-c:v") == "libx264"


def test_run_ffmpeg_returns_completed_process_on_success():
    result = ffmpeg_utils.run_ffmpeg(["sh", "-c", "exit 0"])
    assert isinstance(result, subprocess.CompletedProcess)
    assert result.returncode == 0


def test_run_ffmpeg_raises_with_stderr_on_failure():
    with pytest.raises(RuntimeError) as excinfo:
        ffmpeg_utils.run_ffmpeg(["sh", "-c", "echo boom >&2; exit 3"])
    assert "boom" in str(excinfo.value)
