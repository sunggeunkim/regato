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
        blurb="Quick and cheap. Good for most videos.",
    ),
)

DEFAULT = CATALOGUE[0].id


def default_for(mode: str) -> str | None:
    """What a job in this mode records when nobody chose.

    ``None`` for manual, which runs no analysis. Here rather than at the call
    site so that "a manual job has no analysis model" has one home, the same
    as every other rule about it.
    """
    if mode == "manual":
        return None
    return DEFAULT


def require_offerable(model_id: str) -> None:
    """Refuse a model this app will not run.

    Raises rather than returning a decision, and owns the wording, so the
    refusal reads the same from job creation, from retry and from template
    save. A ``ValueError`` rather than an HTTP error because no module outside
    the route layer knows this app is served over HTTP; routes translate.
    """
    if model_id not in {offered.id for offered in CATALOGUE}:
        raise ValueError(
            f"{model_id} is not a model this app can analyse with"
        )


def for_job(recorded: str | None, *, mode: str) -> str | None:
    """The analysis model a job runs on.

    A recorded model answers itself, retired or not: it is what analysed the
    job. Nothing recorded means a job made before the choice existed, and
    ``OPENAI_MODEL`` is what such a job really ran on.

    A manual-mode job answers ``None``: it runs no analysis, so the question
    has no answer rather than a default one. That is also what keeps an empty
    column meaning one thing - a manual job and a job predating the choice look
    identical in the database, and the mode is what tells them apart.
    """
    if mode == "manual":
        return None
    return recorded or settings.openai_model
