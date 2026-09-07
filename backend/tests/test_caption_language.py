"""Caption language: the language of burned-in on-screen text for a job.

The module answers two questions and only one of them can refuse. Asking what
language a job captions in is a question of fact - a job made before the
choice existed captions in the transcript's language. Asking whether a
language may be *chosen* is the question that says no, and only routes ask it.
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app import caption_language
from app.db_models import ClipRecord, JobRecord, Project, User
from app.job_repository import create_job, get_job
from app.models import Transcript, TranscriptSegment, Word
from app.services.pipeline import run_pipeline
from app.services.translator import translate_transcript
from tests.conftest import TestSessionLocal
from tests.test_pipeline_integration import (
    FakeFfmpegService,
    _build_fake_deps,
)


def test_the_catalogue_offers_english_and_korean_and_defaults_to_korean():
    """The two languages this app will caption in, for now.

    Korean is the default because that is what this app processes. A default
    nothing offers would break the picker and nothing else here would notice.
    """
    ids = [offered.id for offered in caption_language.CATALOGUE]

    assert ids == ["en", "ko"]
    assert caption_language.DEFAULT == "ko"
    assert caption_language.DEFAULT in ids
    assert all(o.label for o in caption_language.CATALOGUE)


def test_a_language_that_is_not_offered_is_refused_by_name():
    """The question that can say no, and the only one routes ask.

    Raised rather than returned, and with the wording here rather than at the
    call site, so it reads the same whether it was hit creating a job,
    retrying one, or saving a template.
    """
    with pytest.raises(ValueError) as refusal:
        caption_language.require_offerable("fr")

    assert "fr" in str(refusal.value)


@pytest.mark.parametrize("offered", caption_language.CATALOGUE, ids=lambda o: o.id)
def test_every_language_in_the_catalogue_may_be_chosen(offered):
    """Read off the catalogue rather than hardcoded, so retiring one entry
    does not leave a test asserting a language nobody offers any more."""
    caption_language.require_offerable(offered.id)


def test_a_recorded_language_is_what_the_job_captions_in():
    assert caption_language.for_job("en") == "en"


def test_a_job_with_nothing_recorded_captions_in_the_transcript_language():
    """A job made before the choice existed really did caption from the
    transcript, whatever language Whisper detected. None means that, and
    nothing else: create_job writes a real code on every job since, so an
    empty column never comes to mean the default.
    """
    assert caption_language.for_job(None) is None


def test_a_new_job_records_the_default_when_nothing_was_chosen():
    """create_job asks this so NULL never means two things."""
    assert caption_language.to_record(None) == "ko"
    assert caption_language.to_record("en") == "en"


def test_captions_need_no_translation_when_the_transcript_is_already_in_that_language():
    assert caption_language.matches_transcript("ko", "ko") is True
    assert caption_language.matches_transcript("en", "en") is True
    assert caption_language.matches_transcript("ko", "en") is False
    assert caption_language.matches_transcript("en", "ja") is False


def _transcript(language, text, words):
    segs_text = text if isinstance(text, list) else [text]
    segs_words = words if isinstance(words[0], list) else [words]
    segments = []
    t = 0.0
    for body, body_words in zip(segs_text, segs_words):
        wobjs = [
            Word(start=t + i, end=t + i + 1, text=w) for i, w in enumerate(body_words)
        ]
        segments.append(TranscriptSegment(
            start=t, end=t + len(body_words), text=body, words=wobjs,
        ))
        t += len(body_words)
    return Transcript(language=language, duration=t, segments=segments)


def test_whisper_saying_korean_does_not_mean_the_words_are_korean():
    """The tag is one label for the whole video. The words are what get burned."""
    english_under_a_korean_tag = _transcript(
        "ko", "Hello world", ["Hello", "world"],
    )
    assert caption_language.already_in("ko", english_under_a_korean_tag) is False
    assert caption_language.already_in("en", english_under_a_korean_tag) is True


def test_a_mixed_korean_and_english_transcript_is_not_already_korean():
    mixed = _transcript(
        "ko",
        ["우리 주위에 계신 분들하고", "Christian faith the Bible"],
        [["우리", "주위에"], ["Christian", "faith"]],
    )
    assert caption_language.already_in("ko", mixed) is False


def test_korean_words_are_already_in_korean():
    korean = _transcript("ko", "우리 주위에", ["우리", "주위에"])
    assert caption_language.already_in("ko", korean) is True
    assert caption_language.already_in("en", korean) is False


@pytest.mark.asyncio
async def test_create_job_records_korean_when_nothing_was_chosen(db):
    """Settled in create_job rather than by each route, so a route added later
    cannot leave the column empty. Empty has to keep meaning "made before the
    choice existed" and nothing else.
    """
    db.add(User(
        id="cap-user", email="cap@test.com", name="Cap",
        google_id="g-cap", role="approved",
    ))
    await db.flush()

    await create_job(
        db, job_id="cap-default", user_id="cap-user", source_type="youtube",
    )
    await db.commit()

    loaded = await get_job(db, "cap-default")
    assert loaded.caption_language == "ko"


@pytest.mark.asyncio
async def test_create_job_records_the_language_that_was_chosen(db):
    db.add(User(
        id="cap-user-en", email="capen@test.com", name="Cap En",
        google_id="g-cap-en", role="approved",
    ))
    await db.flush()

    await create_job(
        db, job_id="cap-en", user_id="cap-user-en", source_type="youtube",
        caption_language="en",
    )
    await db.commit()

    loaded = await get_job(db, "cap-en")
    assert loaded.caption_language == "en"


@pytest.mark.asyncio
async def test_the_catalogue_is_served_with_its_own_default(user_client):
    """The browser never names a language or a default of its own.

    Two catalogues that have to agree is one more than can be tested, and the
    one in the browser is the one nobody would test.
    """
    res = await user_client.get("/api/caption-languages")

    assert res.status_code == 200, res.text
    body = res.json()
    assert [lang["id"] for lang in body["languages"]] == ["en", "ko"]
    assert body["default"] == "ko"
    assert [lang["label"] for lang in body["languages"]] == ["English", "Korean"]


async def _project(db, project_id="cap-proj"):
    db.add(Project(id=project_id, user_id="user-1", name="Captions"))
    await db.commit()
    return project_id


@pytest.mark.asyncio
async def test_creating_a_job_records_the_chosen_caption_language(user_client, db):
    project_id = await _project(db)

    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=captionlang",
        "project_id": project_id,
        "caption_language": "en",
    })

    assert res.status_code == 200, res.text
    job = await get_job(db, res.json()["job_id"])
    assert job.caption_language == "en"


@pytest.mark.asyncio
async def test_creating_a_job_with_an_unknown_caption_language_is_refused(
    user_client, db,
):
    project_id = await _project(db, "cap-proj-fr")

    res = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=captionlangfr",
        "project_id": project_id,
        "caption_language": "fr",
    })

    assert res.status_code == 400, res.text
    assert "fr" in res.json()["detail"]


@pytest.mark.asyncio
async def test_a_job_reports_the_caption_language_it_recorded(user_client, db):
    project_id = await _project(db, "cap-proj-get")

    created = await user_client.post("/api/jobs", data={
        "youtube_url": "https://www.youtube.com/watch?v=captionlangget",
        "project_id": project_id,
        "caption_language": "en",
    })
    job_id = created.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}")

    assert res.status_code == 200, res.text
    assert res.json()["caption_language"] == "en"


def _korean_segment():
    return Transcript(
        language="ko",
        duration=2.0,
        segments=[
            TranscriptSegment(
                start=1.0,
                end=2.0,
                text="안녕하세요 친구",
                words=[
                    Word(start=1.0, end=1.5, text="안녕하세요"),
                    Word(start=1.5, end=2.0, text="친구"),
                ],
            ),
        ],
    )


@patch("app.services.translator.OpenAI")
def test_translated_captions_carry_words_timed_inside_the_original_segment(mock_openai):
    """Karaoke burns words, not segment text. Copying the original words
    would put Korean on an English clip (or the other way around).
    """
    mock_openai.return_value.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Hello there friend"))]
    )

    result = translate_transcript(_korean_segment(), "English")

    words = result.segments[0].words
    assert [w.text for w in words] == ["Hello", "there", "friend"]
    assert words[0].start == pytest.approx(1.0)
    assert words[-1].end == pytest.approx(2.0)
    assert all(1.0 <= w.start <= w.end <= 2.0 for w in words)
    assert [w.text for w in words] != ["안녕하세요", "친구"]


@patch("app.services.translator.OpenAI")
def test_a_truncated_model_reply_does_not_leave_later_segments_in_english(mock_openai):
    """One OpenAI reply cannot hold an hour of segments. Job b048e18a
    translated the opening into Korean and then fell through to the original
    English for the clips, because missing lines reused the source text.
    """
    def fake_create(**kwargs):
        prompt = kwargs["messages"][1]["content"]
        n_items = sum(1 for ln in prompt.splitlines() if ln[:1].isdigit() and ". " in ln[:5])
        # Pretend the model can only return three lines per call.
        k = min(3, n_items)
        body = "\n".join(f"안녕{i}" for i in range(k))
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=body))]
        )

    mock_openai.return_value.chat.completions.create.side_effect = fake_create

    segments = [
        TranscriptSegment(
            start=float(i), end=float(i + 1), text=f"Hello {i}",
            words=[Word(start=float(i), end=float(i + 1), text=f"Hello{i}")],
        )
        for i in range(8)
    ]
    result = translate_transcript(
        Transcript(segments=segments, language="en", duration=8.0),
        "Korean",
    )

    assert [seg.text for seg in result.segments]
    assert all("안녕" in seg.text for seg in result.segments)
    assert all("Hello" not in seg.text for seg in result.segments)
    assert all(
        all("Hello" not in w.text for w in seg.words) for seg in result.segments
    )


class RecordingTranslator:
    """Answers with one Korean word per segment and remembers it was asked."""

    def __init__(self):
        self.calls: list[tuple] = []

    def translate_transcript(self, transcript, target_language):
        self.calls.append((transcript, target_language))
        return Transcript(
            language=target_language,
            duration=transcript.duration,
            segments=[
                TranscriptSegment(
                    start=seg.start,
                    end=seg.end,
                    text="안녕",
                    words=[
                        Word(start=w.start, end=w.end, text="안녕")
                        for w in seg.words
                    ],
                )
                for seg in transcript.segments
            ],
        )


class RecordingCaptioner(FakeFfmpegService):
    def __init__(self):
        super().__init__("captioner")
        self.burned: list[list[str]] = []

    def burn_captions(self, video_path, words, output_path, caption_style):
        self.burned.append([w.text for w in words])
        return super().burn_captions(video_path, words, output_path, caption_style)


class WhisperSaysKoreanButTheWordsAreEnglish:
    """The production shape of job b048e18a: Whisper tagged the video ko,
    and the words that actually get burned are English."""

    def transcribe(self, video_path, job_dir):
        assert Path(video_path).exists(), f"source video missing: {video_path}"
        words = [
            Word(start=0.0, end=1.0, text="Hello"),
            Word(start=1.0, end=2.0, text="world"),
        ]
        seg = TranscriptSegment(start=0.0, end=2.0, text="Hello world", words=words)
        return Transcript(duration=2.0, segments=[seg], language="ko")


async def _caption_job(db, tmp_path, *, caption_language, translator=None, transcriber=None):
    db.add(User(
        id="cap-pipe", email="capipe@test.com", name="Cap Pipe",
        google_id="g-cap-pipe", role="approved",
    ))
    await db.flush()
    await create_job(
        db,
        job_id="cap-pipe-job",
        user_id="cap-pipe",
        source_type="youtube",
        source_url="https://example.com/v",
        platforms="instagram",
        caption_language=caption_language,
    )
    await db.commit()

    deps, fakes = _build_fake_deps(tmp_path, TestSessionLocal)
    captioner = RecordingCaptioner()
    object.__setattr__(deps, "captioner", captioner)
    if translator is not None:
        object.__setattr__(deps, "translator", translator)
    if transcriber is not None:
        object.__setattr__(deps, "transcriber", transcriber)
    await run_pipeline("cap-pipe-job", "https://example.com/v", deps=deps)
    job = await get_job(db, "cap-pipe-job")
    assert job.status == "complete", job.error
    return captioner, Path(tmp_path) / "jobs" / "cap-pipe-job" / "transcript.json"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_captions_are_translated_when_the_transcript_is_in_another_language(
    db, tmp_path,
):
    """A Korean-caption job of an English transcript burns the translation,
    and leaves the job transcript in the spoken language.
    """
    translator = RecordingTranslator()
    captioner, transcript_path = await _caption_job(
        db, tmp_path, caption_language="ko", translator=translator,
    )

    assert len(translator.calls) == 1
    assert translator.calls[0][1] == "Korean"
    assert captioner.burned
    assert all(words == ["안녕"] for words in captioner.burned)
    saved = Transcript.model_validate_json(transcript_path.read_text())
    assert saved.language == "en"
    assert saved.segments[0].text == "Hello world"


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_matching_caption_language_does_not_translate(db, tmp_path):
    translator = RecordingTranslator()
    captioner, _ = await _caption_job(
        db, tmp_path, caption_language="en", translator=translator,
    )

    assert translator.calls == []
    assert captioner.burned
    assert captioner.burned[0] == ["Hello"]


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_korean_captions_are_translated_even_when_whisper_tagged_the_video_korean(
    db, tmp_path,
):
    """Whisper reports one language for the whole video. A Korean greeting
    and an English sermon still come back tagged ko, and the clips we pick
    are the English. Matching that tag against the caption language skipped
    translation and burned English on a Korean-caption job.
    """
    translator = RecordingTranslator()
    captioner, transcript_path = await _caption_job(
        db, tmp_path, caption_language="ko", translator=translator,
        transcriber=WhisperSaysKoreanButTheWordsAreEnglish(),
    )

    assert len(translator.calls) == 1, "translation was skipped because Whisper said ko"
    assert translator.calls[0][1] == "Korean"
    assert captioner.burned
    assert all(words == ["안녕"] for words in captioner.burned)
    saved = Transcript.model_validate_json(transcript_path.read_text())
    assert saved.language == "ko"
    assert saved.segments[0].text == "Hello world"


class KoreanWordsTranscriber:
    def transcribe(self, video_path, job_dir):
        assert Path(video_path).exists(), f"source video missing: {video_path}"
        words = [
            Word(start=0.0, end=1.0, text="우리"),
            Word(start=1.0, end=2.0, text="주위에"),
        ]
        seg = TranscriptSegment(start=0.0, end=2.0, text="우리 주위에", words=words)
        return Transcript(duration=2.0, segments=[seg], language="en")


@pytest.mark.real_pipeline
@pytest.mark.asyncio
async def test_korean_words_are_not_translated_again_for_korean_captions(db, tmp_path):
    """The skip is about the words, not Whisper's tag. A Korean transcript
    tagged en must not pay for a translation into Korean.
    """
    translator = RecordingTranslator()
    captioner, _ = await _caption_job(
        db, tmp_path, caption_language="ko", translator=translator,
        transcriber=KoreanWordsTranscriber(),
    )

    assert translator.calls == []
    assert captioner.burned
    assert captioner.burned[0] == ["우리"]


@pytest.mark.asyncio
async def test_a_template_remembers_the_caption_language(user_client, db):
    project_id = await _project(db, "cap-tpl-proj")

    created = await user_client.post(f"/api/projects/{project_id}/templates", json={
        "name": "Korean captions",
        "caption_language": "en",
    })

    assert created.status_code == 200, created.text
    assert created.json()["caption_language"] == "en"

    listed = await user_client.get(f"/api/projects/{project_id}/templates")
    assert listed.json()["templates"][0]["caption_language"] == "en"


@pytest.mark.asyncio
async def test_a_template_refuses_an_unknown_caption_language(user_client, db):
    project_id = await _project(db, "cap-tpl-fr")

    res = await user_client.post(f"/api/projects/{project_id}/templates", json={
        "name": "French captions",
        "caption_language": "fr",
    })

    assert res.status_code == 400, res.text
    assert "fr" in res.json()["detail"]


@pytest.mark.asyncio
async def test_retrying_with_a_new_prompt_keeps_the_caption_language(user_client, db):
    project_id = await _project(db, "cap-retry-proj")
    db.add(JobRecord(
        id="cap-retry-src",
        user_id="user-1",
        project_id=project_id,
        status="complete",
        source_type="youtube",
        title="Original",
        source_url="https://www.youtube.com/watch?v=captionretry",
        caption_language="en",
        platforms="instagram",
        mode="ai",
    ))
    await db.commit()

    res = await user_client.post("/api/jobs/cap-retry-src/retry-with-prompt", json={
        "system_prompt": "Find the best bits.",
    })

    assert res.status_code == 200, res.text
    new_job = await get_job(db, res.json()["job_id"])
    assert new_job.caption_language == "en"


async def _clip_with_transcripts(db, *, job_id, clip_id, caption_language="ko"):
    from app.config import settings

    db.add(Project(id=f"{job_id}-proj", user_id="user-1", name="Caption Transcript"))
    await db.flush()
    db.add(JobRecord(
        id=job_id, user_id="user-1", project_id=f"{job_id}-proj",
        source_type="upload", status="complete", platforms="instagram",
        mode="ai", caption_language=caption_language,
    ))
    await db.flush()
    db.add(ClipRecord(
        id=clip_id, job_id=job_id, index=0, artifact_name="clip_001",
        title="Clip", start_time=0.0, end_time=2.0, duration=2.0,
        virality_score=7,
        segments='[{"start": 0.0, "end": 2.0}]',
    ))
    await db.commit()

    job_dir = settings.data_dir / "jobs" / job_id
    (job_dir / "clips").mkdir(parents=True, exist_ok=True)
    (job_dir / "transcript.json").write_text(
        Transcript(
            language="en", duration=2.0,
            segments=[TranscriptSegment(
                start=0.0, end=2.0, text="Hello world",
                words=[
                    Word(start=0.0, end=1.0, text="Hello"),
                    Word(start=1.0, end=2.0, text="world"),
                ],
            )],
        ).model_dump_json()
    )
    (job_dir / f"transcript_{caption_language}.json").write_text(
        Transcript(
            language=caption_language, duration=2.0,
            segments=[TranscriptSegment(
                start=0.0, end=2.0, text="안녕",
                words=[
                    Word(start=0.0, end=1.0, text="안녕"),
                    Word(start=1.0, end=2.0, text="하세요"),
                ],
            )],
        ).model_dump_json()
    )
    return job_dir


@pytest.mark.asyncio
async def test_clip_transcript_prefers_the_caption_language_over_the_job_transcript(
    user_client, db,
):
    await _clip_with_transcripts(db, job_id="cap-words-job", clip_id="cap-words-clip")

    res = await user_client.get("/api/clips/cap-words-clip/transcript")

    assert res.status_code == 200, res.text
    assert [w["text"] for w in res.json()["words"]] == ["안녕", "하세요"]


@pytest.mark.asyncio
async def test_a_hand_edited_clip_transcript_still_wins_over_caption_language(
    user_client, db,
):
    job_dir = await _clip_with_transcripts(
        db, job_id="cap-edit-job", clip_id="cap-edit-clip",
    )
    (job_dir / "clips" / "clip_001_transcript.json").write_text(
        '{"words": [{"text": "edited", "start": 0.0, "end": 1.0}]}'
    )

    res = await user_client.get("/api/clips/cap-edit-clip/transcript")

    assert res.status_code == 200, res.text
    assert [w["text"] for w in res.json()["words"]] == ["edited"]
