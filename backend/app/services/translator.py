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


def translate_transcript(transcript: Transcript, target_language: str) -> Transcript:
    """Translate transcript segments to target language using OpenAI."""
    client = OpenAI(api_key=settings.openai_api_key)

    # Batch translate all segment texts
    texts = [seg.text for seg in transcript.segments]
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

    translated_lines = response.choices[0].message.content.strip().splitlines()

    # Build translated transcript keeping original timing
    translated_segments = []
    for i, seg in enumerate(transcript.segments):
        translated_text = translated_lines[i].strip() if i < len(translated_lines) else seg.text
        # Remove leading numbering if present
        if translated_text and translated_text[0].isdigit() and ". " in translated_text[:5]:
            translated_text = translated_text.split(". ", 1)[1]
        translated_segments.append(TranscriptSegment(
            start=seg.start,
            end=seg.end,
            text=translated_text,
            words=_words_for(translated_text, seg.start, seg.end),
        ))

    return Transcript(
        segments=translated_segments,
        language=target_language,
        duration=transcript.duration,
    )
