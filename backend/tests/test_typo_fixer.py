import pytest
from unittest.mock import AsyncMock, patch

from app.models import Word
from app.services import typo_fixer


@pytest.mark.asyncio
async def test_fix_transcript_typos_corrects_errors():
    """Test that typo fixer corrects common transcription errors."""
    words = [
        Word(text="there", start=0.0, end=0.5),
        Word(text="going", start=0.5, end=1.0),
        Word(text="too", start=1.0, end=1.5),
        Word(text="the", start=1.5, end=2.0),
        Word(text="stor", start=2.0, end=2.5),
    ]

    # Mock the OpenAI response
    mock_response = AsyncMock()
    mock_response.choices = [AsyncMock()]
    mock_response.choices[0].message.parsed.words = [
        "they're", "going", "to", "the", "store"
    ]

    with patch("app.services.typo_fixer.client.beta.chat.completions.parse", return_value=mock_response):
        result = await typo_fixer.fix_transcript_typos(words)

    assert len(result) == 5
    assert result[0].text == "they're"
    assert result[2].text == "to"
    assert result[4].text == "store"
    # Timestamps should be preserved
    assert result[0].start == 0.0
    assert result[0].end == 0.5


@pytest.mark.asyncio
async def test_fix_transcript_typos_handles_empty_list():
    """Test that empty word list is handled gracefully."""
    result = await typo_fixer.fix_transcript_typos([])
    assert result == []


@pytest.mark.asyncio
async def test_fix_transcript_typos_handles_word_count_increase():
    """Test handling when LLM splits words (e.g., 'gonna' -> 'going to')."""
    words = [
        Word(text="Im", start=0.0, end=0.5),
        Word(text="gonna", start=0.5, end=1.0),
        Word(text="go", start=1.0, end=1.5),
    ]

    # Mock response with more words (split "gonna" and fixed "Im")
    mock_response = AsyncMock()
    mock_response.choices = [AsyncMock()]
    mock_response.choices[0].message.parsed.words = [
        "I'm", "going", "to", "go"
    ]

    with patch("app.services.typo_fixer.client.beta.chat.completions.parse", return_value=mock_response):
        result = await typo_fixer.fix_transcript_typos(words)

    assert len(result) == 4
    assert result[0].text == "I'm"
    assert result[1].text == "going"
    assert result[2].text == "to"
    assert result[3].text == "go"
    # First 3 words use original timestamps, 4th is estimated
    assert result[0].start == 0.0
    assert result[1].start == 0.5
    assert result[2].start == 1.0
    assert result[3].start == 1.5  # Estimated from previous word


@pytest.mark.asyncio
async def test_fix_transcript_typos_handles_api_error():
    """Test that original words are returned if API fails."""
    words = [
        Word(text="hello", start=0.0, end=0.5),
        Word(text="world", start=0.5, end=1.0),
    ]

    with patch("app.services.typo_fixer.client.beta.chat.completions.parse", side_effect=Exception("API error")):
        result = await typo_fixer.fix_transcript_typos(words)

    # Should return original words on error
    assert len(result) == 2
    assert result[0].text == "hello"
    assert result[1].text == "world"
