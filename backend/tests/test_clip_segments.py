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

    def extract_clip(self, source, start, end, output, padding=0.5):
        return self._touch(output)

    def crop_to_vertical(self, input_path, output_path):
        return self._touch(output_path)

    def burn_captions(self, video_path, words, output_path, caption_style):
        return self._touch(output_path)

    def merge_clips(self, paths, output, transition="cut"):
        return self._touch(output)

    def export_for_platform(self, input_path, platform, output_path, max_duration=None):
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

    def analyze_story(self, transcript, system_prompt, min_dur, max_dur, user_prompt):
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


async def _run_in_thread(func, *args, check_cancelled=None):
    return func(*args)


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
