"""A captioned version must be burned onto the video the clip actually rendered.

A multi-segment clip has no plain ``{name}_cropped.mp4`` unless the render that
produced it wrote one. A file left under that name by an *earlier* render of the
same clip - one that had a different segment shape - is not the clip's video. The
old behaviour burned captions timed for the current clip onto that stale file and
returned 200, which is worse than failing: the user gets a plausible-looking video
whose captions do not match its audio.
"""

import json

import pytest

from app.db_models import ClipRecord, JobRecord, Project


def _mock_burn_captions(video_path, words, output_path, caption_style=None):
    """Stands in for ffmpeg, and demands what ffmpeg demands: a real input file."""
    assert video_path.exists(), f"burn_captions got a missing input: {video_path}"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"captioned-from:" + video_path.read_bytes())
    return output_path


async def _seed_clip(db, *, job_id, clip_id, segments, edit_base_filename=None):
    from app.config import settings

    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Captioned edit"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type="upload", status="complete", platforms="instagram", mode="ai",
    ))
    await db.flush()
    hull_start = segments[0][0]
    hull_end = segments[-1][1]
    db.add(ClipRecord(
        id=clip_id, job_id=job_id, index=0, artifact_name="clip_001",
        title="Clip", start_time=hull_start, end_time=hull_end,
        duration=sum(e - s for s, e in segments),
        virality_score=7,
        segments=json.dumps([{"start": s, "end": e} for s, e in segments]),
        edit_base_filename=edit_base_filename,
    ))
    await db.flush()
    await db.commit()

    job_dir = settings.data_dir / "jobs" / job_id
    clips_dir = job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "transcript.json").write_text(json.dumps({
        "segments": [{"start": 0.0, "end": 95.0, "text": "hi", "words": [
            {"text": "hello", "start": 12.0, "end": 13.0},
            {"text": "again", "start": 31.0, "end": 32.0},
            {"text": "and", "start": 55.0, "end": 56.0},
            {"text": "bye", "start": 85.0, "end": 86.0},
        ]}]
    }))
    return clips_dir


@pytest.mark.asyncio
async def test_a_stale_single_segment_render_is_never_captioned(user_client, db, monkeypatch):
    """The dangerous case: the leftover file exists, so the old code found it."""
    clips_dir = await _seed_clip(
        db, job_id="ce-job-1", clip_id="ce-clip-1",
        segments=[(10.0, 20.0), (30.0, 40.0)],
    )
    # Left behind by an earlier render of this clip as a single 10s-40s range.
    (clips_dir / "clip_001_cropped.mp4").write_bytes(b"stale-single-segment-render")

    calls = []

    def _spy(video_path, words, output_path, caption_style=None):
        calls.append(video_path)
        return _mock_burn_captions(video_path, words, output_path, caption_style)

    monkeypatch.setattr("app.services.captioner.burn_captions", _spy)

    res = await user_client.post(
        "/api/clips/ce-clip-1/generate-captioned-edit",
        json={"version_name": "v1"},
    )

    assert res.status_code == 409, res.text
    assert calls == [], f"captions were burned onto a stale render: {calls}"
    assert list(clips_dir.glob("*_captioned_v1.mp4")) == []
    assert list(clips_dir.glob("*_clean_v1.mp4")) == []


def _mock_extract_clip(source, start, end, output):
    assert source.exists(), f"extract got a missing source: {source}"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(f"[{start}-{end}]".encode())
    return output


def _mock_crop_to_vertical(input_path, output_path):
    assert input_path.exists(), f"crop got a missing input: {input_path}"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(input_path.read_bytes())
    return output_path


def _mock_merge_clips(paths, output, transition="cut"):
    for p in paths:
        assert p.exists(), f"merge got a missing input: {p}"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"".join(p.read_bytes() for p in paths))
    return output


def _mock_export_for_platform(input_path, platform, output_path, max_duration=None):
    assert input_path.exists(), f"export got a missing input: {input_path}"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(input_path.read_bytes())
    return output_path


def _mock_render_preview(input_path, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(input_path.read_bytes())
    return output_path


@pytest.mark.asyncio
async def test_a_trimmed_multi_segment_clip_is_captioned_from_its_own_video(
    user_client, db, monkeypatch
):
    """The whole path a user walks: trim a clip into two ranges, then ask for a
    captioned version. The captions must land on the two ranges stitched
    together - not on the pre-trim render sitting under the same old name."""
    from app.config import settings

    clips_dir = await _seed_clip(
        db, job_id="ce-job-2", clip_id="ce-clip-2", segments=[(10.0, 40.0)],
    )
    (settings.data_dir / "jobs" / "ce-job-2" / "source.mp4").write_bytes(b"src")
    (clips_dir / "clip_001_cropped.mp4").write_bytes(b"pre-trim-render")

    burned_from = []

    def _spy(video_path, words, output_path, caption_style=None):
        burned_from.append(video_path.read_bytes())
        return _mock_burn_captions(video_path, words, output_path, caption_style)

    monkeypatch.setattr("app.services.extractor.extract_clip", _mock_extract_clip)
    monkeypatch.setattr("app.services.cropper.crop_to_vertical", _mock_crop_to_vertical)
    monkeypatch.setattr("app.services.merger.merge_clips", _mock_merge_clips)
    monkeypatch.setattr("app.services.exporter.export_for_platform", _mock_export_for_platform)
    monkeypatch.setattr("app.services.exporter.render_preview", _mock_render_preview)
    monkeypatch.setattr("app.services.captioner.burn_captions", _spy)

    trim = await user_client.post(
        "/api/clips/ce-clip-2/trim",
        json={"segments": [{"start": 12.0, "end": 20.0}, {"start": 30.0, "end": 35.0}]},
    )
    assert trim.status_code == 200, trim.text

    res = await user_client.post(
        "/api/clips/ce-clip-2/generate-captioned-edit",
        json={"version_name": "v1"},
    )
    assert res.status_code == 200, res.text
    assert burned_from == [b"[12.0-20.0][30.0-35.0]"]


@pytest.mark.asyncio
async def test_a_multi_segment_half_of_a_split_is_captioned_from_its_own_video(
    user_client, db, monkeypatch
):
    """Split is the other way a clip changes segment shape, and the half that
    keeps several ranges has to be captionable too."""
    from app.config import settings

    await _seed_clip(
        db, job_id="ce-job-4", clip_id="ce-clip-4",
        segments=[(10.0, 20.0), (50.0, 60.0), (80.0, 90.0)],
        edit_base_filename="clip_001_cropped.mp4",
    )
    (settings.data_dir / "jobs" / "ce-job-4" / "source.mp4").write_bytes(b"src")

    monkeypatch.setattr("app.services.extractor.extract_clip", _mock_extract_clip)
    monkeypatch.setattr("app.services.cropper.crop_to_vertical", _mock_crop_to_vertical)
    monkeypatch.setattr("app.services.merger.merge_clips", _mock_merge_clips)
    monkeypatch.setattr("app.services.exporter.export_for_platform", _mock_export_for_platform)
    monkeypatch.setattr("app.services.exporter.render_preview", _mock_render_preview)

    # Split takes a position on the rendered clip, not a source time. This clip
    # plays 10s-20s then 50s-60s then 80s-90s, so ten seconds in is the moment
    # the second range starts.
    split = await user_client.post(
        "/api/clips/ce-clip-4/split", json={"clip_offset": 10.0}
    )
    assert split.status_code == 200, split.text

    listing = await user_client.get("/api/jobs/ce-job-4/clips")
    two_range_half = next(c for c in listing.json()["clips"] if len(c["segments"]) == 2)

    burned_from = []

    def _spy(video_path, words, output_path, caption_style=None):
        burned_from.append(video_path.read_bytes())
        return _mock_burn_captions(video_path, words, output_path, caption_style)

    monkeypatch.setattr("app.services.captioner.burn_captions", _spy)

    res = await user_client.post(
        f"/api/clips/{two_range_half['id']}/generate-captioned-edit",
        json={"version_name": "v1"},
    )
    assert res.status_code == 200, res.text
    assert burned_from == [b"[50.0-60.0][80.0-90.0]"]


@pytest.mark.parametrize("endpoint", ["re-caption", "edit-transcript"])
@pytest.mark.asyncio
async def test_re_exporting_never_falls_back_to_a_stale_render(
    user_client, db, monkeypatch, endpoint
):
    """Both of these re-export a clip from the same uncaptioned video, so both
    would otherwise publish a stale render as the clip's downloads."""
    clips_dir = await _seed_clip(
        db, job_id=f"ce-job-{endpoint}", clip_id=f"ce-clip-{endpoint}",
        segments=[(10.0, 20.0), (30.0, 40.0)],
    )
    (clips_dir / "clip_001_cropped.mp4").write_bytes(b"stale-single-segment-render")

    exported = []
    monkeypatch.setattr(
        "app.services.exporter.export_for_platform",
        lambda *args, **kwargs: exported.append(args),
    )

    body = (
        {"words": [{"text": "hello", "start": 12.0, "end": 13.0}]}
        if endpoint == "edit-transcript"
        else {}
    )
    res = await user_client.post(f"/api/clips/ce-clip-{endpoint}/{endpoint}", json=body)

    assert res.status_code == 409, res.text
    assert exported == []


class _RecordingService:
    """extractor / cropper / captioner / merger / exporter for the pipeline run.

    Each stand-in demands a real input file, the way its ffmpeg counterpart does,
    and carries its input's bytes forward so the finished file says which source
    ranges went into it."""

    def extract_clip(self, source, start, end, output):
        assert source.exists(), f"extract got a missing source: {source}"
        return _write(output, f"[{start}-{end}]".encode())

    def crop_to_vertical(self, input_path, output_path):
        return _write(output_path, _read(input_path))

    def burn_captions(self, video_path, words, output_path, caption_style=None):
        return _write(output_path, b"captioned(" + _read(video_path) + b")")

    def merge_clips(self, paths, output, transition="cut"):
        return _write(output, b"".join(_read(p) for p in paths))

    def export_for_platform(self, input_path, platform, output_path, max_duration=None):
        return _write(output_path, _read(input_path))

    def render_preview(self, input_path, output_path):
        return _write(output_path, _read(input_path))


def _read(path):
    assert path.exists(), f"a stage got a missing input: {path}"
    return path.read_bytes()


def _write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_story_clip_is_captioned_from_the_video_its_pipeline_run_made(
    user_client, db, monkeypatch
):
    """Story mode is where multi-segment clips come from in the first place, so
    a story clip has to be captionable straight off a pipeline run."""
    from types import SimpleNamespace

    from app.config import settings
    from app.event_bus import event_bus
    from app.job_repository import create_job
    from app.models import (
        StorySegment,
        StorySuggestion,
        Transcript,
        TranscriptSegment,
        Word,
    )
    from app.services.pipeline import PipelineDeps, run_pipeline
    from app.services.storage import get_storage_backend
    from tests.conftest import TestSessionLocal

    job_id = "ce-job-3"
    await create_job(
        db, job_id=job_id, user_id="user-1", source_type="youtube",
        source_url="https://example.com/v", platforms="instagram",
    )
    from app.job_repository import update_job

    await update_job(db, job_id, mode="story")
    await db.commit()

    words = [
        Word(start=1.0, end=2.0, text="Hello"),
        Word(start=6.0, end=7.0, text="world"),
    ]
    transcript = Transcript(
        duration=10.0,
        segments=[TranscriptSegment(start=0.0, end=10.0, text="Hello world", words=words)],
        language="en",
    )
    story = StorySuggestion(
        segments=[
            StorySegment(start_time=1.0, end_time=3.0, description="a"),
            StorySegment(start_time=6.0, end_time=8.0, description="b"),
        ],
        title="A Story",
        description="Two beats",
        narrative_arc="rise",
        virality_score=8,
        reasoning="good",
        transition="cut",
    )

    svc = _RecordingService()

    async def _inline(func, *args, check_cancelled=None, on_queued=None, on_started=None, **kwargs):
        if check_cancelled is not None:
            check_cancelled()
        if on_started is not None:
            await on_started()
        return func(*args, **kwargs)

    deps = PipelineDeps(
        downloader=SimpleNamespace(
            download_video=lambda url, out, jid: (_write(out, b"src"), "Title", 3)
        ),
        transcriber=SimpleNamespace(transcribe=lambda video_path, job_dir: transcript),
        analyzer=SimpleNamespace(analyze_story=lambda *a, **k: [story]),
        extractor=svc, cropper=svc, captioner=svc, merger=svc, exporter=svc,
        audio_mixer=SimpleNamespace(), overlay=SimpleNamespace(),
        run_in_thread=_inline,
        run_transcription_in_thread=_inline,
        storage_backend_factory=get_storage_backend,
        session_maker=TestSessionLocal,
        publish=event_bus.publish,
        data_dir=settings.data_dir,
    )

    await run_pipeline(job_id, "https://example.com/v", deps=deps)

    listing = await user_client.get(f"/api/jobs/{job_id}/clips")
    assert listing.status_code == 200, listing.text
    clip_id = listing.json()["clips"][0]["id"]

    burned_from = []

    def _spy(video_path, words_arg, output_path, caption_style=None):
        burned_from.append(_read(video_path))
        return _write(output_path, b"captioned")

    monkeypatch.setattr("app.services.captioner.burn_captions", _spy)

    res = await user_client.post(
        f"/api/clips/{clip_id}/generate-captioned-edit",
        json={"version_name": "v1"},
    )
    assert res.status_code == 200, res.text
    assert burned_from == [b"[1.0-3.0][6.0-8.0]"]


@pytest.mark.asyncio
async def test_merging_a_legacy_multi_segment_clip_ignores_a_stale_render(
    user_client, db, monkeypatch
):
    """Merging is the fourth consumer of a clip's uncaptioned video, and it used
    to name that file by the same convention. For a multi-segment clip rendered
    before the file was recorded, the file under that name is a leftover from a
    render of a different shape, and merging it in puts footage the user never
    chose into a finished video with no error anywhere."""
    from app.routes import clips as clips_routes

    recorded = await _seed_clip(
        db, job_id="mg-src-1", clip_id="mg-src-clip-1",
        segments=[(10.0, 20.0)], edit_base_filename="clip_001_cropped.mp4",
    )
    (recorded / "clip_001_cropped.mp4").write_bytes(b"first-clip-video")

    legacy = await _seed_clip(
        db, job_id="mg-src-2", clip_id="mg-src-clip-2",
        segments=[(10.0, 20.0), (30.0, 40.0)],
    )
    (legacy / "clip_001_cropped.mp4").write_bytes(b"stale-single-segment-render")
    (legacy / "clip_001.mp4").write_bytes(b"second-clip-extracted")

    real_run = clips_routes._run_merge_pipeline
    captured = {}

    async def _capture(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(clips_routes, "_run_merge_pipeline", _capture)

    res = await user_client.post(
        "/api/clips/merge",
        json={
            "clip_ids": ["mg-src-clip-1", "mg-src-clip-2"],
            "transition": "none",
            "platforms": ["instagram"],
        },
    )
    assert res.status_code == 200, res.text

    merged_from = []

    def _spy_merge(paths, output, transition="cut", fade_duration=0.5):
        merged_from.extend(_read(p) for p in paths)
        return _write(output, b"".join(_read(p) for p in paths))

    monkeypatch.setattr("app.services.merger.merge_clips", _spy_merge)
    monkeypatch.setattr(
        "app.services.exporter.export_for_platform",
        lambda input_path, platform, output_path, max_duration=None: _write(
            output_path, _read(input_path)
        ),
    )

    await real_run(**captured)

    assert merged_from == [b"first-clip-video", b"second-clip-extracted"]


@pytest.mark.asyncio
async def test_the_adopted_original_version_never_names_a_clean_file_it_did_not_write(
    user_client, db
):
    """The migration adopts a clip's first render as a version called "Original".

    It copies the clip's uncaptioned video to stand as that version's clean
    file, but it can only do that for a clip that recorded which file its render
    wrote. A clip from before that was recorded has a preview and no recorded
    base, so no copy happens - and a version naming a file nobody created is the
    same silent artefact this module exists to prevent. A caller downloading it
    gets a missing file rather than an error.
    """
    clips_dir = await _seed_clip(
        db, job_id="ce-job-orig", clip_id="ce-clip-orig",
        segments=[(10.0, 20.0), (30.0, 40.0)],
        edit_base_filename=None,  # rendered before the clip recorded its base
    )
    # A preview exists, so the migration runs. Its uncaptioned video does not.
    (clips_dir / "clip_001_captioned.mp4").write_bytes(b"the-preview")

    res = await user_client.get("/api/clips/ce-clip-orig/versions")
    assert res.status_code == 200, res.text

    original = next(
        v for v in res.json()["versions"] if v["name"] == "Original"
    )
    named = original["clean_filename"]
    assert named is None, (
        f"the version names {named!r} as its clean file, but nothing wrote it"
    )
    assert list(clips_dir.glob("*_clean_original.mp4")) == []
