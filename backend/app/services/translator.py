from openai import OpenAI

from app.config import settings
from app.models import Transcript, TranscriptSegment, Word


def _words_for(text: str, start: float, end: float) -> list[Word]:
    """Karaoke words for a translated segment, timed across its original span.

    English and Korean do not have the same word count, so the original
    words cannot be reused. Split on whitespace (Korean 어절 from the
    translator are space-separated) and spread ``[start, end]`` across
    the tokens in proportion to character length.
    """
    tokens = [token for token in text.split() if token]
    if not tokens:
        return []
    weights = [max(len(token), 1) for token in tokens]
    total = sum(weights)
    span = end - start
    words: list[Word] = []
    cursor = start
    last = len(tokens) - 1
    for i, token in enumerate(tokens):
        token_end = end if i == last else cursor + span * (weights[i] / total)
        words.append(Word(start=cursor, end=token_end, text=token))
        cursor = token_end
    return words


# Small enough that a truncated reply still leaves a remainder we can retry,
# rather than one prompt holding an hour of speech and silently dropping it.
_BATCH = 40


def _clean_line(line: str) -> str:
    text = line.strip()
    if text and text[0].isdigit() and ". " in text[:5]:
        text = text.split(". ", 1)[1]
    return text


def _translate_batch(client: OpenAI, texts: list[str], target_language: str) -> list[str]:
    prompt = (
        f"Translate the following texts to {target_language}. "
        "Return one translation per line, maintaining the same order. "
        "Do not add numbering.\n\n"
        + "\n".join(f"{i+1}. {t}" for i, t in enumerate(texts))
    )
    response = client.chat.completions.create(
        model=settings.openai_model,
        messages=[
            {"role": "system", "content": "You are a professional translator. Translate accurately and naturally."},
            {"role": "user", "content": prompt},
        ],
    )
    raw = response.choices[0].message.content or ""
    return [_clean_line(ln) for ln in raw.splitlines() if _clean_line(ln)]


def translate_transcript(transcript: Transcript, target_language: str) -> Transcript:
    """Translate transcript segments to target language using OpenAI."""
    client = OpenAI(api_key=settings.openai_api_key)

    translated_segments: list[TranscriptSegment] = []
    i = 0
    segments = transcript.segments
    while i < len(segments):
        batch = segments[i : i + _BATCH]
        lines = _translate_batch(client, [seg.text for seg in batch], target_language)
        if not lines:
            raise RuntimeError(
                f"translation returned no lines for {len(batch)} segments "
                f"starting at {i}"
            )
        used = min(len(lines), len(batch))
        for seg, translated_text in zip(batch[:used], lines[:used]):
            translated_segments.append(TranscriptSegment(
                start=seg.start,
                end=seg.end,
                text=translated_text,
                words=_words_for(translated_text, seg.start, seg.end),
            ))
        i += used

    return Transcript(
        segments=translated_segments,
        language=target_language,
        duration=transcript.duration,
    )
