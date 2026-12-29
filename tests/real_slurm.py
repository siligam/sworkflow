"""Tests with a real Slurm, for what the fake one in the other tests only assumes.

Plain `pytest` doesn't collect this file. It is run by .github/workflows/slurm.yml in
a container, or by hand where jobs can be submitted; the folder has to be visible on
the compute nodes:

    pytest -v tests/real_slurm.py --basetemp=some/folder
"""

import re
import subprocess as sp
import time

import pytest
import yaml

LIMITS = "--time=10 --mem=100M"


def call(*command):
    """Run a command and return its exit code and output, which pytest shows on failure."""
    result = sp.run(command, stdout=sp.PIPE, stderr=sp.STDOUT, text=True)
    print(f"$ {' '.join(command)}\n{result.stdout}")
    return result.returncode, result.stdout


def sworkflow(*args):
    code, out = call("sworkflow", *args, "-f", "w.yaml")
    assert code == 0, out
    return out


def wait_until(condition, what, seconds=120):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, f"after {seconds} s still not: {what}"
        time.sleep(2)


def wait_for(name, state):
    """Wait until ``sacct`` has the state, as seen by ``sworkflow status``."""
    pattern = rf"^{name}  \d+  .*\b{state}\b"
    wait_until(
        lambda: re.search(pattern, sworkflow("status"), re.MULTILINE), f"{name} {state}"
    )


def runs():
    """Return the jobs of each run, oldest first."""
    return [yaml.safe_load(p.read_text())["jobs"] for p in sorted(RUNS.glob("run-*.yaml"))]


def job_id(name):
    return runs()[-1][name]["id"]


def is_forgotten(job):
    """Tell whether the controller has dropped a job; ``sacct`` still knows it."""
    code, out = call("scontrol", "show", "job", job)
    return code != 0 and "Invalid job id" in out


@pytest.fixture
def submit(tmp_path, monkeypatch):
    """Submit a workflow in an empty folder, and leave no job behind."""
    global RUNS
    monkeypatch.chdir(tmp_path)
    RUNS = tmp_path / "w.runs"

    def submit(jobs, dependency=None):
        jobs = {name: f"{LIMITS} {job}" for name, job in jobs.items()}
        content = {"dependency": dependency or {}, "jobs": jobs}
        (tmp_path / "w.yaml").write_text(yaml.safe_dump(content, sort_keys=False))
        sworkflow("submit")

    yield submit
    for jobs in runs():
        call("scancel", *(job["id"] for job in jobs.values()))


def test_resume_after_a_failure(submit, tmp_path):
    submit(
        {"a": "--wrap=true", "b": "--wrap='test -e fixed'", "c": "--wrap=true"},
        {"b": "afterok:a", "c": "afterok:b"},
    )
    wait_for("b", "FAILED")
    first = runs()[0]
    (tmp_path / "fixed").touch()
    sworkflow("resume")
    wait_for("c", "COMPLETED")
    second = runs()[1]
    assert second["a"] == first["a"]
    assert second["b"]["id"] != first["b"]["id"]
    assert second["c"]["id"] != first["c"]["id"]
    assert "nothing to submit" in sworkflow("resume")


def test_resume_when_slurm_has_forgotten_the_job_before(submit, tmp_path):
    submit({"a": "--wrap=true", "b": "--wrap='test -e fixed'"}, {"b": "afterok:a"})
    wait_for("b", "FAILED")
    a = job_id("a")
    wait_until(lambda: is_forgotten(a), "a forgotten (MinJobAge)", 300)
    # the reason why `resume` drops conditions that are already met
    code, out = call("sbatch", *LIMITS.split(), f"--dependency=afterok:{a}", "--wrap=true")
    assert code != 0 and "dependency" in out
    (tmp_path / "fixed").touch()
    sworkflow("resume")
    wait_for("b", "COMPLETED")
    assert job_id("a") == a


def test_resume_after_one_task_of_a_running_array(submit, tmp_path):
    submit(
        {
            "arr": "--array=1-2 --wrap='test $SLURM_ARRAY_TASK_ID = 1 || sleep 500'",
            "b": "--wrap='test -e fixed'",
        },
        {"b": "afterok:arr_1"},
    )
    wait_for("b", "FAILED")
    (tmp_path / "fixed").touch()
    sworkflow("resume")
    assert "--dependency" not in runs()[1]["b"]["command"]
    wait_for("b", "COMPLETED")
    assert re.search(r"^arr .*\bRUNNING\b", sworkflow("status"), re.MULTILINE)


def test_cancelled_task_of_an_aftercorr_array(submit):
    submit(
        {
            "a": "--array=1-3 --wrap='test $SLURM_ARRAY_TASK_ID != 2 || sleep 500'",
            "b": "--array=1-3 --wrap=true",
            "c": "--wrap=true",
        },
        {"b": "aftercorr:a", "c": "afterok:b"},
    )
    wait_for("b", "2 COMPLETED, 1 PENDING")
    b = job_id("b")
    call("scancel", f"{b}_2")
    wait_for("b", "2 COMPLETED, 1 (MISSING|CANCELLED)")
    # to see in the log what Slurm still knows
    call("sacct", "-X", "--duplicates", "--format=jobid,jobidraw,state", "-j", b)
    out = sworkflow("resume")
    assert re.search(r"^keep +a ", out, re.MULTILINE)
    assert re.search(r"^submit +b ", out, re.MULTILINE)
    assert "--dependency=afterok:" in runs()[1]["c"]["command"]


@pytest.mark.parametrize("state, command", [("RUNNING", "sleep 500"), ("FAILED", "false")])
def test_resume_keeps_a_requeued_job(submit, state, command):
    submit({"a": f"--requeue --wrap='{command}'"})
    wait_for("a", state)
    a = job_id("a")
    code, out = call("scontrol", "requeue", a)
    assert code == 0, out

    def waits_again():
        return "PENDING" in call("squeue", "--noheader", "--format=%T", "--jobs", a)[1]

    wait_until(waits_again, "back in the queue")
    # to see in the log what `resume` has to work with
    call("sacct", "-X", "--duplicates", "--format=jobid,state,submit,start,end", "-j", a)
    call("sacct", "-X", "--format=jobid,state", "-j", a)
    assert re.search(r"^keep +a ", sworkflow("resume"), re.MULTILINE)
    assert waits_again()  # otherwise this has tested nothing
    assert len(runs()) == 1
