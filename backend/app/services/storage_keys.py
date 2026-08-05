"""Object-key builders for the storage backend.

Single source of truth for the path layout in the object store. Call sites
import these instead of constructing f-strings inline, so renaming the
`jobs/` prefix or versioning the schema is a one-line edit.

These functions return the exact strings the codebase used historically;
the tests in test_storage_keys.py pin them so the migration cannot drift.
"""

import re

from app import tenant_scope
from app.services.source_cache import source_key_path

# What a model size may look like once it is a directory name. The value comes
# from deployment configuration rather than from a request, so this is not a
# defence against an attacker - it is a refusal to turn a name nobody meant as
# a path (a local model directory, say) into one silently.
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def job_source(job_id: str) -> str:
    return f"jobs/{job_id}/source.mp4"


def job_transcript(job_id: str) -> str:
    return f"jobs/{job_id}/transcript.json"


def job_translated_transcript(job_id: str, language: str) -> str:
    return f"jobs/{job_id}/transcript_{language.lower()}.json"


def shared_transcript(source_key: str, model_size: str, scope: str) -> str:
    """Where the transcript of a *video* lives, as opposed to that of a job.

    Filed by what it is - this video, by this model, visible to these people -
    rather than by which job happened to pay for it, because the point of it is
    that any later job about the same video can read it.

    The scope goes above the video and not inside it, because the path names
    the video and nothing else: two tenants uploading byte-identical files land
    on one video path by construction, and a shared directory for a private
    upload would hand one of them the other's transcript.

    Each part is built by whoever owns that vocabulary - ``source_key_path``
    for the video, ``scope_path`` for the audience - so the layout composes
    settled translations rather than re-deriving them here.
    """
    if not _MODEL_NAME.fullmatch(model_size) or ".." in model_size:
        raise ValueError(f"not a usable model name: {model_size!r}")
    return (
        f"transcripts/{tenant_scope.scope_path(scope)}"
        f"/{source_key_path(source_key)}/{model_size}.json"
    )


def job_scene_thumb(job_id: str, index: int) -> str:
    return f"jobs/{job_id}/scenes/scene_{index:03d}.jpg"


def job_prefix(job_id: str) -> str:
    return f"jobs/{job_id}/"


def job_clips_prefix(job_id: str) -> str:
    """Everything every render of every clip of a job wrote - and nothing else.

    The retry path clears this rather than :func:`job_prefix`, because a retry
    re-renders the clips and keeps the source video and the transcript it
    already paid for.
    """
    return f"jobs/{job_id}/clips/"


def clip_extracted(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}.mp4"


def clip_cropped(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}_cropped.mp4"


def clip_captioned(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}_captioned.mp4"


def clip_preview(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}_preview.mp4"


def clip_poster(job_id: str, clip_name: str) -> str:
    """The still a clip card shows before anybody presses play."""
    return f"jobs/{job_id}/clips/{clip_name}_poster.jpg"


def clip_export(job_id: str, export_filename: str) -> str:
    return f"jobs/{job_id}/clips/{export_filename}"


def clip_versions(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}_versions.json"


def clip_transcript(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}_transcript.json"


def clip_caption_style(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}_caption_style.json"


def clip_prefix(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}"


def clip_merged(job_id: str) -> str:
    return f"jobs/{job_id}/clips/merged.mp4"


def project_overlay(project_id: str, filename: str) -> str:
    return f"projects/{project_id}/overlays/{filename}"


def project_watermark(project_id: str, filename: str) -> str:
    return f"projects/{project_id}/watermarks/{filename}"


def project_audio(project_id: str, filename: str) -> str:
    return f"projects/{project_id}/audio/{filename}"
