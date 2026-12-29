"""Honest operator status formatter distinguishing DONE / WAITING / FAILED / NEEDS_RECONCILE."""

from __future__ import annotations

from typing import Sequence

from kernel.contracts.task import TaskRecord, TaskState


def format_task_report(tasks: Sequence[TaskRecord]) -> str:
    """Summarize tasks strictly from persisted board states (never claims unverified DONE)."""
    if not tasks:
        return "No active or recent kernel tasks."
    parts = []
    for t in tasks:
        if t.state == TaskState.DONE:
            parts.append(f"Done ({t.owner_role}): {t.result_summary or t.utterance}")
        elif t.state == TaskState.AWAITING_APPROVAL:
            parts.append(f"Waiting for your Orb click approval ({t.owner_role}): {t.utterance}")
        elif t.state == TaskState.NEEDS_RECONCILE:
            parts.append(f"Needs check after interruption ({t.owner_role}): {t.utterance}")
        elif t.state == TaskState.CANCELLED:
            parts.append(f"Cancelled ({t.owner_role}): {t.utterance}")
        elif t.state == TaskState.FAILED:
            parts.append(f"Failed ({t.owner_role}): {t.error or 'unknown error'}")
        else:
            parts.append(f"{t.state.value} ({t.owner_role}): {t.utterance}")
    return " | ".join(parts)
