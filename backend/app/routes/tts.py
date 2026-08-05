import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import require_approved
from app.config import settings
from app.database import get_db
from app.db_models import User

router = APIRouter()


class TTSRequest(BaseModel):
    text: str
    voice_id: str = "alloy"


@router.post("/tts/generate")
async def generate_tts(
    body: TTSRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    if not body.text or not body.text.strip():
        raise HTTPException(status_code=400, detail="text must not be empty")

    from app.services.tts import AVAILABLE_VOICES, generate_speech
    from app.worker import run_remote_in_thread

    valid_ids = {v["id"] for v in AVAILABLE_VOICES}
    if body.voice_id not in valid_ids:
        raise HTTPException(
            status_code=400,
            detail=f"voice_id must be one of: {', '.join(sorted(valid_ids))}",
        )

    # Build unique output path
    output_dir = settings.data_dir / "tts"
    output_dir.mkdir(parents=True, exist_ok=True)
    file_id = str(uuid.uuid4())
    output_path = output_dir / f"{file_id}.mp3"

    # Synthesis happens at OpenAI, so it waits rather than works: the remote
    # pool, not the four slots ffmpeg and Whisper share.
    result_path = await run_remote_in_thread(
        generate_speech, body.text, body.voice_id, output_path
    )

    return {
        "file_id": file_id,
        "filename": f"{file_id}.mp3",
        "voice_id": body.voice_id,
        "download_url": f"/api/tts/{file_id}/download",
    }


@router.get("/tts/voices")
async def list_voices(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    from app.services.tts import AVAILABLE_VOICES

    return {
        "voices": AVAILABLE_VOICES,
        "provider": settings.tts_provider,
    }
