"""What identifies "the same video" behind a job.

A source key answers one question: which video is this job about? Two jobs that
carry the same key are about the same video, whoever submitted them and however
they phrased the link.
"""

import hashlib

import pytest

from app.services.source_cache import SourceDigest, source_key_for_url


def test_youtube_watch_url_keys_on_the_video_id():
    assert source_key_for_url(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    ) == "youtube:dQw4w9WgXcQ"


def test_short_link_is_the_same_video_as_the_watch_url():
    assert source_key_for_url("https://youtu.be/dQw4w9WgXcQ") == "youtube:dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "url",
    [
        # A link copied at a moment in the video.
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s",
        "https://youtu.be/dQw4w9WgXcQ?t=42",
        # A link copied out of a playlist.
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123&index=4",
        # A link copied with YouTube's own share tracking on it.
        "https://youtu.be/dQw4w9WgXcQ?si=AbCdEf",
        # The parameter order the browser happened to produce.
        "https://www.youtube.com/watch?t=42s&v=dQw4w9WgXcQ",
        # Mobile, no www, and plain http.
        "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com/watch?v=dQw4w9WgXcQ",
        "http://www.youtube.com/watch?v=dQw4w9WgXcQ",
        # A trailing fragment.
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ#foo",
    ],
)
def test_link_variants_all_name_the_same_video(url):
    assert source_key_for_url(url) == "youtube:dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube.com/embed/dQw4w9WgXcQ",
        "https://www.youtube.com/live/dQw4w9WgXcQ",
        "https://www.youtube.com/v/dQw4w9WgXcQ",
        "https://music.youtube.com/watch?v=dQw4w9WgXcQ",
    ],
)
def test_the_other_youtube_link_shapes_name_the_same_video(url):
    assert source_key_for_url(url) == "youtube:dQw4w9WgXcQ"


def test_different_videos_get_different_keys():
    assert source_key_for_url(
        "https://www.youtube.com/watch?v=aaaaaaaaaaa"
    ) != source_key_for_url("https://www.youtube.com/watch?v=bbbbbbbbbbb")


def test_video_ids_differing_only_in_case_are_different_videos():
    # YouTube ids are case sensitive: dQw4w9WgXcQ and dqw4w9wgxcq are two
    # different videos, so lowercasing the id would merge unrelated videos.
    assert source_key_for_url(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    ) != source_key_for_url("https://www.youtube.com/watch?v=dqw4w9wgxcq")


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        # A host we have no id scheme for. Calling its id a YouTube id would
        # let two unrelated videos collide on one key.
        "https://vimeo.com/watch?v=dQw4w9WgXcQ",
        "https://example.com/video.mp4",
        # YouTube pages that are not a single video.
        "https://www.youtube.com/playlist?list=PL123",
        "https://www.youtube.com/@somechannel",
        "https://www.youtube.com/watch",
        # Something in the id position that is not an id: too long, too short,
        # or carrying characters no id contains.
        "https://www.youtube.com/watch?v=" + "x" * 300,
        "https://youtu.be/" + "x" * 300,
        "https://www.youtube.com/shorts/" + "x" * 300,
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/watch?v=dQw4w9WgXc%20",
    ],
)
def test_a_source_we_cannot_identify_has_no_key(url):
    assert source_key_for_url(url) is None


def test_a_key_stays_inside_the_column_that_stores_it():
    # source_key is a VARCHAR(200), and a link can put anything at all in the
    # id position. A key that overflows the column would fail the insert and
    # turn job creation into a server error, so an id we do not recognise
    # takes the "unknown video" path instead.
    for url in (
        "https://www.youtube.com/watch?v=" + "x" * 5000,
        "https://youtu.be/" + "y" * 5000,
    ):
        key = source_key_for_url(url)
        assert key is None or len(key) <= 200


def test_an_uploaded_file_is_keyed_on_its_bytes():
    # The bytes arrive in chunks and are never all in memory at once, so the
    # digest is fed the same way. It must come out the same as hashing the
    # whole file would.
    payload = b"a video, arriving in pieces"
    digest = SourceDigest()
    for start in range(0, len(payload), 7):
        digest.update(payload[start:start + 7])
    assert digest.key() == f"sha256:{hashlib.sha256(payload).hexdigest()}"
