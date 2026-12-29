import subprocess
from unittest.mock import patch

import pytest

from sworkflow.slurm import JobState, Slurm


def states(text, *job_ids):
    with patch("subprocess.check_output", return_value=text.encode()):
        return {i: str(s) for i, s in Slurm().states(job_ids or ["12"]).items()}


@pytest.mark.parametrize("text, expected", [
    ("12|COMPLETED\n", "COMPLETED"),
    ("12|CANCELLED by 1234\n", "CANCELLED"),
    ("12_1|CANCELLED by 1234\n12_2|CANCELLED by 1234\n12_3|COMPLETED\n",
     "2 CANCELLED, 1 COMPLETED"),
    ("12_[3-10]|PENDING\n12_1|RUNNING\n", "8 PENDING, 1 RUNNING"),
    ("12_[1-3,7,9-20:5%4]|PENDING\n", "7 PENDING"),
    ("12|COMPLETED\n12.batch|FAILED\n", "COMPLETED"),
    ("12+0|COMPLETED\n12+1|FAILED\n", "1 COMPLETED, 1 FAILED"),
])
def test_states(text, expected):
    assert states(text) == {"12": expected}


def test_slurm_without_the_log_file_field():
    def old_sacct(command, **kwargs):
        if any("stdout" in part for part in command):
            raise subprocess.CalledProcessError(1, command)
        return b"12|FAILED|00:00:05|1:0\n"

    with patch("subprocess.check_output", side_effect=old_sacct):
        [task] = Slurm().tasks(["12"])["12"]
    assert (task.state, task.reason, task.log) == ("FAILED", "exit code 1", "")


def test_active_counts_the_tasks_of_an_array():
    out = b"12|1|RUNNING\n12|2|PENDING\n12|3|PENDING\n13|N/A|COMPLETING\n"
    with patch("subprocess.check_output", return_value=out):
        active = Slurm().active()
    assert {i: str(s) for i, s in active.items()} == {
        "12": "2 PENDING, 1 RUNNING"}


def test_unknown_job_is_missing():
    assert states("12|RUNNING\n", "12", "13") == {"12": "RUNNING"}


def test_no_ids_no_query():
    with patch("subprocess.check_output") as sp:
        assert Slurm().states([]) == {}
    sp.assert_not_called()


@pytest.mark.parametrize("names, finished, completed, failed", [
    (["COMPLETED"], True, True, False),
    (["COMPLETED", "TIMEOUT"], True, False, True),
    (["RUNNING", "FAILED"], False, False, False),
    (["PENDING"], False, False, False),
    (["SOMETHING_NEW"], False, False, False),
])
def test_job_state(names, finished, completed, failed):
    s = JobState(*names)
    assert (s.finished, s.completed, s.failed) == (finished, completed, failed)


def test_states_can_include_exact_array_task_ids():
    out = b"12_1|COMPLETED\n12_2|FAILED\n12_[3-5]|PENDING\n"
    with patch("subprocess.check_output", return_value=out):
        found = Slurm().states(["12"], include_tasks=True)
    assert {i: str(s) for i, s in found.items()} == {
        "12": "3 PENDING, 1 COMPLETED, 1 FAILED",
        "12_1": "COMPLETED",
        "12_2": "FAILED",
        "12_3": "PENDING",
        "12_4": "PENDING",
        "12_5": "PENDING",
    }
