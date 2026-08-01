"""A clip's words are the words inside its segments, on the rendered timeline.

A multi-segment clip is assembled from several ranges of the source video with
the material between them removed. Anything that reconstructs "what is said in
this clip" therefore has to gather per segment, not across the hull, and has to
shift the timings to account for the removed time - otherwise the subtitles
carry dialogue the viewer never hears and drift further out of sync after every
gap.
"""

import json

import pytest

from app.db_models import ClipRecord, JobRecord, Project


def _words(*specs):
    return [{"text": t, "start": s, "end": e} for t, s, e in specs]


async def _setup(db, *, job_id, clip_id, segments, hull, words, override=None, title="Clip"):
    """A clip plus a job transcript, and optionally a hand-edited override."""
    from app.config import settings

    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Segment Transcript"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type="upload", status="complete", platforms="instagram", mode="story",
    ))
    await db.flush()
    total = sum(e - s for s, e in segments)
    db.add(ClipRecord(
        id=clip_id, job_id=job_id, index=0, artifact_name="story_001",
        title=title, start_time=hull[0], end_time=hull[1], duration=total,
        virality_score=7,
        segments=json.dumps([{"start": s, "end": e} for s, e in segments]),
    ))
    await db.flush()
    await db.commit()

    job_dir = settings.data_dir / "jobs" / job_id
    (job_dir / "clips").mkdir(parents=True, exist_ok=True)
    (job_dir / "transcript.json").write_text(json.dumps({
        "segments": [{"start": 0.0, "end": 500.0, "text": "all", "words": words}]
    }))
    if override is not None:
        (job_dir / "clips" / "story_001_transcript.json").write_text(
            json.dumps({"words": override})
        )


@pytest.mark.asyncio
async def test_subtitles_for_a_multi_segment_clip_omit_the_gap_dialogue(
    user_client, db
):
    await _setup(
        db, job_id="sx-job-1", clip_id="sx-clip-1",
        segments=[(10.0, 20.0), (50.0, 60.0)],
        hull=(10.0, 60.0),
        words=_words(
            ("kept-one", 11.0, 12.0),
            ("gap-word", 30.0, 31.0),
            ("kept-two", 51.0, 52.0),
        ),
    )

    res = await user_client.get("/api/clips/sx-clip-1/subtitle?format=srt")
    assert res.status_code == 200, res.text
    body = res.text

    assert "kept-one" in body
    assert "kept-two" in body
    assert "gap-word" not in body, "dialogue from between the segments reached the subtitles"


@pytest.mark.asyncio
async def test_subtitle_timings_follow_the_rendered_clip_not_the_source(
    user_client, db
):
    """The second segment starts at 10s in the rendered clip, not at 40s, and no
    word may run past the clip's own duration."""
    await _setup(
        db, job_id="sx-job-2", clip_id="sx-clip-2",
        segments=[(10.0, 20.0), (50.0, 60.0)],
        hull=(10.0, 60.0),
        words=_words(
            ("first", 11.0, 12.0),
            ("second", 51.0, 52.0),
        ),
    )

    res = await user_client.get("/api/clips/sx-clip-2/subtitle?format=vtt")
    assert res.status_code == 200
    body = res.text

    # The cue opens at the first word: 11.0 is 1.0s into segment one.
    assert "00:00:01.000" in body
    # It closes at the last word. 52.0 is 2.0s into segment two, which begins
    # 10.0s into the rendered clip, so 12.0s - not 42.0s, which is where
    # subtracting the hull start would have put it.
    assert "00:00:12.000" in body
    assert "00:00:42.000" not in body
    # And nothing may run past the clip's own 20s duration.
    assert "00:00:4" not in body


@pytest.mark.asyncio
async def test_a_single_segment_clip_is_unchanged(user_client, db):
    await _setup(
        db, job_id="sx-job-3", clip_id="sx-clip-3",
        segments=[(10.0, 40.0)],
        hull=(10.0, 40.0),
        words=_words(("hello", 12.0, 13.0), ("outside", 45.0, 46.0)),
    )

    res = await user_client.get("/api/clips/sx-clip-3/subtitle?format=srt")
    assert res.status_code == 200
    body = res.text

    assert "hello" in body
    assert "outside" not in body
    assert "00:00:02,000" in body


@pytest.mark.asyncio
async def test_a_word_overhanging_the_first_segment_never_gets_a_negative_time(
    user_client, db
):
    """Only the part of a word inside the segment is played. A word that starts
    just before the clip does would otherwise rebase to a negative time, which
    SRT formats as a nonsense cue like -1:59:59,500."""
    await _setup(
        db, job_id="sx-job-6", clip_id="sx-clip-6",
        segments=[(10.0, 20.0), (50.0, 60.0)],
        hull=(10.0, 60.0),
        words=_words(
            ("straddler", 9.5, 10.3),
            ("later", 51.0, 52.0),
        ),
    )

    res = await user_client.get("/api/clips/sx-clip-6/subtitle?format=srt")
    assert res.status_code == 200
    body = res.text

    assert "straddler" in body
    assert "-" not in body.split("-->")[0], f"negative timestamp in {body!r}"
    assert "1:59:59" not in body
    # Trimmed to the segment, the word opens the clip at 0:00.
    assert body.startswith("1\n00:00:00,000 --> ")


@pytest.mark.asyncio
async def test_a_word_spanning_two_touching_segments_appears_once(user_client, db):
    """Segments are allowed to touch, and a word across that seam overlaps both.
    The viewer hears it once, so it must be subtitled once."""
    await _setup(
        db, job_id="sx-job-7", clip_id="sx-clip-7",
        segments=[(10.0, 20.0), (20.0, 30.0)],
        hull=(10.0, 30.0),
        words=_words(("seam", 19.5, 20.5)),
    )

    res = await user_client.get("/api/clips/sx-clip-7/subtitle?format=srt")
    assert res.status_code == 200
    body = res.text

    assert body.count("seam") == 1, f"seam word duplicated in {body!r}"


@pytest.mark.asyncio
async def test_a_clip_with_a_blank_title_is_named_after_its_artifact(user_client, db):
    """The analyzer can hand back an empty title, and the download still has to
    produce a file - named after the clip's artifact instead."""
    await _setup(
        db, job_id="sx-job-8", clip_id="sx-clip-8",
        segments=[(10.0, 20.0)],
        hull=(10.0, 20.0),
        words=_words(("hello", 11.0, 12.0)),
        title="",
    )

    res = await user_client.get("/api/clips/sx-clip-8/subtitle?format=srt")
    assert res.status_code == 200, res.text
    assert res.headers["content-disposition"] == 'attachment; filename="story_001.srt"'


@pytest.mark.asyncio
async def test_the_clip_transcript_view_also_excludes_gap_dialogue(user_client, db):
    """The editor reads the same words; it must not offer the user text that is
    not in their clip."""
    await _setup(
        db, job_id="sx-job-4", clip_id="sx-clip-4",
        segments=[(10.0, 20.0), (50.0, 60.0)],
        hull=(10.0, 60.0),
        words=_words(
            ("kept", 11.0, 12.0),
            ("gap-word", 30.0, 31.0),
        ),
    )

    res = await user_client.get("/api/clips/sx-clip-4/transcript")
    assert res.status_code == 200
    texts = [w["text"] for w in res.json()["words"]]

    assert "kept" in texts
    assert "gap-word" not in texts


@pytest.mark.asyncio
async def test_a_hand_edited_transcript_is_also_gathered_per_segment(user_client, db):
    """Overrides carry context words either side of the clip, so the same
    per-segment gathering has to apply to them."""
    await _setup(
        db, job_id="sx-job-5", clip_id="sx-clip-5",
        segments=[(10.0, 20.0), (50.0, 60.0)],
        hull=(10.0, 60.0),
        words=_words(("ignored", 11.0, 12.0)),
        override=_words(
            ("edited-one", 11.0, 12.0),
            ("edited-gap", 30.0, 31.0),
            ("edited-two", 51.0, 52.0),
        ),
    )

    res = await user_client.get("/api/clips/sx-clip-5/transcript")
    assert res.status_code == 200
    texts = [w["text"] for w in res.json()["words"]]

    assert texts == ["edited-one", "edited-two"]


@pytest.mark.asyncio
async def test_a_clip_that_opens_on_a_later_moment_keeps_both_segments_dialogue(
    user_client, db
):
    """Manual grouping lets someone put a later moment first. The clip still
    plays both segments, so the transcript has to carry both segments' words,
    in the order they are heard."""
    await _setup(
        db, job_id="sx-job-9", clip_id="sx-clip-9",
        segments=[(90.0, 100.0), (10.0, 20.0)],
        hull=(10.0, 100.0),
        words=_words(
            ("earlier-source", 11.0, 12.0),
            ("gap-word", 50.0, 51.0),
            ("later-source", 91.0, 92.0),
        ),
    )

    res = await user_client.get("/api/clips/sx-clip-9/transcript")
    assert res.status_code == 200, res.text
    texts = [w["text"] for w in res.json()["words"]]

    assert texts == ["later-source", "earlier-source"]


@pytest.mark.asyncio
async def test_subtitle_timings_for_such_a_clip_follow_the_arranged_order(
    user_client, db
):
    """The 90-100 segment plays first, so its dialogue is at the start of the
    rendered clip and the 10-20 dialogue comes ten seconds later."""
    # A cue holds eight words, so the opening segment gets eight of its own and
    # the second segment's word lands in a cue of its own with its own timing.
    opening = [(f"later-{i}", 91.0 + i, 91.5 + i) for i in range(8)]
    await _setup(
        db, job_id="sx-job-10", clip_id="sx-clip-10",
        segments=[(90.0, 100.0), (10.0, 20.0)],
        hull=(10.0, 100.0),
        words=_words(("earlier-source", 11.0, 12.0), *opening),
    )

    res = await user_client.get("/api/clips/sx-clip-10/subtitle?format=vtt")
    assert res.status_code == 200, res.text
    body = res.text

    assert "later-0" in body
    assert "earlier-source" in body, "the second segment's dialogue was dropped"
    # 91.0 is 1.0s into the segment the clip opens with, and its last word ends
    # 8.5s in.
    assert "00:00:01.000 --> 00:00:08.500" in body
    # 11.0 is 1.0s into the second segment, which begins 10.0s into the clip.
    assert "00:00:11.000 --> 00:00:12.000" in body
    assert body.index("later-0") < body.index("earlier-source")
