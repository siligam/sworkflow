"""Problems found while preparing 0.1.0, run through the CLI with a fake Slurm."""

import os
import stat

import pytest
import yaml
from click.testing import CliRunner

from sworkflow import cli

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
    if command == "vis":  # the graph itself doesn't need Slurm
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
    assert yaml.safe_load(read())["job_ids"] == {"prep": "42", "analyse": "42"}
    assert "--dependency=afterok:42 " in read("calls")


def test_submit_keeps_the_rest_of_the_file(run):
    write(WORKFLOW)
    fake("sbatch", "echo 42")
    run("-f", "w.yaml", "submit")
    assert read().startswith(WORKFLOW)
    run("-f", "w.yaml", "submit", "--force")
    assert read().startswith(WORKFLOW)
    assert read().count("job_ids:") == 1
    assert yaml.safe_load(read())["job_ids"] == {"prep": "42", "analyse": "42"}


@pytest.mark.parametrize(
    "job_ids",
    [
        "job_ids: {prep: '1'}\n",
        "job_ids:\n  prep: '1'\n\n",
        "job_ids:\n# old run\n  prep: '1'\n",
    ],
)
def test_submit_replaces_job_ids_in_the_middle_of_the_file(run, job_ids):
    write(job_ids + WORKFLOW)
    fake("sbatch", "echo 42")
    result = run("-f", "w.yaml", "submit", "--force")
    assert result.exit_code == 0, result.output
    assert "please keep this comment" in read()
    data = yaml.safe_load(read())
    assert data["job_ids"] == {"prep": "42", "analyse": "42"}
    assert data["dependency"] == {"analyse": "afterok:prep"}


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
