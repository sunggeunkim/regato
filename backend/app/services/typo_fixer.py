"""
LLM-based typo correction for transcripts.
"""
import json
import logging
from openai import AsyncOpenAI
from pydantic import BaseModel

from app.config import settings
from app.models import Word

logger = logging.getLogger(__name__)
client = AsyncOpenAI(api_key=settings.openai_api_key)


class CorrectedTranscript(BaseModel):
    """Structured output for typo-corrected transcript."""
    words: list[str]


async def fix_transcript_typos(words: list[Word]) -> list[Word]:
    """
    Use LLM to fix typos and transcription errors in transcript words.

    Preserves timestamps by mapping corrected words back to original word timestamps.
    If word count changes, estimates timestamps for new/merged words.

    Args:
        words: List of Word objects with text and timestamps

    Returns:
        List of Word objects with corrected text and preserved/estimated timestamps
    """
    if not words:
        return words

    try:
        original_words = [w.text for w in words]

        logger.info(f"Fixing typos in {len(original_words)} words")

        # Use OpenAI structured output to get corrected words
        completion = await client.beta.chat.completions.parse(
            model=settings.openai_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Fix typos and transcription errors in the provided words. "
                        "Common issues include: wrong homophones (their/there), missing apostrophes, "
                        "run-together words, OCR-like errors. "
                        "Return the corrected words as an array. "
                        "Preserve the word count and order where possible - only merge or split when clearly needed. "
                        "Don't change proper capitalization, names, or intentional informal speech."
                    )
                },
                {
                    "role": "user",
                    "content": json.dumps({"words": original_words})
                },
            ],
            response_format=CorrectedTranscript,
        )

        corrected_words = completion.choices[0].message.parsed.words
        logger.info(f"Corrected to {len(corrected_words)} words")

        # Map corrected words back to original timestamps
        result = []
        avg_duration = (words[-1].end - words[0].start) / len(words) if len(words) > 1 else 0.3

        for i, corrected_word in enumerate(corrected_words):
            if i < len(words):
                # Reuse existing timestamp
                result.append(Word(
                    text=corrected_word,
                    start=words[i].start,
                    end=words[i].end
                ))
            else:
                # Word was added (word count increased) - estimate timestamp
                last = result[-1] if result else words[-1]
                result.append(Word(
                    text=corrected_word,
                    start=last.end,
                    end=last.end + avg_duration
                ))

        return result

    except Exception as e:
        logger.error(f"Failed to fix typos: {e}")
        # Return original words if correction fails
        return words
