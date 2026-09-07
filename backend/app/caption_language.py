"""Caption language: the language of burned-in on-screen text for a job.

See `docs/adr/0010-caption-language-is-chosen-per-job.md` and the *Caption
language* section of `CONTEXT.md`.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Offered:
    """One caption language this app will burn in, as a person choosing sees it."""

    id: str
    label: str


# The catalogue. In code rather than in the database, because a language
# becomes offerable only once captioning has been checked to render it -
# Korean needs a CJK font, and that is a code-and-test change anyway.
#
# Ids are ISO 639-1, the same codes Whisper reports on a transcript, so
# matching "does this job already have captions in the chosen language?" is
# a comparison of two codes rather than a table of aliases.
CATALOGUE: tuple[Offered, ...] = (
    Offered(id="en", label="English"),
    Offered(id="ko", label="Korean"),
)

# Named rather than taken from the last entry, so that reordering the list
# for readability cannot silently change what every new job captions in.
# Korean is what this app processes.
DEFAULT = "ko"


def require_offerable(language_id: str) -> None:
    """Refuse a language this app will not caption in.

    Raises rather than returning a decision, and owns the wording, so the
    refusal reads the same from job creation, from retry and from template
    save. A ``ValueError`` rather than an HTTP error because no module outside
    the route layer knows this app is served over HTTP; routes translate.
    """
    # What reaches here need not be a string: two retry routes take an untyped
    # JSON body and hand over whatever was in it. A membership test raises on
    # an unhashable operand rather than answering False, which would escape the
    # `except ValueError` at every call site and become a 500.
    if not isinstance(language_id, str):
        raise ValueError(
            f"{language_id!r} is not a language this app can caption in"
        )
    if language_id not in {offered.id for offered in CATALOGUE}:
        raise ValueError(
            f"{language_id} is not a language this app can caption in"
        )


def to_record(chosen: str | None = None) -> str:
    """What a new job should record, given what was chosen for it.

    Always a real code. An empty column means "made before the choice existed"
    and nothing else; writing the default here is what keeps those two from
    becoming indistinguishable. See ADR 0010.
    """
    return chosen or DEFAULT


def for_job(recorded: str | None) -> str | None:
    """The caption language a job burns in.

    A recorded language answers itself, offered or not: it is what the job
    captioned in. Nothing recorded means a job made before the choice existed,
    and such a job captions from the transcript - the question has no chosen
    language rather than a default one.
    """
    return recorded


def matches_transcript(caption_lang: str, transcript_lang: str) -> bool:
    """Whether two ISO 639-1 codes name the same language."""
    return caption_lang == transcript_lang


_HANGUL_START = "\uac00"
_HANGUL_END = "\ud7a3"


def _has_hangul(text: str) -> bool:
    return any(_HANGUL_START <= ch <= _HANGUL_END for ch in text)


def _has_latin(text: str) -> bool:
    return any("a" <= ch.lower() <= "z" for ch in text)


def _segment_is(caption_lang: str, text: str) -> bool:
    if caption_lang == "ko":
        return _has_hangul(text)
    if caption_lang == "en":
        return _has_latin(text) and not _has_hangul(text)
    return False


def already_in(caption_lang: str, transcript) -> bool:
    """Whether the words we would burn are already in the caption language.

    Whisper's language tag is one label for the whole video. A Korean
    greeting plus an English sermon still comes back tagged ko, and the
    clips we pick are the English. The words, not the tag, are what get
    burned.
    """
    texts = [
        seg.text.strip()
        for seg in getattr(transcript, "segments", ())
        if getattr(seg, "text", None) and seg.text.strip()
    ]
    if not texts:
        return True
    return all(_segment_is(caption_lang, t) for t in texts)


def label_for(language_id: str) -> str:
    """The name OpenAI is asked to translate into, and the UI shows.

    A recorded id that has since left the catalogue still answers itself,
    because that is what the job asked for.
    """
    for offered in CATALOGUE:
        if offered.id == language_id:
            return offered.label
    return language_id
