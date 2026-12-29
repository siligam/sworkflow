# CLI Reference

All commands require `-f/--filename` or the `SFILE` environment variable to specify the workflow file.
The option can come before or after the command: `sworkflow -f workflow.yaml vis` or `sworkflow vis -f workflow.yaml`.
Problems such as a missing file, an unknown job name or a dependency cycle are reported as a one-line error (exit code 1) instead of a traceback.

```bash
export SFILE=workflow.yaml   # set once, all commands use it
```

---

## `sworkflow vis`

Print the dependency graph as plain text. The text is rendered locally; each job is indented by its depth and lists its predecessors.

```bash
sworkflow -f workflow.yaml vis [--pdf] [--rankdir LR|RL|TB|BT]
```

| Option | Default | Description |
|--------|---------|-------------|
| `--pdf` | off | Write a Graphviz PDF (`<workflow-name>-graph.pdf`, needs `dot`) instead of printing text |
| `--rankdir` | `LR` | Graph layout direction for the PDF (the text view ignores it). Aliases accepted: `right`/`left`/`down`/`up` |

**Example:**

```bash
sworkflow -f workflow.yaml vis
```

```
preprocess
    train  <- preprocess
        postprocess  <- train
```

For a Graphviz PDF, which also honors `--rankdir`:

```bash
sworkflow -f workflow.yaml vis --pdf --rankdir TB   # writes workflow-graph.pdf
```

This needs the Graphviz `dot` executable; from Python use `Suite.visualize(as_ascii=False)`.

---

## `sworkflow submit`

Submit all jobs to Slurm in dependency order. The job IDs go into a new file in the folder `<workflow-name>.runs`, e.g. `workflow.runs/run-001.yaml`, together with the name of the workflow file, the commands and the time. The workflow file itself is not changed.

```bash
sworkflow -f workflow.yaml submit [--dry-run] [--force]
```

| Option | Description |
|--------|-------------|
| `--dry-run` | Print the sbatch commands without executing them; uses fake job IDs and writes no file |
| `--force` | Submit everything again although there is a run already (refused by default to avoid duplicate jobs) |

Each job ID is saved as soon as it is known. If a later `sbatch` call fails, `resume` submits the rest.

**Recommended workflow:**

```bash
sworkflow -f workflow.yaml vis            # 1. visualize
sworkflow -f workflow.yaml submit --dry-run  # 2. check commands
sworkflow -f workflow.yaml submit         # 3. submit for real
```

---

## `sworkflow resume`

Submit what failed or is missing in the last run. Completed and active jobs are kept.

```bash
sworkflow -f workflow.yaml resume [--dry-run] [--rerun NAME]
```

| Option | Description |
|--------|-------------|
| `--dry-run` | Show the decision for each job and the commands, without running them (job states are still asked for) |
| `--rerun NAME` | Submit this job again even if it completed; can be repeated |

For example, after `train` failed:

```text
keep    preprocess  COMPLETED
submit  train  FAILED
replace postprocess  PENDING
```

- A job that waits for a resubmitted job is submitted again too, even if it completed, because its result came from the old run. With `?` (one condition is enough) it stays as it is if a job that is kept already meets a condition.
- If the old job is still waiting in the queue, it is cancelled first (`replace`). If it is already running, `resume` refuses and does nothing. If it starts in the very moment it should be cancelled, `resume` stops before submitting anything.
- A waiting job is also replaced if you changed its entry under `dependency`.
- A job that can't start any more is skipped, e.g. `afternotok:A` when `A` completed. If it is still waiting in the queue, it is cancelled.
- If you removed or renamed a job in the workflow file while its old Slurm job is still active, `resume` refuses and names it.
- If the workflow was resumed somewhere else in the meantime, `resume` refuses.
- A job array is submitted again as a whole, once all its tasks are over and at least one failed or never ran.
- A completed or active job is kept even if you changed its command in the workflow file. `resume` points this out; use `--rerun` to submit it again. A change inside the script itself is not noticed.
- If Slurm has no record of a job, `resume` refuses rather than guess. This happens in the first moments after submitting, or when the accounting record has expired. If you are sure the job is not running, name it with `--rerun`.

---

## `sworkflow cancel`

Cancel the jobs of the last run that are waiting or running. Shows them and asks first.

```bash
sworkflow -f workflow.yaml cancel [--dry-run] [--yes]
```

| Option | Description |
|--------|-------------|
| `--dry-run` | Show the jobs and the `scancel` commands without running them |
| `-y`, `--yes` | Don't ask |

`resume` submits the cancelled jobs again later. Jobs of an earlier run that was replaced with `submit --force` are not touched.

---

## `sworkflow status`

Query Slurm for the current state of the jobs of the last run. Job arrays are counted by state, e.g. `3 COMPLETED, 1 FAILED`. A job that `sacct` does not know (for example because its accounting record has expired) is shown as `UNKNOWN`.

`MISSING` are tasks of a job array that never started and that Slurm doesn't list any more, e.g. cancelled while they waited with `aftercorr`.

The last column is the run time, for a job array the one of the longest task. For failed jobs the exit code and the log file follow, for a job array those of the first three failed tasks:

```text
preprocess  1234  COMPLETED  00:02:29
train  1235  FAILED  00:00:12
    exit code 1  /work/project/slurm-1235.out
postprocess  1236  PENDING
```

The log file is only shown if your Slurm version reports it.

```bash
sworkflow -f workflow.yaml status [--vis]
```

| Option | Description |
|--------|-------------|
| `--vis` | Overlay job statuses on the dependency graph after printing the table |

---

## Dependency syntax

All standard Slurm dependency conditions are supported:

| Condition | Meaning |
|-----------|---------|
| `afterok` | Run after all predecessors complete successfully |
| `afterany` | Run after all predecessors finish (any exit status) |
| `afternotok` | Run after all predecessors have failed |
| `after` | Run after predecessors start (no status check) |
| `aftercorr` | Run after corresponding array tasks complete |
| `afterburstbuffer` | Run after burst buffer stage-out completes |
| `singleton` | Run once no other job with the same name is running |

Multiple predecessors are colon-separated: `afterok:B:C` means run after **both** B and C succeed.

Every name used under `dependency` must also be defined under `jobs`; an unknown name is an error. A name such as `A_10` means the job `A_10` if there is one, and otherwise task 10 of the job array `A`. Names made only of digits are not allowed.

### Existing Slurm jobs

An all-digit token refers to a job that is already in Slurm and is passed through unchanged:

```yaml
dependency:
  D: afterok:123456:C   # wait for existing job 123456 and for workflow job C
```

### Job arrays

`afterok:array` waits for all tasks of the array, `afterok:array_10` only for task 10. With `aftercorr`, each task of one array waits for the task with the same number in the other.

### Minute-offset syntax

Append `+n` to `after` to start `n` minutes after the predecessor starts. Slurm accepts this only with `after`:

```yaml
dependency:
  D: after:B+1   # D starts 1 minute after B starts
```

### Comma-separated conditions

Combine multiple conditions with a comma:

```yaml
dependency:
  D: afterok:A,afternotok:B   # D runs only if A succeeds AND B fails
```

Use `?` instead of `,` when any one condition is enough:

```yaml
dependency:
  D: afterok:A?afterok:B      # D runs if A OR B succeeds
```

Slurm accepts only one of the two separators in a dependency. With `?`, one job is enough even within `afterok:A:B`.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `command not found: sbatch` | Ensure Slurm is loaded: `module load slurm` |
| `vis --pdf` fails with "needs the Graphviz `dot` executable" | Install Graphviz and ensure `dot` is on PATH (e.g. `module load graphviz`) |
| Jobs stuck in PENDING | Check partition/account constraints; verify `--time`, `--mem`, `--account` flags |
| `Error: jobs not defined in 'jobs': ...` | A name in `dependency` has no entry under `jobs`; check for a typo |
| `Error: workflow was submitted before` | Use `resume` for what failed or is missing, or `submit --force` to submit everything again (earlier jobs keep running) |
| `Error: sacct not found on PATH` or `sacct failed` | Confirm `sacct` is enabled and you have permission to query accounting data |
| Branch stuck with `DependencyNeverSatisfied` | Cancel the unneeded branch: `scancel <job_id>` |
