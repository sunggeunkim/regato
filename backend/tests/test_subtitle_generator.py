import pytest
from app.models import Word
from app.services.subtitle_generator import generate_srt, generate_vtt


def test_generate_srt_basic():
    """Test basic SRT generation."""
    words = [
        Word(text="Hello", start=0.0, end=0.5),
        Word(text="world", start=0.5, end=1.0),
        Word(text="this", start=1.0, end=1.3),
        Word(text="is", start=1.3, end=1.5),
        Word(text="a", start=1.5, end=1.6),
        Word(text="test", start=1.6, end=2.0),
    ]

    srt = generate_srt(words, words_per_line=3)
    lines = srt.strip().split("\n")

    # Should have 2 subtitle blocks (6 words / 3 per line)
    assert "1" in lines[0]
    assert "00:00:00,000 --> 00:00:01,300" in lines[1]
    assert "Hello world this" in lines[2]

    assert "2" in lines[4]
    assert "00:00:01,300 --> 00:00:02,000" in lines[5]
    assert "is a test" in lines[6]


def test_generate_srt_empty():
    """Test SRT generation with empty word list."""
    srt = generate_srt([])
    assert srt == ""


def test_generate_srt_timestamp_formatting():
    """Test correct timestamp formatting in SRT."""
    words = [
        Word(text="test", start=3661.234, end=3662.567),  # 1:01:01.234 - 1:01:02.567
    ]

    srt = generate_srt(words, words_per_line=1)
    # Check for correct hour:minute:second format (allow minor millisecond rounding)
    assert "01:01:01," in srt
    assert "--> 01:01:02,567" in srt


def test_generate_vtt_basic():
    """Test basic WebVTT generation."""
    words = [
        Word(text="Hello", start=0.0, end=0.5),
        Word(text="world", start=0.5, end=1.0),
    ]

    vtt = generate_vtt(words, words_per_line=2)
    lines = vtt.strip().split("\n")

    # WebVTT must start with WEBVTT
    assert lines[0] == "WEBVTT"
    assert "00:00:00.000 --> 00:00:01.000" in vtt
    assert "Hello world" in vtt


def test_generate_vtt_empty():
    """Test WebVTT generation with empty word list."""
    vtt = generate_vtt([])
    assert vtt == "WEBVTT\n\n"


def test_generate_vtt_timestamp_formatting():
    """Test correct timestamp formatting in WebVTT (uses . instead of ,)."""
    words = [
        Word(text="test", start=3661.234, end=3662.567),  # 1:01:01.234 - 1:01:02.567
    ]

    vtt = generate_vtt(words, words_per_line=1)
    # Check for correct hour:minute:second format (allow minor millisecond rounding)
    assert "01:01:01." in vtt
    assert "--> 01:01:02.567" in vtt


def test_words_per_line_grouping():
    """Test that words are correctly grouped per line."""
    words = [Word(text=f"word{i}", start=i * 0.5, end=(i + 1) * 0.5) for i in range(10)]

    # 10 words with 4 per line = 3 subtitle blocks (4, 4, 2)
    srt = generate_srt(words, words_per_line=4)

    # Count subtitle blocks (lines starting with a number)
    lines = srt.strip().split("\n")
    subtitle_indices = [line for line in lines if line.strip() and line.strip().isdigit()]
    assert len(subtitle_indices) == 3

    # Verify first block has 4 words
    assert "word0 word1 word2 word3" in srt
    # Verify last block has 2 words
    assert "word8 word9" in srt
