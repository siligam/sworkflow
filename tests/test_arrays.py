"""Tasks of a job array that sacct doesn't list.

Slurm splits an array with `aftercorr` into single tasks. sacct then shows only
one of the waiting ones, and never one that was cancelled before it started.
"""

import os
import shlex

import pytest
import yaml

from sworkflow.arrays import array_of, task_numbers

from .test_resume import slurm  # noqa: F401

SCRIPT = """#!/bin/bash
#SBATCH --partition=shared --time=10
# a comment

#SBATCH -a 1-3%2  # another one
echo
#SBATCH --array=1-99
"""


@pytest.mark.parametrize("command, array", [
    ("sbatch a.sh", ""),
    ("sbatch --array=1-3 a.sh", "1-3"),
    ("sbatch --array 1-3 a.sh", "1-3"),
    ("sbatch --arr=1-3 a.sh", "1-3"),
    ("sbatch -a 1-3 a.sh", "1-3"),
    ("sbatch -a1-3 a.sh", "1-3"),
    ("sbatch -Wa1-3 a.sh", "1-3"),
    ("sbatch -p shared --mem 1G --wait -H -a 1-3 a.sh", "1-3"),
    ("env X=1 /usr/bin/sbatch --array=1-3 a.sh", "1-3"),
    ("sbatch --array=1-3 --array=5 a.sh", "5"),
    ("sbatch --array=1-3 --wrap='run -a 7'", "1-3"),
    # options of the user's script
    ("sbatch a.sh --array=1-3", ""),
    ("sbatch --parsable a.sh -a 1-3", ""),
    ("sbatch --account=1-3 a.sh", ""),
    ("sbatch --array=nonsense a.sh", ""),
])
def test_array_in_a_command(command, array):
    assert array_of(shlex.split(command)) == array


def test_array_in_a_script(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SBATCH_ARRAY_INX", raising=False)
    (tmp_path / "a.sh").write_text(SCRIPT)
    assert array_of(["sbatch", "a.sh"]) == ""
    assert array_of(["sbatch", "a.sh"], read_script=True) == "1-3%2"
    assert array_of(["sbatch", "--array=5", "a.sh"], read_script=True) == "5"
    assert array_of(["sbatch", "missing.sh"], read_script=True) == ""
    monkeypatch.setenv("SBATCH_ARRAY_INX", "8,9")
    assert array_of(["sbatch", "a.sh"], read_script=True) == "8,9"


def test_task_numbers():
    assert task_numbers("1-3,7-11:2%4") == [1, 2, 3, 7, 9, 11]


@pytest.fixture(params=["command", "script"])
def arrays(request, slurm):  # noqa: F811
    """A -> B (aftercorr, tasks 1 to 3) -> C, all submitted."""
    in_script = request.param == "script"
    with open("B.sh", "w") as fid:
        fid.write("#!/bin/bash\n" + "#SBATCH --array=1-3\n" * in_script)
    b = "B.sh" if in_script else "--array=1-3 B.sh"
    slurm.write(yaml.safe_dump({
        "dependency": {"B": "aftercorr:A", "C": "afterok:B"},
        "jobs": {"A": "--array=1-3 A.sh", "B": b, "C": "C.sh"},
    }))
    slurm.run("submit")
    slurm.log()
    slurm.set(A="ID_1|COMPLETED\nID_2|COMPLETED\nID_3|COMPLETED")
    slurm.b = b
    return slurm


def queue(text):
    with open("queue", "w") as fid:
        fid.write(text)


def test_cancelled_task_that_sacct_never_lists(arrays):
    arrays.set(B="ID_1|COMPLETED\nID_3|COMPLETED", C="CANCELLED by 0")
    status = arrays.run("status")
    assert "B  101  2 COMPLETED, 1 MISSING" in status
    assert "101_2  never started" in status
    # before, B was kept and C was submitted without waiting for anything
    assert "submit  B" in arrays.run("resume")
    assert arrays.log() == [f"sbatch {arrays.b}", "sbatch --dependency=afterok:103 C.sh"]


def test_waiting_tasks_that_only_squeue_lists(arrays):
    arrays.set(B="ID_1|COMPLETED\nID_3|COMPLETED")
    queue("101|2|PENDING")
    assert "B  101  2 COMPLETED, 1 PENDING" in arrays.run("status")
    assert "keep    B" in arrays.run("resume")
    assert arrays.log() == []


def test_array_that_waits_as_a_whole(arrays):
    arrays.set(B="ID_3|PENDING")
    queue("101|1|PENDING\n101|2|PENDING\n101|3|PENDING")
    assert "B  101  3 PENDING" in arrays.run("status")


def test_complete_array_is_kept(arrays):
    arrays.set(B="ID_1|COMPLETED\nID_2|COMPLETED\nID_3|COMPLETED", C="COMPLETED")
    assert "MISSING" not in arrays.run("status")
    arrays.run("resume")
    assert arrays.log() == []


def test_a_later_change_of_the_script_makes_no_difference(arrays):
    arrays.set(B="ID_1|COMPLETED\nID_2|COMPLETED\nID_3|COMPLETED", C="COMPLETED")
    with open("B.sh", "w") as fid:
        fid.write("#!/bin/bash\n#SBATCH --array=1-9\n")
    assert "MISSING" not in arrays.run("status")


def test_run_from_before_0_3_3(arrays):
    path = os.path.join("w.runs", "run-001.yaml")
    with open(path) as fid:
        run = yaml.safe_load(fid)
    assert run["jobs"]["B"].pop("array") == "1-3"
    with open(path, "w") as fid:
        yaml.safe_dump(run, fid)
    arrays.set(B="ID_1|COMPLETED\nID_3|COMPLETED")
    # the command is in the old record, the script isn't
    known = arrays.b != "B.sh"
    assert ("MISSING" in arrays.run("status")) is known
