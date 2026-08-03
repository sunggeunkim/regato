"""The guard that stops the code-review check passing without a review.

The script under test lives in `.github/scripts/`, not in the backend, but this
is where the project's test runner is and where CI already runs it. It is
driven here as a subprocess, the same way the workflow runs it, so what is being
tested is the artifact CI actually executes rather than an importable copy of it.

The two fixtures are trimmed recordings of real runs on PR #107: one that
reviewed the pull request (run 30773344311) and one that walked away from its
own subagents and reported success anyway (run 30774742847).
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / ".github" / "scripts" / "assert_review_ran.py"
FIXTURES = Path(__file__).parent / "fixtures"


def _run(argument) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(argument)],
        capture_output=True,
        text=True,
    )


def test_a_review_that_finished_its_work_passes():
    """The recording of the run that actually reviewed #107. It never
    backgrounded a subagent, so nothing was left running when it ended."""
    result = _run(FIXTURES / "claude_review_completed.json")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "no work outstanding" in result.stdout


def test_a_review_that_abandoned_its_subagents_fails():
    """The recording of a run that launched its eligibility check and its
    CLAUDE.md hunt, announced it would wait for them, and ended instead. It
    reported success and reviewed nothing, which is the whole bug."""
    result = _run(FIXTURES / "claude_review_abandoned.json")

    assert result.returncode == 1
    assert "::error::" in result.stdout
    # The point of failing is to say what was dropped, not just that something was.
    assert "Check PR 107 review eligibility" in result.stdout
    assert "Find relevant CLAUDE.md files for PR 107" in result.stdout


def test_a_session_that_finished_its_background_work_passes(tmp_path):
    """Backgrounding a subagent is not the problem - walking away from one is.
    A run that launches subagents and then waits for them empties the list
    before it ends, and that has to stay green or the guard would punish the
    correct behaviour it is trying to encourage."""
    log = tmp_path / "execution.json"
    log.write_text(
        json.dumps(
            [
                {"type": "system", "subtype": "init"},
                {
                    "type": "system",
                    "subtype": "background_tasks_changed",
                    "tasks": [{"task_id": "a1", "description": "Review for bugs"}],
                },
                {"type": "system", "subtype": "background_tasks_changed", "tasks": []},
                {"type": "result", "subtype": "success", "result": "Reviewed."},
            ]
        )
    )

    result = _run(log)

    assert result.returncode == 0, result.stdout + result.stderr


def test_a_missing_log_is_not_treated_as_a_failure(tmp_path):
    """The action writes the log only when it runs Claude at all. When the step
    is skipped - which happens to every pull request that edits the workflow
    file - there is no log, and the job's own status already says what
    happened. Failing here would turn every CI change red for no new reason."""
    result = _run(tmp_path / "nothing-here.json")

    assert result.returncode == 0
    assert "did not run" in result.stdout


def test_an_empty_path_is_not_treated_as_a_failure():
    """The workflow passes the action's `execution_file` output straight
    through, and a step that was skipped leaves that output empty. An empty
    path is the same statement as a missing one - the review step never ran -
    and it must not be read as the current directory."""
    result = _run("")

    assert result.returncode == 0
    assert "did not run" in result.stdout


@pytest.mark.parametrize(
    "contents", ["not json at all", '{"type": "result"}'], ids=["garbage", "not-a-list"]
)
def test_an_unreadable_log_warns_rather_than_failing(tmp_path, contents):
    """A log this cannot parse is not evidence that the review was fine, but it
    is not evidence that it broke either. Turning a format change into a red
    check on every pull request would be the same false alarm in the other
    direction, so it warns and stands aside."""
    log = tmp_path / "execution.json"
    log.write_text(contents)

    result = _run(log)

    assert result.returncode == 0
    assert "::warning::" in result.stdout


def _write_log(tmp_path, events) -> Path:
    log = tmp_path / "execution.json"
    log.write_text(json.dumps(events))
    return log


INIT = {"type": "system", "subtype": "init"}
SUCCESS = {"type": "result", "subtype": "success", "is_error": False}


@pytest.mark.parametrize(
    "events", [[], [INIT]], ids=["empty", "init-only"]
)
def test_a_log_that_never_reaches_an_end_fails(tmp_path, events):
    """No outstanding tasks is not the same as a finished job. A log that stops
    before the session ends records a run that was cut off partway, and reading
    the absence of abandoned subagents as success would let exactly the silence
    this guard exists to catch through under a different shape."""
    result = _run(_write_log(tmp_path, events))

    assert result.returncode == 1
    assert "::error::" in result.stdout
    assert "no end to the session" in result.stdout


def test_a_session_that_ended_in_error_fails(tmp_path):
    """A session that ended badly did not review anything either."""
    result = _run(
        _write_log(tmp_path, [INIT, {"type": "result", "subtype": "error_during_execution"}])
    )

    assert result.returncode == 1
    assert "::error::" in result.stdout


def test_unreadable_task_entries_still_fail_but_do_not_crash(tmp_path):
    """The list being non-empty is the finding; the descriptions are only there
    to say what was dropped. Entries this cannot read must not turn a real
    finding into a stack trace."""
    result = _run(
        _write_log(
            tmp_path,
            [
                INIT,
                {
                    "type": "system",
                    "subtype": "background_tasks_changed",
                    "tasks": ["not-a-mapping", {"description": "Review for bugs"}],
                },
                SUCCESS,
            ],
        )
    )

    assert result.returncode == 1
    assert "Review for bugs" in result.stdout
    assert "Traceback" not in result.stderr


def test_a_task_list_that_is_not_a_list_warns_rather_than_failing(tmp_path):
    """If the shape of the field changes entirely there is no finding to
    report, only an assumption that no longer holds. Say so; do not invent a
    failure out of it."""
    result = _run(
        _write_log(
            tmp_path,
            [
                INIT,
                {"type": "system", "subtype": "background_tasks_changed", "tasks": "?"},
                SUCCESS,
            ],
        )
    )

    assert result.returncode == 0
    assert "::warning::" in result.stdout


def test_the_workflow_runs_this_script():
    """The guard is only worth anything if the workflow actually calls it, and
    the workflow is the one file in this change that CI cannot exercise on its
    own pull request - the action refuses to run when it differs from master.
    So the wiring is checked here instead.

    The command is split into its executable and arguments and each is checked,
    rather than searching for substrings. Substrings only prove the text is
    present somewhere: a comment naming the script satisfies them, and so does
    a command that merely prints it, neither of which runs the guard.
    """
    import shlex

    import yaml

    workflow = yaml.safe_load(
        (
            Path(__file__).parents[2] / ".github" / "workflows" / "claude-code-review.yml"
        ).read_text()
    )
    steps = workflow["jobs"]["claude-review"]["steps"]
    guard = [
        step["run"] for step in steps if "assert_review_ran.py" in step.get("run", "")
    ]
    assert len(guard) == 1, f"expected exactly one guard step, found {len(guard)}"

    argv = shlex.split(guard[0].strip())
    assert argv[0] in ("python", "python3"), f"the guard is not executed: {argv[0]}"
    assert argv[1] == ".github/scripts/assert_review_ran.py"
    # The guard is useless without the log to read, and the action reports its
    # path through this output.
    assert argv[2] == "${{ steps.claude-review.outputs.execution_file }}"
    assert len(argv) == 3, f"unexpected extra arguments: {argv[3:]}"
