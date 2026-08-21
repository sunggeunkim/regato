from openai import OpenAI
from pydantic import BaseModel

from app.config import settings
from app.models import ClipSuggestion, StorySuggestion, StoryAnalysisResponse, Transcript

DEFAULT_SYSTEM_PROMPT = """You are an expert social media content strategist. You analyze video transcripts to identify the most engaging segments for short-form content (Instagram Reels, YouTube Shorts, TikTok).

Rules:
1. Each clip MUST be {min_duration}-{max_duration} seconds long
2. Clips must be self-contained — they should make sense without additional context
3. Prefer segments with a strong hook in the first 3 seconds (surprising statement, question, bold claim)
4. Avoid cutting mid-sentence. Snap to natural sentence boundaries.
5. Look for: storytelling moments, surprising facts, emotional peaks, humor, actionable advice, controversial takes
6. Return 3-5 clips, ranked by virality_score (10 = highest potential)
7. Provide reasoning for each selection
8. Write the title, description, and reasoning in the same language as the transcript

Timestamps in the transcript are in seconds from the start of the video."""


class AnalysisResponse(BaseModel):
    clips: list[ClipSuggestion]


def _build_system_prompt(
    template: str | None = None,
    min_duration: int = 30,
    max_duration: int = 60,
) -> str:
    """Build the final system prompt with duration values injected."""
    prompt = template or DEFAULT_SYSTEM_PROMPT
    try:
        return prompt.format(min_duration=min_duration, max_duration=max_duration)
    except KeyError:
        # User prompt has other {placeholders} — fall back to simple replace
        return prompt.replace("{min_duration}", str(min_duration)).replace(
            "{max_duration}", str(max_duration)
        )


MAX_USER_PROMPT_LENGTH = 2000


def analyze_transcript(
    transcript: Transcript,
    system_prompt: str | None = None,
    min_clip_duration: int = 30,
    max_clip_duration: int = 60,
    user_prompt: str | None = None,
    *,
    model: str,
) -> list[ClipSuggestion]:
    """Use OpenAI to identify the most engaging clip segments.

    ``model`` is the job's analysis model, settled by ``analysis_model`` and
    passed in rather than read from configuration here, so that what a run
    analysed with is a property of the job rather than of the deployment.
    """
    client = OpenAI(api_key=settings.openai_api_key)

    final_prompt = _build_system_prompt(system_prompt, min_clip_duration, max_clip_duration)

    user_content = f"Here is the transcript:\n\n{transcript.as_text_with_timestamps()}"
    if user_prompt:
        user_content += f"\n\nAdditional instructions from the user:\n{user_prompt}"

    response = client.beta.chat.completions.parse(
        model=model,
        messages=[
            {"role": "system", "content": final_prompt},
            {
                "role": "user",
                "content": user_content,
            },
        ],
        response_format=AnalysisResponse,
    )

    result = response.choices[0].message.parsed
    return sorted(result.clips, key=lambda c: c.virality_score, reverse=True)


SCENE_SYSTEM_PROMPT = """You are an expert social media content strategist analyzing a video that has been split into scenes.

The user wants to create short-form clips ({min_duration}-{max_duration} seconds) for social media.

You will receive:
1. A list of detected scenes with timestamps, durations, and transcript excerpts
2. Optional user instructions about what content to focus on

Rules:
1. Select scenes that would make engaging short-form clips
2. You may combine adjacent scenes if they form a cohesive narrative
3. Each selected clip MUST be {min_duration}-{max_duration} seconds long
4. Prefer scenes with: strong hooks, emotional peaks, humor, actionable advice, surprising facts
5. Return 3-5 clips, ranked by virality_score (10 = highest potential)
6. Provide reasoning for each selection
7. Clip start_time and end_time should align with scene boundaries when possible
8. Write the title, description, and reasoning in the same language as the transcript excerpts"""


def analyze_scenes(
    scenes: list[dict],
    transcript: Transcript | None = None,
    system_prompt: str | None = None,
    min_clip_duration: int = 30,
    max_clip_duration: int = 60,
    user_prompt: str | None = None,
    *,
    model: str,
) -> list[ClipSuggestion]:
    """Use OpenAI to select the best scenes for clips.

    Args:
        scenes: List of scene dicts with index, start_time, end_time, duration.
        transcript: Optional transcript to enrich scene descriptions.
        system_prompt: Optional custom system prompt override.
        min_clip_duration: Minimum clip duration in seconds.
        max_clip_duration: Maximum clip duration in seconds.
        user_prompt: Optional additional instructions from the user.

    Returns:
        Sorted list of ClipSuggestion objects.
    """
    client = OpenAI(api_key=settings.openai_api_key)

    final_prompt = _build_system_prompt(
        system_prompt or SCENE_SYSTEM_PROMPT,
        min_clip_duration,
        max_clip_duration,
    )

    # Build scene descriptions
    scene_lines = []
    for scene in scenes:
        line = (
            f"Scene {scene['index'] + 1}: "
            f"[{scene['start_time']:.1f}s - {scene['end_time']:.1f}s] "
            f"({scene['duration']:.1f}s)"
        )
        # Add transcript excerpt if available
        if transcript:
            excerpt = _get_transcript_for_range(
                transcript, scene["start_time"], scene["end_time"]
            )
            if excerpt:
                line += f' Transcript: "{excerpt}"'
        scene_lines.append(line)

    user_content = (
        f"Here are the {len(scenes)} detected scenes:\n\n"
        + "\n".join(scene_lines)
    )
    if user_prompt:
        user_content += f"\n\nAdditional instructions from the user:\n{user_prompt}"

    response = client.beta.chat.completions.parse(
        model=model,
        messages=[
            {"role": "system", "content": final_prompt},
            {"role": "user", "content": user_content},
        ],
        response_format=AnalysisResponse,
    )

    result = response.choices[0].message.parsed
    return sorted(result.clips, key=lambda c: c.virality_score, reverse=True)


STORY_SYSTEM_PROMPT = """You are an expert social media content strategist specializing in long-form story reels.

You analyze video transcripts to identify compelling narrative arcs that can be turned into story-format reels (60-180 seconds) for Instagram Reels, YouTube Shorts, and TikTok.

Rules:
1. Each story MUST be {min_duration}-{max_duration} seconds total across all its segments
2. Each individual segment MUST be at least 10 seconds long
3. A story can be a single contiguous section OR multiple non-contiguous segments that together tell a cohesive narrative
4. For non-contiguous segments, the content should flow naturally when combined — shared theme, progressive argument, or narrative arc
5. Prefer stories with: a clear beginning/middle/end, emotional progression, setup-payoff structure, surprising revelations
6. Provide a narrative_arc description (e.g. "setup → conflict → resolution", "question → exploration → answer")
7. Set transition to "crossfade" for non-contiguous segments or "cut" for contiguous ones
8. Return 1-3 stories, ranked by virality_score (10 = highest potential)
9. Avoid cutting mid-sentence. Snap to natural sentence boundaries.
10. Write the title, description, and segment descriptions in the same language as the transcript

Timestamps in the transcript are in seconds from the start of the video."""


def analyze_story(
    transcript: Transcript,
    system_prompt: str | None = None,
    min_duration: int = 60,
    max_duration: int = 180,
    user_prompt: str | None = None,
    *,
    model: str,
) -> list[StorySuggestion]:
    """Use OpenAI to identify story arcs for long-form reels."""
    client = OpenAI(api_key=settings.openai_api_key)

    final_prompt = _build_system_prompt(
        system_prompt or STORY_SYSTEM_PROMPT, min_duration, max_duration
    )

    user_content = f"Here is the transcript:\n\n{transcript.as_text_with_timestamps()}"
    if user_prompt:
        user_content += f"\n\nAdditional instructions from the user:\n{user_prompt}"

    response = client.beta.chat.completions.parse(
        model=model,
        messages=[
            {"role": "system", "content": final_prompt},
            {"role": "user", "content": user_content},
        ],
        response_format=StoryAnalysisResponse,
    )

    result = response.choices[0].message.parsed
    return sorted(result.stories, key=lambda s: s.virality_score, reverse=True)


def _get_transcript_for_range(
    transcript: Transcript, start: float, end: float
) -> str:
    """Extract transcript text that falls within a time range."""
    texts = []
    for seg in transcript.segments:
        # Include segment if it overlaps with the range
        if seg.end > start and seg.start < end:
            texts.append(seg.text.strip())
    combined = " ".join(texts)
    # Truncate to keep LLM context manageable
    if len(combined) > 200:
        return combined[:197] + "..."
    return combined
