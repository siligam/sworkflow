# -*- coding: utf-8 -*-
# suite.py
import os

import graphviz

from . import utils
from .model import Workflow
from .resume import plan_resume
from .runs import Run
from .slurm import DryRun, Slurm, state_of


class Suite:
    """A Slurm job workflow that can be submitted, resumed, queried and drawn.

    Holds the dependency relationships between jobs, their commands, and the
    Slurm job IDs of the last run. Jobs are submitted in topological order, so
    the ID of a job is known before another one refers to it.

    Attributes:
        dependency: Maps each job name to a Slurm dependency string, e.g.
            ``{"train": "afterok:preprocess"}``. Jobs not listed here are
            treated as roots with no dependencies.
        jobs: Maps each job name to the shell command or script path used to
            submit it. ``sbatch`` and ``--parsable`` are added if absent.
        job_ids: Maps each job name to its Slurm job ID string in the last
            run; empty if the workflow was not submitted yet.
        status: Maps each job name to its Slurm state (e.g. ``"RUNNING"``, or
            ``"3 COMPLETED, 1 FAILED"`` for a job array), populated by
            :meth:`update_status`.
        tasks: Maps each job name to its :class:`~sworkflow.slurm.Task` list,
            with run time, exit code and log file; one entry, or several for a
            job array. Populated by :meth:`update_status`.
        filename: Path to the workflow file. The runs are recorded next to it,
            see :mod:`sworkflow.runs`.

    Example::

        dependency = {
            'D': 'afterany:C:B',
            'C': 'afterok:A',
            'B': 'after:A',
        }

        jobs = {
            'A': 'sleep.sh',
            'B': 'sleep.sh',
            'C': 'sleep.sh',
            'D': 'sleep.sh',
        }

        s = Suite(dependency, jobs)
        s.visualize()
        s.submit()
    """

    def __init__(self, dependency: dict, jobs: dict = None, job_ids: dict = None):
        """Initialize a Suite.

        Args:
            dependency: Maps job names to Slurm dependency strings. Each value
                follows Slurm's ``--dependency`` syntax, e.g.
                ``"afterok:preprocess"`` or ``"afterok:B:C"`` for multiple
                predecessors.
            jobs: Maps job names to the command or script used to submit them.
                If it is empty, every job gets ``sbatch --wrap="sleep 2"`` (a
                quick demo).
            job_ids: Job IDs of a workflow that was submitted before.
        """
        self.dependency = dependency
        self.jobs = jobs or {}
        self.job_ids = job_ids or {}
        self.status = {}
        self.tasks = {}
        self.filename = None

    @classmethod
    def load_yaml(cls, filename):
        """Load a workflow from a YAML file, with the job IDs of its last run.

        A ``job_ids`` section in the file, as written by sworkflow 0.1, is
        used as long as there is no newer run.

        Args:
            filename: Path to the YAML workflow file.

        Returns:
            A new :class:`Suite` instance with :attr:`filename` set to the
            given path.

        Raises:
            ValueError: If the content doesn't have the expected form, e.g. a
                job without a command.
        """
        dependency, jobs, job_ids = utils.check_workflow(utils.load_yaml(filename))
        run = Run.latest(filename)
        c = cls(dependency, jobs, run.job_ids if run else job_ids)
        c.filename = filename
        return c

    def save_yaml(self, filename, include_job_ids=True):
        """Serialize the workflow to a YAML file.

        Args:
            filename: Destination path for the YAML file.
            include_job_ids: When ``True`` (default), the job IDs are written
                too, so that this one file is enough to check the status.
        """
        d = {"dependency": self.dependency, "jobs": self.jobs}
        if include_job_ids:
            d["job_ids"] = self.job_ids
        utils.save_yaml(d, filename)

    def workflow(self) -> Workflow:
        """Return the parsed and checked workflow.

        Raises:
            ValueError: If a dependency can't be understood or names a job that
                isn't defined, or if a job both sets its own ``--dependency``
                and has a dependency entry.
            graphlib.CycleError: If jobs wait for each other in a circle.
        """
        return Workflow(self.dependency, self.jobs)

    def submit(self, dry_run=False, force=False):
        """Submit all jobs to Slurm in dependency order.

        Each run is recorded in its own file next to :attr:`filename`; the
        workflow file is not changed. A suite made in Python without a file is
        first saved as ``submit.yaml``. If a later ``sbatch`` call fails, the
        jobs submitted so far are in the record and :meth:`resume` submits the
        rest.

        Args:
            dry_run: When ``True``, commands are printed to stdout instead of
                executed and fake random job IDs are used. Writes no file and
                doesn't change :attr:`job_ids`.
            force: Submit even though :attr:`job_ids` is already populated
                (the workflow was submitted before). The earlier jobs keep
                running in Slurm.

        Returns:
            Dict mapping each job name to its Slurm job ID string (a fake ID
            in dry-run mode).

        Raises:
            ValueError: If :attr:`job_ids` is populated and ``force`` is false,
                or if the workflow has a mistake.
        """
        if self.job_ids and not (dry_run or force):
            raise ValueError(
                "workflow was submitted before; use `sworkflow resume` for what "
                "failed or is missing, or --force (force=True in Python) to submit "
                "everything again"
            )
        workflow = self.workflow()
        to_submit = {job.name: job.dependency for job in workflow}
        return self._execute(workflow, to_submit, dry_run=dry_run)

    def _last_run(self):
        """Return the record of the run that :attr:`job_ids` is from, or None."""
        run = Run.latest(self.filename) if self.filename else None
        return run if run and run.job_ids == self.job_ids else None

    def plan_resume(self, rerun=()):
        """Work out what :meth:`resume` would do, without doing it.

        Args:
            rerun: Names of jobs to submit again even if they completed.

        Returns:
            A :class:`~sworkflow.resume.ResumePlan`.
        """
        if not self.job_ids:
            raise ValueError("nothing to resume, the workflow was not submitted yet")
        slurm = Slurm()
        if not slurm.has_accounting():
            raise ValueError("sacct not found on PATH, can't ask Slurm for the job states")
        workflow = self.workflow()
        # before sacct: a task that starts in between is then in one of the two
        queued = slurm.queued()
        active = slurm.active(queued)
        lost = [
            f"{name} ({job_id})"
            for name, job_id in self.job_ids.items()
            if name not in workflow.jobs and job_id in active
        ]
        if lost:
            raise ValueError(
                f"not in the workflow file any more, but still active: {', '.join(lost)}. "
                "Wait until it has finished, or cancel it with scancel"
            )
        ids = [self.job_ids[name] for name in workflow.jobs if name in self.job_ids]
        for job in workflow:
            references = job.dependency.references if job.dependency else []
            ids += [r.name for r in references if r.external]
        run = self._last_run()
        records = run.jobs if run else {}
        commands = {n: job["command"] for n, job in records.items() if "command" in job}
        arrays = run.arrays if run else {}
        states = slurm.states(ids, include_tasks=True, arrays=arrays, queued=queued)
        for job_id, state in active.items():
            # Slurm can put e.g. a preempted job back into the queue by itself
            if job_id in states and states[job_id].failed:
                states = {
                    i: s for i, s in states.items() if not i.startswith(f"{job_id}_")
                }
                states[job_id] = state
        return plan_resume(workflow, self.job_ids, states, rerun, commands)

    def resume(self, dry_run=False, rerun=(), plan=None):
        """Submit what failed or is missing in the last run.

        Completed and active jobs stay as they are. A job that waits for a
        resubmitted job is submitted again too, even if it completed; if it is
        still waiting in the queue, the old one is cancelled first. A job array
        is submitted again as a whole.

        Args:
            dry_run: Print the commands instead of running them. The job states
                are still asked for.
            rerun: Names of jobs to submit again even if they completed.
            plan: The result of :meth:`plan_resume`, if you already have it.

        Returns:
            Dict mapping job names to job IDs, for the jobs that were kept and
            the ones that were submitted.

        Raises:
            ValueError: If there is no earlier run or a newer one, if Slurm
                doesn't know the state of a job, or if a job that has to be
                replaced is running.
        """
        plan = plan or self.plan_resume(rerun)
        if not (plan.submit or plan.cancel):
            return self.job_ids
        return self._execute(
            self.workflow(),
            plan.submit,
            kept={n: i for n, i in self.job_ids.items() if n not in plan.submit},
            cancel=plan.cancel,
            dry_run=dry_run,
        )

    def active(self) -> dict:
        """Return the jobs of the last run that are waiting or running.

        Returns:
            Dict mapping job names to their :class:`~sworkflow.slurm.JobState`.
        """
        if not self.job_ids:
            return {}
        states = Slurm().active()
        return {n: states[i] for n, i in self.job_ids.items() if i in states}

    def cancel(self, dry_run=False) -> dict:
        """Cancel the jobs of the last run that are waiting or running.

        :meth:`resume` submits them again later.

        Args:
            dry_run: Print the commands instead of running them.

        Returns:
            Dict mapping the names of the cancelled jobs to their job IDs.

        Raises:
            ValueError: If a job is still active afterwards.
        """
        jobs = {name: self.job_ids[name] for name in self.active()}
        if jobs:
            slurm = DryRun() if dry_run else Slurm()
            complaint = slurm.cancel(list(jobs.values())[::-1])
            left = self.active() if complaint else {}
            if left:
                raise ValueError(f"not cancelled: {', '.join(left)}\n{complaint}")
        return jobs

    def _execute(self, workflow, to_submit, kept=None, cancel=None, dry_run=False):
        """Cancel and submit jobs, recording each one as soon as it has an ID."""
        slurm = DryRun() if dry_run else Slurm()
        job_ids = {n: i for n, i in (kept or {}).items() if n in workflow.jobs}
        run = None
        if not dry_run:
            # without a file of its own, the suite is written to submit.yaml
            own_file = self.filename is None or not os.path.exists(self.filename)
            filename = self.filename or "submit.yaml"
            before = Run.latest(filename) if kept is not None else None
            if before and before.job_ids != self.job_ids:
                if self.filename:
                    raise ValueError(
                        f"{before.path} is newer than the run to resume. Was the "
                        "workflow resumed somewhere else just now?"
                    )
                before = None  # the record of some other workflow
            run = Run.create(filename, before and os.path.basename(before.path))
            for name, job_id in job_ids.items():
                old = before.jobs.get(name) if before else None
                run.jobs[name] = old or {"id": job_id}
        submitted = 0
        try:
            if cancel:
                # the last one first: with `afterany` a job could start as soon as
                # the one before it is cancelled
                slurm.cancel_pending(list(cancel.values())[::-1])
                active = {} if dry_run else slurm.active()
                started = [
                    f"{name} ({job_id})"
                    for name, job_id in cancel.items()
                    if job_id in active and not active[job_id].pending
                ]
                if started:
                    raise ValueError(
                        f"started before it could be cancelled: {', '.join(started)}. "
                        "Nothing was submitted. Wait until it has finished, or cancel "
                        "it with scancel, then resume again"
                    )
            for name, dependency in to_submit.items():
                waits_for = dependency.render(job_ids) if dependency else ""
                command = workflow.jobs[name].sbatch(waits_for)
                job_ids[name] = slurm.submit(name, command)
                submitted += 1
                if run:
                    run.add(name, job_ids[name], command)
        finally:
            job_ids = {n: job_ids[n] for n in workflow.jobs if n in job_ids}
            if run and submitted:
                self.job_ids = job_ids
                self.status = {}
                self.tasks = {}
                self.filename = filename
                if own_file:
                    self.save_yaml(filename, include_job_ids=False)
            elif run:
                run.discard()
        return job_ids

    def _label(self, name):
        parts = [name, self.job_ids.get(name), self.status.get(name)]
        return " ".join(filter(None, parts))

    def graph(self, rankdir="LR"):
        """Build a Graphviz directed graph of the workflow.

        Each node is labeled with the job name, its Slurm job ID (if
        submitted), and its status as of the last :meth:`update_status`. Edges
        point from each prerequisite to its dependent job.

        Args:
            rankdir: Graphviz layout direction. One of ``"LR"`` (left-right,
                default), ``"RL"``, ``"TB"``, or ``"BT"``.

        Returns:
            A :class:`graphviz.Digraph` instance.
        """
        g = graphviz.Digraph()
        g.graph_attr["rankdir"] = rankdir
        workflow = self.workflow()
        for job in workflow:
            g.node(job.name, self._label(job.name))
        for job in workflow:
            for predecessor in job.predecessors:
                g.edge(predecessor, job.name)
        return g

    def visualize(self, rankdir="LR", as_ascii=True, view_pdf=True):
        """Render the workflow dependency graph.

        Doesn't ask Slurm for anything; call :meth:`update_status` first to see
        the job states in the graph. Behaviour depends on the execution
        environment:

        - **Jupyter notebook**: returns the :class:`graphviz.Digraph` object
          directly so Jupyter renders it inline.
        - **Terminal (default)**: prints a local plain-text rendering (see
          :func:`~sworkflow.utils.ascii_graph`). Nothing leaves the machine.
        - **PDF mode** (``as_ascii=False``): renders a PDF with Graphviz and
          optionally opens it in the default viewer.

        Args:
            rankdir: Graph layout direction passed to :meth:`graph`.
            as_ascii: When ``True`` (default), render ASCII art in the
                terminal. When ``False``, produce a PDF file.
            view_pdf: When ``as_ascii=False``, automatically open the rendered
                PDF. Has no effect in ASCII mode.

        Returns:
            The :class:`graphviz.Digraph` instance (Jupyter and text mode), or
            the path of the rendered PDF (``as_ascii=False``).

        Raises:
            graphviz.ExecutableNotFound: In PDF mode, if the Graphviz ``dot``
                executable is not installed.
        """
        g = self.graph(rankdir=rankdir)
        if utils.in_jupyter():
            return g
        if as_ascii:
            print(utils.ascii_graph(self.workflow(), self._label))
            return g
        stem = os.path.splitext(os.path.basename(self.filename or "sworkflow"))[0]
        name = f"{stem}-graph"
        try:
            return g.render(name, view=view_pdf, cleanup=True)
        finally:
            # graphviz writes the DOT source first and only removes it after a
            # successful render, so a missing `dot` would leave it behind
            if os.path.exists(name):
                os.remove(name)

    def update_status(self):
        """Query Slurm for the current state of all submitted jobs.

        Uses ``sacct`` to fetch job states for every ID in :attr:`job_ids`.
        The tasks of a job array are counted by state, e.g.
        ``"3 COMPLETED, 1 FAILED"``; ``MISSING`` are tasks that never started
        and that Slurm doesn't list. Results are stored in :attr:`status`, and
        the run times, exit codes and log files in :attr:`tasks`.

        Returns:
            A list of ``(job_name, job_id, state)`` tuples for each job, with
            ``None`` for a state Slurm doesn't know. Returns an empty list if
            :attr:`job_ids` is empty or if ``sacct`` is not available on the
            current system.
        """
        slurm = Slurm()
        if not self.job_ids or not slurm.has_accounting():
            return []
        run = self._last_run()
        arrays = run.arrays if run else {}
        # before sacct: a task that starts in between is then in one of the two
        queued = slurm.queued() if arrays else {}
        tasks = slurm.tasks(self.job_ids.values(), arrays=arrays, queued=queued)
        result = []
        for name, job_id in self.job_ids.items():
            self.tasks[name] = tasks.get(job_id, [])
            state = str(state_of(tasks[job_id])) if job_id in tasks else None
            self.status[name] = state
            result.append((name, job_id, state))
        return result
