"""Retrying an uploaded job with a new prompt.

Retrying reruns the work against the same video, so the new job needs that
video. For a YouTube source it is fetched again from the URL. For an upload
there is no URL to fetch from - the bytes only exist because someone sent them
once - so they have to be carried across, or the new job starts with nothing.
"""

import json
from unittest.mock import patch

import pytest

from app.db_models import JobRecord, Project
from app.models import Transcript, TranscriptSegment, Word


def _mock_extract_clip(source, start, end, output):
    # The real extractor fails without its input, so the stand-in must too -
    # otherwise a missing source video passes straight through the test.
    assert source.exists(), f"source video missing: {source}"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"extracted")
    return output


def _mock_crop_to_vertical(input_path, output_path):
    assert input_path.exists(), f"input missing: {input_path}"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"cropped")
    return output_path


def _mock_burn_captions(video_path, words, output_path, caption_style=None):
    assert video_path.exists(), f"input missing: {video_path}"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"captioned")
    return output_path


def _mock_export_for_platform(input_path, platform, output_path, max_duration=None):
    assert input_path.exists(), f"input missing: {input_path}"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"exported")
    return output_path


def _mock_render_preview(input_path, output_path):
    assert input_path.exists(), f"input missing: {input_path}"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(b"preview")
    return output_path


def _mock_transcribe(video_path, job_dir):
    assert video_path.exists(), f"source video missing: {video_path}"
    return Transcript(
        segments=[TranscriptSegment(
            start=0.0, end=60.0, text="hello",
            words=[Word(start=1.0, end=1.5, text="hello", probability=0.9)],
        )],
        language="en", duration=60.0,
    )


class _Suggestion:
    def __init__(self):
        self.start_time = 5.0
        self.end_time = 25.0
        self.title = "A clip"
        self.description = "d"
        self.virality_score = 7
        self.reasoning = "because"


def _mock_analyze(transcript, system_prompt, min_dur, max_dur, user_prompt, *, model):
    return [_Suggestion()]


def _mock_translate(transcript, target_language):
    return transcript


def _patches():
    return [
        patch("app.services.extractor.extract_clip", side_effect=_mock_extract_clip),
        patch("app.services.cropper.crop_to_vertical", side_effect=_mock_crop_to_vertical),
        patch("app.services.captioner.burn_captions", side_effect=_mock_burn_captions),
        patch("app.services.exporter.export_for_platform", side_effect=_mock_export_for_platform),
        patch("app.services.exporter.render_preview", side_effect=_mock_render_preview),
        # Never load a real model or run a real transcription.
        patch("app.services.transcriber.transcribe", side_effect=_mock_transcribe),
        patch("app.services.analyzer.analyze_transcript", side_effect=_mock_analyze),
        # New jobs record Korean captions by default; the mock transcript is
        # English, so the pipeline would otherwise call OpenAI.
        patch("app.services.translator.translate_transcript", side_effect=_mock_translate),
    ]


async def _settle(client, job_id, tasks_before):
    """Wait for the background pipeline run itself, then read the job once.

    Polling the job over HTTP while the run is writing is a race on this
    suite's database: in-memory SQLite serves every session from one shared
    connection, so a poll request's session teardown can roll back whatever
    the run had written and not yet committed. The same race was fixed the
    same way in test_clip_artifact_naming.py (PR #125). Awaiting the task
    leaves the run alone with the connection; the one read happens after the
    run has fully finished.
    """
    import asyncio

    launched = {
        t
        for t in asyncio.all_tasks() - tasks_before
        if t is not asyncio.current_task()
    }
    assert launched, f"retry of job {job_id} started no background task"
    done, pending = await asyncio.wait(launched, timeout=10)
    assert not pending, f"job {job_id} never settled"
    res = await client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200, res.text
    return res.json()


async def _uploaded_job(db, *, job_id, source_type="upload", source_url=None):
    from app.config import settings

    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Retry"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type=source_type, source_url=source_url,
        source_filename="talk.mp4" if source_type == "upload" else None,
        status="complete", platforms="instagram", mode="ai", title="Original",
    ))
    await db.flush()
    await db.commit()

    job_dir = settings.data_dir / "jobs" / job_id
    (job_dir / "clips").mkdir(parents=True, exist_ok=True)
    (job_dir / "source.mp4").write_bytes(b"the original upload")
    (job_dir / "transcript.json").write_text(json.dumps({"segments": []}))


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_retrying_an_uploaded_job_with_a_new_prompt_completes(user_client, db):
    """The whole point of a retry is that it runs. Asserting on completion and
    clips rather than on where the bytes came from, so this survives the later
    move to a shared source location."""
    await _uploaded_job(db, job_id="ru-job-1")

    patchers = _patches()
    for p in patchers:
        p.start()
    try:
        import asyncio

        tasks_before = asyncio.all_tasks()
        res = await user_client.post(
            "/api/jobs/ru-job-1/retry-with-prompt",
            json={"system_prompt": "Find the best bits", "title": "Second attempt"},
        )
        assert res.status_code == 200, res.text
        new_job_id = res.json()["job_id"]

        settled = await _settle(user_client, new_job_id, tasks_before)
    finally:
        for p in patchers:
            p.stop()

    assert settled["status"] == "complete", f"retry failed: {settled.get('error')}"
    assert len(settled["clips"]) == 1


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_retrying_a_youtube_job_with_a_new_prompt_still_works(user_client, db):
    """The YouTube path fetches from the URL and must be untouched by this."""
    await _uploaded_job(
        db, job_id="ru-job-2", source_type="youtube",
        source_url="https://youtube.com/watch?v=abc",
    )

    def _mock_download(url, output_path, job_id):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"downloaded")
        return output_path, "A video", 42

    patchers = _patches() + [
        patch("app.services.downloader.download_video", side_effect=_mock_download)
    ]
    for p in patchers:
        p.start()
    try:
        import asyncio

        tasks_before = asyncio.all_tasks()
        res = await user_client.post(
            "/api/jobs/ru-job-2/retry-with-prompt",
            json={"system_prompt": "Find the best bits"},
        )
        assert res.status_code == 200, res.text
        settled = await _settle(user_client, res.json()["job_id"], tasks_before)
    finally:
        for p in patchers:
            p.stop()

    assert settled["status"] == "complete", f"retry failed: {settled.get('error')}"
