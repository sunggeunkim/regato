"""Unit tests for the ASS subtitle builder and the burn-in command builder.

The generated ASS text is the test surface — asserted with no ffmpeg present.
An explicit font is passed so the builder stays pure (no fc-list probe).
"""

import pytest

from app.models import Word
from app.services import captioner, ffmpeg_utils


@pytest.fixture(autouse=True)
def _force_libx264(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "_use_nvenc", False)


def _words():
    return [
        Word(start=0.0, end=0.5, text="Hello"),
        Word(start=0.5, end=1.0, text="world"),
    ]


def test_build_ass_header_carries_style():
    ass = captioner.build_ass(
        _words(),
        caption_style={"font_family": "Impact", "font_size": "large", "font_color": "#FF0000"},
    )
    assert "[Script Info]" in ass
    assert "PlayResX: 1080" in ass
    # font + size (large → 88) land in the Default style line
    assert "Style: Default,Impact,88," in ass
    # #FF0000 → ASS &H000000FF (BGR order)
    assert "&H000000FF" in ass


def test_build_ass_karaoke_tags():
    ass = captioner.build_ass(_words(), caption_style={"font_family": "Impact", "animation": "karaoke"})
    # 0.5s word → 50 centiseconds
    assert r"{\kf50}Hello" in ass
    assert "Dialogue: 0," in ass


def test_build_ass_pop_animation():
    ass = captioner.build_ass(_words(), caption_style={"font_family": "Impact", "animation": "pop"})
    assert r"\fscx0\fscy0\t(" in ass
    assert r"\kf50}" in ass


def test_build_ass_none_animation_is_plain():
    ass = captioner.build_ass(_words(), caption_style={"font_family": "Impact", "animation": "none"})
    assert r"\kf" not in ass
    assert "Hello world" in ass


def test_build_ass_position_top_alignment():
    ass = captioner.build_ass(_words(), caption_style={"font_family": "Impact", "position": "top"})
    # alignment 8 (top), margin 100 — last style fields are ...,Alignment,MarginL,MarginR,MarginV,...
    style_line = next(line for line in ass.splitlines() if line.startswith("Style: Default,"))
    assert ",8,40,40,100,0" in style_line


def test_build_ass_auto_font_does_not_raise():
    # The "auto" font path probes fc-list via subprocess; it must resolve (or fall
    # back) without raising — guards against a dropped subprocess import.
    ass = captioner.build_ass(_words(), caption_style={"font_family": "auto"})
    assert "Style: Default," in ass


def test_build_caption_command():
    argv = captioner.build_caption_command("in.mp4", "subs.ass", "out.mp4")
    assert argv[:4] == ["ffmpeg", "-y", "-i", "in.mp4"]
    assert argv[argv.index("-vf") + 1] == "ass=subs.ass"
    assert argv[argv.index("-c:a") + 1] == "copy"
    assert argv[-1] == "out.mp4"
