"""The analysis model: which OpenAI model reads a transcript and picks the clips.

See `docs/adr/0009-the-analysis-model-is-chosen-per-job.md` and the *Analysing a
transcript* section of `CONTEXT.md`.
"""

from dataclasses import dataclass

from app.config import settings


@dataclass(frozen=True)
class Offered:
    """One analysis model this app will run, as a person choosing sees it."""

    id: str
    label: str
    blurb: str


# The catalogue. In code rather than in the database, because a model becomes
# offerable only once somebody has checked it answers in the shape the analyzer
# parses, and that is a code-and-test change anyway. A list an admin could edit
# would let one row break every analysis run with nothing to catch it.
#
# The blurb is not decoration: "gpt-5.4-nano" and "gpt-5.4" mean nothing to
# somebody choosing between them.
CATALOGUE: tuple[Offered, ...] = (
    Offered(
        id="gpt-5.4-nano",
        label="Fast",
        blurb="About 3-5 seconds, and the cheapest. Fine for most videos.",
    ),
    Offered(
        id="gpt-5.6-luna",
        label="Luna",
        blurb="About 7-10 seconds. Picks its clips more carefully than Fast.",
    ),
    Offered(
        id="gpt-5.6-terra",
        label="Terra",
        blurb="About 7-18 seconds. Much like Luna in practice.",
    ),
    Offered(
        id="gpt-5.6-sol",
        label="Sol",
        blurb="About 14-19 seconds. The most deliberate of the three named models.",
    ),
    Offered(
        id="gpt-5.5",
        label="Thorough",
        blurb="About 12-19 seconds and the dearest. Try it when the others miss the point.",
    ),
)

# Every entry above was called through the real analyzer against an English
# transcript at least three times, not merely checked for existence: the bar
# is that a model answers in the shape this app parses, in the language the
# prompt asks for.
#
# Tried and refused, so nobody spends the calls again:
#
# gpt-5.4 and gpt-5.4-mini answer in Spanish for an English transcript,
#   against the prompt's own rule that the title, description and reasoning
#   follow the transcript's language. gpt-5.4 did it every time; gpt-5.4-mini
#   did it about one run in four, which is the worse of the two - it passed
#   three checks first and would have shipped looking fine.
# gpt-5.4-pro is not a chat model, so the structured call this app makes gets
#   a 404. Offering it would need the analyzer to speak a second OpenAI API.

# The first entry is the default, so a job made by somebody who ignored the
# picker runs on what every job ran on before the picker existed.
DEFAULT = CATALOGUE[0].id


# The modes that reach the analyze stage. Named as a set rather than tested
# against "manual", because that is not the only mode that analyses nothing: a
# clip-merge job stitches finished clips together and never asks a model
# anything either. Keying on what a mode *does* means a mode added later is
# excluded until somebody says otherwise, which is the safe direction - a mode
# wrongly given a model claims on its own page to have been analysed.
ANALYSING_MODES = frozenset({"ai", "scene", "story"})


def to_record(mode: str, chosen: str | None = None) -> str | None:
    """What a job in this mode should record, given what was chosen for it.

    One question rather than two, because the two answers have to agree: a
    caller that applied "the default is X" without also applying "this mode
    records nothing" would file a model against a job that never analyses,
    and its page would then say it had been analysed. Asking once is what
    stops half the rule being applied.
    """
    if mode not in ANALYSING_MODES:
        return None
    return chosen or DEFAULT


def require_offerable(model_id: str) -> None:
    """Refuse a model this app will not run.

    Raises rather than returning a decision, and owns the wording, so the
    refusal reads the same from job creation, from retry and from template
    save. A ``ValueError`` rather than an HTTP error because no module outside
    the route layer knows this app is served over HTTP; routes translate.
    """
    # What reaches here need not be a string: two retry routes take an untyped
    # JSON body and hand over whatever was in it. A membership test raises on
    # an unhashable operand rather than answering False, which would escape the
    # `except ValueError` at every call site and become a 500.
    if not isinstance(model_id, str):
        raise ValueError(f"{model_id!r} is not a model this app can analyse with")
    if model_id not in {offered.id for offered in CATALOGUE}:
        raise ValueError(
            f"{model_id} is not a model this app can analyse with"
        )


def for_job(recorded: str | None, *, mode: str) -> str | None:
    """The analysis model a job runs on.

    A recorded model answers itself, retired or not: it is what analysed the
    job. Nothing recorded means a job made before the choice existed, and
    ``OPENAI_MODEL`` is what such a job really ran on.

    A job in a mode that analyses nothing - manual, merge - answers ``None``:
    the question has no answer for it rather than a default one. That is also
    what keeps an empty column meaning one thing, since such a job and a job
    predating the choice look identical in the database and only the mode
    tells them apart.
    """
    if mode not in ANALYSING_MODES:
        return None
    return recorded or settings.openai_model
