import pytest
import pytest_asyncio

from app.clip_repository import add_clip
from app.db_models import JobRecord, Tag, User
from app.job_repository import (
    add_tag_to_job,
    create_job,
    get_job,
    list_user_jobs,
    remove_tag_from_job,
    update_job,
)


@pytest_asyncio.fixture
async def repo_user(db):
    user = User(
        id="repo-user",
        email="repo@test.com",
        name="Repo User",
        google_id="google-repo",
        role="approved",
    )
    db.add(user)
    await db.commit()
    return user


@pytest.mark.asyncio
async def test_create_and_get_job(db, repo_user):
    job = await create_job(
        db,
        job_id="repo-job-1",
        user_id=repo_user.id,
        source_type="youtube",
        source_url="https://youtube.com/test",
    )
    await db.commit()

    loaded = await get_job(db, "repo-job-1")
    assert loaded is not None
    assert loaded.source_url == "https://youtube.com/test"
    assert loaded.user_id == repo_user.id
    assert loaded.status == "queued"


@pytest.mark.asyncio
async def test_get_nonexistent_job(db):
    loaded = await get_job(db, "nonexistent")
    assert loaded is None


@pytest.mark.asyncio
async def test_update_job(db, repo_user):
    await create_job(db, job_id="repo-job-2", user_id=repo_user.id, source_type="upload")
    await db.commit()

    await update_job(db, "repo-job-2", status="complete", progress_percent=100)
    await db.commit()

    loaded = await get_job(db, "repo-job-2")
    assert loaded.status == "complete"
    assert loaded.progress_percent == 100


@pytest.mark.asyncio
async def test_add_clip_with_exports(db, repo_user):
    await create_job(db, job_id="repo-job-3", user_id=repo_user.id, source_type="youtube")
    await db.commit()

    clip_data = {
        "index": 0,
        "title": "Test Clip",
        "description": "A test clip",
        "start_time": 5.0,
        "end_time": 35.0,
        "duration": 30.0,
        "virality_score": 7,
        "reasoning": "Good hook",
        "preview_url": "/api/clips/repo-job-3/clip_001_captioned.mp4",
        "exports": [
            {
                "platform": "instagram",
                "filename": "clip_001_instagram.mp4",
                "file_size_bytes": 2048000,
                "download_url": "/api/clips/repo-job-3/clip_001_instagram.mp4",
            },
            {
                "platform": "tiktok",
                "filename": "clip_001_tiktok.mp4",
                "file_size_bytes": 1800000,
                "download_url": "/api/clips/repo-job-3/clip_001_tiktok.mp4",
            },
        ],
    }

    clip = await add_clip(db, "repo-job-3", clip_data)
    await db.commit()

    assert clip.title == "Test Clip"

    loaded = await get_job(db, "repo-job-3")
    assert len(loaded.clips) == 1
    assert len(loaded.clips[0].exports) == 2


@pytest.mark.asyncio
async def test_list_user_jobs_pagination(db, repo_user):
    for i in range(5):
        await create_job(
            db, job_id=f"page-job-{i}", user_id=repo_user.id, source_type="youtube"
        )
    await db.commit()

    # Page 1
    jobs, total = await list_user_jobs(db, repo_user.id, page=1, per_page=2)
    assert total == 5
    assert len(jobs) == 2

    # Page 3
    jobs, total = await list_user_jobs(db, repo_user.id, page=3, per_page=2)
    assert len(jobs) == 1


@pytest.mark.asyncio
async def test_list_user_jobs_filter_status(db, repo_user):
    await create_job(db, job_id="status-1", user_id=repo_user.id, source_type="youtube")
    await create_job(db, job_id="status-2", user_id=repo_user.id, source_type="youtube")
    await db.commit()

    await update_job(db, "status-1", status="complete")
    await update_job(db, "status-2", status="failed")
    await db.commit()

    jobs, total = await list_user_jobs(db, repo_user.id, status="complete")
    assert total == 1
    assert jobs[0].job.id == "status-1"


@pytest.mark.asyncio
async def test_tag_operations(db, repo_user):
    await create_job(db, job_id="tag-repo-job", user_id=repo_user.id, source_type="youtube")
    tag = Tag(id="tag-repo-1", user_id=repo_user.id, name="test-tag")
    db.add(tag)
    await db.commit()

    # Add tag
    await add_tag_to_job(db, "tag-repo-job", "tag-repo-1")
    await db.commit()

    loaded = await get_job(db, "tag-repo-job")
    assert len(loaded.tags) == 1
    assert loaded.tags[0].name == "test-tag"

    # Remove tag
    await remove_tag_from_job(db, "tag-repo-job", "tag-repo-1")
    await db.commit()

    loaded = await get_job(db, "tag-repo-job")
    assert len(loaded.tags) == 0


@pytest.mark.asyncio
async def test_add_tag_idempotent(db, repo_user):
    """Adding the same tag twice should not duplicate."""
    await create_job(db, job_id="tag-idem-job", user_id=repo_user.id, source_type="youtube")
    tag = Tag(id="tag-idem", user_id=repo_user.id, name="idem-tag")
    db.add(tag)
    await db.commit()

    await add_tag_to_job(db, "tag-idem-job", "tag-idem")
    await db.commit()
    await add_tag_to_job(db, "tag-idem-job", "tag-idem")
    await db.commit()

    loaded = await get_job(db, "tag-idem-job")
    assert len(loaded.tags) == 1
