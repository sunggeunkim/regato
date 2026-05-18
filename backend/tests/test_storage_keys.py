"""Tests for the storage_keys module — the single source of truth for the
object-key path layout. These tests pin the exact string shapes so the
call-site migration can't silently rename anything."""


def test_job_source_key():
    from app.services.storage_keys import job_source
    assert job_source("abc-123") == "jobs/abc-123/source.mp4"


def test_job_transcript_key():
    from app.services.storage_keys import job_transcript
    assert job_transcript("abc-123") == "jobs/abc-123/transcript.json"


def test_job_translated_transcript_lowercases_language():
    from app.services.storage_keys import job_translated_transcript
    assert (
        job_translated_transcript("abc-123", "ES")
        == "jobs/abc-123/transcript_es.json"
    )


def test_job_scene_thumb_zero_pads_index():
    from app.services.storage_keys import job_scene_thumb
    assert job_scene_thumb("abc-123", 0) == "jobs/abc-123/scenes/scene_000.jpg"
    assert job_scene_thumb("abc-123", 42) == "jobs/abc-123/scenes/scene_042.jpg"
    assert job_scene_thumb("abc-123", 999) == "jobs/abc-123/scenes/scene_999.jpg"


def test_job_prefix_key():
    from app.services.storage_keys import job_prefix
    assert job_prefix("abc-123") == "jobs/abc-123/"


def test_clip_extracted_key():
    from app.services.storage_keys import clip_extracted
    assert clip_extracted("abc-123", "clip_1") == "jobs/abc-123/clips/clip_1.mp4"


def test_clip_cropped_key():
    from app.services.storage_keys import clip_cropped
    assert (
        clip_cropped("abc-123", "clip_1")
        == "jobs/abc-123/clips/clip_1_cropped.mp4"
    )


def test_clip_captioned_key():
    from app.services.storage_keys import clip_captioned
    assert (
        clip_captioned("abc-123", "clip_1")
        == "jobs/abc-123/clips/clip_1_captioned.mp4"
    )


def test_clip_export_key():
    from app.services.storage_keys import clip_export
    assert (
        clip_export("abc-123", "clip_1_instagram.mp4")
        == "jobs/abc-123/clips/clip_1_instagram.mp4"
    )


def test_clip_versions_key():
    from app.services.storage_keys import clip_versions
    assert (
        clip_versions("abc-123", "clip_1")
        == "jobs/abc-123/clips/clip_1_versions.json"
    )


def test_clip_transcript_key():
    from app.services.storage_keys import clip_transcript
    assert (
        clip_transcript("abc-123", "clip_1")
        == "jobs/abc-123/clips/clip_1_transcript.json"
    )


def test_clip_caption_style_key():
    from app.services.storage_keys import clip_caption_style
    assert (
        clip_caption_style("abc-123", "clip_1")
        == "jobs/abc-123/clips/clip_1_caption_style.json"
    )


def test_clip_prefix_key():
    from app.services.storage_keys import clip_prefix
    assert clip_prefix("abc-123", "clip_1") == "jobs/abc-123/clips/clip_1"


def test_clip_merged_key():
    from app.services.storage_keys import clip_merged
    assert clip_merged("abc-123") == "jobs/abc-123/clips/merged.mp4"


def test_project_overlay_key():
    from app.services.storage_keys import project_overlay
    assert (
        project_overlay("proj-1", "logo.png")
        == "projects/proj-1/overlays/logo.png"
    )


def test_project_watermark_key():
    from app.services.storage_keys import project_watermark
    assert (
        project_watermark("proj-1", "mark.png")
        == "projects/proj-1/watermarks/mark.png"
    )


def test_project_audio_key():
    from app.services.storage_keys import project_audio
    assert (
        project_audio("proj-1", "music.mp3")
        == "projects/proj-1/audio/music.mp3"
    )
