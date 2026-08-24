import json

import pytest

from app.db_models import JobRecord, Project


@pytest.mark.asyncio
async def test_create_job_with_caption_style(user_client, db):
    project = Project(id="cap-proj", user_id="user-1", name="Caption Test")
    db.add(project)
    await db.commit()

    style = {
        "font_family": "Impact",
        "font_size": "large",
        "font_color": "#FFFF00",
        "outline_style": "outline",
        "position": "center",
        "animation": "pop",
    }
    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "cap-proj",
            "caption_style": json.dumps(style),
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    data = res.json()
    assert data["caption_style"] is not None
    parsed = data["caption_style"]
    assert parsed["font_family"] == "Impact"
    assert parsed["font_size"] == "large"
    assert parsed["animation"] == "pop"


@pytest.mark.asyncio
async def test_create_job_with_invalid_caption_style(user_client, db):
    project = Project(id="cap-proj-2", user_id="user-1", name="Caption Test 2")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "cap-proj-2",
            "caption_style": "not-json",
        },
    )
    assert res.status_code == 400
    assert "caption_style" in res.json()["detail"].lower()


@pytest.mark.asyncio
async def test_create_job_without_caption_style(user_client, db):
    project = Project(id="cap-proj-3", user_id="user-1", name="Caption Test 3")
    db.add(project)
    await db.commit()

    res = await user_client.post(
        "/api/jobs",
        data={
            "youtube_url": "https://youtube.com/watch?v=test",
            "project_id": "cap-proj-3",
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]

    res = await user_client.get(f"/api/jobs/{job_id}")
    assert res.status_code == 200
    assert res.json()["caption_style"] is None


@pytest.mark.asyncio
async def test_caption_style_hex_to_ass_color():
    from app.services.captioner import _hex_to_ass_color

    # #FFFFFF -> &H00FFFFFF (white)
    assert _hex_to_ass_color("#FFFFFF") == "&H00FFFFFF"
    # #FF0000 -> &H000000FF (red: ASS is BGR)
    assert _hex_to_ass_color("#FF0000") == "&H000000FF"
    # #00FF00 -> &H0000FF00 (green)
    assert _hex_to_ass_color("#00FF00") == "&H0000FF00"
    # #0000FF -> &H00FF0000 (blue)
    assert _hex_to_ass_color("#0000FF") == "&H00FF0000"
    # #FFFF00 -> &H0000FFFF (yellow)
    assert _hex_to_ass_color("#FFFF00") == "&H0000FFFF"


def test_caption_style_defaults_to_the_large_font_size():
    """A style with nothing said about size is a large one, everywhere.

    The Pydantic model is what a route validates against and the captioner is
    what renders; a default that differs between them means a caption that is
    one size when it is checked and another when it is drawn.
    """
    from app.models import CaptionStyle
    from app.services import captioner

    assert CaptionStyle().font_size == "large"
    assert CaptionStyle().font_size == captioner.DEFAULT_FONT_SIZE
