"""
Generate subtitle files in standard formats (SRT, VTT, ASS).
"""
from pathlib import Path
from app.models import Word


def _format_timestamp_srt(seconds: float) -> str:
    """Format timestamp for SRT format: HH:MM:SS,mmm"""
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds % 1) * 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _format_timestamp_vtt(seconds: float) -> str:
    """Format timestamp for WebVTT format: HH:MM:SS.mmm"""
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds % 1) * 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def generate_srt(words: list[Word], words_per_line: int = 8) -> str:
    """
    Generate SRT subtitle file content from word-level timestamps.

    Groups words into lines for readability.

    Args:
        words: List of Word objects with text, start, and end timestamps
        words_per_line: Number of words to group per subtitle line

    Returns:
        SRT formatted subtitle string
    """
    if not words:
        return ""

    lines = []
    subtitle_index = 1

    # Group words into chunks
    for i in range(0, len(words), words_per_line):
        chunk = words[i:i + words_per_line]
        text = " ".join(w.text for w in chunk)
        start_time = chunk[0].start
        end_time = chunk[-1].end

        lines.append(f"{subtitle_index}")
        lines.append(f"{_format_timestamp_srt(start_time)} --> {_format_timestamp_srt(end_time)}")
        lines.append(text)
        lines.append("")  # Blank line between subtitles

        subtitle_index += 1

    return "\n".join(lines)


def generate_vtt(words: list[Word], words_per_line: int = 8) -> str:
    """
    Generate WebVTT subtitle file content from word-level timestamps.

    Args:
        words: List of Word objects with text, start, and end timestamps
        words_per_line: Number of words to group per subtitle line

    Returns:
        WebVTT formatted subtitle string
    """
    if not words:
        return "WEBVTT\n\n"

    lines = ["WEBVTT", ""]

    # Group words into chunks
    for i in range(0, len(words), words_per_line):
        chunk = words[i:i + words_per_line]
        text = " ".join(w.text for w in chunk)
        start_time = chunk[0].start
        end_time = chunk[-1].end

        lines.append(f"{_format_timestamp_vtt(start_time)} --> {_format_timestamp_vtt(end_time)}")
        lines.append(text)
        lines.append("")  # Blank line between subtitles

    return "\n".join(lines)


def save_subtitle_file(words: list[Word], output_path: Path, format: str = "srt", words_per_line: int = 8) -> None:
    """
    Save subtitle file in the specified format.

    Args:
        words: List of Word objects with text, start, and end timestamps
        output_path: Path where the subtitle file will be saved
        format: Subtitle format ("srt" or "vtt")
        words_per_line: Number of words to group per subtitle line
    """
    if format.lower() == "srt":
        content = generate_srt(words, words_per_line)
    elif format.lower() == "vtt":
        content = generate_vtt(words, words_per_line)
    else:
        raise ValueError(f"Unsupported subtitle format: {format}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")
