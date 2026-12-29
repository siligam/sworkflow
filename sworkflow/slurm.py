"""The only place that talks to Slurm."""

from __future__ import annotations

import os
import random
import re
import shlex
import shutil
import subprocess as sp
from collections import Counter
from dataclasses import dataclass

# States a job doesn't leave any more. Everything else counts as still active,
# so a state missing here never leads to a job being submitted twice.
FAILED_STATES = {
    "BOOT_FAIL",
    "CANCELLED",
    "DEADLINE",
    "FAILED",
    "NODE_FAIL",
    "OUT_OF_MEMORY",
    "PREEMPTED",
    "REVOKED",
    "TIMEOUT",
}


class JobState:
    """State of a job, or of all tasks of a job array together."""

    def __init__(self, *states: str):
        self.counts = Counter(states)

    @property
    def finished(self) -> bool:
        return set(self.counts) <= FAILED_STATES | {"COMPLETED"}

    @property
    def completed(self) -> bool:
        return set(self.counts) == {"COMPLETED"}

    @property
    def failed(self) -> bool:
        """Finished, and at least one task didn't complete."""
        return self.finished and not self.completed

    @property
    def pending(self) -> bool:
        """Nothing of it has started yet."""
        return set(self.counts) == {"PENDING"}

    def __str__(self):
        if sum(self.counts.values()) == 1:
            return next(iter(self.counts))
        return ", ".join(f"{n} {state}" for state, n in self.counts.most_common())


@dataclass(frozen=True)
class Task:
    """One row of ``sacct``: a job, or a task of a job array.

    Attributes:
        id: ID as Slurm writes it, e.g. ``"12"`` or ``"12_3"``.
        state: Slurm state, e.g. ``"FAILED"``.
        elapsed: Run time as Slurm writes it, e.g. ``"1-02:30:00"``.
        exit_code: ``"code:signal"``, e.g. ``"1:0"``.
        log: Path of the output file, ``""`` if Slurm doesn't tell.
    """

    id: str
    state: str
    elapsed: str = ""
    exit_code: str = ""
    log: str = ""

    @property
    def failed(self) -> bool:
        return self.state in FAILED_STATES

    @property
    def ran(self) -> bool:
        """``False`` for a job that was cancelled before it started."""
        never = self.state == "CANCELLED" and self.elapsed == "00:00:00"
        return self.state != "PENDING" and not never

    @property
    def reason(self) -> str:
        """The exit code in words, ``""`` for 0."""
        code, _, signal = self.exit_code.partition(":")
        if signal.strip("0"):
            return f"signal {signal}"
        return f"exit code {code}" if code.strip("0") else ""


class Slurm:
    """Runs the Slurm commands."""

    def submit(self, name: str, command: list) -> str:
        """Submit a job and return its ID."""
        failure = None
        try:
            out = sp.check_output(command)
        except sp.CalledProcessError as e:
            # `sbatch --wait` ends with the exit code of the job
            out, failure = e.output or b"", e
        out = out.decode("utf-8").strip()
        job_id = out.split(";")[0]  # "jobid;cluster" on a multi-cluster setup
        if failure and not job_id.isdigit():
            raise failure
        if not job_id.isdigit():
            raise ValueError(f"no job ID in the answer of sbatch for '{name}': {out!r}")
        return job_id

    def cancel_pending(self, job_ids: list):
        """Cancel jobs, but only those that have not started."""
        sp.check_output(["scancel", "--state=PENDING", *job_ids])

    def cancel(self, job_ids: list) -> str:
        """Cancel jobs, waiting or running.

        Returns:
            What ``scancel`` complained about, ``""`` if nothing. It also
            complains about a job that ended in the meantime, and still
            cancels the others.
        """
        for command in self._cancel_commands(job_ids):
            result = sp.run(command, stderr=sp.PIPE)
        return result.stderr.decode("utf-8").strip() if result.returncode else ""

    @staticmethod
    def _cancel_commands(job_ids):
        # the waiting ones first: with `afterany` they would start as soon as
        # the job before them is cancelled
        return [["scancel", "--state=PENDING", *job_ids], ["scancel", *job_ids]]

    def active(self) -> dict:
        """Ask ``squeue`` for the user's jobs that are waiting or running.

        Unlike ``sacct`` it knows a job right after it was submitted. Jobs that
        are just ending (``COMPLETING``) are left out.

        Returns:
            Maps job IDs to :class:`JobState`.
        """
        out = sp.check_output(["squeue", "--me", "--noheader", "--array", "--format=%F|%T"])
        found = {}
        for line in out.decode("utf-8").splitlines():
            job_id, _, state = line.strip().partition("|")
            if state != "COMPLETING":
                found.setdefault(job_id, []).append(state)
        return {job_id: JobState(*states) for job_id, states in found.items()}

    @staticmethod
    def has_accounting() -> bool:
        return shutil.which("sacct") is not None

    def states(self, job_ids, *, include_tasks=False) -> dict:
        """Ask ``sacct`` for the states.

        Args:
            include_tasks: Also give the state of each array task, under its
                full ID (e.g. ``"12_3"``).

        Returns:
            Maps job IDs to :class:`JobState`. IDs unknown to Slurm are missing.
        """
        rows_by_job = self._sacct(job_ids, "jobid,state")
        states = {i: state_of(rows) for i, rows in rows_by_job.items()}
        if include_tasks:
            for job_id, rows in rows_by_job.items():
                for row in rows:
                    for number in _task_numbers(row.id):
                        states[f"{job_id}_{number}"] = JobState(row.state)
        return states

    def tasks(self, job_ids) -> dict:
        """Ask ``sacct`` for the states, run times, exit codes and log files.

        Returns:
            Maps job IDs to a list of :class:`Task`. IDs unknown to Slurm are
            missing.
        """
        fields = "jobid,state,elapsed,exitcode"
        try:
            # an older Slurm doesn't know the log file and answers with an error
            return self._sacct(
                job_ids, fields + ",stdout", "--expand-patterns", stderr=sp.DEVNULL
            )
        except sp.CalledProcessError:
            return self._sacct(job_ids, fields)

    @staticmethod
    def _sacct(job_ids, fields, *options, **kwargs):
        job_ids = list(dict.fromkeys(job_ids))
        if not job_ids:
            return {}
        out = sp.check_output(
            ["sacct", "-n", "-P", "-X", *options, f"--format={fields}", "-j", ",".join(job_ids)],
            # don't cut the list of waiting array tasks short
            env={**os.environ, "SLURM_BITSTR_LEN": "0"},
            **kwargs,
        )
        found = {}
        for line in out.decode("utf-8").splitlines():
            # the log file comes last, its name may have a "|" in it
            row_id, _, rest = line.strip().partition("|")
            state, *more = rest.split("|", 3)
            match = re.match(r"\d+", row_id)
            if not match or "." in row_id or not state:
                continue
            # "CANCELLED by 1234" -> "CANCELLED"
            found.setdefault(match[0], []).append(Task(row_id, state.split()[0], *more))
        return found


class DryRun(Slurm):
    """Prints what would change something, still asks for states."""

    def submit(self, name, command):
        print(f"{name}=$({shlex.join(command)})")
        return str(random.randint(0, 1000))

    def cancel_pending(self, job_ids):
        print(shlex.join(["scancel", "--state=PENDING", *job_ids]))

    def cancel(self, job_ids):
        for command in self._cancel_commands(job_ids):
            print(shlex.join(command))
        return ""


def state_of(tasks) -> JobState:
    """Combine the rows of one job."""
    # a plain job has no task numbers and counts once
    return JobState(*(t.state for t in tasks for _ in _task_numbers(t.id) or [0]))


def _task_numbers(row_id) -> list:
    """List the array tasks in a row, none for a plain job.

    Tasks that never started share a row: ``12_[1-3,7-9:2%4]``.
    """
    match = re.search(r"_(?:(\d+)|\[([\d,:-]+)(?:%\d+)?\])$", row_id)
    if not match:
        return []
    numbers = []
    for part in (match[1] or match[2]).split(","):
        span, _, step = part.partition(":")
        first, _, last = span.partition("-")
        numbers += range(int(first), int(last or first) + 1, int(step or 1))
    return numbers
