import shutil
import subprocess
from graphlib import CycleError

import click
import graphviz
import yaml

from . import Suite
from .slurm import MISSING

"""

sworkflow --filename name.yaml vis
sworkflow --filename name.yaml vis --pdf --rankdir TB
export SFILE=name.yaml
sworkflow vis --rankdir 'TB'
sworkflow submit --dry-run
sworkflow submit
sworkflow resume
sworkflow cancel
SFILE=other.yaml sworkflow vis

"""


class Config:
    def __init__(self):
        self.filename = None
        self.from_env = False

    def load(self):
        """Load and validate the workflow file, turning failures into CLI errors."""
        if not self.filename:
            raise click.UsageError(
                "no workflow file: use -f/--filename or set the SFILE environment variable"
            )
        if self.from_env:
            click.echo(f"suite definition: {self.filename}\n")
        try:
            suite = Suite.load_yaml(self.filename)
            suite.workflow()
        except CycleError as e:  # a ValueError too, so it has to come first
            raise click.ClickException("dependency cycle: " + " -> ".join(e.args[1]))
        except (OSError, ValueError, yaml.YAMLError) as e:
            raise click.ClickException(str(e))
        return suite


pass_config = click.make_pass_decorator(Config, ensure=True)


def _set_filename(ctx, param, value):
    if value:
        config = ctx.ensure_object(Config)
        config.filename = value
        config.from_env = False


# so that `sworkflow vis -f name.yaml` works as well as `sworkflow -f name.yaml vis`
filename_option = click.option(
    "-f",
    "--filename",
    type=click.Path(),
    expose_value=False,
    callback=_set_filename,
    help="yaml file containing job dependency",
)


@click.group()
@click.option(
    "-f",
    "--filename",
    envvar="SFILE",
    type=click.Path(),
    help="yaml file containing job dependency",
)
@click.pass_context
def cli(ctx, filename):
    """slurm job dependency management

    Define task dependencies in a yaml file. Visualize the dependency graph to
    ensure expected workflow and then submit the job to slurm. Check the status
    of the submitted job.

    NOTE: All commands need a workflow file. Either provide the
    `-f/--filename` option, before or after the command, or set the
    environment variable `SFILE`.
    """
    config = ctx.ensure_object(Config)
    config.filename = filename
    source = ctx.get_parameter_source("filename")
    config.from_env = source is click.core.ParameterSource.ENVIRONMENT


@cli.command("vis")
@filename_option
@click.option(
    "--rankdir",
    default="LR",
    show_default=True,
    help="direction of graph layout, LR|RL|TB|BT",
)
@click.option(
    "--pdf",
    is_flag=True,
    help="write a Graphviz PDF (<name>-graph.pdf, needs `dot`) instead of text",
)
@pass_config
def visualize(ctx, rankdir, pdf):
    """Visualize the task dependency as described in the yaml file.

    Prints a plain-text graph, or with `--pdf` writes a Graphviz PDF next to
    the current directory. Change the PDF layout with `--rankdir`; it also
    accepts `right|left|down|up` as parameters.
    """
    mapper = {
        "LR": ("lr", "r", "right", "forward", "forwards"),
        "RL": ("rl", "l", "left", "backward", "backwards"),
        "TB": ("tb", "d", "down", "downward", "downwards"),
        "BT": ("bt", "u", "up", "upward", "upwards"),
    }
    rank = rankdir.lower()
    for name, options in mapper.items():
        if rank in options:
            target = name
            break
    else:
        target = None
    if target is None:
        click.echo(f"{rankdir} is not valid, using default LeftRight layout.")
        target = "LR"
    suite = ctx.load()
    if not pdf:
        suite.visualize(rankdir=target)
        return
    try:
        path = suite.visualize(rankdir=target, as_ascii=False, view_pdf=False)
    except graphviz.ExecutableNotFound:
        raise click.ClickException(
            "--pdf needs the Graphviz `dot` executable on PATH "
            "(e.g. `module load graphviz`, `conda install graphviz`)"
        )
    click.echo(f"wrote {path}")


def _run(action, **options):
    """Submit or resume, turning failures into CLI errors."""
    try:
        return action(**options)
    except ValueError as e:
        raise click.ClickException(str(e))
    except subprocess.CalledProcessError as e:
        raise click.ClickException(
            f"Slurm command failed: {e}\nIf some jobs were submitted before that, "
            "`sworkflow resume` submits the rest."
        )
    except FileNotFoundError as e:
        raise click.ClickException(
            f"command not found: {e.filename} (is Slurm loaded, e.g. `module load slurm`?)"
        )
    except OSError as e:
        raise click.ClickException(str(e))


@cli.command()
@filename_option
@click.option(
    "--dry-run", is_flag=True, help="simulates job submission with Fake job-ids"
)
@click.option(
    "--force", is_flag=True, help="submit everything again even if there is a run already"
)
@pass_config
def submit(ctx, dry_run, force):
    """Submits all jobs to slurm and records the job-ids of this run

    The record goes into the folder <workflow-name>.runs next to the yaml file,
    which itself is not changed. `--dry-run` prints the sbatch commands with
    fake job-ids and writes nothing. A workflow that was submitted before is
    refused unless `--force`; see also `resume`.
    """
    suite = ctx.load()
    click.echo(_run(suite.submit, dry_run=dry_run, force=force))


@cli.command()
@filename_option
@click.option(
    "--dry-run", is_flag=True, help="shows what would be done, without doing it"
)
@click.option(
    "--rerun",
    metavar="NAME",
    multiple=True,
    help="submit this job again even if it completed; can be repeated",
)
@pass_config
def resume(ctx, dry_run, rerun):
    """Submits what failed or is missing in the last run

    Completed and active jobs are kept. Jobs that wait for a resubmitted job are
    submitted again too; if the old one is still waiting, it is cancelled.
    """
    suite = ctx.load()
    plan = _run(suite.plan_resume, rerun=rerun)
    for name in suite.workflow().jobs:
        if name in plan.submit:
            action = "replace" if name in plan.cancel else "submit"
        else:
            action = "keep" if name in plan.keep else "skip"
        state = plan.states.get(name, "not submitted")
        note = "  (can't start any more)" if action == "skip" else ""
        if action == "skip" and name in plan.cancel:
            note = "  (can't start any more, is cancelled)"
        if name in plan.changed:
            note = f"  (command changed since then; --rerun {name} submits it again)"
        click.echo(f"{action:<8}{name}  {state}{note}")
    if not (plan.submit or plan.cancel):
        click.echo("nothing to submit")
        return
    click.echo(_run(suite.resume, dry_run=dry_run, plan=plan))


@cli.command()
@filename_option
@click.option(
    "--dry-run", is_flag=True, help="shows what would be cancelled, without doing it"
)
@click.option("-y", "--yes", is_flag=True, help="don't ask before cancelling")
@pass_config
def cancel(ctx, dry_run, yes):
    """Cancels the jobs of the last run that are waiting or running

    Shows them and asks first. `resume` submits them again later.
    """
    suite = ctx.load()
    active = _run(suite.active)
    if not active:
        click.echo("nothing to cancel")
        return
    for name, state in active.items():
        click.echo(f"{name}  {suite.job_ids[name]}  {state}")
    if not (dry_run or yes):
        click.confirm("cancel these jobs?", abort=True)
    _run(suite.cancel, dry_run=dry_run)
    if not dry_run:
        click.echo("cancelled")


MAX_LOGS = 3


def _details(tasks):
    """Return the run time of a job, and lines about what failed."""
    times = [t.elapsed for t in tasks if t.ran and t.elapsed]
    # "1-00:00:00" is longer than "23:00:00", in both senses
    longest = max(times, key=lambda t: (len(t), t), default="")
    failed = [
        t for t in tasks if t.failed and (t.ran or t.state == MISSING) and (t.reason or t.log)
    ]
    lines = []
    for task in failed[:MAX_LOGS]:
        parts = [task.id if len(tasks) > 1 else "", task.reason, task.log]
        lines.append("    " + "  ".join(filter(None, parts)))
    if len(failed) > MAX_LOGS:
        lines.append(f"    and {len(failed) - MAX_LOGS} more")
    return longest, lines


@cli.command()
@filename_option
@click.option("--vis", is_flag=True, help="shows status in graph visualization")
@pass_config
def status(ctx, vis):
    """Gets the current status of the submitted job suite by querying slurm
    controller.

    Shows the state and the run time of each job, for a job array the longest
    one. For failed jobs also the exit code and the log file.
    """
    suite = ctx.load()
    try:
        res = suite.update_status()
    except subprocess.CalledProcessError as e:
        raise click.ClickException(f"sacct failed: {e}")
    if not res and suite.job_ids and shutil.which("sacct") is None:
        raise click.ClickException(
            "sacct not found on PATH, can't ask Slurm for the job states"
        )
    if not res:
        click.echo(f"not submitted yet: no run of {ctx.filename} found")
    for name, job_id, state in res:
        longest, lines = _details(suite.tasks.get(name, []))
        row = [name, job_id, state or "UNKNOWN", longest]
        click.echo("  ".join(filter(None, row)))
        for line in lines:
            click.echo(line)
    if vis:
        suite.visualize()
