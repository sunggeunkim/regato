from pathlib import Path

from openai import OpenAI

from app.config import settings

AVAILABLE_VOICES = [
    {"id": "alloy", "name": "Alloy", "description": "Neutral and balanced"},
    {"id": "echo", "name": "Echo", "description": "Warm and clear"},
    {"id": "fable", "name": "Fable", "description": "Expressive and dynamic"},
    {"id": "onyx", "name": "Onyx", "description": "Deep and authoritative"},
    {"id": "nova", "name": "Nova", "description": "Friendly and upbeat"},
    {"id": "shimmer", "name": "Shimmer", "description": "Soft and gentle"},
]


def list_voices() -> list[dict]:
    return AVAILABLE_VOICES


def generate_speech(
    text: str, voice_id: str = "alloy", output_path: Path | None = None
) -> Path:
    """Generate TTS audio using OpenAI's API."""
    client = OpenAI(api_key=settings.openai_api_key)

    if voice_id not in [v["id"] for v in AVAILABLE_VOICES]:
        voice_id = "alloy"

    response = client.audio.speech.create(
        model="tts-1",
        voice=voice_id,
        input=text,
    )

    if output_path is None:
        output_path = settings.data_dir / "tts" / f"{voice_id}_output.mp3"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    response.stream_to_file(str(output_path))
    return output_path
