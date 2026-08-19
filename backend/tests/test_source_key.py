"""What identifies "the same video" behind a job.

A source key answers one question: which video is this job about? Two jobs that
carry the same key are about the same video, whoever submitted them and however
they phrased the link.
"""

import hashlib

import pytest

from app.services import source_cache
from app.services.source_cache import (
    SourceDigest,
    digest_file,
    source_key_for_url,
    source_key_path,
)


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


def test_an_id_with_a_newline_glued_to_it_is_not_that_video():
    # parse_qs decodes %0A, so a link can put a newline right after eleven
    # legal characters. Accepting it would mint a second key for a video that
    # already has one, which reads as a cache miss forever.
    assert source_key_for_url(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ%0A"
    ) is None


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


def test_a_youtube_key_becomes_a_path_under_its_own_directory():
    assert source_key_path(
        source_key_for_url("https://youtu.be/dQw4w9WgXcQ")
    ) == "youtube/dQw4w9WgXcQ"


def test_an_upload_key_becomes_a_path_under_a_different_directory():
    digest = SourceDigest()
    digest.update(b"an upload")
    hex_digest = hashlib.sha256(b"an upload").hexdigest()

    assert source_key_path(digest.key()) == f"sha256/{hex_digest}"


def test_a_path_from_a_key_is_safe_to_use_as_one():
    # The point of the split is that what comes out can be a directory name on
    # any filesystem and a path segment in a URL without escaping. A colon
    # fails both: illegal on Windows and SMB, percent-encoded in a URL.
    for key in ("youtube:dQw4w9WgXcQ", f"sha256:{'a' * 64}"):
        path = source_key_path(key)
        kind, _, value = path.partition("/")
        assert ":" not in path
        assert kind in ("youtube", "sha256")
        assert value and ".." not in value and "/" not in value


@pytest.mark.parametrize(
    "not_a_key",
    [
        # "Unknown video" is the stored value on plenty of jobs, so handing it
        # here is the mistake a caller is most likely to make. It has to be
        # refused the way every other non-key is, not crash somewhere else.
        None,
        "",
        "dQw4w9WgXcQ",              # no kind at all
        "vimeo:12345",              # a kind we never mint
        "youtube:",                 # nothing to name
        "youtube:../../etc/passwd",  # the reason the value is checked
        "sha256:../secrets",
        "youtube:a/b",
        # Path-safe, so the traversal check waves these through, but neither
        # minter can produce one. A value of the wrong shape is a corrupted or
        # hand-written key, and giving it a directory of its own would file a
        # video under a name nothing can look up again.
        "youtube:short",                    # a video id is exactly 11 characters
        "youtube:waytoolongtobeavideoid",
        "sha256:not-a-digest",
        "sha256:" + "a" * 63,               # one hex digit short
        "sha256:" + "A" * 64,               # hexdigest() is lower case
    ],
)
def test_only_a_key_we_minted_can_become_a_path(not_a_key):
    # Every caller of this passes a stored source_key. One that does not is a
    # bug, and turning it into a path anyway is how a write lands outside the
    # directory it was meant for.
    with pytest.raises(ValueError):
        source_key_path(not_a_key)


def test_an_uploaded_file_is_keyed_on_its_bytes():
    # The bytes arrive in chunks and are never all in memory at once, so the
    # digest is fed the same way. It must come out the same as hashing the
    # whole file would.
    payload = b"a video, arriving in pieces"
    digest = SourceDigest()
    for start in range(0, len(payload), 7):
        digest.update(payload[start:start + 7])
    assert digest.key() == f"sha256:{hashlib.sha256(payload).hexdigest()}"


class TestDigestFile:
    """Hashing a file that arrived in pieces.

    A chunked upload cannot carry a running digest between requests: a
    ``SourceDigest`` holds a live hashlib object, which neither pickles nor
    copies. So the assembled file is hashed once, at the moment it becomes a
    job. The key it produces must be indistinguishable from one built by
    feeding the same bytes in as they streamed.
    """

    def test_a_file_hashes_to_the_key_of_its_bytes(self, tmp_path):
        payload = bytes(range(256)) * 5_000
        path = tmp_path / "source.mp4"
        path.write_bytes(payload)

        assert digest_file(path) == f"sha256:{hashlib.sha256(payload).hexdigest()}"

    def test_it_agrees_with_a_digest_fed_as_the_bytes_streamed(self, tmp_path):
        """The two ways of arriving at a key must never disagree, or the same
        video uploaded two ways would be two videos."""
        payload = b"a sermon, in bytes" * 10_000
        path = tmp_path / "source.mp4"
        path.write_bytes(payload)

        streamed = SourceDigest()
        for start in range(0, len(payload), 7):
            streamed.update(payload[start : start + 7])

        assert digest_file(path) == streamed.key()

    def test_an_empty_file_still_has_a_key(self, tmp_path):
        path = tmp_path / "empty.mp4"
        path.write_bytes(b"")

        assert digest_file(path) == f"sha256:{hashlib.sha256(b'').hexdigest()}"

    def test_it_never_holds_the_whole_file_in_memory(self, tmp_path, monkeypatch):
        """The file it is handed is allowed to be two gigabytes, so it has to
        read in bounded pieces rather than one lump."""
        payload = b"x" * (3 * 1024 * 1024 + 17)  # over the read size, ragged
        path = tmp_path / "big.mp4"
        path.write_bytes(payload)
        fed = []

        real = SourceDigest

        class SpyDigest(real):
            def update(self, chunk: bytes) -> None:
                fed.append(len(chunk))
                super().update(chunk)

        monkeypatch.setattr(source_cache, "SourceDigest", SpyDigest)

        assert digest_file(path) == f"sha256:{hashlib.sha256(payload).hexdigest()}"
        assert len(fed) > 1, "the file was read in one lump"
        assert max(fed) <= 1024 * 1024
        assert sum(fed) == len(payload)
