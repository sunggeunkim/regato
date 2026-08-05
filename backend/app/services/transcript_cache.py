"""Reusing a transcript across jobs about the same video.

Transcription is the most expensive thing this product does and the one thing
contending for a single shared GPU, and until now it was only ever skipped when
the *same job id* ran again. Submitting a link twice, retrying with a different
prompt, running a batch and setting up an A/B test all mint new job ids and
transcribe identical audio from scratch.

An entry is identified by the video, the model that produced it, and who may
see it - never by the job that paid for it. It always holds raw, unmodified
Whisper output for that model. That one sentence is what makes an entry safe to
share, cheap to invalidate and reproducible, and it is why a transcript a user
has corrected by hand is never written back here: those corrections belong to
the job that was edited, not to the video.

An entry is only any use to a job that starts after the entry exists, though,
and the two things that most obviously ask for the same video - a batch and an
A/B test - start every one of their jobs in the same instant. They all look, all
miss, and all queue for the GPU to transcribe identical audio in turn. So this
module also owns the *in-flight* half of the same idea: at most one run at a
time produces a transcript for a given video, and anything else about that video
waits for it rather than joining the GPU queue behind it. See
``one_transcription``.

Nothing in this module raises. A cache is an optimisation; a broken one
degrades to the uncached path, which is slow but correct. A caller therefore
never has to decide what a cache failure means for the job.
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from sqlalchemy.exc import IntegrityError

from app import tenant_scope, transcript_repository
from app.models import Transcript
from app.services import json_io, storage_keys
from app.services.storage import download_in_thread, upload_in_thread

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TranscriptIdentity:
    """Which stored transcript a job is entitled to, and where it would file one.

    ``scope`` is where an entry for this video is filed; ``user_id`` and
    ``tenant_id`` are who is asking. The first decides the write, the second
    decides the read, and both are worked out from the same job - they are
    carried together so that a caller holding an identity never has to
    re-derive either.
    """

    source_key: str
    model_size: str
    scope: str
    user_id: str
    tenant_id: str | None


def identity_for(
    source_key: str | None,
    *,
    model_size: str,
    user_id: str,
    tenant_id: str | None,
) -> TranscriptIdentity | None:
    """The identity for a job's video, or ``None`` when it has none.

    A job with no source key is a job whose video we could not identify, and
    ``None`` means exactly that: it neither reads nor writes an entry, and runs
    like any other job. A key of an unrecognised shape is a corrupted or
    hand-written value and is treated the same way, because filing a video
    under an identity nothing will look up again is worse than not filing it.
    """
    if not source_key:
        return None
    try:
        scope = tenant_scope.transcript_scope(
            source_key, user_id=user_id, tenant_id=tenant_id
        )
    except ValueError:
        logger.warning(
            "Job source key %r is not one we can file a transcript under; "
            "this job will transcribe without reading or writing the cache",
            source_key,
        )
        return None
    return TranscriptIdentity(
        source_key=source_key,
        model_size=model_size,
        scope=scope,
        user_id=user_id,
        tenant_id=tenant_id,
    )


async def fetch(
    identity: TranscriptIdentity,
    *,
    session_maker,
    storage,
    data_dir: Path,
) -> Transcript | None:
    """A previously stored transcript of this video, or ``None`` to transcribe.

    A row whose stored transcript has gone missing or will not parse is a claim
    that turned out to be false. It is deleted rather than left alone, because
    leaving it sends every later job about this video down the same dead end,
    and the next successful run files a fresh one in its place.
    """
    found: tuple[str, Transcript] | None = None
    try:
        async with session_maker() as db:
            entry = await transcript_repository.find_entry(
                db,
                source_key=identity.source_key,
                model_size=identity.model_size,
                user_id=identity.user_id,
                tenant_id=identity.tenant_id,
            )
            if entry is None:
                return None

            transcript = await _read(entry.storage_key, storage=storage, data_dir=data_dir)
            if transcript is None:
                logger.warning(
                    "Stored transcript %s for %s is missing or unreadable; "
                    "dropping the entry and transcribing again",
                    entry.storage_key,
                    identity.source_key,
                )
                await transcript_repository.drop_entry(db, entry)
                await db.commit()
                return None
            found = (entry.id, transcript)
    except Exception:  # noqa: BLE001 - see the module docstring
        logger.exception(
            "Could not look up a stored transcript for %s; transcribing instead",
            identity.source_key,
        )
        return None

    entry_id, transcript = found
    # Recorded after the hit has been decided, and in its own transaction, so
    # that a database hiccup while bookkeeping costs a timestamp rather than a
    # run of the GPU. Nothing reads last_used_at yet, and a transcript in hand
    # is worth more than the record that it was reused.
    await _record_reuse(session_maker, entry_id, identity.source_key)
    return transcript


async def _record_reuse(session_maker, entry_id: str, source_key: str) -> None:
    """Bump an entry's ``last_used_at``, and shrug if that cannot be done."""
    try:
        async with session_maker() as db:
            entry = await transcript_repository.get_entry(db, entry_id)
            if entry is not None:
                await transcript_repository.touch_entry(db, entry)
                await db.commit()
    except Exception:  # noqa: BLE001 - see the module docstring
        logger.warning(
            "Could not record the reuse of the stored transcript for %s",
            source_key,
            exc_info=True,
        )


async def store(
    transcript: Transcript,
    identity: TranscriptIdentity,
    *,
    session_maker,
    storage,
    data_dir: Path,
    device: str,
    compute_type: str,
    replace: bool = False,
) -> None:
    """File a freshly produced transcript so later jobs can reuse it.

    The transcript is written from the object the transcriber returned rather
    than from any file on disk, which is how the "raw, unmodified Whisper
    output" invariant is kept: there is no moment between producing it and
    filing it when anything else could have touched it.

    The object goes down before the row. A crash between the two then leaves an
    orphaned object, which is a clean miss - the opposite order would leave a
    row promising a transcript that is not there.

    ``replace`` says this transcript was produced to correct what is stored, so
    an entry already there is rewritten to point at it instead of winning.
    Overwriting is safe precisely because an entry holds nothing but raw
    Whisper output at a given model size: whoever re-transcribes the same video
    at the same model produces an equally valid entry.
    """
    try:
        storage_key = storage_keys.shared_transcript(
            identity.source_key, identity.model_size, identity.scope
        )
        local_path = data_dir / storage_key
        await json_io.write_model(local_path, transcript)
        await upload_in_thread(storage, local_path, storage_key)

        described = dict(
            storage_key=storage_key,
            segment_count=len(transcript.segments),
            duration=transcript.duration,
            language=transcript.language,
            device=device,
            compute_type=compute_type,
        )

        async def _correct(db) -> bool:
            """Rewrite the entry this run was told to replace, if it is there."""
            entry = await transcript_repository.find_scoped_entry(
                db,
                source_key=identity.source_key,
                model_size=identity.model_size,
                scope=identity.scope,
            )
            if entry is None:
                return False
            await transcript_repository.replace_entry(db, entry, **described)
            await db.commit()
            # Said out loud, with who asked for it. A YouTube entry is filed
            # `global`, so this rewrites the one entry every tenant reuses -
            # which is the deal the store is built on, since an entry is raw
            # Whisper output and anyone can produce another. It does mean a
            # forced run that went badly (a truncated download, say) degrades
            # something shared, and the only way to work out afterwards whose
            # run did it is to have written it down.
            logger.info(
                "%s replaced the stored transcript for %s (scope %s) at their request",
                identity.user_id,
                identity.source_key,
                identity.scope,
            )
            return True

        async with session_maker() as db:
            if replace and await _correct(db):
                return
            try:
                await transcript_repository.record_entry(
                    db,
                    source_key=identity.source_key,
                    model_size=identity.model_size,
                    scope=identity.scope,
                    **described,
                )
                await db.commit()
            except IntegrityError:
                # Another run transcribed the same video at the same time and
                # got its row in first.
                await db.rollback()
                if replace:
                    # This run was asked to correct what is stored, so the row
                    # that arrived in the meantime is the one to correct.
                    if not await _correct(db):
                        logger.warning(
                            "Could not store the transcript for %s: an entry "
                            "appeared and then vanished while replacing it",
                            identity.source_key,
                        )
                    return
                # Both transcripts are of the same video by the same model, so
                # either is a correct entry; the one already there wins and
                # this one is dropped. Two runs racing is wasteful, not wrong,
                # and removing the waste is a different piece of work.
                logger.info(
                    "Another run already stored a transcript for %s; keeping theirs",
                    identity.source_key,
                )
    except Exception:  # noqa: BLE001 - see the module docstring
        logger.exception(
            "Could not store the transcript for %s; the job is unaffected",
            identity.source_key,
        )


# ---- one transcription at a time, per video ----

# The transcript each in-flight run is producing, keyed the way an entry is
# filed: the video, the model, and the audience. Two jobs share a key only when
# either could have read the other's stored entry, so waiting for somebody
# else's transcript never hands a job one it was not entitled to.
#
# In process, like the GPU lock, the event bus and the live-pipeline registry -
# which is how this app runs. A second process would produce a second
# transcript, and the store's own unique constraint already settles that case:
# one row wins and the loser's work is dropped.
_in_flight: dict[tuple[str, str, str], "asyncio.Future[Transcript | None]"] = {}


def _flight_key(identity: TranscriptIdentity) -> tuple[str, str, str]:
    return (identity.source_key, identity.model_size, identity.scope)


class Production:
    """One run's part in making sure a video is transcribed once, not N times.

    ``ready`` is a transcript another run produced while this one waited, or
    ``None`` when this run is the one that has to produce it. A producer hands
    what it made back with :meth:`produced`; leaving the block without doing so
    says the run did not manage it, and releases anyone waiting to transcribe
    for themselves.
    """

    def __init__(self, ready: Transcript | None = None, future=None):
        self.ready = ready
        self._future = future

    @property
    def is_producer(self) -> bool:
        return self._future is not None

    def produced(self, transcript: Transcript) -> None:
        if self._future is not None and not self._future.done():
            self._future.set_result(transcript)


@asynccontextmanager
async def one_transcription(
    identity: TranscriptIdentity | None,
    *,
    on_wait: Callable[[], Awaitable[None]] | None = None,
):
    """Hold the right to transcribe this video, or wait for whoever holds it.

    A caller reaching here has already looked in the store and found nothing.
    That answer is only true of the moment it was asked, and a batch or an A/B
    test asks it from every one of its jobs at once - so without this they all
    miss together and all transcribe the same audio, one after another, on the
    one GPU.

    Waiting here rather than in the GPU queue is the point. A job queued for the
    GPU is ahead of unrelated jobs that really do need it; a job waiting on
    ``production.ready`` is out of that queue entirely, and gets its answer the
    moment the run in front finishes rather than after its own transcription.

    ``on_wait`` fires only when there really is another run to wait for, so a
    caller can say which of the two long silences this one is.

    An identity of ``None`` - a video we cannot name, or a run told to ignore
    what is stored - neither joins nor shares, and gets an inert production.
    """
    if identity is None:
        yield Production()
        return

    key = _flight_key(identity)

    # Looping because a production that ends without a transcript releases its
    # waiters to produce one themselves, and by then a different run may have
    # started one. Each turn waits for a whole transcription attempt, so this
    # cannot spin.
    waited = False
    loop = asyncio.get_running_loop()
    while True:
        pending = _in_flight.get(key)
        # A future belongs to the loop that made it, and awaiting one from
        # another loop never returns. Production has a single loop so this
        # cannot happen there; a test suite has one per test, and an entry left
        # behind by a previous loop would hang the next run rather than fail it.
        if pending is not None and pending.get_loop() is not loop:
            _in_flight.pop(key, None)
            pending = None
        if pending is None:
            break
        if on_wait is not None and not waited:
            waited = True
            await on_wait()
        ready = None
        try:
            # Shielded: a job cancelled while waiting must take itself out of
            # the queue without cancelling the run everybody else is waiting on.
            ready = await asyncio.shield(pending)
        except Exception:  # noqa: BLE001 - see the module docstring
            logger.exception(
                "The run producing a transcript for %s failed; transcribing instead",
                identity.source_key,
            )
        if ready is not None:
            yield Production(ready=ready)
            return

    # Registered with no await between the look and the claim, so two runs
    # cannot both come away believing they are the producer.
    future: "asyncio.Future[Transcript | None]" = loop.create_future()
    _in_flight[key] = future
    try:
        yield Production(future=future)
    finally:
        # Taken out of the registry before the answer lands, so nobody can join
        # a production that has already ended.
        _in_flight.pop(key, None)
        if not future.done():
            future.set_result(None)


async def _read(storage_key: str, *, storage, data_dir: Path) -> Transcript | None:
    """The transcript behind an entry, or ``None`` if it cannot be had.

    The canonical bytes are a real file under the data directory, and the
    object store is a copy of it. That way round matters: in local mode the
    storage backend is a no-op, so a design that asked the backend whether the
    object existed would silently answer "no" forever there.
    """
    local_path = data_dir / storage_key
    await download_in_thread(storage, storage_key, local_path)
    try:
        return await json_io.read_model(local_path, Transcript)
    except Exception:  # noqa: BLE001 - anything unreadable is a miss
        logger.warning("Stored transcript %s will not parse", storage_key, exc_info=True)
        return None
