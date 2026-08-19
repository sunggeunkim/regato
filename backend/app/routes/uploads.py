"""Sending a video to the server in pieces.

A source video cannot travel in one request over the public site: Cloudflare
refuses a body over 100 MB at its own edge and answers the browser itself, so
the bytes never arrive and nothing here ever hears about it. The browser sends
the file in chunks instead.

The rules live in `services/upload_session.py`; this is the HTTP shape of them.
Two choices worth knowing:

*A session nobody owns reads as absent.* Every refusal for somebody else's
upload is a 404 rather than a 403, so the endpoint never confirms that an id
exists to a person who has no business knowing.

*A misplaced chunk is answered with the offset it should have had.* The client
carries on from there instead of asking, which is also what makes a resend
harmless: a chunk whose answer was lost is sent again, and the reply says it
already landed.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import can_write_project, require_approved
from app.database import get_db
from app.db_models import UploadSession, User
from app.services import upload_session

router = APIRouter()


class BeginUploadRequest(BaseModel):
    project_id: str
    filename: str | None = None
    size_bytes: int


async def _own_session(db, upload_id: str, user: User) -> UploadSession:
    """The caller's own session, or a refusal that admits nothing."""
    session = (
        await db.execute(
            select(UploadSession).where(
                UploadSession.id == upload_id,
                UploadSession.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if session is None:
        raise HTTPException(status_code=404, detail="Upload not found")
    return session


def _state(session: UploadSession, received: int) -> dict:
    return {
        "upload_id": session.id,
        "filename": session.filename,
        "size_bytes": session.size_bytes,
        "received_bytes": received,
        "chunk_size": upload_session.CHUNK_SIZE,
    }


@router.post("/uploads", status_code=201)
async def begin_upload_endpoint(
    body: BeginUploadRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Start a transfer, having checked everything that can be checked now.

    The project and the size are both settled before a byte moves, because the
    alternative is somebody spending an hour uploading into a refusal.
    """
    project = await can_write_project(db, body.project_id, user)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    try:
        session = await upload_session.begin_upload(
            db,
            user_id=user.id,
            project_id=body.project_id,
            filename=body.filename,
            size_bytes=body.size_bytes,
        )
    except upload_session.UploadRefused as refusal:
        raise HTTPException(status_code=413, detail=str(refusal))

    await db.commit()
    return _state(session, 0)


@router.put("/uploads/{upload_id}")
async def append_chunk_endpoint(
    upload_id: str,
    offset: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Append one chunk at the offset it says it starts at.

    The body is read from the stream rather than through a form: there is
    nothing to name, and a chunk is megabytes, so wrapping it in multipart
    would only cost a parse.
    """
    session = await _own_session(db, upload_id, user)

    chunk = bytearray()
    async for piece in request.stream():
        chunk.extend(piece)
        if len(chunk) > upload_session.CHUNK_SIZE * 2:
            # Far past anything the client was told to send. Refuse rather than
            # accumulate whatever arrives.
            raise HTTPException(status_code=413, detail="Chunk is too large")

    try:
        received = await upload_session.append_chunk(
            db, session, offset=offset, chunk=bytes(chunk)
        )
    except LookupError:
        # Claimed by another request while this chunk was arriving, so there is
        # no longer an upload here to add to.
        await db.commit()
        raise HTTPException(status_code=404, detail="Upload not found")
    except upload_session.OffsetMismatch as mismatch:
        await db.commit()
        return JSONResponse(
            status_code=409,
            content={
                "detail": "That chunk does not start where this upload ended",
                "upload_id": upload_id,
                "received_bytes": mismatch.received,
            },
        )
    except upload_session.UploadRefused as refusal:
        await db.commit()
        raise HTTPException(status_code=413, detail=str(refusal))

    await db.commit()
    return _state(session, received)


@router.get("/uploads/{upload_id}")
async def upload_state_endpoint(
    upload_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """How far this transfer got - the question a resuming browser asks.

    A page that reloads has forgotten everything except which upload it was;
    the server still has the bytes, and their length is the answer.
    """
    session = await _own_session(db, upload_id, user)
    received = await upload_session.received_offset(upload_id)
    return _state(session, received)


@router.delete("/uploads/{upload_id}", status_code=204)
async def discard_upload_endpoint(
    upload_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_approved),
):
    """Give up on a transfer now rather than leaving it for the sweep."""
    session = await _own_session(db, upload_id, user)
    try:
        await upload_session.discard_upload(db, session)
    except LookupError:
        # Claimed while this was being asked for. Its bytes belong to a job
        # now, so there is nothing here to give up on.
        raise HTTPException(status_code=404, detail="Upload not found")
    await db.commit()
    return Response(status_code=204)
