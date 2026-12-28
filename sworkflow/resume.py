"""Decides which jobs of an earlier run have to be submitted again."""

from __future__ import annotations

from dataclasses import dataclass, field

from .model import NeverMet
from .slurm import JobState


@dataclass
class ResumePlan:
    """What :meth:`sworkflow.Suite.resume` is going to do.

    Attributes:
        submit: Maps the jobs to submit to what they still have to wait for
            (a :class:`~sworkflow.model.Dependency`, or ``None``).
        cancel: Waiting jobs of the earlier run that are replaced, name to ID.
        keep: Jobs that are done or still active and stay as they are.
        skip: Jobs that can't start any more, e.g. ``afternotok:A`` when ``A``
            completed.
        states: State of the jobs in the earlier run, where there is one.
    """

    submit: dict = field(default_factory=dict)
    cancel: dict = field(default_factory=dict)
    keep: list = field(default_factory=list)
    skip: list = field(default_factory=list)
    states: dict = field(default_factory=dict)


def plan_resume(workflow, job_ids, states, rerun=()) -> ResumePlan:
    """Compare a workflow with the state of its last run.

    A job is submitted if it failed, was never submitted, is listed in
    ``rerun``, or waits for a job that is submitted again (its result would
    come from the old run).

    Args:
        workflow: The :class:`~sworkflow.model.Workflow`.
        job_ids: Maps job names to the IDs of the last run.
        states: Maps job IDs to :class:`~sworkflow.slurm.JobState`.
        rerun: Names of jobs to submit in any case.

    Raises:
        ValueError: If Slurm doesn't know a job, or a job that has to be
            replaced is running.
    """
    wrong = [name for name in rerun if name not in workflow.jobs]
    if wrong:
        raise ValueError(f"no such job: {', '.join(wrong)}")
    plan = ResumePlan()
    unknown, running = [], []

    def is_met(kind, reference):
        if reference.external:
            state = None if reference.task else states.get(reference.name)
        elif reference.name in plan.submit:
            state = None
        else:  # kept, or skipped and possibly never submitted
            state = plan.states.get(reference.name, JobState("CANCELLED"))
        if state is None or not state.finished:
            return None
        if kind in ("afterok", "aftercorr"):
            return state.completed
        if kind == "afternotok":
            return not state.completed
        return True

    for job in workflow:
        name = job.name
        state = states.get(job_ids.get(name))
        if state is not None:
            plan.states[name] = state
        elif name in job_ids and name not in rerun:
            unknown.append(name)
            continue
        outdated = any(p in plan.submit for p in job.predecessors)
        if state and not (state.failed or outdated or name in rerun):
            plan.keep.append(name)
            continue
        try:
            waits_for = job.dependency and job.dependency.reduce(is_met)
        except NeverMet:
            plan.skip.append(name)
            continue
        if state and not state.finished:
            if not state.pending:
                running.append(name)
            else:
                plan.cancel[name] = job_ids[name]
        plan.submit[name] = waits_for

    if unknown:
        raise ValueError(
            f"Slurm has no record of: {', '.join(unknown)}. Just submitted? Then try "
            "again in a moment. If they are not running any more, submit them again "
            "with --rerun NAME (rerun=[...] in Python)"
        )
    if running:
        raise ValueError(
            f"would have to be replaced but is running: {', '.join(running)}. "
            "Wait until it has finished, or cancel it with scancel"
        )
    return plan
