"""Problems found while preparing 0.1.0, run through the CLI with a fake Slurm."""

import os
import stat

import pytest
import yaml
from click.testing import CliRunner

from sworkflow import Suite, cli
from sworkflow.runs import Run

WORKFLOW = """\
# my pipeline, please keep this comment
jobs:
  prep: prep.sh   # makes the input
  analyse: analyse.sh
dependency:
  analyse: afterok:prep
"""


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run the CLI in an empty folder where only the fake commands are on PATH."""
    monkeypatch.delenv("SFILE", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "bin").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))

    def _run(*args):
        result = CliRunner().invoke(cli, list(args))
        # a SystemExit is a clean exit; anything else would be a traceback
        assert result.exception is None or isinstance(result.exception, SystemExit), (
            repr(result.exception)
        )
        return result

    return _run


def fake(name, body):
    path = os.path.join("bin", name)
    with open(path, "w") as fid:
        fid.write("#!/bin/sh\n" + body + "\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)


def write(text, name="w.yaml"):
    with open(name, "w") as fid:
        fid.write(text)


def read(name="w.yaml"):
    with open(name) as fid:
        return fid.read()


@pytest.mark.parametrize("command", ["vis", "submit", "status"])
def test_filename_is_accepted_after_the_command(run, command):
    write(WORKFLOW)
    extra = ["--dry-run"] if command == "submit" else []
    result = run(command, "-f", "w.yaml", *extra)
    assert result.exit_code == 0, result.output


def test_filename_after_the_command_wins(run):
    write(WORKFLOW)
    write("jobs: {other: other.sh}", "other.yaml")
    assert "other" in run("-f", "w.yaml", "vis", "-f", "other.yaml").output


def test_shows_the_file_in_use_when_filename_overrides_sfile(run, monkeypatch):
    write(WORKFLOW)
    monkeypatch.setenv("SFILE", "elsewhere.yaml")
    result = run("-f", "w.yaml", "vis")
    assert result.exit_code == 0
    assert "elsewhere.yaml" not in result.output


def test_submit_without_sbatch_is_a_clean_error(run):
    write(WORKFLOW)
    result = run("-f", "w.yaml", "submit")
    assert result.exit_code == 1
    assert "sbatch" in result.output
    assert read() == WORKFLOW


@pytest.mark.parametrize("command", ["vis", "status"])
def test_failing_sacct_is_a_clean_error(run, command):
    write(WORKFLOW + "job_ids: {prep: '1', analyse: '2'}\n")
    fake("sacct", "exit 1")
    result = run("-f", "w.yaml", command)
    if command == "vis":  # doesn't ask Slurm
        assert result.exit_code == 0
        assert "prep" in result.output
    else:
        assert result.exit_code == 1
        assert "sacct" in result.output


def test_status_says_why_there_is_nothing_to_show(run):
    write(WORKFLOW)
    assert "not submitted" in run("-f", "w.yaml", "status").output
    write(WORKFLOW + "job_ids: {prep: '1', analyse: '2'}\n")
    result = run("-f", "w.yaml", "status")
    assert result.exit_code == 1
    assert "sacct" in result.output


def test_status_accepts_unquoted_job_ids(run):
    write(WORKFLOW + "job_ids:\n  prep: 1\n  analyse: 2\n")
    fake("sacct", "echo '1|COMPLETED'; echo '2|RUNNING'")
    result = run("-f", "w.yaml", "status")
    assert result.exit_code == 0
    assert "prep  1  COMPLETED" in result.output


def test_submit_drops_the_cluster_name_from_the_job_id(run):
    # "sbatch --parsable" prints "jobid;cluster" on a multi-cluster setup
    write(WORKFLOW)
    fake("sbatch", 'echo "$@" >> calls; echo "42;levante"')
    result = run("-f", "w.yaml", "submit")
    assert result.exit_code == 0, result.output
    assert Suite.load_yaml("w.yaml").job_ids == {"prep": "42", "analyse": "42"}
    assert "--dependency=afterok:42 " in read("calls")


@pytest.mark.parametrize("old", ["", "job_ids: {prep: '1', analyse: '2'}\n"])
def test_submit_leaves_the_workflow_file_alone(run, old):
    write(WORKFLOW + old)
    fake("sbatch", "echo 42")
    for _ in range(2):
        result = run("-f", "w.yaml", "submit", "--force")
        assert result.exit_code == 0, result.output
    assert read() == WORKFLOW + old
    assert sorted(os.listdir("w.runs")) == ["run-001.yaml", "run-002.yaml"]
    assert Suite.load_yaml("w.yaml").job_ids == {"prep": "42", "analyse": "42"}


def test_run_file_content(run):
    write(WORKFLOW)
    fake("sbatch", "echo 42")
    run("-f", "w.yaml", "submit")
    content = yaml.safe_load(read("w.runs/run-001.yaml"))
    assert content["workflow"] == "w.yaml"
    assert content["submitted"]
    assert content["jobs"]["analyse"] == {
        "id": "42",
        "command": "sbatch --parsable --dependency=afterok:42 analyse.sh",
    }


def test_yaml_and_yml_keep_their_own_runs(run):
    write("jobs: {a: a.sh}\n", "w.yaml")
    write("jobs: {a: a.sh}\n", "w.yml")
    fake("sbatch", "echo 1")
    assert run("-f", "w.yaml", "submit").exit_code == 0
    fake("sbatch", "echo 2")
    # not refused as a second submit of the same workflow
    result = run("-f", "w.yml", "submit")
    assert result.exit_code == 0, result.output
    assert sorted(os.listdir("w.runs")) == ["run-001.yaml", "run-002.yaml"]
    assert Suite.load_yaml("w.yaml").job_ids == {"a": "1"}
    assert Suite.load_yaml("w.yml").job_ids == {"a": "2"}


def test_resume_ignores_a_newer_run_of_the_other_file(run):
    write("jobs: {a: a.sh}\n", "w.yaml")
    write("jobs: {a: a.sh}\n", "w.yml")
    fake("sbatch", "echo 1")
    run("-f", "w.yaml", "submit")
    run("-f", "w.yml", "submit")
    first = Run.create("w.yaml", resumes="run-001.yaml")
    assert first.path == os.path.join("w.runs", "run-003.yaml")
    first.add("a", "3", ["sbatch", "a.sh"])
    with pytest.raises(ValueError, match="run-003.yaml"):
        Run.create("w.yaml", resumes="run-001.yaml")


def test_run_from_an_older_version_without_the_workflow_name(run):
    write("jobs: {a: a.sh}\n", "w.yml")
    os.mkdir("w.runs")
    write("jobs: {a: {id: '7', command: sbatch a.sh}}\n", "w.runs/run-001.yaml")
    assert Suite.load_yaml("w.yml").job_ids == {"a": "7"}
    assert run("-f", "w.yml", "submit").exit_code == 1  # still refused


def test_answer_without_a_job_id_is_a_clean_error(run):
    write(WORKFLOW)
    fake("sbatch", "echo hello")
    result = run("-f", "w.yaml", "submit")
    assert result.exit_code == 1
    assert "hello" in result.output


def test_damaged_run_file_is_a_clean_error(run):
    write(WORKFLOW)
    os.mkdir("w.runs")
    write("jobs: {prep: 12}\n", "w.runs/run-001.yaml")
    result = run("-f", "w.yaml", "status")
    assert result.exit_code == 1
    assert "run-001.yaml" in result.output


def test_empty_dependency_section(run):
    write("dependency:\njobs:\n  a: a.sh\n")
    result = run("-f", "w.yaml", "vis")
    assert result.exit_code == 0
    assert "a" in result.output


@pytest.mark.parametrize(
    "text",
    [
        "- a\n- b\n",
        "jobs: [a, b]\n",
        "jobs:\n  a:\n",
        "jobs: {a: a.sh, b: b.sh}\ndependency:\n  b:\n",
        "jobs: {a: a.sh, b: b.sh}\ndependency:\n  b: [a]\n",
    ],
)
@pytest.mark.parametrize("command", [["vis"], ["submit", "--dry-run"]])
def test_malformed_file_is_a_clean_error(run, text, command):
    write(text)
    result = run("-f", "w.yaml", *command)
    assert result.exit_code == 1
    assert "Error" in result.output


def test_space_after_the_comma(run):
    write("jobs: {a: a.sh, b: b.sh, c: c.sh}\ndependency:\n  c: afterok:a, afterany:b\n")
    result = run("-f", "w.yaml", "submit", "--dry-run")
    assert result.exit_code == 0, result.output
    assert "--dependency=afterok:" in result.output
    assert ", afterany" not in result.output


@pytest.mark.parametrize("command, ok", [
    ("analyse.sh -d data", True),
    ("sbatch -d afterok:7 analyse.sh", False),
    ("sbatch -dafterok:7 analyse.sh", False),
    ("sbatch --dependency afterok:7 analyse.sh", False),
])
def test_only_slurms_own_dependency_flag_is_refused(run, command, ok):
    write(f"jobs: {{a: a.sh, b: '{command}'}}\ndependency: {{b: 'afterok:a'}}\n")
    result = run("-f", "w.yaml", "submit", "--dry-run")
    assert (result.exit_code == 0) is ok, result.output


def test_job_name_that_yaml_reads_as_a_boolean(run):
    write("jobs: {no: a.sh}\n")
    result = run("-f", "w.yaml", "vis")
    assert result.exit_code == 1
    assert "quotes" in result.output


def test_second_submit_names_the_command_line_option(run):
    write(WORKFLOW + "job_ids: {prep: '1', analyse: '2'}\n")
    result = run("-f", "w.yaml", "submit")
    assert result.exit_code == 1
    assert "--force" in result.output
