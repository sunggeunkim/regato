"""A crossfade merge encodes the material once, whatever the clip count.

Folding clips in a pair at a time re-encodes everything joined so far at every
join, so the encoding cost grows with the square of the clip count. The clip
compilation endpoint hands this whole lists of clips, which is exactly where
that hurts most.

Real ffmpeg runs on tiny generated clips, because the thing worth pinning is
that one filter graph really does produce the video the chain of passes used
to - an argv assertion cannot tell you whether ffmpeg accepts the graph.
"""

import pytest

from app.services import ffmpeg_utils, merger


@pytest.fixture(autouse=True)
def _force_libx264(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "_use_nvenc", False)


def _clip(path, duration, colour):
    ffmpeg_utils.run_ffmpeg([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=c={colour}:size=128x128:rate=30:duration={duration}",
        "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
        "-shortest",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        str(path),
    ])
    return path


@pytest.fixture
def three_clips(tmp_path):
    return [
        _clip(tmp_path / "a.mp4", 2, "red"),
        _clip(tmp_path / "b.mp4", 2, "green"),
        _clip(tmp_path / "c.mp4", 2, "blue"),
    ]


def test_crossfade_merge_runs_one_ffmpeg_encode(three_clips, tmp_path, monkeypatch):
    """Three clips used to mean two encodes plus a copy. Now it is one encode,
    and the only other ffmpeg calls are the ffprobes that measure the inputs."""
    encodes = []
    real_run = ffmpeg_utils.run_ffmpeg

    def counting_run(argv, **kwargs):
        if argv[0] == "ffmpeg":
            encodes.append(argv)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(merger, "run_ffmpeg", counting_run)

    out = tmp_path / "merged.mp4"
    merger.merge_clips(three_clips, out, "crossfade", 0.5)

    assert len(encodes) == 1
    assert encodes[0].count("-i") == 3


def test_crossfade_merge_length_is_the_sum_less_every_fade(three_clips, tmp_path):
    """Each fade overlaps the two clips it joins, so it takes fade_duration off
    the running time. Two joins over three two-second clips: 6 - 2 x 0.5 = 5."""
    out = tmp_path / "merged.mp4"
    merger.merge_clips(three_clips, out, "crossfade", 0.5)

    assert merger._get_duration(out) == pytest.approx(5.0, abs=0.1)


def test_crossfade_merge_keeps_its_audio(three_clips, tmp_path):
    """The audio is crossfaded alongside the video, so the merged file has to
    still carry a sound track as long as the picture."""
    out = tmp_path / "merged.mp4"
    merger.merge_clips(three_clips, out, "crossfade", 0.5)

    probe = ffmpeg_utils.run_ffmpeg([
        "ffprobe", "-v", "error",
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,duration",
        "-of", "csv=p=0",
        str(out),
    ])
    codec, duration = probe.stdout.decode().strip().split(",")
    assert codec == "aac"
    assert float(duration) == pytest.approx(5.0, abs=0.2)


def test_two_clip_crossfade_still_works(tmp_path):
    """The pair case is no longer a branch of its own - it is the chain with one
    join - so it needs pinning that it did not regress into the general path."""
    clips = [_clip(tmp_path / "a.mp4", 2, "red"), _clip(tmp_path / "b.mp4", 2, "green")]
    out = tmp_path / "merged.mp4"
    merger.merge_clips(clips, out, "crossfade", 0.5)

    assert merger._get_duration(out) == pytest.approx(3.5, abs=0.1)
