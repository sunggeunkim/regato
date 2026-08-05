"""What it costs to work out which words a clip says.

Two things sit between a job's transcript and a clip's sixty-odd words, and
both used to be charged for the whole video rather than for the clip.

The first is the filter itself: an hour of speech is about nine thousand words,
a clip is twenty-five seconds of it, and every word of the hour was validated
into a ``Word`` model before the filter looked at any of them.

The second is the document. A clip nobody has edited takes its words from the
job's own transcript, and that is every clip the pipeline renders - so the
batch version listing, which migrates a whole page of clips' ``Original``
entries on the first ask, fetched, read and parsed the same 400 KB document
once per card.

Measured through the real endpoint on a fresh twenty-clip job with an hour of
speech behind it: 1,056.8 ms against 112.3 ms.
"""

import json

import pytest

import app.routes.clips as clips_routes
from app.models import Word
from tests.test_batch_version_listing import _seed_job_with_clips
from tests.test_version_listing_cost import (
    _RecordingStorage,
    recording_store,  # noqa: F401  (fixture)
)


def _hour_of_speech(seconds: float = 3600.0, step: float = 0.4) -> list[dict]:
    """A word every ``step`` seconds, the shape Whisper writes."""
    words, t = [], 0.0
    while t < seconds:
        words.append({"text": "word", "start": round(t, 3), "end": round(t + step, 3)})
        t += step
    return words


def test_only_the_words_the_clip_keeps_are_built_into_models(monkeypatch):
    """The filter reads the raw entries; the model is for what survives it."""
    built = []

    def counting(**kwargs):
        built.append(kwargs)
        return Word(**kwargs)

    monkeypatch.setattr(clips_routes, "Word", counting)

    hour = _hour_of_speech()
    kept = clips_routes._gather_words_in_segments(hour, [(120.0, 145.0)])

    assert len(hour) == 9000
    assert 50 < len(kept) < 80, len(kept)
    assert len(built) == len(kept), (
        f"built {len(built)} models to keep {len(kept)} words"
    )


def test_the_filter_still_takes_exactly_the_words_inside_the_segments():
    """The rewrite must not move which words a clip says.

    A word is kept when it overlaps a segment at all, it belongs to the
    earliest segment it overlaps, and the result is ordered by where each
    segment plays rather than by source time.
    """
    raw = [
        {"text": "before", "start": 0.0, "end": 0.5},
        {"text": "second-half", "start": 20.5, "end": 21.0},
        {"text": "gap", "start": 12.0, "end": 12.5},
        {"text": "first-half", "start": 5.0, "end": 5.5},
        {"text": "seam", "start": 9.8, "end": 10.2},
        {"text": "after", "start": 99.0, "end": 99.5},
    ]
    # The clip plays its later range first, which manual grouping allows.
    got = clips_routes._gather_words_in_segments(raw, [(20.0, 25.0), (5.0, 10.0)])

    assert [(i, w.text) for i, w in got] == [
        (0, "second-half"),
        (1, "first-half"),
        (1, "seam"),
    ]


def test_a_word_touching_a_seam_belongs_to_the_earlier_segment_only():
    raw = [{"text": "seam", "start": 9.9, "end": 10.1}]
    got = clips_routes._gather_words_in_segments(raw, [(5.0, 10.0), (10.0, 15.0)])
    assert [(i, w.text) for i, w in got] == [(0, "seam")]


@pytest.mark.asyncio
async def test_a_batch_reads_the_job_transcript_once_however_many_clips_name_it(
    user_client, db, recording_store, monkeypatch  # noqa: F811
):
    """The document is the job's, not the clip's - so the batch reads it once."""
    reads: list[str] = []
    real = clips_routes._read_job_transcript_words

    async def counting(job_id: str):
        reads.append(job_id)
        return await real(job_id)

    monkeypatch.setattr(clips_routes, "_read_job_transcript_words", counting)

    await _seed_job_with_clips(db, "oneread", clips=6)
    for index in range(6):
        name = f"clip_{index:03d}"
        recording_store._store[f"jobs/oneread-job/clips/{name}_captioned.mp4"] = b"v"
    recording_store._store["jobs/oneread-job/transcript.json"] = json.dumps(
        {"segments": [{"words": _hour_of_speech(seconds=600.0)}]}, separators=(",", ":")
    ).encode()

    ids = ",".join(f"oneread-clip-{i}" for i in range(6))
    res = await user_client.get(f"/api/clips/versions?ids={ids}")
    assert res.status_code == 200, res.text
    assert len(res.json()["clips"]) == 6
    assert reads == ["oneread-job"], reads


@pytest.mark.asyncio
async def test_a_batch_spanning_two_jobs_reads_each_jobs_transcript(
    user_client, db, recording_store, monkeypatch  # noqa: F811
):
    """The library page mixes jobs; one shared read is one read per job."""
    reads: list[str] = []
    real = clips_routes._read_job_transcript_words

    async def counting(job_id: str):
        reads.append(job_id)
        return await real(job_id)

    monkeypatch.setattr(clips_routes, "_read_job_transcript_words", counting)

    for slug in ("twoja", "twojb"):
        await _seed_job_with_clips(db, slug, clips=2)
        for index in range(2):
            name = f"clip_{index:03d}"
            recording_store._store[f"jobs/{slug}-job/clips/{name}_captioned.mp4"] = b"v"
        recording_store._store[f"jobs/{slug}-job/transcript.json"] = json.dumps(
            {"segments": [{"words": _hour_of_speech(seconds=120.0)}]},
            separators=(",", ":"),
        ).encode()

    ids = "twoja-clip-0,twoja-clip-1,twojb-clip-0,twojb-clip-1"
    res = await user_client.get(f"/api/clips/versions?ids={ids}")
    assert res.status_code == 200, res.text
    assert sorted(reads) == ["twoja-job", "twojb-job"], reads


@pytest.mark.asyncio
async def test_the_shared_read_still_gives_each_clip_its_own_words(
    user_client, db, recording_store  # noqa: F811
):
    """One document, several clips: each Original entry carries its own words."""
    await _seed_job_with_clips(db, "ownwords", clips=3)
    for index in range(3):
        name = f"clip_{index:03d}"
        recording_store._store[f"jobs/ownwords-job/clips/{name}_captioned.mp4"] = b"v"
    # _seed_job_with_clips puts clip i at [i*30, i*30+25].
    recording_store._store["jobs/ownwords-job/transcript.json"] = json.dumps(
        {
            "segments": [
                {
                    "words": [
                        {"text": "zero", "start": 1.0, "end": 1.4},
                        {"text": "one", "start": 31.0, "end": 31.4},
                        {"text": "two", "start": 61.0, "end": 61.4},
                    ]
                }
            ]
        },
        separators=(",", ":"),
    ).encode()

    ids = "ownwords-clip-0,ownwords-clip-1,ownwords-clip-2"
    res = await user_client.get(f"/api/clips/versions?ids={ids}")
    assert res.status_code == 200, res.text

    from app.config import settings

    clips_dir = settings.data_dir / "jobs" / "ownwords-job" / "clips"
    for index, expected in enumerate(("zero", "one", "two")):
        name = f"clip_{index:03d}"
        stored = json.loads((clips_dir / f"{name}_transcript_original.json").read_text())
        assert [w["text"] for w in stored["words"]] == [expected], (index, stored)


def test_the_recording_store_is_the_one_the_other_cost_tests_use():
    """A guard on the import above: these tests only mean something against a
    store that records what it moved."""
    assert hasattr(_RecordingStorage, "head")
