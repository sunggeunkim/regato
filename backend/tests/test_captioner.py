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


class _FcListResult:
    def __init__(self, stdout: str):
        self.stdout = stdout


def _mock_fc_list(monkeypatch, stdout: str):
    def fake_run(cmd, **kwargs):
        assert cmd[0] == "fc-list"
        return _FcListResult(stdout)

    monkeypatch.setattr(captioner.subprocess, "run", fake_run)


@pytest.fixture(autouse=True)
def _forget_the_font():
    """The picked font is remembered for the life of the process, so a test that
    mocks ``fc-list`` has to start from nothing or it reads another test's answer.
    """
    captioner._font = None
    yield
    captioner._font = None


def test_the_font_is_asked_of_this_machine_once(monkeypatch):
    """A caption burn runs once per clip, per story segment, and again on every
    re-caption - and this answer cannot change while the process runs, so paying
    a process spawn and a fontconfig walk for each of them is pure cost.
    """
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return _FcListResult("Noto Sans CJK KR\n")

    monkeypatch.setattr(captioner.subprocess, "run", fake_run)

    assert captioner.pick_font() == "Noto Sans CJK KR"
    assert captioner.pick_font() == "Noto Sans CJK KR"
    assert captioner.pick_font() == "Noto Sans CJK KR"
    assert len(calls) == 1


def test_the_arial_fallback_is_remembered_too(monkeypatch):
    """A machine with no Korean font is still a machine that has been asked."""
    calls = []

    def raise_missing(cmd, **kwargs):
        calls.append(cmd)
        raise FileNotFoundError("fc-list not installed")

    monkeypatch.setattr(captioner.subprocess, "run", raise_missing)

    assert captioner.pick_font() == "Arial"
    assert captioner.pick_font() == "Arial"
    assert len(calls) == 1


def test_probe_font_prefers_noto_sans_cjk_kr(monkeypatch):
    # Debian's fonts-noto-cjk (installed in the backend image) exposes the
    # family "Noto Sans CJK KR" — it must win over lower-priority entries.
    _mock_fc_list(monkeypatch, "NanumGothic\nNoto Sans CJK KR\nGulim\n")
    assert captioner._probe_font() == "Noto Sans CJK KR"


def test_probe_font_walks_priority_order(monkeypatch):
    _mock_fc_list(monkeypatch, "Gulim\nNanumGothic\n")
    assert captioner._probe_font() == "NanumGothic"


def test_probe_font_multi_family_line_uses_first_family(monkeypatch):
    # fc-list emits comma-separated family aliases on one line.
    _mock_fc_list(monkeypatch, "Noto Sans CJK KR,Noto Sans CJK KR Regular\n")
    assert captioner._probe_font() == "Noto Sans CJK KR"


def test_probe_font_unknown_korean_font_still_used(monkeypatch):
    # Any lang=ko font beats the Arial fallback, even if not in the list.
    _mock_fc_list(monkeypatch, "Some Hangul Font\n")
    assert captioner._probe_font() == "Some Hangul Font"


def test_probe_font_no_korean_fonts_falls_back_to_arial(monkeypatch):
    _mock_fc_list(monkeypatch, "")
    assert captioner._probe_font() == "Arial"


def test_probe_font_missing_fc_list_falls_back_to_arial(monkeypatch):
    def raise_missing(cmd, **kwargs):
        raise FileNotFoundError("fc-list not installed")

    monkeypatch.setattr(captioner.subprocess, "run", raise_missing)
    assert captioner._probe_font() == "Arial"
