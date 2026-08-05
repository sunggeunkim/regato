"""What a scene's description is, and what it costs to work out.

A scene carries the words spoken during it as its ``description``: the scene
picker prints it under the cell, it is stored on the job, and it is what the
model choosing which scenes become clips actually reads. That answer used to be
written out three times - the pipeline's scene stage, the detect-scenes
endpoint, and again inside ``analyze_scenes``, which rebuilt for its prompt the
very text the scenes it was handed already carried - and each copy scanned every
transcript segment for every scene.

These pin the one home, its answer, and that the work follows the two lists
rather than their product.
"""

import random

import pytest

from app.services.analyzer import analyze_scenes
from app.services.scene_detector import DESCRIPTION_MAX_CHARS, describe_scenes


class _Segment:
    """A transcript segment that counts how often it is looked at."""

    def __init__(self, start, end, text, tally):
        self.start_ = start
        self.end_ = end
        self.text = text
        self._tally = tally

    @property
    def start(self):
        self._tally[0] += 1
        return self.start_

    @property
    def end(self):
        self._tally[0] += 1
        return self.end_


class _Transcript:
    def __init__(self, segments):
        self.segments = segments


def _transcript(spans, tally=None):
    tally = tally if tally is not None else [0]
    return _Transcript([_Segment(s, e, t, tally) for s, e, t in spans]), tally


def _scenes(bounds):
    return [
        {"index": i, "start_time": s, "end_time": e, "duration": e - s}
        for i, (s, e) in enumerate(bounds)
    ]


def test_a_scene_is_described_by_the_speech_that_overlaps_it():
    transcript, _ = _transcript([
        (0.0, 4.0, "  before  "),
        (5.0, 9.0, "during the scene"),
        (9.5, 12.0, "and still during"),
        (20.0, 24.0, "long after"),
    ])
    scenes = _scenes([(4.5, 15.0)])

    describe_scenes(scenes, transcript)

    assert scenes[0]["description"] == "during the scene and still during"


def test_a_segment_straddling_a_boundary_belongs_to_both_scenes_it_covers():
    transcript, _ = _transcript([(8.0, 12.0, "across the join")])
    scenes = _scenes([(0.0, 10.0), (10.0, 20.0)])

    describe_scenes(scenes, transcript)

    assert scenes[0]["description"] == "across the join"
    assert scenes[1]["description"] == "across the join"


def test_a_scene_with_nothing_spoken_in_it_is_described_as_empty():
    transcript, _ = _transcript([(0.0, 4.0, "elsewhere")])
    scenes = _scenes([(10.0, 20.0)])

    describe_scenes(scenes, transcript)

    assert scenes[0]["description"] == ""


def test_a_job_with_no_transcript_still_gets_scenes_with_a_description_key():
    scenes = _scenes([(0.0, 5.0), (5.0, 9.0)])

    assert describe_scenes(scenes, None) is scenes
    assert [s["description"] for s in scenes] == ["", ""]


def test_a_description_is_a_label_rather_than_the_scene_s_whole_speech():
    spans = [(float(i), float(i) + 1.0, "sentence number %d" % i) for i in range(200)]
    transcript, _ = _transcript(spans)
    scenes = _scenes([(0.0, 200.0)])

    describe_scenes(scenes, transcript)

    assert len(scenes[0]["description"]) == DESCRIPTION_MAX_CHARS
    assert scenes[0]["description"].startswith("sentence number 0 sentence number 1 ")


def test_scenes_out_of_time_order_are_still_described_by_their_own_speech():
    """The walk visits scenes in start order; the caller's order is preserved."""
    transcript, _ = _transcript([
        (0.0, 4.0, "early words"),
        (50.0, 54.0, "late words"),
    ])
    scenes = _scenes([(48.0, 60.0), (0.0, 5.0)])

    describe_scenes(scenes, transcript)

    assert scenes[0]["description"] == "late words"
    assert scenes[1]["description"] == "early words"


def test_the_work_follows_the_two_lists_rather_than_their_product():
    """An hour of speech against a thousand scenes is not a million comparisons."""
    random.seed(11)
    spans = []
    at = 0.0
    while at < 3600:
        length = random.uniform(2.5, 5.5)
        spans.append((at, at + length, "some words here"))
        at += length
    transcript, tally = _transcript(spans)

    cuts = sorted(random.uniform(0, at) for _ in range(999))
    bounds = []
    previous = 0.0
    for cut in cuts + [at]:
        bounds.append((previous, cut))
        previous = cut
    scenes = _scenes(bounds)

    describe_scenes(scenes, transcript)

    # The nested scan this replaced looked at every segment for every scene,
    # twice per scene (its end, then its start): 1,000 x ~900 x 2.
    product = len(scenes) * len(spans)
    assert tally[0] < 6 * (len(scenes) + len(spans))
    assert tally[0] < product / 50


def test_every_scene_is_described_by_exactly_what_the_nested_scan_would_have_said():
    """The linear walk is the same answer, not an approximation of it."""
    random.seed(4)
    spans = []
    at = 0.0
    while at < 600:
        length = random.uniform(1.0, 6.0)
        spans.append((at, at + length, " ".join("w%d" % random.randint(0, 99)
                                                for _ in range(random.randint(1, 12)))))
        at += length
    transcript, _ = _transcript(spans)

    cuts = sorted(random.uniform(0, at) for _ in range(120))
    bounds = []
    previous = 0.0
    for cut in cuts + [at]:
        bounds.append((previous, cut))
        previous = cut
    scenes = _scenes(bounds)

    expected = []
    for start, end in bounds:
        excerpt = ""
        for s, e, text in spans:
            if e > start and s < end:
                excerpt += text.strip() + " "
        expected.append(excerpt.strip()[:DESCRIPTION_MAX_CHARS])

    describe_scenes(scenes, transcript)

    assert [s["description"] for s in scenes] == expected


def test_a_silent_segment_leaves_no_gap_in_the_description():
    """Whisper can emit a segment with no text; it should not read as a pause."""
    transcript, _ = _transcript([
        (0.0, 2.0, "first"),
        (2.0, 4.0, "   "),
        (4.0, 6.0, "second"),
    ])
    scenes = _scenes([(0.0, 6.0)])

    describe_scenes(scenes, transcript)

    assert scenes[0]["description"] == "first second"


def _stub_openai(monkeypatch, captured):
    """Stand in for the OpenAI client and record the user message it is sent."""
    from app.services import analyzer

    class _Completions:
        def parse(self, *, model, messages, response_format):
            captured["messages"] = messages

            class _Message:
                parsed = analyzer.AnalysisResponse(clips=[])

            class _Choice:
                message = _Message()

            class _Response:
                choices = [_Choice()]

            return _Response()

    class _Client:
        def __init__(self, **kwargs):
            self.beta = type("beta", (), {"chat": type("chat", (), {
                "completions": _Completions()})()})()

    monkeypatch.setattr(analyzer, "OpenAI", _Client)


def test_the_scene_analysis_prompt_carries_the_description_the_scene_already_has(
    monkeypatch,
):
    captured = {}
    _stub_openai(monkeypatch, captured)

    scenes = _scenes([(0.0, 10.0), (10.0, 20.0)])
    scenes[0]["description"] = "the first scene speaks"
    scenes[1]["description"] = ""

    analyze_scenes(scenes)

    prompt = captured["messages"][1]["content"]
    assert 'Transcript: "the first scene speaks"' in prompt
    assert prompt.count("Transcript:") == 1


def test_the_scene_analysis_does_not_rebuild_the_excerpts_from_a_transcript(monkeypatch):
    """It is handed scenes, not speech: nothing here scans a transcript again."""
    import inspect

    from app.services import analyzer

    source = inspect.getsource(analyzer.analyze_scenes)
    assert "transcript" not in inspect.signature(analyzer.analyze_scenes).parameters
    assert ".segments" not in source


@pytest.mark.asyncio
async def test_the_pipeline_s_scene_stage_describes_its_scenes_through_the_one_home(
    monkeypatch,
):
    """Two homes for this answer is how the picker and the model disagree."""
    import inspect

    from app.routes import jobs as jobs_routes
    from app.services import pipeline

    for source in (
        inspect.getsource(pipeline.AnalyzeStage._scene),
        inspect.getsource(jobs_routes),
    ):
        assert "describe_scenes(" in source

    # Neither carries its own copy of the scan.
    assert 'scene["description"] =' not in inspect.getsource(pipeline.AnalyzeStage._scene)
    assert 'scene["description"] =' not in inspect.getsource(jobs_routes)
