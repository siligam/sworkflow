"""Resume through the CLI, with a fake Slurm that keeps jobs in a folder.

Like the real one, the fake sbatch rejects a dependency on a job that is over
(Slurm forgets jobs MinJobAge seconds after their end).
"""

import os
import stat
import sys
from unittest.mock import patch

import pytest
import yaml
from click.testing import CliRunner

from sworkflow import Suite, cli
from sworkflow.model import Workflow
from sworkflow.resume import plan_resume
from sworkflow.slurm import Slurm

HEAD = f"#!{sys.executable}\nimport os, re, sys\nargs = sys.argv[1:]\n"

SBATCH = HEAD + """
dep = next((a.split("=")[1] for a in args if a.startswith("--dependency=")), "")
for job in re.findall(r"\\d+", re.sub(r"[+_]\\d+", "", dep)):
    if open("slurm/" + job).read().split()[0] not in ("PENDING", "RUNNING"):
        sys.exit("sbatch: error: Job dependency problem")
if os.path.exists("broken") and open("broken").read() == args[-1]:
    sys.exit("sbatch: error: no")
job = str(100 + len(os.listdir("slurm")))
open("slurm/" + job, "w").write("PENDING")
open("log", "a").write(" ".join(["sbatch", *args[1:]]) + "\\n")
print(job)
if "--wait" in args:
    open("slurm/" + job, "w").write("FAILED")
    sys.exit(1)
"""

SACCT = HEAD + """
for job in args[-1].split(","):
    state = open("slurm/" + job).read()
    if state:
        for line in state.splitlines():
            print(line if "|" in line else job + "|" + line)
"""

SCANCEL = HEAD + """
only_waiting = args[0] == "--state=PENDING"
jobs = args[1:] if only_waiting else args
open("log", "a").write(" ".join(["scancel", *jobs]) + "\\n")
if os.path.exists("stuck"):
    sys.exit("scancel: error: no")
ended = False
if os.path.exists("starts"):  # just before scancel gets there
    open("slurm/" + open("starts").read(), "w").write("RUNNING")
for job in jobs:
    state = open("slurm/" + job).read()
    if state == "PENDING" or (state == "RUNNING" and not only_waiting):
        open("slurm/" + job, "w").write("CANCELLED by 1")
    ended = ended or state not in ("PENDING", "RUNNING")
if ended:
    sys.exit("scancel: error: Invalid job id specified")
"""

SQUEUE = HEAD + """
print("7|N/A|RUNNING")  # not from this workflow
for job in sorted(os.listdir("slurm")):
    state = open("slurm/" + job).read()
    if state in ("PENDING", "RUNNING", "COMPLETING"):
        print(job + "|N/A|" + state)
if os.path.exists("queue"):  # array tasks
    print(open("queue").read())
if os.path.exists("requeued"):  # sacct still has the old state
    print(open("requeued").read() + "|N/A|PENDING")
"""


class FakeSlurm:
    def write(self, text):
        with open("w.yaml", "w") as fid:
            fid.write(text)

    def run(self, *args, ok=True, answer=None):
        result = CliRunner().invoke(cli, ["-f", "w.yaml", *args], input=answer)
        assert result.exception is None or isinstance(result.exception, SystemExit), (
            repr(result.exception)
        )
        assert (result.exit_code == 0) is ok, result.output
        return result.output

    def set(self, **states):
        ids = Suite.load_yaml("w.yaml").job_ids
        for name, state in states.items():
            with open("slurm/" + ids[name], "w") as fid:
                fid.write(state.replace("ID", ids[name]))

    def log(self):
        """Commands since the last call."""
        if not os.path.exists("log"):
            return []
        with open("log") as fid:
            lines = fid.read().splitlines()
        os.remove("log")
        return lines

    def started(self, dependency, *names, **states):
        jobs = {name: name + ".sh" for name in names}
        self.write(yaml.safe_dump({"dependency": dependency, "jobs": jobs}, sort_keys=False))
        self.run("submit")
        self.log()
        self.set(**states)


@pytest.fixture
def slurm(tmp_path, monkeypatch):
    monkeypatch.delenv("SFILE", raising=False)
    monkeypatch.chdir(tmp_path)
    os.mkdir("slurm")
    os.mkdir("bin")
    fakes = {"sbatch": SBATCH, "sacct": SACCT, "scancel": SCANCEL, "squeue": SQUEUE}
    for name, text in fakes.items():
        path = os.path.join("bin", name)
        with open(path, "w") as fid:
            fid.write(text)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    return FakeSlurm()


CHAIN = {"B": "afterok:A", "C": "afterok:B"}


@pytest.mark.parametrize("c_state", ["PENDING", "CANCELLED by 0"])
def test_failed_job_and_what_waits_for_it(slurm, c_state):
    # C is still waiting, or was cancelled by Slurm (kill_invalid_depend)
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="FAILED", C=c_state)
    slurm.run("resume")
    cancel = ["scancel 102"] if c_state == "PENDING" else []
    # A is over, so B must not refer to it
    assert slurm.log() == cancel + ["sbatch B.sh", "sbatch --dependency=afterok:103 C.sh"]
    assert Suite.load_yaml("w.yaml").job_ids == {"A": "100", "B": "103", "C": "104"}


def test_run_record_of_a_resume(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="FAILED")
    slurm.run("resume")
    with open("w.runs/run-002.yaml") as fid:
        content = yaml.safe_load(fid)
    assert content["resumes"] == "run-001.yaml"
    assert content["jobs"]["A"] == {"id": "100", "command": "sbatch --parsable A.sh"}
    assert content["jobs"]["B"]["id"] == "103"


def test_submission_that_broke_off(slurm):
    slurm.write("dependency: {B: 'afterok:A', C: 'afterok:B'}\n"
                "jobs: {A: A.sh, B: B.sh, C: C.sh}\n")
    with open("broken", "w") as fid:
        fid.write("B.sh")
    assert "resume" in slurm.run("submit", ok=False)
    assert slurm.log() == ["sbatch A.sh"]
    os.remove("broken")
    slurm.run("resume")  # A is still waiting: B has to refer to it
    assert slurm.log() == ["sbatch --dependency=afterok:100 B.sh",
                           "sbatch --dependency=afterok:101 C.sh"]


def test_resume_that_broke_off_can_be_resumed(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="FAILED")
    with open("broken", "w") as fid:
        fid.write("C.sh")
    slurm.run("resume", ok=False)
    os.remove("broken")
    slurm.log()
    slurm.run("resume")
    assert slurm.log() == ["sbatch --dependency=afterok:103 C.sh"]


def test_failure_before_the_first_job_keeps_the_old_run(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="FAILED")
    with open("broken", "w") as fid:
        fid.write("B.sh")
    slurm.run("resume", ok=False)
    assert os.listdir("w.runs") == ["run-001.yaml"]
    os.remove("broken")
    slurm.log()
    slurm.run("resume")
    assert len(slurm.log()) == 2


def test_nothing_to_do(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="RUNNING")
    assert "nothing to submit" in slurm.run("resume")
    assert slurm.log() == []
    assert os.listdir("w.runs") == ["run-001.yaml"]


def test_dry_run_changes_nothing(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="FAILED")
    out = slurm.run("resume", "--dry-run")
    assert "keep    A  COMPLETED" in out
    assert "submit  B  FAILED" in out
    assert "replace C  PENDING" in out
    assert "scancel --state=PENDING 102" in out
    assert "B=$(sbatch --parsable B.sh)" in out
    assert slurm.log() == []
    assert os.listdir("w.runs") == ["run-001.yaml"]


def test_branch_that_was_not_taken_is_left_alone(slurm):
    dep = {"ok": "afterok:A", "bad": "afternotok:A", "end": "afterany:ok:bad"}
    slurm.started(dep, "A", "ok", "bad", "end", A="COMPLETED", ok="FAILED",
                  bad="CANCELLED by 0", end="COMPLETED")
    assert "skip    bad" in slurm.run("resume")
    assert slurm.log() == ["sbatch ok.sh", "sbatch --dependency=afterany:104 end.sh"]
    assert "bad" in Suite.load_yaml("w.yaml").job_ids


def test_what_depends_on_a_skipped_job(slurm):
    dep = {"bad": "afternotok:A", "after_bad": "afterok:bad"}
    slurm.started(dep, "A", "bad", "after_bad", A="COMPLETED",
                  bad="CANCELLED by 0", after_bad="CANCELLED by 0")
    assert "nothing to submit" in slurm.run("resume")


def test_completed_job_downstream_runs_again(slurm):
    slurm.started({"B": "afterany:A"}, "A", "B", A="FAILED", B="COMPLETED")
    slurm.run("resume")
    assert slurm.log() == ["sbatch A.sh", "sbatch --dependency=afterany:102 B.sh"]


def test_running_job_downstream_is_refused(slurm):
    slurm.started({"B": "afterany:A"}, "A", "B", A="FAILED", B="RUNNING")
    assert "is running: B" in slurm.run("resume", ok=False)
    assert slurm.log() == []


def test_any_of(slurm):
    dep = {"C": "afterok:A?afterok:B"}
    slurm.started(dep, "A", "B", "C", A="COMPLETED", B="RUNNING", C="FAILED")
    slurm.run("resume")
    assert slurm.log() == ["sbatch C.sh"]


def test_any_of_with_one_left(slurm):
    dep = {"C": "afternotok:A:B?afterok:D"}
    slurm.started(dep, "A", "B", "D", "C", A="COMPLETED", B="RUNNING",
                  D="RUNNING", C="FAILED")
    slurm.run("resume")
    assert slurm.log() == ["sbatch --dependency=afternotok:101?afterok:102 C.sh"]


def test_array(slurm):
    slurm.started({"B": "afterok:A", "C": "afterok:A_2"}, "A", "B", "C",
                  A="ID_1|COMPLETED\nID_2|TIMEOUT", B="CANCELLED by 0", C="CANCELLED by 0")
    slurm.run("resume")
    assert slurm.log() == ["sbatch A.sh", "sbatch --dependency=afterok:103 B.sh",
                           "sbatch --dependency=afterok:103_2 C.sh"]


def test_array_that_is_not_over_yet_is_kept(slurm):
    slurm.started({}, "A", A="ID_1|FAILED\nID_[2-9]|PENDING")
    assert "keep    A  8 PENDING, 1 FAILED" in slurm.run("resume")


def test_rerun(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="COMPLETED", C="COMPLETED")
    slurm.run("resume", "--rerun", "B")
    assert slurm.log() == ["sbatch B.sh", "sbatch --dependency=afterok:103 C.sh"]
    assert "no such job: X" in slurm.run("resume", "--rerun", "X", ok=False)


def test_job_unknown_to_slurm(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="", B="FAILED", C="CANCELLED by 0")
    assert "no record of: A" in slurm.run("resume", ok=False)
    assert slurm.log() == []
    slurm.run("resume", "--rerun", "A")
    assert len(slurm.log()) == 3


def test_new_job_in_the_workflow_file(slurm):
    slurm.started({}, "A", A="COMPLETED")
    slurm.write("jobs: {A: A.sh, N: N.sh}\ndependency: {N: 'afterok:A'}\n")
    slurm.run("resume")
    assert slurm.log() == ["sbatch N.sh"]


def test_external_job(slurm):
    with open("slurm/100", "w") as fid:
        fid.write("RUNNING")
    slurm.started({"A": "afterok:100"}, "A", A="FAILED")
    slurm.run("resume")
    assert slurm.log() == ["sbatch --dependency=afterok:100 A.sh"]
    slurm.set(A="FAILED")
    with open("slurm/100", "w") as fid:
        fid.write("COMPLETED")
    slurm.run("resume")
    assert slurm.log() == ["sbatch A.sh"]


def test_file_submitted_with_0_1(slurm):
    for job, state in {"100": "COMPLETED", "101": "FAILED"}.items():
        with open("slurm/" + job, "w") as fid:
            fid.write(state)
    slurm.write("jobs: {A: A.sh, B: B.sh}\ndependency: {B: 'afterok:A'}\n"
                "job_ids: {A: '100', B: '101'}\n")
    slurm.run("resume")
    assert slurm.log() == ["sbatch B.sh"]
    assert Suite.load_yaml("w.yaml").job_ids == {"A": "100", "B": "102"}


def test_not_submitted_yet(slurm):
    slurm.write("jobs: {A: A.sh}\n")
    assert "not submitted yet" in slurm.run("resume", ok=False)


def test_second_submit_points_to_resume(slurm):
    slurm.started({}, "A")
    assert "resume" in slurm.run("submit", ok=False)


def test_from_python_without_a_file(slurm):
    suite = Suite({"B": "afterok:A"}, {"A": "A.sh", "B": "B.sh"})
    suite.submit()
    with open("slurm/100", "w") as fid:
        fid.write("FAILED")
    assert suite.resume() == {"A": "102", "B": "103"}
    assert Suite.load_yaml("submit.yaml").job_ids == {"A": "102", "B": "103"}


def test_changed_command_is_pointed_out(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="COMPLETED", C="FAILED")
    assert "changed" not in slurm.run("resume", "--dry-run")
    slurm.write("dependency: {B: 'afterok:A', C: 'afterok:B'}\n"
                "jobs: {A: A.sh, B: B.sh --new, C: C.sh --new}\n")
    out = slurm.run("resume").splitlines()
    assert out[0] == "keep    A  COMPLETED"
    assert out[1].startswith("keep    B  COMPLETED  (command changed")
    assert "--rerun B" in out[1]
    assert out[2] == "submit  C  FAILED"
    # B is kept once more, still with the old command
    assert "--rerun B" in slurm.run("resume")
    slurm.run("resume", "--rerun", "B")
    assert "changed" not in slurm.run("resume")


def test_changed_command_with_its_own_dependency(slurm):
    slurm.write("jobs: {A: '--dependency=singleton A.sh'}\n")
    slurm.run("submit")
    slurm.set(A="COMPLETED")
    assert "changed" not in slurm.run("resume")
    slurm.write("jobs: {A: '--dependency=singleton B.sh'}\n")
    assert "changed" in slurm.run("resume")


def test_cancel(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="RUNNING")
    out = slurm.run("cancel", answer="y\n")
    assert "B  101  RUNNING" in out and "C  102  PENDING" in out
    assert "A  100" not in out
    # what waits goes first, and only then what runs
    assert slurm.log() == ["scancel 102 101", "scancel 102 101"]
    assert "nothing to cancel" in slurm.run("cancel")
    slurm.run("resume")
    assert slurm.log() == ["sbatch B.sh", "sbatch --dependency=afterok:103 C.sh"]


def test_cancel_asks_first(slurm):
    slurm.started(CHAIN, "A", "B", "C")
    slurm.run("cancel", ok=False, answer="n\n")
    slurm.run("cancel", ok=False)  # nobody there to answer
    assert "scancel 102 101 100" in slurm.run("cancel", "--dry-run")
    assert slurm.log() == []
    slurm.run("cancel", "--yes")
    assert len(slurm.log()) == 2


def test_cancel_leaves_out_a_job_that_is_just_ending(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETING", B="RUNNING")
    assert "A  100" not in slurm.run("cancel", "--yes")
    assert slurm.log() == ["scancel 102 101", "scancel 102 101"]


def test_failed_cancel_names_the_jobs_that_are_left(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="RUNNING")
    with open("stuck", "w"):
        pass
    out = slurm.run("cancel", "--yes", ok=False)
    assert "not cancelled: B, C" in out and "scancel: error: no" in out
    assert "cancelled\n" not in out.replace("not cancelled", "")


def test_cancel_before_submit(slurm):
    slurm.write("jobs: {A: A.sh}\n")
    assert "nothing to cancel" in slurm.run("cancel")


def test_status_of_a_failed_job(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="ID|COMPLETED|00:02:00|0:0|/w/a.out",
                  B="ID|FAILED|1-00:00:12|1:0|/w/b|1.out",
                  C="ID|CANCELLED by 0|00:00:00|0:0|/w/c.out")
    assert slurm.run("status").splitlines() == [
        "A  100  COMPLETED  00:02:00",
        "B  101  FAILED  1-00:00:12",
        "    exit code 1  /w/b|1.out",
        "C  102  CANCELLED",
    ]


def test_status_of_an_array(slurm):
    rows = ["ID_1|COMPLETED|00:00:09|0:0|/w/1", "ID_2|OUT_OF_MEMORY|00:00:10|0:125|/w/2"]
    rows += [f"ID_{i}|FAILED|00:00:01|2:0|" for i in range(3, 7)]
    slurm.started({}, "A", A="\n".join([*rows, "ID_[7-9]|PENDING|00:00:00|0:0|"]))
    assert slurm.run("status").splitlines() == [
        "A  100  4 FAILED, 3 PENDING, 1 COMPLETED, 1 OUT_OF_MEMORY  00:00:10",
        "    100_2  signal 125  /w/2",
        "    100_3  exit code 2",
        "    100_4  exit code 2",
        "    and 2 more",
    ]


def test_resume_after_completed_task_of_active_array(slurm):
    # Task 1 finished, although the rest of the array is still running.
    slurm.started({"B": "afterok:A_1"}, "A", "B",
                  A="ID_1|COMPLETED\nID_2|RUNNING", B="FAILED")
    slurm.run("resume")
    assert slurm.log() == ["sbatch B.sh"]
    assert Suite.load_yaml("w.yaml").job_ids["A"] == "100"


def test_resume_skips_unreachable_task_dependency(slurm):
    slurm.started({"B": "afterok:A_1"}, "A", "B",
                  A="ID_1|FAILED\nID_2|RUNNING", B="CANCELLED by 0")
    assert "skip    B" in slurm.run("resume")
    assert slurm.log() == []


def test_resume_keeps_dependency_on_running_task(slurm):
    slurm.started({"B": "afterok:A_2"}, "A", "B",
                  A="ID_1|COMPLETED\nID_2|RUNNING", B="FAILED")
    out = slurm.run("resume", "--dry-run")
    assert "--dependency=afterok:100_2" in out
    assert slurm.log() == []


def test_resume_after_completed_external_array_task(slurm):
    with open("slurm/100", "w") as fid:
        fid.write("PENDING")
    slurm.started({"B": "afterok:100_1"}, "B", B="FAILED")
    with open("slurm/100", "w") as fid:
        fid.write("100_1|COMPLETED\n100_2|FAILED")
    slurm.run("resume")
    assert slurm.log() == ["sbatch B.sh"]


def test_delay_after_a_task_of_a_finished_array(slurm):
    slurm.started({"B": "after:A_1+10"}, "A", "B",
                  A="ID_1|COMPLETED\nID_2|COMPLETED", B="FAILED")
    slurm.run("resume")
    assert slurm.log() == ["sbatch B.sh"]


def test_task_of_an_array_that_was_cancelled_as_a_group(slurm):
    # A can't start, so Slurm cancelled it before any task had its own row
    slurm.started({"A": "afternotok:P", "B": "afterok:A_1"}, "P", "A", "B",
                  P="COMPLETED", A="ID_[1-5]|CANCELLED by 0", B="CANCELLED by 0")
    assert "skip    B" in slurm.run("resume")
    assert slurm.log() == []


# What becomes of B, which waits for task 1 of an array: it starts at once
# ("go"), still has to wait ("wait") or can't start any more ("skip").
TASK_1 = {
    #                    afterok afternotok afterany  after   after+10
    "1|COMPLETED":      ("go",   "skip",    "go",     "go",   "wait"),
    "1|FAILED":         ("skip", "go",      "go",     "go",   "wait"),
    "[1,3]|CANCELLED":  ("skip", "go",      "go",     "go",   "wait"),
    "1|RUNNING":        ("wait", "wait",    "wait",   "wait", "wait"),
    "[1,3]|PENDING":    ("wait", "wait",    "wait",   "wait", "wait"),
}
KINDS = ("afterok:{}_1", "afternotok:{}_1", "afterany:{}_1", "after:{}_1", "after:{}_1+10")


@pytest.mark.parametrize("external", [False, True])
@pytest.mark.parametrize("rest", ["RUNNING", "PENDING", "COMPLETED", "FAILED"])
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("task", TASK_1)
def test_waiting_for_one_task(task, kind, rest, external):
    dependency = kind.format("100" if external else "A")
    jobs = {"B": "B.sh"} if external else {"A": "A.sh", "B": "B.sh"}
    rows = f"100_{task}\n100_2|{rest}\n101|FAILED\n".encode()
    with patch("subprocess.check_output", return_value=rows):
        states = Slurm().states(["100", "101"], include_tasks=True)
    plan = plan_resume(Workflow({"B": dependency}, jobs), {"A": "100", "B": "101"}, states)

    expected = TASK_1[task][KINDS.index(kind)]
    if states["100"].finished:
        if not external and states["100"].failed:
            expected = "wait"  # for the new array
        elif kind.endswith("+10"):
            expected = "go"
    if expected == "skip":
        assert plan.skip == ["B"]
    else:
        left = plan.submit["B"]
        assert (left and left.render({"A": "100"})) == (
            kind.format("100") if expected == "wait" else None
        )


def write(path, text):
    with open(path, "w") as fid:
        fid.write(text)


@pytest.mark.parametrize("state", ["RUNNING", "PENDING"])
def test_active_job_that_is_not_in_the_file_any_more(slurm, state):
    slurm.started({"B": "afterany:A"}, "A", "B", A="FAILED", B=state)
    slurm.write("jobs: {A: A.sh, B2: B.sh}\ndependency: {B2: 'afterany:A'}\n")
    assert "B (101)" in slurm.run("resume", ok=False)
    assert slurm.log() == []
    write("slurm/101", "COMPLETED")
    slurm.run("resume")
    assert slurm.log() == ["sbatch A.sh", "sbatch --dependency=afterany:102 B.sh"]


def test_replaced_jobs_are_cancelled_last_one_first(slurm):
    # otherwise C could start as soon as B is cancelled
    slurm.started({"B": "afterok:A", "C": "afterany:B"}, "A", "B", "C", A="FAILED")
    slurm.run("resume")
    assert slurm.log()[0] == "scancel 102 101"


def test_job_that_starts_before_it_can_be_replaced(slurm):
    slurm.started({"B": "afterok:A"}, "A", "B", A="COMPLETED")
    write("starts", "101")
    assert "B (101)" in slurm.run("resume", "--rerun", "A", ok=False)
    assert slurm.log() == ["scancel 101"]
    assert os.listdir("w.runs") == ["run-001.yaml"]


@pytest.mark.parametrize("state", ["COMPLETED", "RUNNING"])
def test_any_of_that_was_met_by_a_kept_job(slurm, state):
    slurm.started({"C": "afterok:A?afterok:B"}, "A", "B", "C",
                  A="COMPLETED", B="FAILED", C=state)
    slurm.run("resume")
    assert slurm.log() == ["sbatch B.sh"]


def test_waiting_job_whose_dependency_was_removed(slurm):
    slurm.started({"B": "afterok:A"}, "A", "B", A="FAILED")
    slurm.write("jobs: {A: A.sh, B: B.sh}\n")
    assert "replace B" in slurm.run("resume")
    assert slurm.log() == ["scancel 101", "sbatch A.sh", "sbatch B.sh"]


def test_waiting_job_whose_dependency_was_changed(slurm):
    dep = {"C": "afterok:A"}
    slurm.started(dep, "A", "B", "C", A="RUNNING", B="RUNNING")
    slurm.write("jobs: {A: A.sh, B: B.sh, C: C.sh}\ndependency: {C: 'afterok:A:B'}\n")
    slurm.run("resume")
    assert slurm.log() == ["scancel 102", "sbatch --dependency=afterok:100:101 C.sh"]


@pytest.mark.parametrize("dependency", [
    "afterok:A:B", "afterok:A,afterany:B", "afterok:A?afterok:B", "after:B+5", "singleton"])
def test_waiting_job_with_the_same_dependency_is_kept(slurm, dependency):
    slurm.started({"C": dependency}, "A", "B", "C", A="COMPLETED", B="RUNNING")
    assert "nothing to submit" in slurm.run("resume")
    assert slurm.log() == []


def test_waiting_job_that_can_never_start(slurm):
    dep = {"ok": "afterok:A", "bad": "afternotok:A", "end": "afterany:ok:bad"}
    slurm.started(dep, "A", "ok", "bad", "end", A="COMPLETED", ok="FAILED")
    assert "skip    bad" in slurm.run("resume")
    assert slurm.log() == ["scancel 103 102", "sbatch ok.sh",
                           "sbatch --dependency=afterany:104 end.sh"]


def test_only_a_job_that_can_never_start_is_left(slurm):
    slurm.started({"bad": "afternotok:A"}, "A", "bad", A="COMPLETED")
    assert "is cancelled" in slurm.run("resume")
    assert slurm.log() == ["scancel 101"]
    assert os.listdir("w.runs") == ["run-001.yaml"]
    assert "nothing to submit" in slurm.run("resume")


def test_parsable_from_an_older_version_is_no_change(slurm):
    slurm.write("jobs: {A: 'sbatch -p x --parsable A.sh'}\n")
    slurm.run("submit")
    slurm.set(A="COMPLETED")
    path = "w.runs/run-001.yaml"
    with open(path) as fid:
        text = fid.read()
    write(path, text.replace("sbatch --parsable -p", "sbatch -p"))
    assert "changed" not in slurm.run("resume")


def test_waiting_job_with_aftercorr_is_kept(slurm):
    # its other tasks can still start
    write("slurm/100", "PENDING")
    slurm.started({"B": "aftercorr:100"}, "B")
    write("slurm/100", "100_1|COMPLETED\n100_2|FAILED")
    assert "keep    B" in slurm.run("resume")
    assert slurm.log() == []


def test_job_that_slurm_requeued(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="PREEMPTED")
    write("requeued", "101")
    assert "keep    B" in slurm.run("resume")
    assert slurm.log() == []


def test_external_job_unknown_to_slurm(slurm):
    write("slurm/100", "RUNNING")
    slurm.started({"B": "afterok:100", "C": "afterok:B"}, "B", "C", B="FAILED")
    write("slurm/100", "")
    assert "no record of: 100" in slurm.run("resume", ok=False)
    assert slurm.log() == []  # C must not be cancelled


def test_two_resumes_at_the_same_time(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="FAILED")
    first, second = Suite.load_yaml("w.yaml"), Suite.load_yaml("w.yaml")
    plan = second.plan_resume()
    first.resume()
    slurm.log()
    with pytest.raises(ValueError, match="run-002.yaml"):
        second.resume(plan=plan)
    assert slurm.log() == []


def test_resume_while_another_one_is_starting(slurm):
    slurm.started(CHAIN, "A", "B", "C", A="COMPLETED", B="FAILED")
    write("w.runs/run-002.yaml", "")  # reserved, no job submitted yet
    assert "run-002.yaml" in slurm.run("resume", ok=False)
    assert slurm.log() == []


def test_sbatch_wait_with_a_failing_job(slurm):
    slurm.write("jobs: {A: 'sbatch --wait A.sh'}\n")
    slurm.run("submit")
    assert Suite.load_yaml("w.yaml").job_ids == {"A": "100"}


def test_task_that_the_array_does_not_have(slurm):
    rows = "\n".join(f"ID_{i}|COMPLETED" for i in range(1, 6))
    slurm.started({}, "A", A=rows)
    slurm.write("jobs: {A: A.sh, B: B.sh}\ndependency: {B: 'afterok:A_7'}\n")
    assert "A_7" in slurm.run("resume", ok=False)
    assert slurm.log() == []
    slurm.write("jobs: {A: A.sh, B: B.sh}\ndependency: {B: 'afterok:A_05'}\n")
    slurm.run("resume")
    assert slurm.log() == ["sbatch B.sh"]


def test_parsable_among_the_arguments_of_the_script():
    job = Workflow({}, {"A": "sbatch A.sh --parsable"}).jobs["A"]
    assert job.sbatch() == ["sbatch", "--parsable", "A.sh", "--parsable"]


def test_short_form_of_the_dependency_flag():
    with pytest.raises(ValueError, match="its own --dependency"):
        Workflow({"B": "afterok:A"}, {"A": "A.sh", "B": "sbatch --depend=afterok:9 B.sh"})
