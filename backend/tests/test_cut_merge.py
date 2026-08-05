"""A plain-cut merge copies the streams when the clips already agree.

A cut adds nothing to the pictures - it only decides which one follows which -
so re-encoding every frame to make one is a whole pass of work for a result
identical to the input. Clips out of this pipeline's own crop and caption
stages agree on every codec parameter by construction, which is exactly the
case ffmpeg's concat demuxer can staple together with a stream copy.

The tests run real ffmpeg, because a copy-concat is the kind of change an argv
assertion cannot vouch for: pieces whose sequence headers disagree produce a
file that probes fine and falls apart on playback, so the output has to be
decoded packet by packet to know it is right.
"""

import pytest

from app.services import ffmpeg_utils, merger


@pytest.fixture(autouse=True)
def _force_libx264(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "_use_nvenc", False)


def _clip(path, duration=2, colour="red", size="128x128", profile="main", audio=True):
    audio_in = (
        ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        if audio
        else []
    )
    audio_args = ["-c:a", "aac"] if audio else ["-an"]
    ffmpeg_utils.run_ffmpeg([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=c={colour}:size={size}:rate=30:duration={duration}",
        *audio_in,
        "-shortest",
        # veryfast rather than ultrafast: ultrafast turns off the tools that
        # separate the profiles, so every clip comes out Constrained Baseline
        # whatever -profile:v asked for, and the mismatch cases below would be
        # testing nothing.
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-profile:v", profile, "-level:v", "3.1",
        *audio_args,
        str(path),
    ])
    return path


@pytest.fixture
def three_clips(tmp_path):
    return [
        _clip(tmp_path / "a.mp4", colour="red"),
        _clip(tmp_path / "b.mp4", colour="green"),
        _clip(tmp_path / "c.mp4", colour="blue"),
    ]


def _decode_errors(path):
    """Decode every packet. The only honest check on a copy-concat: a file whose
    segments disagree probes with the right duration and frame count and still
    falls apart when something actually reads the pictures."""
    result = ffmpeg_utils.run_ffmpeg(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"]
    )
    return result.stderr.decode("utf-8", "replace").strip()


def _stream_duration(path, kind):
    probe = ffmpeg_utils.run_ffmpeg([
        "ffprobe", "-v", "error",
        "-select_streams", kind,
        "-show_entries", "stream=duration",
        "-of", "csv=p=0",
        str(path),
    ])
    return float(probe.stdout.decode().strip().rstrip(","))


# ---------- the decision ----------

def test_clips_from_one_encoder_are_copyable(three_clips):
    """The case the pipeline actually produces: several ranges of one source cut
    by the same stage with the same settings."""
    assert merger.concat_copyable(three_clips) is True


def test_a_differing_profile_is_not_copyable(tmp_path):
    """Profile lives in the H.264 sequence header, and a copy-concat keeps only
    the first clip's for the whole track, so a clip encoded at another profile
    would be decoded against the wrong one."""
    clips = [
        _clip(tmp_path / "a.mp4", profile="main"),
        _clip(tmp_path / "b.mp4", profile="baseline"),
    ]
    assert merger.concat_copyable(clips) is False


def test_a_differing_resolution_is_not_copyable(tmp_path):
    clips = [
        _clip(tmp_path / "a.mp4", size="128x128"),
        _clip(tmp_path / "b.mp4", size="160x128"),
    ]
    assert merger.concat_copyable(clips) is False


def test_a_clip_without_audio_is_not_copyable(tmp_path):
    """A stream copy joins track for track: a clip carrying no audio beside one
    that does is two different sets of streams, not one."""
    clips = [
        _clip(tmp_path / "a.mp4"),
        _clip(tmp_path / "b.mp4", audio=False),
    ]
    assert merger.concat_copyable(clips) is False


def test_an_unreadable_file_is_not_copyable(tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    assert merger.concat_copyable([_clip(tmp_path / "a.mp4"), broken]) is False


# ---------- the fast path ----------

def test_matching_clips_are_stream_copied(three_clips, tmp_path, monkeypatch):
    """One ffmpeg run, and it copies rather than encodes. The ffprobes that read
    each clip's parameters are not ffmpeg runs and do not count."""
    runs = []
    real_run = ffmpeg_utils.run_ffmpeg

    def recording_run(argv, **kwargs):
        if argv[0] == "ffmpeg":
            runs.append(argv)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(merger, "run_ffmpeg", recording_run)

    out = tmp_path / "merged.mp4"
    merger.merge_clips(three_clips, out, "cut")

    assert len(runs) == 1
    assert runs[0][runs[0].index("-c") + 1] == "copy"
    assert "-filter_complex" not in runs[0]
    assert "libx264" not in runs[0]


def test_the_joined_file_decodes_cleanly(three_clips, tmp_path):
    out = tmp_path / "merged.mp4"
    merger.merge_clips(three_clips, out, "cut")

    assert _decode_errors(out) == ""


def test_the_joined_length_is_the_sum_of_the_parts(three_clips, tmp_path):
    """A cut takes nothing off and adds nothing on. The re-encode used to round
    at every join; the copy carries each clip's frames through untouched."""
    out = tmp_path / "merged.mp4"
    merger.merge_clips(three_clips, out, "cut")

    expected = sum(merger._get_duration(c) for c in three_clips)
    assert merger._get_duration(out) == pytest.approx(expected, abs=0.05)


def test_the_sound_stays_beside_the_picture(three_clips, tmp_path):
    """The worry with stapling encoded audio together is that each piece's
    priming samples push the track a little further ahead of the video at every
    join. Over two joins the two tracks have to still end together."""
    out = tmp_path / "merged.mp4"
    merger.merge_clips(three_clips, out, "cut")

    assert _stream_duration(out, "a:0") == pytest.approx(
        _stream_duration(out, "v:0"), abs=0.05
    )


def test_the_concat_list_is_cleaned_up(three_clips, tmp_path):
    """The demuxer reads its inputs from a file on disk. Leaving it behind next
    to the clips is how a later step finds something it did not put there."""
    out = tmp_path / "merged.mp4"
    merger.merge_clips(three_clips, out, "cut")

    assert list(tmp_path.glob("*.txt")) == []


def test_the_list_is_cleaned_up_when_ffmpeg_fails(three_clips, tmp_path, monkeypatch):
    def failing_run(argv, **kwargs):
        if argv[0] == "ffmpeg":
            raise RuntimeError("ffmpeg command failed")
        return ffmpeg_utils.run_ffmpeg(argv, **kwargs)

    monkeypatch.setattr(merger, "run_ffmpeg", failing_run)

    with pytest.raises(RuntimeError):
        merger.merge_clips(three_clips, tmp_path / "merged.mp4", "cut")

    assert list(tmp_path.glob("*.txt")) == []


# ---------- the fallback ----------

def test_clips_that_disagree_are_re_encoded(tmp_path, monkeypatch):
    """Nothing regresses for a set that cannot be copied: it takes the filter
    graph this stage always used, and still produces a playable file."""
    clips = [
        _clip(tmp_path / "a.mp4", profile="main"),
        _clip(tmp_path / "b.mp4", profile="baseline"),
    ]
    runs = []
    real_run = ffmpeg_utils.run_ffmpeg

    def recording_run(argv, **kwargs):
        if argv[0] == "ffmpeg":
            runs.append(argv)
        return real_run(argv, **kwargs)

    monkeypatch.setattr(merger, "run_ffmpeg", recording_run)

    out = tmp_path / "merged.mp4"
    merger.merge_clips(clips, out, "cut")

    assert len(runs) == 1
    assert "-filter_complex" in runs[0]
    assert _decode_errors(out) == ""


# ---------- the command ----------

def test_concat_copy_command_shape(tmp_path):
    argv = ffmpeg_utils.build_concat_copy_command(tmp_path / "list.txt", tmp_path / "o.mp4")

    assert argv[:2] == ["ffmpeg", "-y"]
    assert "-f" in argv and argv[argv.index("-f") + 1] == "concat"
    assert argv[argv.index("-safe") + 1] == "0"
    assert argv[argv.index("-c") + 1] == "copy"
    # The joined file can be the clip's preview, and a browser cannot report the
    # duration of an MP4 whose moov atom sits after the pictures.
    assert "-movflags" in argv and argv[argv.index("-movflags") + 1] == "+faststart"
    assert argv[-1] == str(tmp_path / "o.mp4")


def test_concat_list_names_every_input_in_order(tmp_path):
    paths = [tmp_path / "a.mp4", tmp_path / "b.mp4"]
    written = ffmpeg_utils.write_concat_list(paths, tmp_path / "list.txt")

    assert written.read_text().splitlines() == [f"file '{p}'" for p in paths]
