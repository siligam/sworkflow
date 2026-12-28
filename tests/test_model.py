from graphlib import CycleError

import pytest

from sworkflow.model import Workflow
from sworkflow.utils import ascii_graph, in_jupyter


def workflow(dependency, *names):
    return Workflow(dependency, {name: f"{name}.sh" for name in names})


def render(text, *names, job="x"):
    """Dependency of one job as Slurm gets it, with IDs like <A>."""
    jobs = workflow({job: text}, job, *names).jobs
    return jobs[job].dependency.render({name: f"<{name}>" for name in jobs})


@pytest.mark.parametrize("text, expected", [
    ("afterok:A", "afterok:<A>"),
    ("afterok:A:B", "afterok:<A>:<B>"),
    ("afterok:A,afternotok:B", "afterok:<A>,afternotok:<B>"),
    ("afterok:A, afterany:B", "afterok:<A>,afterany:<B>"),
    ("afterok:A?afterany:B", "afterok:<A>?afterany:<B>"),
    ("after:A+5", "after:<A>+5"),
    ("afterok:A_10", "afterok:<A>_10"),
    ("after:A_10+5", "after:<A>_10+5"),
    ("singleton", "singleton"),
    ("afterok:123456", "afterok:123456"),
    ("afterok:123456_7", "afterok:123456_7"),
    ("afterok:123456:A", "afterok:123456:<A>"),
])
def test_dependency_for_slurm(text, expected):
    assert render(text, "A", "B") == expected


def test_names_with_underscore_dot_and_dash():
    names = ("pre_process", "pre.v1", "a-b", "a[0]", "a{b}")
    assert render("afterok:" + ":".join(names), *names) == "afterok:" + ":".join(
        f"<{n}>" for n in names
    )


def test_job_name_that_looks_like_an_array_task():
    assert render("afterok:member_1:member_2", "member_1", "member_2") == (
        "afterok:<member_1>:<member_2>"
    )
    assert render("after:member_1+5", "member_1") == "after:<member_1>+5"


def test_defined_job_wins_over_array_task():
    assert render("afterok:A_1:A_2", "A", "A_1") == "afterok:<A_1>:<A>_2"


@pytest.mark.parametrize("text, message", [
    ("aftrok:A", "unknown condition 'aftrok'"),
    ("A", "unknown condition 'A'"),
    ("afterok", "needs a job name"),
    ("afterok:", "needs a job name"),
    ("afterok:A:", "needs a job name"),
    ("singleton:A", "takes no job names"),
    ("afterok:A,afterok:B?afterok:A", "can't be combined"),
    ("afterok:C", "jobs not defined in 'jobs': C"),
    ("afterok:C_1", "jobs not defined in 'jobs': C_1"),
])
def test_mistakes(text, message):
    with pytest.raises(ValueError, match=message):
        render(text, "A", "B")


def test_all_undefined_jobs_are_listed():
    with pytest.raises(ValueError, match="z, y$"):
        workflow({"x": "afterok:y", "z": "afterok:x"}, "x")


def test_numeric_job_name():
    with pytest.raises(ValueError, match="plain number"):
        workflow({}, "123")


def test_unbalanced_quote_names_the_job():
    with pytest.raises(ValueError, match="command of 'a'"):
        Workflow({}, {"a": "--wrap='sleep"})


def test_order_and_predecessors():
    w = workflow({"D": "afterok:B:C,afterany:B", "B": "afterok:A", "C": "afterok:A"},
                 "D", "C", "B", "A", "single")
    order = list(w.jobs)
    assert sorted(order) == ["A", "B", "C", "D", "single"]
    assert order.index("A") < order.index("B") < order.index("D")
    assert order.index("A") < order.index("C") < order.index("D")
    assert w.jobs["D"].predecessors == ["B", "C"]


def test_cycle():
    with pytest.raises(CycleError):
        workflow({"A": "afterok:B", "B": "afterok:A"}, "A", "B")


def test_without_commands_every_job_sleeps():
    w = Workflow({"B": "afterok:A:12", "C": "after:A_1"}, {})
    assert sorted(w.jobs) == ["A", "B", "C"]
    assert w.jobs["A"].sbatch() == ["sbatch", "--parsable", "--wrap=sleep 2"]


@pytest.mark.parametrize("command, expected", [
    ("a.sh", ["sbatch", "--parsable", "--dependency=D", "a.sh"]),
    ("sbatch a.sh", ["sbatch", "--parsable", "--dependency=D", "a.sh"]),
    ("sbatch --parsable a.sh", ["sbatch", "--dependency=D", "--parsable", "a.sh"]),
    ("env X=1 sbatch a.sh",
     ["env", "X=1", "sbatch", "--parsable", "--dependency=D", "a.sh"]),
])
def test_sbatch_command(command, expected):
    assert Workflow({}, {"a": command}).jobs["a"].sbatch("D") == expected


def test_own_dependency_flag_kept_without_entry():
    job = Workflow({}, {"a": "sbatch --dependency=afterok:9 a.sh"}).jobs["a"]
    assert job.sbatch() == ["sbatch", "--parsable", "--dependency=afterok:9", "a.sh"]


def test_ascii_graph():
    w = workflow({"b": "afterok:a", "c": "afterany:a:b"}, "a", "b", "c")
    assert ascii_graph(w) == "a\n    b  <- a\n        c  <- a, b"
    assert ascii_graph(w, str.upper).startswith("A\n")


def test_not_in_jupyter():
    assert in_jupyter() is False
