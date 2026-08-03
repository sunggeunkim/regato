"""Object-key builders for the storage backend.

Single source of truth for the path layout in the object store. Call sites
import these instead of constructing f-strings inline, so renaming the
`jobs/` prefix or versioning the schema is a one-line edit.

These functions return the exact strings the codebase used historically;
the tests in test_storage_keys.py pin them so the migration cannot drift.
"""


def job_source(job_id: str) -> str:
    return f"jobs/{job_id}/source.mp4"


def job_transcript(job_id: str) -> str:
    return f"jobs/{job_id}/transcript.json"


def job_translated_transcript(job_id: str, language: str) -> str:
    return f"jobs/{job_id}/transcript_{language.lower()}.json"


def job_scene_thumb(job_id: str, index: int) -> str:
    return f"jobs/{job_id}/scenes/scene_{index:03d}.jpg"


def job_prefix(job_id: str) -> str:
    return f"jobs/{job_id}/"


def clip_extracted(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}.mp4"


def clip_cropped(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}_cropped.mp4"


def clip_captioned(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}_captioned.mp4"


def clip_preview(job_id: str, clip_name: str) -> str:
    return f"jobs/{job_id}/clips/{clip_name}_preview.mp4"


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
