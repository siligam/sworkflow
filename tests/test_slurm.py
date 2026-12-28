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
