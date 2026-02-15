import json
import pytest
from app.db_models import Project, JobRecord
from app.config import settings

@pytest.mark.asyncio
async def test_get_transcript(user_client, db, tmp_path, monkeypatch):
    project = Project(id="tr-proj-1", user_id="user-1", name="Transcript Test")
    db.add(project)
    await db.flush()
    job = JobRecord(id="tr-job-1", user_id="user-1", project_id="tr-proj-1", source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    # Create transcript file
    job_dir = settings.data_dir / "jobs" / "tr-job-1"
    job_dir.mkdir(parents=True, exist_ok=True)
    transcript = {"segments": [{"start": 0, "end": 5, "text": "Hello world", "words": []}], "language": "en", "duration": 10.0}
    (job_dir / "transcript.json").write_text(json.dumps(transcript))

    res = await user_client.get("/api/jobs/tr-job-1/transcript")
    assert res.status_code == 200
    assert res.json()["language"] == "en"

@pytest.mark.asyncio
async def test_transcript_not_found(user_client, db):
    project = Project(id="tr-proj-2", user_id="user-1", name="Transcript Test 2")
    db.add(project)
    await db.flush()
    job = JobRecord(id="tr-job-2", user_id="user-1", project_id="tr-proj-2", source_type="youtube", status="complete")
    db.add(job)
    await db.commit()

    res = await user_client.get("/api/jobs/tr-job-2/transcript")
    assert res.status_code == 404

@pytest.mark.asyncio
async def test_transcript_requires_auth(anon_client):
    res = await anon_client.get("/api/jobs/any/transcript")
    assert res.status_code == 401
