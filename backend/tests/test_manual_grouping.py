"""Manual mode can mark several selected ranges as one clip.

Manual mode already lets a user pick ranges of the source video, but each range
became its own clip. Grouping lets several ranges form a single multi-segment
clip - the shape the renderer has always supported and story mode already
produces.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.db_models import JobRecord
from app.event_bus import event_bus
from app.models import Transcript, TranscriptSegment, Word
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
            segments=[TranscriptSegment(
                start=0.0, end=200.0, text="w",
                words=[Word(start=float(i), end=float(i) + 0.5, text=f"w{i}", probability=0.9)
                       for i in range(0, 200)],
            )],
            language="en", duration=200.0,
        )


async def _run_in_thread(func, *args, check_cancelled=None, on_queued=None, on_started=None, **kwargs):
    if on_started is not None:
        await on_started()
    return func(*args, **kwargs)


def _deps(tmp_path, session_maker):
    from app.services.storage import get_storage_backend

    svc = _FakeFfmpeg("svc")
    return PipelineDeps(
        downloader=SimpleNamespace(), transcriber=_FakeTranscriber(),
        analyzer=SimpleNamespace(), extractor=svc, cropper=svc, captioner=svc,
        audio_mixer=SimpleNamespace(), overlay=SimpleNamespace(), exporter=svc,
        merger=svc, run_in_thread=_run_in_thread,
        run_transcription_in_thread=_run_in_thread,
        storage_backend_factory=get_storage_backend, session_maker=session_maker,
        publish=event_bus.publish, data_dir=tmp_path,
    )


async def _run_manual_job(db, tmp_path, job_id, manual_segments):
    from tests.conftest import TestSessionLocal

    db.add(JobRecord(
        id=job_id, user_id="user-1", source_type="upload", status="queued",
        platforms="instagram", mode="manual",
        manual_segments=json.dumps(manual_segments),
    ))
    await db.commit()

    source = tmp_path / "jobs" / job_id / "source.mp4"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"src")

    await run_pipeline(job_id, str(source), deps=_deps(tmp_path, TestSessionLocal))
    return job_id


async def _clips(client, job_id):
    res = await client.get(f"/api/jobs/{job_id}/clips")
    assert res.status_code == 200
    return sorted(res.json()["clips"], key=lambda c: c["index"])


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_grouped_ranges_become_one_multi_segment_clip(
    user_client, approved_user, db, tmp_path
):
    await _run_manual_job(db, tmp_path, "mg-job-1", [
        {"start": 10.0, "end": 20.0, "group": "a"},
        {"start": 50.0, "end": 65.0, "group": "a"},
        {"start": 90.0, "end": 100.0, "group": "a"},
    ])

    clips = await _clips(user_client, "mg-job-1")
    assert len(clips) == 1
    assert [(s["start"], s["end"]) for s in clips[0]["segments"]] == [
        (10.0, 20.0), (50.0, 65.0), (90.0, 100.0)
    ]
    assert clips[0]["duration"] == pytest.approx(10.0 + 15.0 + 10.0)
    assert clips[0]["start_time"] == 10.0
    assert clips[0]["end_time"] == 100.0


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_ungrouped_ranges_still_become_one_clip_each(
    user_client, approved_user, db, tmp_path
):
    await _run_manual_job(db, tmp_path, "mg-job-2", [
        {"start": 10.0, "end": 20.0},
        {"start": 50.0, "end": 60.0},
    ])

    clips = await _clips(user_client, "mg-job-2")
    assert len(clips) == 2
    assert [(s["start"], s["end"]) for s in clips[0]["segments"]] == [(10.0, 20.0)]
    assert [(s["start"], s["end"]) for s in clips[1]["segments"]] == [(50.0, 60.0)]


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_grouped_and_ungrouped_ranges_mix(
    user_client, approved_user, db, tmp_path
):
    await _run_manual_job(db, tmp_path, "mg-job-3", [
        {"start": 10.0, "end": 20.0, "group": "a"},
        {"start": 30.0, "end": 40.0},
        {"start": 50.0, "end": 60.0, "group": "a"},
    ])

    clips = await _clips(user_client, "mg-job-3")
    assert len(clips) == 2
    grouped = [c for c in clips if len(c["segments"]) == 2][0]
    assert [(s["start"], s["end"]) for s in grouped["segments"]] == [(10.0, 20.0), (50.0, 60.0)]


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_a_group_keeps_the_order_the_user_arranged(
    user_client, approved_user, db, tmp_path
):
    """A user may deliberately put a later moment first. The rendered order is
    theirs, not chronological."""
    await _run_manual_job(db, tmp_path, "mg-job-4", [
        {"start": 90.0, "end": 100.0, "group": "a"},
        {"start": 10.0, "end": 20.0, "group": "a"},
    ])

    clips = await _clips(user_client, "mg-job-4")
    assert len(clips) == 1
    assert [(s["start"], s["end"]) for s in clips[0]["segments"]] == [
        (90.0, 100.0), (10.0, 20.0)
    ]
    # The recorded span is still the outer bound of the material used, not the
    # first start and last end, which would record a start after the end.
    assert clips[0]["start_time"] == 10.0
    assert clips[0]["end_time"] == 100.0


async def _project(client) -> str:
    res = await client.post("/api/projects", json={"name": "Grouping"})
    assert res.status_code in (200, 201), res.text
    return res.json()["id"]


@pytest.mark.asyncio
async def test_overlapping_ranges_in_one_group_are_rejected(user_client):
    """Stitching overlapping ranges would play the same footage twice."""
    project_id = await _project(user_client)
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=abc",
            "project_id": project_id,
            "mode": "manual",
            "manual_segments": json.dumps([
                {"start": 10.0, "end": 30.0, "group": "a"},
                {"start": 20.0, "end": 40.0, "group": "a"},
            ]),
        },
    )
    assert res.status_code == 400
    assert "overlap" in res.json()["detail"]


@pytest.mark.asyncio
async def test_ranges_in_different_groups_may_overlap(user_client):
    """Two separate clips may legitimately cover the same moment."""
    project_id = await _project(user_client)
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=abc",
            "project_id": project_id,
            "mode": "manual",
            "manual_segments": json.dumps([
                {"start": 10.0, "end": 30.0, "group": "a"},
                {"start": 20.0, "end": 40.0, "group": "b"},
            ]),
        },
    )
    assert res.status_code in (200, 201), res.text
