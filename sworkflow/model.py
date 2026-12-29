"""The workflow as objects: jobs, and the conditions between them.

Dependency strings are parsed here, once, against the known job names. The
rest of the package works with the result and never looks into the strings.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, replace
from graphlib import TopologicalSorter
from itertools import takewhile
from typing import Callable, Optional

CONDITIONS = {
    "after",
    "afterany",
    "afterburstbuffer",
    "aftercorr",
    "afternotok",
    "afterok",
    "singleton",
}

DEFAULT_COMMAND = 'sbatch --wrap="sleep 2"'

_REFERENCE = re.compile(r"(?P<name>.+?)(?P<task>_\d+)?(?P<delay>\+\d+)?")


class UnknownJob(ValueError):
    """A dependency names a job that is not part of the workflow."""


@dataclass(frozen=True)
class Reference:
    """A job named in a condition, e.g. ``A``, ``A_10``, ``A+5`` or ``123456``.

    Attributes:
        name: Name of the workflow job, or the ID of an existing Slurm job.
        task: Array task as Slurm writes it (``"_10"``), or ``""``.
        delay: Delay in minutes as Slurm writes it (``"+5"``), or ``""``.
        external: ``True`` for an existing Slurm job.
    """

    name: str
    task: str = ""
    delay: str = ""
    external: bool = False

    @classmethod
    def parse(cls, text: str, known) -> Reference:
        """Parse one reference. A job called ``A_10`` wins over task 10 of ``A``."""
        match = _REFERENCE.fullmatch(text)
        if match:
            name, task, delay = (part or "" for part in match.groups())
            for candidate in (
                cls(text),
                cls(name + task, delay=delay),
                cls(name, task, delay),
            ):
                if candidate.name in known:
                    return candidate
            if name.isdigit():
                return cls(name, task, delay, external=True)
        raise UnknownJob(text)

    def render(self, job_ids: dict) -> str:
        """Return the reference with the real job ID."""
        job_id = self.name if self.external else job_ids[self.name]
        return f"{job_id}{self.task}{self.delay}"


@dataclass(frozen=True)
class Condition:
    """One condition, e.g. ``afterok:A:B``."""

    kind: str
    references: tuple = ()

    @classmethod
    def parse(cls, text: str, known) -> Condition:
        kind, *names = (part.strip() for part in text.split(":"))
        if kind not in CONDITIONS:
            raise ValueError(
                f"unknown condition '{kind}', expected one of: "
                + ", ".join(sorted(CONDITIONS))
            )
        if kind == "singleton" and names:
            raise ValueError("'singleton' takes no job names")
        if kind != "singleton" and not all(names or [""]):
            raise ValueError(f"'{kind}' needs a job name after each ':'")
        return cls(kind, tuple(Reference.parse(name, known) for name in names))

    def render(self, job_ids: dict) -> str:
        return ":".join([self.kind, *(r.render(job_ids) for r in self.references)])


@dataclass(frozen=True)
class Dependency:
    """Everything one job waits for.

    Attributes:
        conditions: The conditions in the order they were written.
        any_of: ``False`` if all of them must be met (``,``), ``True`` if one
            is enough (``?``). Slurm then also needs only one of the jobs in
            ``afterok:A:B``.
    """

    conditions: tuple
    any_of: bool = False

    @classmethod
    def parse(cls, text: str, known) -> Dependency:
        if "," in text and "?" in text:
            raise ValueError("',' and '?' can't be combined, Slurm accepts only one")
        any_of = "?" in text
        parts = text.split("?" if any_of else ",")
        return cls(tuple(Condition.parse(part, known) for part in parts), any_of)

    @property
    def references(self) -> list:
        return [r for c in self.conditions for r in c.references]

    def render(self, job_ids: dict) -> str:
        """Return the value for ``sbatch --dependency`` with real job IDs."""
        separator = "?" if self.any_of else ","
        return separator.join(c.render(job_ids) for c in self.conditions)

    def reduce(self, is_met: Callable) -> Optional[Dependency]:
        """Leave out what is already decided.

        Args:
            is_met: Called with the kind of the condition and one reference.
                Returns ``True`` if it is met, ``False`` if it can never be met
                and ``None`` if that is still open.

        Returns:
            What is left to wait for, or ``None`` if there is nothing left.

        Raises:
            NeverMet: If the job can never start.
        """
        left = []
        for condition in self.conditions:
            if not condition.references:  # singleton: only Slurm can tell
                left.append(condition)
                continue
            still_open = []
            for reference in condition.references:
                met = is_met(condition.kind, reference)
                if met is None:
                    still_open.append(reference)
                elif met and self.any_of:
                    return None
                elif not met and not self.any_of:
                    raise NeverMet
            if still_open:
                left.append(replace(condition, references=tuple(still_open)))
        if left:
            return replace(self, conditions=tuple(left))
        if self.any_of:
            raise NeverMet
        return None


class NeverMet(Exception):
    """The conditions of a job can't be met any more."""


@dataclass(frozen=True)
class Job:
    """One job: its name, its command and what it waits for."""

    name: str
    command: str
    dependency: Optional[Dependency] = None

    @property
    def predecessors(self) -> list:
        """Names of the workflow jobs this one waits for, without repeats."""
        references = self.dependency.references if self.dependency else []
        return list(dict.fromkeys(r.name for r in references if not r.external))

    def sbatch(self, dependency: str = "") -> list:
        """Return the full ``sbatch`` command as a list of arguments.

        ``sbatch`` is put in front unless the command already has it, possibly
        after a prefix such as ``env X=1``. The extra flags follow it directly.

        Args:
            dependency: Value for ``--dependency``; empty for none.
        """
        parts = shlex.split(self.command)
        at = next(
            (i for i, p in enumerate(parts) if os.path.basename(p) == "sbatch"), None
        )
        if at is None:
            parts.insert(0, "sbatch")
            at = 0
        # only right after sbatch: further on it can belong to the user's script
        options = takewhile(lambda p: p.startswith("-"), parts[at + 1 :])
        extra = [] if "--parsable" in options else ["--parsable"]
        if dependency:
            extra.append(f"--dependency={dependency}")
        parts[at + 1 : at + 1] = extra
        return parts


class Workflow:
    """The checked workflow.

    Attributes:
        jobs: Maps each job name to its :class:`Job`, in submission order.
    """

    def __init__(self, dependency: dict, commands: dict):
        """Parse and check a workflow.

        Args:
            dependency: Maps job names to Slurm dependency strings.
            commands: Maps job names to commands. If it is empty, every job
                named in ``dependency`` gets a short ``sleep`` (a quick demo).

        Raises:
            ValueError: If a dependency can't be understood, names an unknown
                job, or competes with a ``--dependency`` in the command.
            graphlib.CycleError: If jobs wait for each other in a circle.
        """
        demo = not commands
        known = _demo_names(dependency) if demo else commands
        for name in known:
            if name.isdigit():
                raise ValueError(
                    f"job name '{name}': a plain number means an existing Slurm job"
                )
        missing = [name for name in dependency if name not in known]
        parsed = {}
        for name, text in dependency.items():
            try:
                parsed[name] = Dependency.parse(text, known)
            except UnknownJob as e:
                missing.append(str(e))
            except ValueError as e:
                raise ValueError(f"dependency of '{name}': {e}") from None
        if missing:
            names = ", ".join(dict.fromkeys(missing))
            raise ValueError(f"jobs not defined in 'jobs': {names}")

        jobs = {}
        for name in [*parsed, *(n for n in known if n not in parsed)]:
            command = DEFAULT_COMMAND if demo else commands[name]
            try:
                parts = shlex.split(command)
            except ValueError as e:
                raise ValueError(f"command of '{name}': {e}") from None
            if name in parsed and has_dependency_flag(parts):
                raise ValueError(
                    f"job '{name}' has its own --dependency flag and an "
                    "entry under 'dependency'; use only one"
                )
            jobs[name] = Job(name, command, parsed.get(name))
        order = TopologicalSorter({n: j.predecessors for n, j in jobs.items()})
        self.jobs = {name: jobs[name] for name in order.static_order()}

    def __iter__(self):
        return iter(self.jobs.values())


def _demo_names(dependency):
    """Collect the job names when there is no ``jobs`` section to look them up."""
    names = dict.fromkeys(dependency)
    for text in dependency.values():
        for part in re.split("[,?]", text):
            for reference in part.split(":")[1:]:
                match = _REFERENCE.fullmatch(reference.strip())
                if match and not match["name"].isdigit():
                    if reference.strip() not in names:
                        names[match["name"]] = None
    return names


def has_dependency_flag(parts):
    """Tell whether an sbatch command sets its own ``--dependency``.

    ``sbatch`` also takes a shortened form, e.g. ``--depend``. A plain ``-d``
    counts only in front of a Slurm condition, since it can also be an argument
    of the user's script (``job.sh -d data``).
    """
    condition = re.compile(r"-d(after\w*:|singleton)")
    for part, following in zip(parts, [*parts[1:], ""]):
        flag = part.partition("=")[0]
        if len(flag) >= len("--dep") and "--dependency".startswith(flag):
            return True
        if condition.match(part + following if part == "-d" else part):
            return True
    return False
