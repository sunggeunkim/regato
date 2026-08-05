"""What it costs to ask twice for something that has not changed.

Two things this app serves are asked for over and over and hardly ever differ
between two asks. A job's transcript is about 700 KB for an hour of speech, and
the browser fetches the whole of it on the job page and again on every clip
editor open - twenty-one times over a twenty-clip review. A clip's files are
worse: the poster on every card and the video behind it were served with
``no-store``, which forbids the browser from keeping a copy at all, so a page
view pulled every one of them again from scratch.

The answer is the one HTTP already has. Send a validator with the document; when
the browser offers that validator back, reply 304 with no body. These tests pin
that the validator is sent, that offering it back gets an empty 304, that it
moves the moment the file behind it changes (so nothing stale can be served),
that answering 304 does not read the document at all, and that the validator is
the same string a ``FileResponse`` hands out for the same file - a route that
answered 200 and 304 with two different validators would look fixed and buy
nothing, because the client's copy would never match.
"""

import json
import os
from pathlib import Path

import pytest
from fastapi.responses import FileResponse

from app.config import settings
from app.db_models import JobRecord
from app.services import http_cache, json_io


def _transcript(segments: int = 3) -> dict:
    return {
        "segments": [
            {
                "start": i * 2.0,
                "end": i * 2.0 + 1.8,
                "text": f"segment {i}",
                "words": [
                    {"start": i * 2.0, "end": i * 2.0 + 0.5, "text": "hello", "probability": 0.9}
                ],
            }
            for i in range(segments)
        ],
        "language": "en",
        "duration": segments * 2.0,
    }


async def _seed_job(db, job_id: str) -> None:
    db.add(
        JobRecord(
            id=job_id,
            user_id="user-1",
            source_type="upload",
            status="complete",
            title="A job",
        )
    )
    await db.commit()


def _write_transcript(job_id: str, data: dict) -> Path:
    path = settings.data_dir / "jobs" / job_id / "transcript.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, separators=(",", ":")))
    return path


def _write_clip_file(job_id: str, filename: str, body: bytes) -> Path:
    clips_dir = settings.data_dir / "jobs" / job_id / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    path = clips_dir / filename
    path.write_bytes(body)
    return path


# --- the validators themselves ---------------------------------------------


def test_a_validator_is_a_quoted_strong_entity_tag(tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"some video bytes")

    tag = http_cache.etag_for_stat(os.stat(path))

    assert tag.startswith('"') and tag.endswith('"'), "an entity tag is a quoted string"
    assert not tag.startswith("W/")


def test_a_file_validator_is_the_one_a_file_response_hands_out(tmp_path):
    """The 304 and the 200 must name the same version.

    A ``FileResponse`` derives its own ETag from the file's stat. If this module
    derived a different one, the browser would offer back a tag the route never
    recognises and every revalidation would come back as a full body - the fix
    would look applied and buy nothing.
    """
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"some video bytes")
    stat_result = os.stat(path)

    response = FileResponse(path=path, stat_result=stat_result)

    assert http_cache.etag_for_stat(stat_result) == response.headers["etag"]


def test_a_file_validator_moves_when_the_file_is_rewritten(tmp_path):
    """A re-caption rewrites a clip's video under the same name."""
    path = tmp_path / "clip_001_captioned.mp4"
    path.write_bytes(b"the first render")
    before = http_cache.etag_for_stat(os.stat(path))

    os.utime(path, (0, 0))  # a rewrite lands a new modification time
    path.write_bytes(b"a longer second render")

    assert http_cache.etag_for_stat(os.stat(path)) != before


@pytest.mark.parametrize(
    "offered,expected",
    [
        (None, False),
        ("", False),
        ('"abc"', True),
        ('W/"abc"', True),  # If-None-Match compares weakly
        ('"zzz", "abc"', True),
        ('"zzz"', False),
        ("*", True),  # "any version at all"
    ],
)
def test_what_the_client_offers_back_decides_whether_it_is_current(offered, expected):
    assert http_cache.is_unchanged(offered, '"abc"') is expected


def test_a_not_modified_answer_carries_no_body():
    response = http_cache.not_modified('"abc"')

    assert response.status_code == 304
    assert response.body == b""
    assert response.headers["etag"] == '"abc"'
    assert response.headers["cache-control"] == http_cache.CACHE_CONTROL


# --- the transcript endpoint ------------------------------------------------


@pytest.mark.asyncio
async def test_a_transcript_arrives_with_a_validator_and_permission_to_keep_it(db, user_client):
    await _seed_job(db, "cond-tx-1")
    _write_transcript("cond-tx-1", _transcript())

    res = await user_client.get("/api/jobs/cond-tx-1/transcript")

    assert res.status_code == 200
    assert res.headers["etag"]
    assert res.headers["cache-control"] == "private, no-cache"
    assert "no-store" not in res.headers["cache-control"]


@pytest.mark.asyncio
async def test_asking_again_for_an_unchanged_transcript_sends_no_document(db, user_client):
    """The clip editor's fetch, on the second and every later editor open."""
    await _seed_job(db, "cond-tx-2")
    data = _transcript(40)
    _write_transcript("cond-tx-2", data)

    first = await user_client.get("/api/jobs/cond-tx-2/transcript")
    second = await user_client.get(
        "/api/jobs/cond-tx-2/transcript",
        headers={"If-None-Match": first.headers["etag"]},
    )

    assert first.status_code == 200
    assert len(first.content) > 1000
    assert second.status_code == 304
    assert second.content == b""
    assert second.headers["etag"] == first.headers["etag"]


@pytest.mark.asyncio
async def test_answering_that_a_transcript_is_current_does_not_read_it(
    db, user_client, monkeypatch
):
    """The whole point of deciding from the stat rather than from the contents.

    A validator hashed from the document would mean reading all 700 KB back and
    hashing it on the event loop to answer "you already have this".
    """
    await _seed_job(db, "cond-tx-5")
    _write_transcript("cond-tx-5", _transcript(20))

    first = await user_client.get("/api/jobs/cond-tx-5/transcript")

    reads = []
    real_read = json_io.read_bytes

    async def counting_read(path):
        reads.append(path)
        return await real_read(path)

    monkeypatch.setattr(json_io, "read_bytes", counting_read)
    second = await user_client.get(
        "/api/jobs/cond-tx-5/transcript",
        headers={"If-None-Match": first.headers["etag"]},
    )

    assert second.status_code == 304
    assert reads == []


@pytest.mark.asyncio
async def test_an_edited_transcript_is_sent_in_full_on_the_next_ask(db, user_client):
    """Nothing stale: ``PATCH`` changes the bytes, so it changes the validator.

    This is the property the old ``no-store`` was reaching for, kept without
    forbidding the browser to hold a copy.
    """
    await _seed_job(db, "cond-tx-3")
    _write_transcript("cond-tx-3", _transcript())

    first = await user_client.get("/api/jobs/cond-tx-3/transcript")
    patched = await user_client.patch(
        "/api/jobs/cond-tx-3/transcript",
        json={"segments": [{"start": 0.0, "end": 1.0, "text": "corrected by hand"}]},
    )
    assert patched.status_code == 200

    second = await user_client.get(
        "/api/jobs/cond-tx-3/transcript",
        headers={"If-None-Match": first.headers["etag"]},
    )

    assert second.status_code == 200
    assert b"corrected by hand" in second.content
    assert second.headers["etag"] != first.headers["etag"]


@pytest.mark.asyncio
async def test_one_job_s_validator_does_not_answer_for_another_job(db, user_client):
    await _seed_job(db, "cond-tx-4a")
    await _seed_job(db, "cond-tx-4b")
    _write_transcript("cond-tx-4a", _transcript(2))
    _write_transcript("cond-tx-4b", _transcript(5))

    a = await user_client.get("/api/jobs/cond-tx-4a/transcript")
    b = await user_client.get(
        "/api/jobs/cond-tx-4b/transcript",
        headers={"If-None-Match": a.headers["etag"]},
    )

    assert b.status_code == 200
    assert b.json() == _transcript(5)


# --- the clip file route ----------------------------------------------------


@pytest.mark.asyncio
async def test_a_clip_file_may_be_kept_and_revalidated_rather_than_refetched(db, user_client):
    """The poster on every card and the video behind it.

    ``no-store`` meant a page view pulled all of them again; ``no-cache`` means
    it asks about all of them again, which is a round trip with no body.
    """
    await _seed_job(db, "cond-clip-1")
    _write_clip_file("cond-clip-1", "clip_001_poster.jpg", b"\xff\xd8\xff" + b"jpeg bytes")

    res = await user_client.get("/api/clips/cond-clip-1/clip_001_poster.jpg")

    assert res.status_code == 200
    assert res.headers["cache-control"] == "private, no-cache"
    assert "no-store" not in res.headers["cache-control"]
    assert res.headers["etag"]


@pytest.mark.asyncio
async def test_asking_again_for_an_unchanged_clip_file_sends_no_bytes(db, user_client):
    await _seed_job(db, "cond-clip-2")
    _write_clip_file("cond-clip-2", "clip_001_captioned.mp4", b"pretend this is 21 MB")

    first = await user_client.get("/api/clips/cond-clip-2/clip_001_captioned.mp4")
    second = await user_client.get(
        "/api/clips/cond-clip-2/clip_001_captioned.mp4",
        headers={"If-None-Match": first.headers["etag"]},
    )

    assert first.status_code == 200
    assert first.content == b"pretend this is 21 MB"
    assert second.status_code == 304
    assert second.content == b""


@pytest.mark.asyncio
async def test_a_re_rendered_clip_file_is_sent_in_full_on_the_next_ask(db, user_client):
    """A re-caption writes different video under the same name."""
    await _seed_job(db, "cond-clip-3")
    path = _write_clip_file("cond-clip-3", "clip_001_captioned.mp4", b"the first render")

    first = await user_client.get("/api/clips/cond-clip-3/clip_001_captioned.mp4")
    os.utime(path, (0, 0))
    path.write_bytes(b"a different render entirely")

    second = await user_client.get(
        "/api/clips/cond-clip-3/clip_001_captioned.mp4",
        headers={"If-None-Match": first.headers["etag"]},
    )

    assert second.status_code == 200
    assert second.content == b"a different render entirely"


@pytest.mark.asyncio
async def test_a_missing_clip_file_is_still_a_404(db, user_client):
    """The stat that builds the validator is also the existence check."""
    await _seed_job(db, "cond-clip-4")
    (settings.data_dir / "jobs" / "cond-clip-4" / "clips").mkdir(parents=True, exist_ok=True)

    res = await user_client.get("/api/clips/cond-clip-4/nothing_here.mp4")

    assert res.status_code == 404


@pytest.mark.asyncio
async def test_a_range_request_for_a_clip_file_still_gets_its_range(db, user_client):
    """A video player asks for bytes, not for the whole file."""
    await _seed_job(db, "cond-clip-5")
    _write_clip_file("cond-clip-5", "clip_001_captioned.mp4", b"0123456789")

    res = await user_client.get(
        "/api/clips/cond-clip-5/clip_001_captioned.mp4",
        headers={"Range": "bytes=2-5"},
    )

    assert res.status_code == 206
    assert res.content == b"2345"
