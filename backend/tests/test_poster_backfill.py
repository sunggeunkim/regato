"""What a clip card costs when the clip has no poster.

A render cuts a poster for every clip it produces, but every clip rendered
before posters existed has none - and a card with nothing to show has to load
the video to draw anything. Measured in headless Chrome, twenty such cards pull
about 6 MB of each clip: 122 MB and twenty video requests, on every page view,
for ever.

So the poster is cut on the first ask instead. These pin that the cut happens,
that it comes off the clip's clean video rather than off whatever else is
lying about, that it happens once, that a clip with nothing to cut from says so
rather than guessing, and that both clip payloads name it.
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

    def upload(self, local_path, key):
        self._store[key] = Path(local_path).read_bytes()
        self.ops.append(("upload", key))

    def download(self, key, local_path):
        self.ops.append(("download", key))
        if Path(local_path).exists() or key not in self._store:
            return
        Path(local_path).parent.mkdir(parents=True, exist_ok=True)
        Path(local_path).write_bytes(self._store[key])

    def head(self, key):
        self.ops.append(("head", key))
        return key in self._store

    def delete(self, key):
        self._store.pop(key, None)

    def delete_prefix(self, prefix):
        self.delete_prefixes(prefix, [prefix])

    def delete_prefixes(self, root, prefixes):
        return None

    def stream(self, key, range_header=None, if_none_match=None):
        return None

    def keys_by(self, op):
        return [key for name, key in self.ops if name == op]


class _Cutter:
    """A stand-in for ffmpeg's still cut.

    It demands what the real one demands - a video to read - so this cannot pass
    on a handler that hands it a name of a file nobody wrote.
    """

    def __init__(self, *, fails: bool = False):
        self.cuts: list[tuple[str, float]] = []
        self.fails = fails

    def __call__(self, video_path, timestamp, output_path, width=480):
        if self.fails:
            raise RuntimeError("ffmpeg said no")
        assert Path(video_path).exists(), f"no video to cut a still from: {video_path}"
        self.cuts.append((Path(video_path).name, timestamp))
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"\xff\xd8\xff jpeg")
        return Path(output_path)


VIDEO = b"v" * (128 * 1024)


@pytest.fixture
def recording_store():
    from app.services import storage

    rec = _RecordingStorage()
    storage._backend_instance = rec
    return rec


@pytest.fixture
def cutter(monkeypatch):
    from app.routes import clips as clips_routes

    cut = _Cutter()
    monkeypatch.setattr(clips_routes, "write_frame_thumbnail", cut)
    return cut


async def _clip_without_a_poster(
    db, slug, *, edit_base="clip_001_cropped.mp4", segments=None, owner="user-1"
):
    """A finished clip from before posters existed: no `poster_url` on the record.

    Every test in the suite shares one `data_dir` and there is no per-test
    cleanup, so each test takes ids of its own - a job id another test also used
    would answer from that test's leftover files.
    """
    job_id, clip_id, project_id = f"{slug}-job", f"{slug}-clip", f"{slug}-proj"
    db.add(Project(id=project_id, user_id=owner, name="Poster backfill"))
    await db.flush()
    db.add(
        JobRecord(
            id=job_id,
            user_id=owner,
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
            preview_url=f"/api/clips/{job_id}/clip_001_captioned.mp4",
        )
    )
    await db.commit()
    return job_id, clip_id


def _seed_render(rec, job_id, clip_name="clip_001"):
    """The objects a render left behind before it cut posters."""
    rec._store[f"jobs/{job_id}/clips/{clip_name}_cropped.mp4"] = VIDEO
    rec._store[f"jobs/{job_id}/clips/{clip_name}_captioned.mp4"] = VIDEO


@pytest.mark.asyncio
async def test_a_clip_with_no_poster_gets_one_cut_on_the_first_ask(
    user_client, db, recording_store, cutter
):
    job_id, clip_id = await _clip_without_a_poster(db, "cutme")
    _seed_render(recording_store, job_id)

    res = await user_client.get(f"/api/clips/{clip_id}/poster")

    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith("image/jpeg")
    assert res.content.startswith(b"\xff\xd8\xff")
    assert len(cutter.cuts) == 1
    assert f"jobs/{job_id}/clips/clip_001_poster.jpg" in recording_store.keys_by("upload")


@pytest.mark.asyncio
async def test_the_still_comes_off_the_clip_s_clean_video(
    user_client, db, recording_store, cutter
):
    """The card opens on the clip's clean view, so a still carrying captions
    over a video that plays none would be a picture of a different clip."""
    job_id, clip_id = await _clip_without_a_poster(db, "cleanview")
    _seed_render(recording_store, job_id)

    res = await user_client.get(f"/api/clips/{clip_id}/poster")
    assert res.status_code == 200, res.text

    assert cutter.cuts == [("clip_001_cropped.mp4", 0.0)]


@pytest.mark.asyncio
async def test_the_poster_is_cut_once_however_often_it_is_asked_for(
    user_client, db, recording_store, cutter
):
    """The whole point is that a page stops paying per view: the cut is stored
    and recorded, so the second ask is a read and every later payload names the
    file directly rather than this handler."""
    job_id, clip_id = await _clip_without_a_poster(db, "onlyonce")
    _seed_render(recording_store, job_id)

    first = await user_client.get(f"/api/clips/{clip_id}/poster")
    second = await user_client.get(f"/api/clips/{clip_id}/poster")

    assert first.status_code == 200 and second.status_code == 200
    assert len(cutter.cuts) == 1

    page = await user_client.get(f"/api/jobs/{job_id}")
    assert page.status_code == 200, page.text
    assert page.json()["clips"][0]["poster_url"] == (
        f"/api/clips/{job_id}/clip_001_poster.jpg"
    )


@pytest.mark.asyncio
async def test_a_clip_with_no_clean_video_to_cut_from_says_so(
    user_client, db, recording_store, cutter
):
    """A clip made of several ranges that was rendered before the render
    recorded which file holds its whole video has no file this can honestly
    cut - and `{name}_cropped.mp4` there is a leftover from a render of a
    different shape. 404 rather than a picture of the wrong footage."""
    job_id, clip_id = await _clip_without_a_poster(
        db,
        "noedit",
        edit_base=None,
        segments=[{"start": 0.0, "end": 5.0}, {"start": 9.0, "end": 12.0}],
    )
    _seed_render(recording_store, job_id)

    res = await user_client.get(f"/api/clips/{clip_id}/poster")

    assert res.status_code == 404
    assert cutter.cuts == []


@pytest.mark.asyncio
async def test_a_cut_that_fails_leaves_the_card_to_load_the_video(
    user_client, db, recording_store, monkeypatch
):
    """A poster is decoration: a failed cut answers 404 and nothing is stored,
    rather than a broken image being recorded on the clip for ever."""
    from app.routes import clips as clips_routes

    monkeypatch.setattr(clips_routes, "write_frame_thumbnail", _Cutter(fails=True))
    job_id, clip_id = await _clip_without_a_poster(db, "cutfails")
    _seed_render(recording_store, job_id)

    res = await user_client.get(f"/api/clips/{clip_id}/poster")

    assert res.status_code == 404
    assert not any(k.endswith("_poster.jpg") for k in recording_store.keys_by("upload"))


@pytest.mark.asyncio
async def test_somebody_else_s_clip_has_no_poster_to_give(
    user_client, db, recording_store, cutter
):
    job_id, clip_id = await _clip_without_a_poster(db, "notyours", owner="admin-1")
    _seed_render(recording_store, job_id)

    res = await user_client.get(f"/api/clips/{clip_id}/poster")

    assert res.status_code == 404
    assert cutter.cuts == []


@pytest.mark.asyncio
async def test_both_clip_payloads_name_a_poster_for_a_clip_that_has_none(
    user_client, db, recording_store, cutter
):
    """A clip reaches the browser two ways - a job's own page and the clip
    library - and a poster missing from either is a page of cards loading whole
    videos to draw thumbnails."""
    job_id, clip_id = await _clip_without_a_poster(db, "bothways")
    _seed_render(recording_store, job_id)

    page = await user_client.get(f"/api/jobs/{job_id}")
    assert page.status_code == 200, page.text
    assert page.json()["clips"][0]["poster_url"] == f"/api/clips/{clip_id}/poster"

    library = await user_client.get("/api/clip-library")
    assert library.status_code == 200, library.text
    mine = [c for c in library.json()["clips"] if c["id"] == clip_id]
    assert mine and mine[0]["poster_url"] == f"/api/clips/{clip_id}/poster"


@pytest.mark.asyncio
async def test_both_clip_payloads_name_the_clip_s_own_clean_render(
    user_client, db, recording_store, cutter
):
    """A card decides whether the poster stands in for what it is about to play
    by comparing that video against this name, so it has to reach the browser
    both ways too. It is also the name the card used to guess from the clip's
    index, which is wrong for a clip that was split."""
    job_id, clip_id = await _clip_without_a_poster(
        db, "cleanname", edit_base="clip_002_a_cropped.mp4"
    )
    _seed_render(recording_store, job_id)

    page = await user_client.get(f"/api/jobs/{job_id}")
    assert page.status_code == 200, page.text
    assert page.json()["clips"][0]["clean_url"] == (
        f"/api/clips/{job_id}/clip_002_a_cropped.mp4"
    )

    library = await user_client.get("/api/clip-library")
    assert library.status_code == 200, library.text
    mine = [c for c in library.json()["clips"] if c["id"] == clip_id]
    assert mine and mine[0]["clean_url"] == f"/api/clips/{job_id}/clip_002_a_cropped.mp4"


@pytest.mark.asyncio
async def test_a_clip_with_no_knowable_clean_render_names_none(
    user_client, db, recording_store, cutter
):
    """The clip whose clean view cannot be named is the same clip whose poster
    cannot be cut - a multi-segment clip from before the render recorded which
    file holds its whole video. Naming a leftover would play a video of a
    different shape."""
    job_id, clip_id = await _clip_without_a_poster(
        db,
        "noclean",
        edit_base=None,
        segments=[{"start": 0.0, "end": 4.0}, {"start": 6.0, "end": 10.0}],
    )
    _seed_render(recording_store, job_id)

    page = await user_client.get(f"/api/jobs/{job_id}")
    assert page.status_code == 200, page.text
    assert page.json()["clips"][0]["clean_url"] is None


@pytest.mark.asyncio
async def test_a_clip_that_already_has_a_poster_names_the_file(user_client, db):
    """A clip the render cut one for names that file, so its card never reaches
    the cutting endpoint at all."""
    job_id, clip_id = await _clip_without_a_poster(db, "hasone")
    clip = await db.get(ClipRecord, clip_id)
    clip.poster_url = f"/api/clips/{job_id}/clip_001_poster.jpg"
    await db.commit()

    page = await user_client.get(f"/api/jobs/{job_id}")
    assert page.status_code == 200, page.text
    assert page.json()["clips"][0]["poster_url"] == (
        f"/api/clips/{job_id}/clip_001_poster.jpg"
    )


@pytest.mark.asyncio
async def test_a_poster_already_on_this_machine_is_served_without_cutting(
    user_client, db, recording_store, cutter
):
    """In local mode the file at its canonical path is the object, so a poster
    sitting there is the answer - no store round trip and no ffmpeg."""
    job_id, clip_id = await _clip_without_a_poster(db, "already")
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (clips_dir / "clip_001_poster.jpg").write_bytes(b"\xff\xd8\xff on disk")

    res = await user_client.get(f"/api/clips/{clip_id}/poster")

    assert res.status_code == 200
    assert res.content == b"\xff\xd8\xff on disk"
    assert cutter.cuts == []
