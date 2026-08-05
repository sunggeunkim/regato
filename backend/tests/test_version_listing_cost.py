"""What a clip's version list costs the object store.

Every clip card on a job page asks for its clip's versions the moment it
mounts, and for a clip nobody has versioned - which is every clip the pipeline
renders - that request migrates an "Original" entry into being. That migration
used to answer "does this clip have a captioned render?" by fetching the whole
video, and used to give the entry a clean file by fetching the clip's
uncaptioned video, copying it under a second name and uploading the copy.
Three whole videos moved per clip, on a page that mounts a card per clip.

These tests pin what the request moves rather than a byte count, because the
shape is the reason for the size: a yes/no question is a `head`, and the
clip's own render is named rather than duplicated.
"""
import json
from pathlib import Path

import pytest

from app.config import settings
from app.db_models import ClipRecord, JobRecord, Project


class _RecordingStorage:
    """A store that remembers which of its methods each key went through."""

    def __init__(self):
        self._store: dict[str, bytes] = {}
        self.ops: list[tuple[str, str]] = []
        self.bytes_moved = 0

    def upload(self, local_path, key):
        data = Path(local_path).read_bytes()
        self._store[key] = data
        self.bytes_moved += len(data)
        self.ops.append(("upload", key))

    def download(self, key, local_path):
        if Path(local_path).exists() or key not in self._store:
            self.ops.append(("download", key))
            return
        Path(local_path).parent.mkdir(parents=True, exist_ok=True)
        Path(local_path).write_bytes(self._store[key])
        self.bytes_moved += len(self._store[key])
        self.ops.append(("download", key))

    def head(self, key):
        self.ops.append(("head", key))
        return key in self._store

    def delete(self, key):
        self._store.pop(key, None)
        self.ops.append(("delete", key))

    def delete_prefix(self, prefix):
        self.delete_prefixes(prefix, [prefix])

    def delete_prefixes(self, root, prefixes):
        self.ops.append(("delete_prefixes", root))

    def stream(self, key, range_header=None, if_none_match=None):
        return None

    def keys_by(self, op):
        return [key for name, key in self.ops if name == op]


VIDEO = b"v" * (256 * 1024)


async def _job_with_rendered_clip(db, slug, *, edit_base="clip_001_cropped.mp4", segments=None):
    """A finished single-clip job, under ids of this test's own.

    Every test in the suite shares one `data_dir`, and a migration turns on
    whether the clip's captioned video is there - so a job id another test also
    used would answer from that test's leftovers.
    """
    job_id, clip_id, project_id = f"{slug}-job", f"{slug}-clip", f"{slug}-proj"
    project = Project(id=project_id, user_id="user-1", name="Version cost")
    db.add(project)
    await db.flush()
    db.add(
        JobRecord(
            id=job_id,
            user_id="user-1",
            project_id=project_id,
            source_type="upload",
            status="complete",
            platforms="youtube",
        )
    )
    await db.flush()
    db.add(
        ClipRecord(
            id=clip_id,
            job_id=job_id,
            index=0,
            title="Clip",
            description="",
            start_time=0.0,
            end_time=10.0,
            duration=10.0,
            virality_score=5,
            reasoning="",
            artifact_name="clip_001",
            edit_base_filename=edit_base,
            segments=json.dumps(segments) if segments else None,
        )
    )
    await db.commit()
    return job_id, clip_id


def _seed_store(rec, job_id, clip_name="clip_001"):
    """The objects a finished render leaves behind, with nothing local."""
    rec._store[f"jobs/{job_id}/clips/{clip_name}_captioned.mp4"] = VIDEO
    rec._store[f"jobs/{job_id}/clips/{clip_name}_cropped.mp4"] = VIDEO
    rec._store[f"jobs/{job_id}/transcript.json"] = json.dumps(
        {"segments": [{"words": [{"text": "hi", "start": 1.0, "end": 1.4}]}]}
    ).encode()


@pytest.fixture
def recording_store():
    from app.services import storage

    rec = _RecordingStorage()
    storage._backend_instance = rec
    return rec


@pytest.mark.asyncio
async def test_listing_versions_never_fetches_a_clip_video(user_client, db, recording_store):
    """The migration asks whether the captioned render exists; it does not read it.

    A `head` carries no body. The download it replaces carried the whole clip.
    """
    await _job_with_rendered_clip(db, "novid")
    _seed_store(recording_store, "novid-job")

    res = await user_client.get("/api/clips/novid-clip/versions")
    assert res.status_code == 200, res.text

    videos = [k for k in recording_store.keys_by("download") if k.endswith(".mp4")]
    assert videos == []
    assert "jobs/novid-job/clips/clip_001_captioned.mp4" in recording_store.keys_by("head")


@pytest.mark.asyncio
async def test_listing_versions_stores_no_copy_of_the_clip(user_client, db, recording_store):
    """No second copy of the clip's video is written, here or in the store."""
    await _job_with_rendered_clip(db, "nocopy")
    _seed_store(recording_store, "nocopy-job")

    res = await user_client.get("/api/clips/nocopy-clip/versions")
    assert res.status_code == 200, res.text

    uploaded_videos = [k for k in recording_store.keys_by("upload") if k.endswith(".mp4")]
    assert uploaded_videos == []
    assert recording_store.bytes_moved < len(VIDEO)

    clips_dir = settings.data_dir / "jobs" / "nocopy-job" / "clips"
    assert not (clips_dir / "clip_001_clean_original.mp4").exists()


@pytest.mark.asyncio
async def test_original_version_names_the_clips_own_files(user_client, db, recording_store):
    """Both halves of "Original" point at the clip's own render.

    The captioned half always did; the clean half is now consistent with it
    rather than a duplicate of the file it would otherwise name.

    The active version being "Original" is what a card has to cope with: this
    listing runs for every clip on the page a moment after it mounts, so
    "Original is active" is the ordinary state of a clip nobody has versioned,
    not a special case. Its clean half naming the clip's own render is what lets
    the card keep showing the clip's poster - see `clipPreview.js`.
    """
    await _job_with_rendered_clip(db, "names")
    _seed_store(recording_store, "names-job")

    res = await user_client.get("/api/clips/names-clip/versions")
    body = res.json()
    assert body["active_version"] == "Original"
    original = body["versions"][0]
    assert original["captioned_filename"] == "clip_001_captioned.mp4"
    assert original["clean_filename"] == "clip_001_cropped.mp4"


@pytest.mark.asyncio
async def test_a_clip_with_no_recorded_edit_base_gets_no_clean_file(
    user_client, db, recording_store
):
    """A clip rendered before its video was recorded gets no clean half rather
    than a name guessed from a convention that may not hold for it."""
    await _job_with_rendered_clip(db, "noedit", edit_base=None, segments=[{"start": 0.0, "end": 4.0}, {"start": 6.0, "end": 10.0}])
    _seed_store(recording_store, "noedit-job")

    res = await user_client.get("/api/clips/noedit-clip/versions")
    assert res.json()["versions"][0]["clean_filename"] is None


@pytest.mark.asyncio
async def test_no_version_is_migrated_without_a_captioned_render(
    user_client, db, recording_store
):
    """The `head` answers no and nothing is written."""
    await _job_with_rendered_clip(db, "nocap")
    # Deliberately no captioned object.
    recording_store._store["jobs/nocap-job/clips/clip_001_cropped.mp4"] = VIDEO

    res = await user_client.get("/api/clips/nocap-clip/versions")
    assert res.json() == {"versions": [], "active_version": None}
    assert recording_store.keys_by("upload") == []


@pytest.mark.asyncio
async def test_a_second_listing_migrates_nothing(user_client, db, recording_store):
    """The migration is once per clip; the metadata it writes is what stops it."""
    await _job_with_rendered_clip(db, "second")
    _seed_store(recording_store, "second-job")

    assert (await user_client.get("/api/clips/second-clip/versions")).status_code == 200
    del recording_store.ops[:]

    res = await user_client.get("/api/clips/second-clip/versions")
    assert res.json()["versions"][0]["name"] == "Original"
    assert recording_store.keys_by("upload") == []


@pytest.mark.asyncio
async def test_deleting_the_migrated_original_keeps_the_clips_own_videos(
    user_client, db, recording_store
):
    """Removing a version must not remove the clip.

    "Original" names the clip's body and its edit base rather than snapshots of
    them, so a delete that swept a version's every named file took the clip's
    only playable video and the file every re-caption starts from.
    """
    await _job_with_rendered_clip(db, "keep")
    _seed_store(recording_store, "keep-job")

    assert (await user_client.get("/api/clips/keep-clip/versions")).status_code == 200

    clips_dir = settings.data_dir / "jobs" / "keep-job" / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    for name in ("clip_001_captioned.mp4", "clip_001_cropped.mp4"):
        (clips_dir / name).write_bytes(VIDEO)

    res = await user_client.delete("/api/clips/keep-clip/version/Original")
    assert res.status_code == 200, res.text
    assert res.json()["versions_remaining"] == 0

    for name in ("clip_001_captioned.mp4", "clip_001_cropped.mp4"):
        assert (clips_dir / name).exists(), name
        assert f"jobs/keep-job/clips/{name}" in recording_store._store, name

    # The version's own file is still the version's to remove.
    assert "jobs/keep-job/clips/clip_001_transcript_original.json" in [
        k for _, k in recording_store.ops if k.endswith("_transcript_original.json")
    ]


@pytest.mark.asyncio
async def test_deleting_a_saved_version_still_removes_its_own_files(user_client, db, recording_store):
    """The carve-out is for the clip's own renders, not for versions."""
    await _job_with_rendered_clip(db, "saved")
    clips_dir = settings.data_dir / "jobs" / "saved-job" / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    own = {
        "versions": [
            {
                "name": "Punchy",
                "created_at": "2026-01-01T00:00:00Z",
                "captioned_filename": "clip_001_captioned_punchy.mp4",
                "clean_filename": "clip_001_clean_punchy.mp4",
                "transcript_filename": "clip_001_transcript_punchy.json",
                "caption_style_filename": None,
            }
        ],
        "active_version": "Punchy",
    }
    (clips_dir / "clip_001_versions.json").write_text(json.dumps(own))
    for name in ("clip_001_captioned_punchy.mp4", "clip_001_clean_punchy.mp4"):
        (clips_dir / name).write_bytes(VIDEO)
        recording_store._store[f"jobs/saved-job/clips/{name}"] = VIDEO

    res = await user_client.delete("/api/clips/saved-clip/version/Punchy")
    assert res.status_code == 200, res.text

    for name in ("clip_001_captioned_punchy.mp4", "clip_001_clean_punchy.mp4"):
        assert not (clips_dir / name).exists(), name
        assert f"jobs/saved-job/clips/{name}" not in recording_store._store, name
