#!/usr/bin/env python3
"""Fail the review job when the review session ended with work still in flight.

The code-review command farms its work out to subagents: an eligibility check, a
CLAUDE.md file hunt, a summariser, four reviewers, then a validator per finding.
Subagents run in the background by default, and the session ends when the main
agent's turn ends. Put those together and there is a way for the whole review to
evaporate: the agent launches its first subagents, says it will wait for them,
and yields. Nothing wakes it, because the yielded turn *was* the run. The job
then exits zero having reviewed nothing, and the check goes green.

That is worse than a failed review. A green check with no comments is exactly
what a clean review looks like, so nobody goes and looks.

This reads the execution log the action leaves behind and fails the job when the
session ended with subagents still running. The signal is the
``background_tasks_changed`` event, which carries the list of background tasks
alive at that moment: a session that finished its work leaves an empty list, or
never backgrounds anything at all. One that walked away leaves its abandoned
subagents named in the final event, and this prints them.

It deliberately does not try to judge whether the review was any *good*, or even
whether it posted. The command is allowed to look at a pull request and decide
not to review it - a draft, a trivial change, or one it has already commented on
- and those runs correctly say nothing. The only thing being asserted here is
that the session reached a decision instead of wandering off mid-sentence.

Usage: assert_review_ran.py <path-to-claude-execution-output.json>
"""

import json
import sys
from pathlib import Path

BACKGROUND_TASKS_CHANGED = "background_tasks_changed"


def outstanding_tasks(events: list):
    """The background tasks still running when the session ended.

    Each ``background_tasks_changed`` event carries the full list of live
    background tasks as of that moment, so the last one is the state at exit.
    A run that never backgrounded anything emits none of these events at all,
    which is the same answer: nothing was left running.

    Returns ``None`` when the field is not a list, which means this no longer
    knows how to read it - a different answer from "nothing was running".
    """
    changes = [
        event
        for event in events
        if isinstance(event, dict) and event.get("subtype") == BACKGROUND_TASKS_CHANGED
    ]
    if not changes:
        return []
    tasks = changes[-1].get("tasks") or []
    if not isinstance(tasks, list):
        return None
    return tasks


def session_ended(events: list) -> bool:
    """Whether the log records the session reaching a successful end.

    No outstanding subagents is not by itself a finished job: a log that stops
    before the session ends - or has nothing in it at all - has no abandoned
    tasks to find, and reading that absence as success would let the same
    silence through under a different shape.
    """
    results = [
        event
        for event in events
        if isinstance(event, dict) and event.get("type") == "result"
    ]
    if not results:
        return False
    final = results[-1]
    return final.get("subtype") == "success" and not final.get("is_error")


def describe(task) -> str:
    """Name one abandoned task. The list being non-empty is the finding; these
    descriptions only say what was dropped, so an entry in a shape this cannot
    read must not turn a real finding into a stack trace."""
    if isinstance(task, dict):
        return task.get("description") or "(no description)"
    return "(unreadable task entry)"


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(f"usage: {Path(argv[0]).name} <execution-output.json>", file=sys.stderr)
        return 2

    # The workflow passes the action's `execution_file` output straight through,
    # and a step that was skipped leaves that output empty. Catch that before it
    # becomes a Path, because an empty path is the *current directory* rather
    # than nothing, and the confusing error that follows would bury the plain
    # fact that the review step never ran.
    raw = argv[1].strip()
    if not raw:
        print("The review step produced no execution log path; it did not run. Nothing to check.")
        return 0

    path = Path(raw)
    if not path.exists():
        # The action writes this file only when it actually runs Claude. No file
        # means the step never got that far - it was skipped, or it failed
        # outright - and either way the job's own status already says so. There
        # is nothing here for this check to add.
        print(f"No execution log at {path}; the review step did not run. Nothing to check.")
        return 0

    try:
        events = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        # A log that cannot be read is not evidence of a good run, but it is not
        # evidence of a bad one either, and failing every job over a format
        # change would be its own kind of false alarm. Say so loudly instead.
        print(f"::warning::Could not read the review execution log ({exc}).")
        return 0

    if not isinstance(events, list):
        print("::warning::The review execution log was not a list of events.")
        return 0

    abandoned = outstanding_tasks(events)
    if abandoned is None:
        print(
            "::warning::The review log no longer records background tasks in a "
            "shape this understands, so it could not be checked."
        )
        return 0

    if not abandoned:
        if not session_ended(events):
            print(
                "::error::The review log records no end to the session, so the "
                "run was cut off before it could review anything."
            )
            return 1
        print("The review session finished with no work outstanding.")
        return 0

    print(
        "::error::The review ended while its own subagents were still running, "
        "so no review was produced. This job would otherwise have passed silently."
    )
    for task in abandoned:
        print(f"  still running at exit: {describe(task)}")
    print(
        "\nThe session yields and the run ends with it, so a subagent launched in "
        "the background is never heard from. Re-run the job; if it keeps "
        "happening, the review needs to stop backgrounding its subagents."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
