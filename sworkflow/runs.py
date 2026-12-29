"""Records of what was submitted: one file per run, next to the workflow file.

``workflow.yaml`` gets the folder ``workflow.runs`` with ``run-001.yaml``,
``run-002.yaml`` and so on. The workflow file itself is never changed.
``workflow.yml`` uses the same folder, so each run names its workflow file.
"""

from __future__ import annotations

import os
import re
import shlex
from datetime import datetime

import yaml

from .arrays import array_of

_NAME = re.compile(r"run-(\d+)\.yaml")


def folder(filename) -> str:
    """Return the folder with the runs of a workflow file."""
    return os.path.splitext(os.fspath(filename))[0] + ".runs"


def _paths(filename):
    """List the run files, oldest first."""
    where = folder(filename)
    try:
        names = [n for n in os.listdir(where) if _NAME.fullmatch(n)]
    except (FileNotFoundError, NotADirectoryError):
        return []
    names.sort(key=lambda n: int(_NAME.fullmatch(n)[1]))
    return [os.path.join(where, n) for n in names]


class Run:
    """One submission of a workflow.

    Attributes:
        path: The file of this run.
        jobs: Maps job names to ``{"id": ..., "command": ...}``, for a job array
            also ``"array"`` with its tasks, e.g. ``"1-3"``.
        workflow: Name of the workflow file, None in runs from before 0.3.2.
    """

    def __init__(self, path, jobs=None, submitted=None, resumes=None, workflow=None):
        self.path = path
        self.jobs = jobs or {}
        self.submitted = submitted
        self.resumes = resumes
        self.workflow = workflow

    def belongs_to(self, filename) -> bool:
        """Tell whether this is a run of the workflow file.

        True if the run doesn't say: it is from before 0.3.2, or just reserved.
        """
        return self.workflow in (None, os.path.basename(filename))

    @property
    def job_ids(self) -> dict:
        return {name: job["id"] for name, job in self.jobs.items()}

    @property
    def arrays(self) -> dict:
        """Map the IDs of the job arrays to their tasks, as far as they are known.

        Runs from before 0.3.3 only tell if ``--array`` is in the command.
        """
        found = {}
        for job in self.jobs.values():
            array = job.get("array") or array_of(shlex.split(job.get("command", "")))
            if array:
                found[job["id"]] = str(array)
        return found

    @classmethod
    def latest(cls, filename):
        """Return the last run of a workflow in which a job was submitted, or None."""
        for path in reversed(_paths(filename)):
            run = cls.load(path)
            if run.jobs and run.belongs_to(filename):
                return run
        return None

    @classmethod
    def load(cls, path):
        with open(path) as fid:
            content = yaml.safe_load(fid) or {}
        try:
            jobs = {
                name: {**job, "id": str(job["id"])}
                for name, job in (content.get("jobs") or {}).items()
            }
        except (AttributeError, KeyError, TypeError):
            raise ValueError(f"{path} is not a run file of sworkflow") from None
        return cls(
            path,
            jobs,
            content.get("submitted"),
            content.get("resumes"),
            content.get("workflow"),
        )

    @classmethod
    def create(cls, filename, resumes=None):
        """Reserve the file of a new run.

        Called before the first job is submitted, so that a folder without
        write access is noticed while nothing has happened yet.

        Args:
            resumes: Name of the run file that is resumed.

        Raises:
            ValueError: If there is a newer run than the resumed one.
        """
        os.makedirs(folder(filename), exist_ok=True)
        paths = _paths(filename)
        if resumes:
            newest = next(p for p in reversed(paths) if cls.load(p).belongs_to(filename))
            if os.path.basename(newest) != resumes:
                raise ValueError(
                    f"{newest} is newer than the run to resume. Is another resume "
                    "running? If not, and the file is empty, delete it"
                )
        number = int(_NAME.search(paths[-1])[1]) + 1 if paths else 1
        path = os.path.join(folder(filename), f"run-{number:03d}.yaml")
        with open(path, "x"):  # fails if someone else took the number just now
            pass
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        workflow = os.path.basename(filename)
        return cls(path, submitted=now, resumes=resumes, workflow=workflow)

    def add(self, name, job_id, command):
        """Add a job and save at once, so that a crash loses nothing."""
        self.jobs[name] = {"id": job_id, "command": shlex.join(command)}
        array = array_of(command, read_script=True)
        if array:
            self.jobs[name]["array"] = array
        self.save()

    def save(self):
        content = {"workflow": self.workflow, "submitted": self.submitted}
        if self.resumes:
            content["resumes"] = self.resumes
        content["jobs"] = self.jobs
        temporary = self.path + ".tmp"
        with open(temporary, "w") as fid:
            yaml.safe_dump(content, fid, sort_keys=False, width=1000)
        os.replace(temporary, self.path)

    def discard(self):
        """Remove the file of a run in which nothing was submitted."""
        os.remove(self.path)
        try:
            os.rmdir(os.path.dirname(self.path))
        except OSError:
            pass  # there are other runs
