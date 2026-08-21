"""A clip remembers the segments it was assembled from.

Story mode already builds clips out of several ranges of the source video, but
until the segments are stored the database only keeps the outer hull - so a
rendered multi-segment clip cannot be reopened, re-rendered, or transcribed
without silently reintroducing the footage between its segments.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.db_models import JobRecord, User
from app.event_bus import event_bus
from app.models import StorySegment, StorySuggestion, Transcript, TranscriptSegment, Word
from app.services.pipeline import PipelineDeps, run_pipeline


class _FakeFfmpeg:
    def __init__(self, name):
        self.name = name

    def _touch(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.name.encode())
        return path

    def _require(self, path) -> None:
        # ffmpeg fails when its input is not there, so this fails too. A
        # stand-in that quietly invents an output for a missing input passes
        # code that the real tool would reject.
        assert Path(path).exists(), f"{self.name} input missing: {path}"

    def extract_clip(self, source, start, end, output):
        self._require(source)
        return self._touch(output)

    def crop_to_vertical(self, input_path, output_path):
        self._require(input_path)
        return self._touch(output_path)

    def burn_captions(self, video_path, words, output_path, caption_style):
        self._require(video_path)
        return self._touch(output_path)

    def merge_clips(self, paths, output, transition="cut"):
        for path in paths:
            self._require(path)
        return self._touch(output)

    def export_for_platform(self, input_path, platform, output_path, max_duration=None):
        self._require(input_path)
        return self._touch(output_path)

    def render_preview(self, input_path, output_path):
        self._require(input_path)
        return self._touch(output_path)


class _FakeTranscriber:
    def transcribe(self, video_path: Path, job_dir: Path) -> Transcript:
        return Transcript(
            segments=[
                TranscriptSegment(
                    start=0.0, end=120.0, text="words",
                    words=[Word(start=float(i), end=float(i) + 0.5, text=f"w{i}",
                                probability=0.9)
                           for i in range(0, 120)],
                )
            ],
            language="en",
            duration=120.0,
        )


class _StoryAnalyzer:
    """Returns one story stitched from three separate moments."""

    segments = [(10.0, 20.0), (50.0, 65.0), (100.0, 110.0)]

    def analyze_story(self, transcript, system_prompt, min_dur, max_dur, user_prompt, *, model):
        return [
            StorySuggestion(
                segments=[
                    StorySegment(start_time=s, end_time=e) for s, e in self.segments
                ],
                title="Three moments",
                description="A story",
                narrative_arc="arc",
                virality_score=8,
                reasoning="because",
                transition="cut",
            )
        ]


async def _run_in_thread(func, *args, check_cancelled=None, on_queued=None, on_started=None, **kwargs):
    if on_started is not None:
        await on_started()
    return func(*args, **kwargs)


def _story_deps(tmp_path, session_maker):
    from app.services.storage import get_storage_backend

    svc = _FakeFfmpeg("svc")
    return PipelineDeps(
        downloader=SimpleNamespace(),
        transcriber=_FakeTranscriber(),
        analyzer=_StoryAnalyzer(),
        extractor=svc,
        cropper=svc,
        captioner=svc,
        audio_mixer=SimpleNamespace(),
        overlay=SimpleNamespace(),
        exporter=svc,
        merger=svc,
        run_in_thread=_run_in_thread,
        run_transcription_in_thread=_run_in_thread,
        storage_backend_factory=get_storage_backend,
        session_maker=session_maker,
        publish=event_bus.publish,
        data_dir=tmp_path,
    )


async def _run_story_job(db, tmp_path, job_id="seg-job"):
    from tests.conftest import TestSessionLocal

    db.add(JobRecord(
        id=job_id,
        user_id="user-1",
        source_type="upload",
        status="queued",
        platforms="instagram",
        mode="story",
        story_config='{"min_duration": 20, "max_duration": 180}',
    ))
    await db.commit()

    source = tmp_path / "jobs" / job_id / "source.mp4"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"fake-video")

    await run_pipeline(
        job_id, str(source), deps=_story_deps(tmp_path, TestSessionLocal)
    )
    return job_id


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_story_clip_remembers_every_segment_it_was_built_from(
    user_client, approved_user, db, tmp_path
):
    job_id = await _run_story_job(db, tmp_path)

    res = await user_client.get(f"/api/jobs/{job_id}/clips")
    assert res.status_code == 200
    clips = res.json()["clips"]
    assert len(clips) == 1

    assert [
        (s["start"], s["end"]) for s in clips[0]["segments"]
    ] == _StoryAnalyzer.segments


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_story_clips_duration_excludes_the_gaps_between_its_segments(
    user_client, approved_user, db, tmp_path
):
    """The hull spans the whole arc; the duration is only the footage kept.
    Confusing the two is what silently reintroduces or truncates material."""
    job_id = await _run_story_job(db, tmp_path, job_id="seg-job-2")

    clip = (await user_client.get(f"/api/jobs/{job_id}/clips")).json()["clips"][0]

    assert clip["start_time"] == 10.0
    assert clip["end_time"] == 110.0
    assert clip["duration"] == pytest.approx(10.0 + 15.0 + 10.0)
    assert clip["duration"] < clip["end_time"] - clip["start_time"]


@pytest.mark.asyncio
async def test_a_clip_predating_stored_segments_reads_as_one_segment(
    user_client, db
):
    """Clips rendered before segments were stored must not have to be
    special-cased by anything downstream."""
    from app.db_models import ClipRecord

    db.add(JobRecord(
        id="seg-legacy-job", user_id="user-1", source_type="upload",
        status="complete", platforms="instagram",
    ))
    await db.flush()
    db.add(ClipRecord(
        id="seg-legacy-clip", job_id="seg-legacy-job", index=0,
        title="Old clip", start_time=12.0, end_time=42.0, duration=30.0,
        virality_score=5,
    ))
    await db.commit()

    clip = (
        await user_client.get("/api/jobs/seg-legacy-job/clips")
    ).json()["clips"][0]

    assert [(s["start"], s["end"]) for s in clip["segments"]] == [(12.0, 42.0)]


def _mock_extract_clip(source, start, end, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"extracted")
    return output


def _mock_crop_to_vertical(input_path, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"cropped")
    return output_path


def _mock_export_for_platform(input_path, platform, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"exported")
    return output_path


def _mock_render_preview(input_path, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(input_path.read_bytes())
    return output_path


def _mock_merge_clips(paths, output, transition="cut"):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"".join(p.read_bytes() for p in paths))
    return output


def _render_patches():
    from unittest.mock import patch

    return [
        patch("app.services.extractor.extract_clip", side_effect=_mock_extract_clip),
        patch("app.services.cropper.crop_to_vertical", side_effect=_mock_crop_to_vertical),
        patch(
            "app.services.exporter.export_for_platform",
            side_effect=_mock_export_for_platform,
        ),
        patch(
            "app.services.exporter.render_preview",
            side_effect=_mock_render_preview,
        ),
        # Splitting a multi-segment clip renders each half from several ranges,
        # so the halves are stitched - without this the real merger runs.
        patch("app.services.merger.merge_clips", side_effect=_mock_merge_clips),
    ]


async def _seed_multi_segment_clip(db, *, job_id, clip_id):
    """A rendered three-segment story clip, as the pipeline leaves it."""
    import json

    from app.config import settings
    from app.db_models import ClipRecord, Project

    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Segments Test"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type="upload", status="complete", platforms="instagram",
        mode="story",
    ))
    await db.flush()
    db.add(ClipRecord(
        id=clip_id, job_id=job_id, index=0, artifact_name="story_001",
        title="Three moments", start_time=10.0, end_time=110.0, duration=35.0,
        virality_score=8,
        segments=json.dumps(
            [{"start": s, "end": e} for s, e in _StoryAnalyzer.segments]
        ),
    ))
    await db.commit()

    source = settings.data_dir / "jobs" / job_id / "source.mp4"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"fake-video")


@pytest.mark.asyncio
async def test_trimming_a_multi_segment_clip_leaves_it_with_the_trimmed_range(
    user_client, db
):
    """Trim re-renders from one range, so the clip must stop claiming the
    segments it no longer contains - and duration must stay their sum."""
    await _seed_multi_segment_clip(db, job_id="seg-trim-job", clip_id="seg-trim-clip")

    patchers = _render_patches()
    for p in patchers:
        p.start()
    try:
        res = await user_client.post(
            "/api/clips/seg-trim-clip/trim",
            json={"start_time": 15.0, "end_time": 35.0},
        )
        assert res.status_code == 200
    finally:
        for p in patchers:
            p.stop()

    clip = (await user_client.get("/api/jobs/seg-trim-job/clips")).json()["clips"][0]
    assert [(s["start"], s["end"]) for s in clip["segments"]] == [(15.0, 35.0)]
    assert clip["duration"] == pytest.approx(
        sum(e - s for s, e in [(15.0, 35.0)])
    )


@pytest.mark.asyncio
async def test_splitting_a_multi_segment_clip_gives_both_halves_their_own_range(
    user_client, db
):
    await _seed_multi_segment_clip(db, job_id="seg-split-job", clip_id="seg-split-clip")

    patchers = _render_patches()
    for p in patchers:
        p.start()
    try:
        res = await user_client.post(
            "/api/clips/seg-split-clip/split", json={"clip_offset": 20.0}
        )
        assert res.status_code == 200
    finally:
        for p in patchers:
            p.stop()

    clips = (await user_client.get("/api/jobs/seg-split-job/clips")).json()["clips"]
    assert len(clips) == 2
    # The clip is [(10,20), (50,65), (100,110)]. Twenty seconds into the
    # rendered clip the viewer is ten seconds into the middle segment, at
    # source time 60, so that segment is divided and the rest distributed. The
    # halves keep their gaps rather than collapsing to a span, which would drag
    # the discarded footage back in.
    assert [(s["start"], s["end"]) for s in clips[0]["segments"]] == [(10.0, 20.0), (50.0, 60.0)]
    assert [(s["start"], s["end"]) for s in clips[1]["segments"]] == [(60.0, 65.0), (100.0, 110.0)]
    for c in clips:
        assert c["duration"] == pytest.approx(
            sum(s["end"] - s["start"] for s in c["segments"])
        )


@pytest.mark.asyncio
async def test_the_clip_library_reports_the_same_segments_as_the_job_view(
    user_client, db
):
    """The clip card is shared across views, so its inputs must be too."""
    await _seed_multi_segment_clip(db, job_id="seg-lib-job", clip_id="seg-lib-clip")

    from_job = (
        await user_client.get("/api/jobs/seg-lib-job/clips")
    ).json()["clips"][0]["segments"]
    library = (await user_client.get("/api/clip-library")).json()["clips"]

    assert [c["id"] for c in library] == ["seg-lib-clip"]
    assert library[0]["segments"] == from_job
