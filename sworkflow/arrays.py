"""Which tasks a job array has, read from the ``sbatch`` command or the script."""

from __future__ import annotations

import os
import shlex

# Options of sbatch that take no value, or only one after "=". After any other
# option without "=" comes its value.
_NO_VALUE = {
    "--contiguous",
    "--exclusive",
    "--get-user-env",
    "--help",
    "--hold",
    "--ignore-pbs",
    "--nice",
    "--no-kill",
    "--no-requeue",
    "--overcommit",
    "--oversubscribe",
    "--parsable",
    "--propagate",
    "--quiet",
    "--reboot",
    "--requeue",
    "--spread-job",
    "--test-only",
    "--usage",
    "--use-min-nodes",
    "--verbose",
    "--version",
    "--wait",
}
_NO_VALUE_SHORT = "HOQVWhksv"


def task_numbers(spec: str) -> list:
    """List the tasks of an array as Slurm writes it, e.g. ``1-3,7-9:2%4``."""
    numbers = []
    for part in spec.partition("%")[0].split(","):
        span, _, step = part.partition(":")
        first, _, last = span.partition("-")
        numbers += range(int(first), int(last or first) + 1, int(step or 1))
    return numbers


def array_of(command: list, read_script=False) -> str:
    """Return the value of ``--array`` for a command, ``""`` if there is none.

    Args:
        command: The full ``sbatch`` command as a list of arguments.
        read_script: Also look at the ``#SBATCH`` lines of the script. Only
            right when the job is submitted, the script can change later.
    """
    at = next((i for i, p in enumerate(command) if os.path.basename(p) == "sbatch"), -1)
    array, script = _scan(command[at + 1 :])
    if not array and read_script:
        array = os.environ.get("SBATCH_ARRAY_INX", "") or _array_in(script)
    try:
        task_numbers(array or "0")
    except ValueError:
        return ""  # sbatch will complain, or it is a form we don't know
    return array


def _scan(arguments):
    """Return the value of ``--array``, and the script (``""`` if there is none)."""
    array = ""
    rest = iter(arguments)
    for part in rest:
        if part == "--":
            return array, next(rest, "")
        if not part.startswith("-") or part == "-":
            return array, part
        if part.startswith("--"):
            flag, has_value, value = part.partition("=")
            if not has_value and flag not in _NO_VALUE:
                value = next(rest, "")
            # sbatch also takes a shortened form
            is_array = len(flag) >= len("--ar") and "--array".startswith(flag)
        else:
            letters = part[1:].lstrip(_NO_VALUE_SHORT)  # -Wa1-3 is -W -a 1-3
            flag, value = letters[:1], letters[1:]
            if flag and not value:
                value = next(rest, "")
            is_array = flag == "a"
        if is_array:
            array = value
    return array, ""


def _array_in(script):
    """Return the value of ``--array`` in the ``#SBATCH`` lines of a script."""
    array = ""
    try:
        with open(script, errors="replace") as fid:
            for line in fid:
                if line.startswith("#SBATCH"):
                    options = shlex.split(line[len("#SBATCH") :], comments=True)
                    array = _scan(options)[0] or array
                elif line.strip() and not line.startswith("#"):
                    break  # sbatch stops at the first command, too
    except (OSError, ValueError):
        pass
    return array
