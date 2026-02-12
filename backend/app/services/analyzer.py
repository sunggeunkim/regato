from openai import OpenAI
from pydantic import BaseModel

from app.config import settings
from app.models import ClipSuggestion, Transcript

SYSTEM_PROMPT = """You are an expert social media content strategist. You analyze video transcripts to identify the most engaging segments for short-form content (Instagram Reels, YouTube Shorts, TikTok).

Rules:
1. Each clip MUST be 15-60 seconds long
2. Clips must be self-contained — they should make sense without additional context
3. Prefer segments with a strong hook in the first 3 seconds (surprising statement, question, bold claim)
4. Avoid cutting mid-sentence. Snap to natural sentence boundaries.
5. Look for: storytelling moments, surprising facts, emotional peaks, humor, actionable advice, controversial takes
6. Return 3-5 clips, ranked by virality_score (10 = highest potential)
7. Provide reasoning for each selection

Timestamps in the transcript are in seconds from the start of the video."""


class AnalysisResponse(BaseModel):
    clips: list[ClipSuggestion]


def analyze_transcript(transcript: Transcript) -> list[ClipSuggestion]:
    """Use OpenAI to identify the most engaging clip segments."""
    client = OpenAI(api_key=settings.openai_api_key)

    response = client.beta.chat.completions.parse(
        model=settings.openai_model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Here is the transcript:\n\n{transcript.as_text_with_timestamps()}",
            },
        ],
        response_format=AnalysisResponse,
        temperature=0.7,
    )

    result = response.choices[0].message.parsed
    return sorted(result.clips, key=lambda c: c.virality_score, reverse=True)
