from openai import OpenAI

from app.config import settings
from app.models import Transcript, TranscriptSegment, Word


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
            start=seg.start, end=seg.end, text=translated_text, words=seg.words,
        ))

    return Transcript(
        segments=translated_segments,
        language=target_language,
        duration=transcript.duration,
    )
