"""A clip's rendered artifacts must land where the clip itself points.

Story-mode clips and AI-mode clips are named differently on disk. Editing a clip
re-renders it, and if the re-render writes under a name the clip does not
reference, the edit succeeds while the video the user watches never changes.

These exercise the user-visible loop: edit the clip, then fetch what the clip's
own preview URL serves.
"""

from unittest.mock import patch

import pytest

from app.db_models import ClipRecord, JobRecord, Project


def _mock_extract_clip(source, start, end, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(f"extracted:{start}-{end}".encode())
    return output


def _mock_crop_to_vertical(input_path, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(input_path.read_bytes().replace(b"extracted", b"cropped"))
    return output_path


def _mock_export_for_platform(input_path, platform, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(input_path.read_bytes())
    return output_path


def _mock_render_preview(input_path, output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(input_path.read_bytes())
    return output_path


_service_patches = {
    "app.services.extractor.extract_clip": _mock_extract_clip,
    "app.services.cropper.crop_to_vertical": _mock_crop_to_vertical,
    "app.services.exporter.export_for_platform": _mock_export_for_platform,
    "app.services.exporter.render_preview": _mock_render_preview,
}


def _apply_patches():
    patchers = []
    for target, replacement in _service_patches.items():
        p = patch(target, side_effect=replacement)
        p.start()
        patchers.append(p)
    return patchers


def _stop_patches(patchers):
    for p in patchers:
        p.stop()


async def _setup_clip(db, *, job_id, clip_id, mode, artifact_name):
    """A completed job with one already-rendered clip, as the pipeline leaves it."""
    from app.config import settings

    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Naming Test"))
    await db.flush()
    db.add(JobRecord(
        id=job_id,
        user_id="user-1",
        project_id=f"{job_id}-proj",
        source_type="upload",
        status="complete",
        platforms="instagram",
        mode=mode,
    ))
    await db.flush()
    db.add(ClipRecord(
        id=clip_id,
        job_id=job_id,
        index=0,
        artifact_name=artifact_name,
        title="Test Clip",
        start_time=10.0,
        end_time=40.0,
        duration=30.0,
        virality_score=7,
        preview_url=f"/api/clips/{job_id}/{artifact_name}_captioned.mp4",
    ))
    await db.flush()
    await db.commit()

    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "jobs" / job_id / "source.mp4").write_bytes(b"fake-video")
    # What the pipeline rendered the first time round.
    (clips_dir / f"{artifact_name}_captioned.mp4").write_bytes(b"original-render")


async def _preview_bytes(client, db, clip_id):
    """Fetch whatever the clip currently points at as its preview."""
    clip = await db.get(ClipRecord, clip_id)
    await db.refresh(clip)
    res = await client.get(clip.preview_url.replace("/api", "/api"))
    return res


@pytest.mark.asyncio
async def test_trimming_a_story_clip_updates_what_its_preview_plays(user_client, db):
    await _setup_clip(
        db, job_id="an-story-job", clip_id="an-story-clip",
        mode="story", artifact_name="story_001",
    )
    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/an-story-clip/trim",
            json={"start_time": 15.0, "end_time": 35.0},
        )
        assert res.status_code == 200
    finally:
        _stop_patches(patchers)

    preview = await _preview_bytes(user_client, db, "an-story-clip")
    assert preview.status_code == 200
    assert preview.content != b"original-render", (
        "the clip's preview still serves the pre-trim render"
    )
    assert b"15.0-35.0" in preview.content


@pytest.mark.asyncio
async def test_trimming_a_clip_predating_stored_names_still_updates_its_preview(
    user_client, db
):
    """Clips rendered before artifact names were recorded carry no name, and
    must keep resolving to the convention they were written under."""
    await _setup_clip(
        db, job_id="an-legacy-job", clip_id="an-legacy-clip",
        mode="ai", artifact_name="clip_001",
    )
    clip = await db.get(ClipRecord, "an-legacy-clip")
    clip.artifact_name = None
    await db.commit()

    patchers = _apply_patches()
    try:
        res = await user_client.post(
            "/api/clips/an-legacy-clip/trim",
            json={"start_time": 15.0, "end_time": 35.0},
        )
        assert res.status_code == 200
    finally:
        _stop_patches(patchers)

    preview = await _preview_bytes(user_client, db, "an-legacy-clip")
    assert preview.status_code == 200
    assert b"15.0-35.0" in preview.content


@pytest.mark.asyncio
async def test_deleting_a_story_clip_removes_its_files(user_client, db):
    from app.config import settings

    await _setup_clip(
        db, job_id="an-del-job", clip_id="an-del-clip",
        mode="story", artifact_name="story_001",
    )
    clips_dir = settings.data_dir / "jobs" / "an-del-job" / "clips"
    (clips_dir / "story_001_instagram.mp4").write_bytes(b"export")

    res = await user_client.post(
        "/api/clips/delete", json={"clip_ids": ["an-del-clip"]}
    )
    assert res.status_code == 200

    leftovers = sorted(p.name for p in clips_dir.glob("story_001*"))
    assert leftovers == [], f"deleted clip left its files behind: {leftovers}"


def _mock_merge_clips(paths, output, transition="cut", fade_duration=0.5):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"merged:" + b",".join(p.name.encode() for p in paths))
    return output


async def _await_job_settled(client, job_id, tasks_before):
    """Wait for the background merge run itself, then read the job once.

    Polling the job over HTTP while the run is writing is what this used to
    do, and it is a race on this suite's database: in-memory SQLite serves
    every session from one shared connection, so a poll request's session
    teardown can roll back whatever the run had written and not yet
    committed. That surfaced twice in CI - a job stuck in a live status, and
    a completed merge whose clip row had vanished - both with nothing wrong
    in the code under test. Awaiting the task leaves the run alone with the
    connection; the one read happens after the run has fully finished.
    """
    import asyncio

    launched = {
        t
        for t in asyncio.all_tasks() - tasks_before
        if t is not asyncio.current_task()
    }
    assert launched, f"merge job {job_id} started no background task"
    done, pending = await asyncio.wait(launched, timeout=10)
    assert not pending, f"merge job {job_id} never settled"
    res = await client.get(f"/api/jobs/{job_id}")
    return res.json()


@pytest.mark.asyncio
async def test_merging_story_clips_finds_their_source_files(user_client, db):
    from app.config import settings

    await _setup_clip(
        db, job_id="an-mrg-job", clip_id="an-mrg-clip-1",
        mode="story", artifact_name="story_001",
    )
    clips_dir = settings.data_dir / "jobs" / "an-mrg-job" / "clips"
    db.add(ClipRecord(
        id="an-mrg-clip-2",
        job_id="an-mrg-job",
        index=1,
        artifact_name="story_002",
        title="Second",
        start_time=50.0,
        end_time=70.0,
        duration=20.0,
        virality_score=7,
        preview_url="/api/clips/an-mrg-job/story_002_captioned.mp4",
    ))
    await db.commit()
    (clips_dir / "story_002_captioned.mp4").write_bytes(b"original-render-2")

    patchers = [
        patch("app.services.merger.merge_clips", side_effect=_mock_merge_clips),
        patch(
            "app.services.exporter.export_for_platform",
            side_effect=_mock_export_for_platform,
        ),
        patch(
            "app.services.exporter.render_preview",
            side_effect=_mock_render_preview,
        ),
    ]
    for p in patchers:
        p.start()
    try:
        import asyncio

        tasks_before = asyncio.all_tasks()
        res = await user_client.post(
            "/api/clips/merge",
            json={
                "clip_ids": ["an-mrg-clip-1", "an-mrg-clip-2"],
                "platforms": "instagram",
            },
        )
        assert res.status_code == 200
        merged_job_id = res.json()["job_id"]
        merged = await _await_job_settled(user_client, merged_job_id, tasks_before)
    finally:
        for p in patchers:
            p.stop()

    assert merged["status"] == "complete", (
        f"merge could not locate the story clips: {merged.get('error')}"
    )

    # The merged clip's files are written under "merged", so the record must say
    # so - otherwise deleting it addresses a name nothing was written under.
    merged_dir = settings.data_dir / "jobs" / merged_job_id / "clips"
    assert (merged_dir / "merged.mp4").exists()

    clips = (await user_client.get(f"/api/jobs/{merged_job_id}/clips")).json()["clips"]
    assert len(clips) == 1
    res = await user_client.post(
        "/api/clips/delete", json={"clip_ids": [clips[0]["id"]]}
    )
    assert res.status_code == 200

    leftovers = sorted(p.name for p in merged_dir.glob("merged*"))
    assert leftovers == [], f"deleted merged clip left its files behind: {leftovers}"


@pytest.mark.asyncio
async def test_a_story_clips_transcript_edit_is_what_its_transcript_reads_back(
    user_client, db
):
    """The editor writes the override under the clip's own name; every reader
    must look under that same name or the edit silently disappears."""
    from app.config import settings

    await _setup_clip(
        db, job_id="an-tr-job", clip_id="an-tr-clip",
        mode="story", artifact_name="story_001",
    )
    clips_dir = settings.data_dir / "jobs" / "an-tr-job" / "clips"
    (clips_dir / "story_001_cropped.mp4").write_bytes(b"cropped")

    patchers = [
        patch(
            "app.services.exporter.export_for_platform",
            side_effect=_mock_export_for_platform,
        )
    ]
    for p in patchers:
        p.start()
    try:
        res = await user_client.post(
            "/api/clips/an-tr-clip/edit-transcript",
            json={"words": [{"text": "edited", "start": 12.0, "end": 13.0}]},
        )
        assert res.status_code == 200
    finally:
        for p in patchers:
            p.stop()

    read_back = await user_client.get("/api/clips/an-tr-clip/transcript")
    assert read_back.status_code == 200
    assert [w["text"] for w in read_back.json()["words"]] == ["edited"]


@pytest.mark.asyncio
async def test_a_transcript_edit_saved_under_the_legacy_name_is_still_read(
    user_client, db
):
    """Overrides written before artifact names were recorded live under the
    index-derived name and must keep resolving."""
    import json

    from app.config import settings

    await _setup_clip(
        db, job_id="an-tr-legacy-job", clip_id="an-tr-legacy-clip",
        mode="story", artifact_name="story_001",
    )
    clips_dir = settings.data_dir / "jobs" / "an-tr-legacy-job" / "clips"
    (clips_dir / "clip_001_transcript.json").write_text(json.dumps({
        "words": [{"text": "legacy", "start": 12.0, "end": 13.0}]
    }))

    read_back = await user_client.get("/api/clips/an-tr-legacy-clip/transcript")
    assert read_back.status_code == 200
    assert [w["text"] for w in read_back.json()["words"]] == ["legacy"]
