# Quick Start

## 1. Define your workflow

Create a `workflow.yaml` file describing the dependencies between your jobs:

```yaml
dependency:
  train: afterok:preprocess
  postprocess: afterok:train

jobs:
  preprocess: preprocess.sh
  train: train.sh
  postprocess: postprocess.sh
```

The `dependency` section maps each job to a Slurm dependency string.
The `jobs` section maps each job name to the shell command or script used to submit it.

!!! tip
    If a job command does not include `sbatch`, it is prepended automatically.
    You can pass raw `sbatch` flags directly, e.g. `--mem=40G my_script.sh`.
    Every job named under `dependency` must be defined under `jobs`; an unknown name (usually a typo) is an error.

## 2. Visualize the graph

Before submitting, render the dependency graph to verify it looks correct:

```bash
sworkflow -f workflow.yaml vis
```

Output (plain text; each job is indented by its depth and lists its predecessors):

```
preprocess
    train  <- preprocess
        postprocess  <- train
```

## 3. Dry-run

Check the exact `sbatch` commands that will be generated without running anything:

```bash
sworkflow -f workflow.yaml submit --dry-run
```

Output (the job IDs are fake; a dry run does not touch `workflow.yaml`):

```
preprocess=$(sbatch --parsable preprocess.sh)
train=$(sbatch --parsable --dependency=afterok:576 train.sh)
postprocess=$(sbatch --parsable --dependency=afterok:627 postprocess.sh)
{'preprocess': '576', 'train': '627', 'postprocess': '655'}
```

## 4. Submit

```bash
sworkflow -f workflow.yaml submit
```

Job IDs are printed and recorded in `workflow.runs/run-001.yaml`, so `status` and `resume` can find them later. Your `workflow.yaml` is not changed.
Running `submit` again is refused, to avoid duplicate jobs; add `--force` to submit everything anyway.

## 5. Check status

```bash
sworkflow -f workflow.yaml status
```

For a failed job it also shows the exit code and the log file:

```
preprocess  1234  COMPLETED  00:02:29
train  1235  FAILED  00:00:12
    exit code 1  /work/project/slurm-1235.out
postprocess  1236  PENDING
```

## 6. Resume after a failure

Fix the problem, then submit only what failed and what depends on it:

```bash
sworkflow -f workflow.yaml resume --dry-run   # look first
sworkflow -f workflow.yaml resume
```

The rules are in the [CLI reference](cli.md#sworkflow-resume).

## 7. Cancel

Cancel everything that is still waiting or running. It shows the jobs and asks first:

```bash
sworkflow -f workflow.yaml cancel
```

## Using the `SFILE` environment variable

Set `SFILE` once to avoid repeating `-f workflow.yaml` on every command:

```bash
export SFILE=workflow.yaml
sworkflow vis
sworkflow submit --dry-run
sworkflow submit
sworkflow status
sworkflow resume
sworkflow cancel
```

---

## YAML schema

```yaml
dependency:        # map[job] -> "<condition>:<dep1>[:<dep2>...]"
  train: afterok:preprocess
  eval: afterany:train:postprocess

jobs:              # map[job] -> shell command or path to script
  preprocess: preprocess.sh
  train: train.sh
  postprocess: postprocess.sh
  eval: eval.sh
```

See [Dependency syntax](cli.md#dependency-syntax) for the full list of supported conditions.

---

## Python API

You can also define and run workflows entirely in Python:

```python
import sworkflow

dependency = {
    "train": "afterok:preprocess",
    "postprocess": "afterok:train",
}

jobs = {
    "preprocess": "preprocess.sh",
    "train": "train.sh",
    "postprocess": "postprocess.sh",
}

suite = sworkflow.Suite(dependency, jobs)

suite.visualize(as_ascii=True)      # print ASCII graph
suite.submit()                       # submit; saves submit.yaml and submit.runs/run-001.yaml
suite.update_status()                # query sacct for current state
suite.resume()                       # submit only what failed or is missing
suite.cancel()                       # cancel what is waiting or running, without asking
```

`submit(dry_run=True)` prints the commands and returns fake IDs without storing them on the suite or writing a file.
`submit()` on a suite that was submitted before raises `ValueError`; pass `force=True` to submit again.

### Reload a submitted workflow

`submit()` records the job IDs next to the workflow file. Reload it later to check status:

```python
suite = sworkflow.Suite.load_yaml("submit.yaml")
suite.update_status()
print(suite.status)
print(suite.tasks)      # run times, exit codes and log files
```

### Load from YAML

```python
suite = sworkflow.Suite.load_yaml("workflow.yaml")
suite.visualize()
suite.submit()
```
