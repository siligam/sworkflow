"""The only place that talks to Slurm."""

from __future__ import annotations

import os
import random
import re
import shlex
import shutil
import subprocess as sp
from collections import Counter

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


class Slurm:
    """Runs the Slurm commands."""

    def submit(self, name: str, command: list) -> str:
        """Submit a job and return its ID."""
        out = sp.check_output(command).decode("utf-8").strip()
        job_id = out.split(";")[0]  # "jobid;cluster" on a multi-cluster setup
        if not job_id.isdigit():
            raise ValueError(f"no job ID in the answer of sbatch for '{name}': {out!r}")
        return job_id

    def cancel_pending(self, job_ids: list):
        """Cancel jobs, but only those that have not started."""
        sp.check_output(["scancel", "--state=PENDING", *job_ids])

    @staticmethod
    def has_accounting() -> bool:
        return shutil.which("sacct") is not None

    def states(self, job_ids) -> dict:
        """Ask ``sacct`` for the states.

        Returns:
            Maps job IDs to :class:`JobState`. IDs unknown to Slurm are missing.
        """
        job_ids = list(dict.fromkeys(job_ids))
        if not job_ids:
            return {}
        command = ["sacct", "-n", "-P", "-X", "--format=jobid,state"]
        out = sp.check_output(
            [*command, "-j", ",".join(job_ids)],
            # don't cut the list of waiting array tasks short
            env={**os.environ, "SLURM_BITSTR_LEN": "0"},
        )
        found = {}
        for line in out.decode("utf-8").splitlines():
            row_id, _, state = line.strip().partition("|")
            match = re.match(r"\d+", row_id)
            if not match or "." in row_id or not state:
                continue
            # "CANCELLED by 1234" -> "CANCELLED"
            found.setdefault(match[0], []).extend([state.split()[0]] * _tasks(row_id))
        return {job_id: JobState(*states) for job_id, states in found.items()}


class DryRun(Slurm):
    """Prints what would change something, still asks for states."""

    def submit(self, name, command):
        print(f"{name}=$({shlex.join(command)})")
        return str(random.randint(0, 1000))

    def cancel_pending(self, job_ids):
        print(shlex.join(["scancel", "--state=PENDING", *job_ids]))


def _tasks(row_id):
    """Count the tasks in a row; waiting ones share a row: ``12_[1-3,7-9:2%4]``."""
    match = re.search(r"_\[([\d,:-]+)(%\d+)?\]$", row_id)
    if not match:
        return 1
    count = 0
    for part in match[1].split(","):
        span, _, step = part.partition(":")
        first, _, last = span.partition("-")
        count += len(range(int(first), int(last or first) + 1, int(step or 1)))
    return count
