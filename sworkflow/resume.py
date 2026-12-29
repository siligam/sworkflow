"""Decides which jobs of an earlier run have to be submitted again."""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field

from .model import Dependency, NeverMet, has_dependency_flag
from .slurm import JobState


@dataclass
class ResumePlan:
    """What :meth:`sworkflow.Suite.resume` is going to do.

    Attributes:
        submit: Maps the jobs to submit to what they still have to wait for
            (a :class:`~sworkflow.model.Dependency`, or ``None``).
        cancel: Waiting jobs of the earlier run that are replaced or can't
            start any more, name to ID.
        keep: Jobs that are done or still active and stay as they are.
        skip: Jobs that can't start any more, e.g. ``afternotok:A`` when ``A``
            completed.
        states: State of the jobs in the earlier run, where there is one.
        changed: Kept jobs whose command in the workflow file is not the one
            that was submitted. A change inside a script is not noticed.
    """

    submit: dict = field(default_factory=dict)
    cancel: dict = field(default_factory=dict)
    keep: list = field(default_factory=list)
    skip: list = field(default_factory=list)
    states: dict = field(default_factory=dict)
    changed: list = field(default_factory=list)


def _is_changed(job, submitted):
    """Compare a job with the full ``sbatch`` command it was submitted with."""
    # who added --parsable, and how often, makes no difference
    now = [p for p in job.sbatch() if p != "--parsable"]
    then = [p for p in shlex.split(submitted) if p != "--parsable"]
    if then == now:
        return False
    # without the job IDs that sworkflow put in
    added = _submitted_dependency(then)
    if added:
        then.remove(f"--dependency={added}")
    return then != now


def _submitted_dependency(command):
    """Return the value of ``--dependency`` in a list of arguments, or ``""``."""
    flag = "--dependency="
    return next((p[len(flag) :] for p in command if p.startswith(flag)), "")


def _waits_for_the_same(job, waits_for, submitted, job_ids, is_met):
    """Tell whether a waiting job still waits for what the workflow file says.

    Args:
        waits_for: What is left of the dependency in the workflow file.
        submitted: The ``sbatch`` command the job was submitted with.
    """
    if has_dependency_flag(job.sbatch()):
        return True  # not from sworkflow; see _is_changed
    then = _submitted_dependency(shlex.split(submitted))
    try:
        then = Dependency.parse(then, ()).reduce(is_met) if then else None
    except NeverMet:
        return False
    return _parts(then, job_ids) == _parts(waits_for, job_ids)


def _parts(dependency, job_ids):
    """Return the single conditions of a dependency, to compare two of them."""
    if dependency is None:
        return set(), False
    parts = {
        (c.kind, r.render(job_ids)) for c in dependency.conditions for r in c.references
    } | {(c.kind, "") for c in dependency.conditions if not c.references}
    return parts, dependency.any_of and len(parts) > 1


def plan_resume(workflow, job_ids, states, rerun=(), commands=None) -> ResumePlan:
    """Compare a workflow with the state of its last run.

    A job is submitted if it failed, was never submitted, is listed in
    ``rerun``, or waits for a job that is submitted again (its result would
    come from the old run). A job that is still waiting is also replaced if its
    dependency in the workflow file has changed.

    Args:
        workflow: The :class:`~sworkflow.model.Workflow`.
        job_ids: Maps job names to the IDs of the last run.
        states: Maps job IDs to :class:`~sworkflow.slurm.JobState`.
        rerun: Names of jobs to submit in any case.
        commands: Maps job names to the ``sbatch`` commands of the last run,
            as far as they are known.

    Raises:
        ValueError: If Slurm doesn't know a job or an array task, or a job that
            has to be replaced is running.
    """
    wrong = [name for name in rerun if name not in workflow.jobs]
    if wrong:
        raise ValueError(f"no such job: {', '.join(wrong)}")
    plan = ResumePlan()
    unknown, running = [], []

    def is_met(kind, reference):
        if reference.name in plan.submit:
            return None
        if reference.external:
            job_id = reference.name
            state = states.get(job_id)
        else:  # kept, or skipped and possibly never submitted
            job_id = job_ids.get(reference.name)
            state = plan.states.get(reference.name, JobState("CANCELLED"))
            if reference.name in plan.skip and reference.name in plan.cancel:
                state = JobState("CANCELLED")  # going to be
        if reference.task and state is not None:
            if reference.delay and not state.finished:
                return None  # the state doesn't tell when the task started
            # a single task can be over while its array is still active
            task = f"{job_id}_{int(reference.task[1:])}"
            if task not in states and any(i.startswith(f"{job_id}_") for i in states):
                raise ValueError(
                    f"job array {job_id} has no task {reference.name}{reference.task}; "
                    "if the array has changed, submit it again with --rerun"
                )
            state = states.get(task, state)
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
        submitted = (commands or {}).get(name)
        never = False
        waits_for = None
        try:
            waits_for = job.dependency and job.dependency.reduce(is_met)
        except NeverMet:
            never = True
        outdated = any(p in plan.submit for p in job.predecessors)
        if outdated and job.dependency.any_of and waits_for is None:
            outdated = False  # one of the others is enough
        keep = state and not (state.failed or outdated or name in rerun)
        if keep and state.pending:
            if never:
                # with aftercorr some of the tasks may still start
                kinds = {c.kind for c in job.dependency.conditions}
                keep = "aftercorr" in kinds
            elif submitted:
                keep = _waits_for_the_same(job, waits_for, submitted, job_ids, is_met)
        if keep:
            plan.keep.append(name)
            if submitted and _is_changed(job, submitted):
                plan.changed.append(name)
            continue
        if never:
            plan.skip.append(name)
            if state and state.pending:
                plan.cancel[name] = job_ids[name]
            continue
        if state and not state.finished:
            if not state.pending:
                running.append(name)
            else:
                plan.cancel[name] = job_ids[name]
        plan.submit[name] = waits_for

    external = [
        r.name
        for waits_for in plan.submit.values()
        for r in (waits_for.references if waits_for else [])
        if r.external and r.name not in states
    ]
    if external:
        raise ValueError(
            f"Slurm has no record of: {', '.join(dict.fromkeys(external))}. Just "
            "submitted? Then try again in a moment. If it is over, take it out of the "
            "dependency in the workflow file"
        )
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
