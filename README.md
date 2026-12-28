# sworkflow

A lightweight Python toolkit for composing, visualizing, and submitting **Slurm job workflows** with complex dependencies.

Instead of writing fragile Bash scripts with nested `sbatch --dependency` calls, `sworkflow` lets you
**declare dependencies** cleanly in Python or YAML, visualize them as a graph, and submit jobs in the
correct order.

## ❓ Why sworkflow?

Traditional Bash or “Python-flavored Bash” workflows for Slurm often suffer from:

- Fragile chaining: manual `sbatch --dependency` wiring, brittle string parsing
- Hard fan-in/out: merging branches and complex DAGs is error-prone
- Little validation/visibility: cycles and typos appear late at submit/run time
- Poor reuse: copy-pasted scripts with ad-hoc parameters

`sworkflow` addresses this by:

- Declarative DAGs: dependencies as data (YAML/Python), not shell glue
- Built-in validation: uses `graphlib.TopologicalSorter` to prevent cycles and order jobs
- Visualization first: render the DAG before submitting
- Consistent submission: captures job IDs and applies dependency rules uniformly
- Python API + CLI: use as a library or via simple commands

Quick contrast:

**Bash (fragile):**

```bash
jid_pre=$(sbatch --parsable preprocess.sh)
jid_train=$(sbatch --parsable --dependency=afterok:$jid_pre train.sh)
jid_post=$(sbatch --parsable --dependency=afterok:$jid_train postprocess.sh)

echo "preprocess=$jid_pre train=$jid_train postprocess=$jid_post"
```

**sworkflow (declarative):**

```yaml
dependency:
  train: afterok:preprocess
  postprocess: afterok:train
jobs:
  preprocess: preprocess.sh
  train: train.sh
  postprocess: postprocess.sh
```

## 🧭 Table of Contents

- [sworkflow](#sworkflow)
  - [❓ Why sworkflow?](#-why-sworkflow)
  - [🧭 Table of Contents](#-table-of-contents)
  - [🚀 Features](#-features)
  - [📦 Prerequisites](#-prerequisites)
  - [🔧 Installation](#-installation)
  - [⚡ Quick Start](#-quick-start)
    - [Example workflow (`workflow.yaml`)](#example-workflow-workflowyaml)
    - [Submit and visualize](#submit-and-visualize)
  - [🧾 YAML schema (quick reference)](#-yaml-schema-quick-reference)
  - [🐍 Python API](#-python-api)
  - [🌳 Advanced Workflows](#-advanced-workflows)
    - [Branch and Merge](#branch-and-merge)
    - [Job Arrays](#job-arrays)
  - [🔗 Dependency syntax](#-dependency-syntax)
  - [📊 Visualization](#-visualization)
  - [❓ CLI Reference](#-cli-reference)
  - [🧪 Examples](#-examples)
  - [⚠️ Error Handling](#️-error-handling)
  - [🛠️ Troubleshooting](#️-troubleshooting)
  - [🧭 Scope \& limitations](#-scope--limitations)
  - [📚 Resources](#-resources)
  - [🤝 Contributing](#-contributing)
  - [📜 License](#-license)

---

## 🚀 Features

- **Declarative workflow definition** – express dependencies in a dictionary or YAML file
- **Visualization** – generate ASCII or graph-based DAGs before submission
- **Python API & CLI** – use as a library or standalone tool
- **Safer workflows** – rejects dependency cycles and unknown job names before anything is submitted, ensures correct ordering
- **Resume** – after a failure, submit only what failed and what depends on it
- **Status and cancel** – see run times, exit codes and log files, or cancel the whole workflow with one command
- **Config-driven** – define jobs in YAML for reuse and easy editing

---

## 📦 Prerequisites

- Python **3.10+**
- A working Slurm environment (`sbatch`, `sacct`, `squeue`, `scancel` available)
- Optional: [Graphviz](https://graphviz.org) for advanced graph visualization

---

## 🔧 Installation

> **Note:** the package is called `sworkflow-hpc` on PyPI, because `sworkflow` belongs to a different project there. The command and the Python import are still `sworkflow`.

Install the latest release:

```bash
pip install sworkflow-hpc
```

Or clone the repository and install:

```bash
git clone https://github.com/siligam/sworkflow.git
cd sworkflow

# Option A: Conda environment
conda env create -f environment.yaml -n sworkflow
conda activate sworkflow
pip install .

# Option B: Virtualenv / system install
python3 -m venv venv
source venv/bin/activate
pip install .
```

---

## ⚡ Quick Start

### Example workflow (`workflow.yaml`)

```yaml
dependency:
  train: afterok:preprocess
  postprocess: afterok:train

jobs:
  preprocess: preprocess.sh
  train: train.sh
  postprocess: postprocess.sh
```

### Submit and visualize

```bash
# Visualize the dependency graph
sworkflow -f workflow.yaml vis

# Dry-run first to verify the generated sbatch commands
sworkflow -f workflow.yaml submit --dry-run

# Submit for real — job IDs are saved in workflow.runs/run-001.yaml
sworkflow -f workflow.yaml submit

# Check job status
sworkflow -f workflow.yaml status

# After a failure: submit only what failed and what depends on it
sworkflow -f workflow.yaml resume
```

## 🧾 YAML schema (quick reference)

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

**Note:** If a job value does not include the word `sbatch`, `sworkflow` will automatically prepend
`sbatch --parsable` and inject the appropriate `--dependency=...` flag based on your `dependency`
mapping. You may also pass raw sbatch flags directly (e.g., `--array=... --wrap=...`).
If the command already contains `sbatch` (even after a prefix such as `env X=1 sbatch job.sh`), the flags are
inserted right after it. A job that sets its own `--dependency` *and* has a `dependency` entry is rejected.

**Job names:** every name used under `dependency` must also be defined under `jobs`. `step_2` means the
job `step_2` if there is one, and otherwise task 2 of job array `step`.
Names made only of digits are not allowed, since a bare number refers to an existing Slurm job ID.

---

## 🐍 Python API

Define workflows directly in Python:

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

suite.visualize(as_ascii=True)
suite.submit()           # submits jobs; saves submit.yaml and submit.runs/run-001.yaml
suite.update_status()    # queries sacct and populates suite.status
suite.resume()           # submits only what failed or is missing
```

`submit(dry_run=True)` prints the commands and returns fake job IDs without storing them or writing any file.
A suite that was submitted before refuses a second `submit()` (to avoid duplicate jobs); pass `force=True` to override.

`submit()` saves a suite without a file as `submit.yaml` and records the job IDs in `submit.runs/`. You can reload a previously submitted workflow to check status:

```python
suite = sworkflow.Suite.load_yaml("submit.yaml")
suite.update_status()
```

---

## 🌳 Advanced Workflows

### Branch and Merge

```yaml
dependency:
  B: afterok:A
  C: afterok:A
  D: afterok:B:C
  E: afterok:D

jobs:
  A: A.sh
  B: B.sh
  C: C.sh
  D: D.sh
  E: E.sh
```

This produces:

```text
    A
   / \
  B   C
   \ /
    D
    |
    E
```

### Job Arrays

```yaml
dependency:
  analyze: afterok:array

jobs:
  array: --array=10,20,30 --wrap='sleep $SLURM_ARRAY_TASK_ID'
  analyze: analyze.sh
```

## 🔗 Dependency syntax

All standard Slurm dependency conditions are supported:

| Condition | Meaning |
|-----------|---------|
| `afterok` | Run after all predecessors complete successfully |
| `afterany` | Run after all predecessors finish (any exit status) |
| `afternotok` | Run after any predecessor fails |
| `after` | Run after predecessors start (no status check) |
| `aftercorr` | Run after corresponding array tasks complete |
| `afterburstbuffer` | Run after burst buffer stage-out completes |
| `singleton` | Run once no other job with the same name is running |

Multiple predecessors are colon-separated: `afterok:B:C` means run after both B and C succeed.
Combine conditions with `,` (**all** must be satisfied, e.g. `afterok:A,afternotok:B`) or `?` (**any** one is enough); Slurm accepts only one of the two in a dependency.
Append `+n` to delay a dependency by `n` minutes, e.g. `after:B+1`.
All referenced predecessors must be defined under `jobs`; an unknown name is an error.
An all-digit token such as `afterok:123456` refers to an existing Slurm job and is passed through as-is.

Example:

```yaml
dependency:
  D: afterok:B:C
jobs:
  B: sbatch B.sh
  C: sbatch C.sh
  D: sbatch D.sh
```

---

## 📊 Visualization

`sworkflow` can render ASCII or Graphviz diagrams.

```bash
sworkflow -f workflow.yaml vis
```

Output (plain text, rendered locally; each job is indented by its depth and lists its predecessors):

```text
preprocess
    train  <- preprocess
        postprocess  <- train
```

For a Graphviz diagram run `sworkflow -f workflow.yaml vis --pdf`, which writes `<workflow-name>-graph.pdf`
into the current directory (requires the `dot` executable). `--rankdir` sets the layout direction of the PDF;
the text view ignores it. From Python use `suite.visualize(as_ascii=False)`.

---

## ❓ CLI Reference

All commands require `-f/--filename` or the `SFILE` environment variable to specify the workflow file.
The option can come before or after the command: `sworkflow -f workflow.yaml vis` or `sworkflow vis -f workflow.yaml`.
Problems such as a missing file, an unknown job name or a dependency cycle are reported as a one-line error (exit code 1) instead of a traceback.

```bash
export SFILE=workflow.yaml   # set once, all commands use it
```

### `sworkflow vis`

Print the dependency graph as plain text.

```bash
sworkflow -f workflow.yaml vis [--pdf] [--rankdir LR|RL|TB|BT]
```

| Option | Default | Description |
|--------|---------|-------------|
| `--pdf` | off | Write a Graphviz PDF (`<workflow-name>-graph.pdf`, needs `dot`) instead of printing text |
| `--rankdir` | `LR` | Graph layout direction for the PDF (the text view ignores it). Aliases accepted: `right`/`left`/`down`/`up` |

### `sworkflow submit`

Submit all jobs to Slurm in dependency order. The job IDs go into a new file in the folder `<workflow-name>.runs`, e.g. `workflow.runs/run-001.yaml`, together with the commands and the time. The workflow file itself is not changed.

```bash
sworkflow -f workflow.yaml submit [--dry-run] [--force]
```

| Option | Description |
|--------|-------------|
| `--dry-run` | Print the sbatch commands without executing them; uses fake job IDs and writes no file |
| `--force` | Submit everything again although there is a run already (refused by default to avoid duplicate jobs) |

Each job ID is saved as soon as it is known. If a later `sbatch` call fails, `resume` submits the rest.

### `sworkflow resume`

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

- A job that waits for a resubmitted job is submitted again too, even if it completed, because its result came from the old run.
- If the old job is still waiting in the queue, it is cancelled first (`replace`). If it is already running, `resume` refuses and does nothing.
- A job that can't start any more is skipped, e.g. `afternotok:A` when `A` completed.
- A job array is submitted again as a whole, once all its tasks are over and at least one failed.
- A completed or active job is kept even if you changed its command in the workflow file. `resume` points this out; use `--rerun` to submit it again. A change inside the script itself is not noticed.
- If Slurm has no record of a job, `resume` refuses rather than guess. This happens in the first moments after submitting, or when the accounting record has expired. If you are sure the job is not running, name it with `--rerun`.

### `sworkflow cancel`

Cancel the jobs of the last run that are waiting or running. Shows them and asks first.

```bash
sworkflow -f workflow.yaml cancel [--dry-run] [--yes]
```

| Option | Description |
|--------|-------------|
| `--dry-run` | Show the jobs and the `scancel` commands without running them |
| `-y`, `--yes` | Don't ask |

`resume` submits the cancelled jobs again later. Jobs of an earlier run that was replaced with `submit --force` are not touched.

### `sworkflow status`

Query Slurm for the current state of the jobs of the last run. Job arrays are counted by state, e.g. `3 COMPLETED, 1 FAILED`. A job that `sacct` does not know (for example because its accounting record has expired) is shown as `UNKNOWN`.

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

## 🧪 Examples

See `examples/minimal/` for a minimal runnable setup:

- `examples/minimal/workflow.yaml` – declarative DAG
- `examples/minimal/preprocess.sh`, `examples/minimal/train.sh`, `examples/minimal/postprocess.sh` – sample jobs

Run locally (requires Slurm):

```bash
export SFILE=examples/minimal/workflow.yaml
sworkflow vis
sworkflow submit
```

Note: make scripts executable first:

```bash
chmod +x examples/minimal/*.sh
```

---

## ⚠️ Error Handling

- Dependencies are resolved using `graphlib.TopologicalSorter`, preventing cycles
- A dependency on a job that is not defined under `jobs` (usually a typo) is rejected before any job is submitted
- `submit` refuses a workflow that was submitted before unless `--force` is given
- Jobs will only run if their dependency conditions (`afterok`, `afterany`, `afternotok`) are satisfied
- Use `sworkflow status` to monitor running workflows, and `sworkflow resume` after a failure

## 🛠️ Troubleshooting

- `command not found: sbatch` – ensure Slurm is installed/loaded and on your PATH (e.g., `module load slurm`)
- `vis --pdf` fails with "needs the Graphviz `dot` executable" – install Graphviz and ensure `dot` is on PATH (e.g. `module load graphviz`)
- Jobs stuck in PENDING – check partition/account/QA constraints and your
  `sbatch` resource flags (`--time`, `--mem`, `--account`, etc.)
- `Error: jobs not defined in 'jobs': ...` – a name in `dependency` has no entry under `jobs`; check for a typo
- `Error: workflow was submitted before` – use `resume` for what failed or is missing, or `submit --force` to submit everything again (the earlier jobs keep running)
- `Error: sacct not found on PATH` or `sacct failed` – confirm `sacct` is enabled at your site and you have permission to query accounting data

## 🧭 Scope & limitations

- Designed for Slurm; requires `sbatch`/`sacct`/`scancel`
- No automatic retries (you decide when to `resume`) beyond what you script in your job commands
- Not a full workflow engine (no caching, scheduling, or cross-cluster orchestration)
- `status` relies on Slurm accounting and may be subject to site-specific retention/latency

---

## 📚 Resources

- [Slurm job dependencies documentation](https://slurm.schedmd.com/sbatch.html#OPT_dependency)
- Presentation: [GoeHPCoffee — Workflow management with sworkflow](https://pad.gwdg.de/s/UYOiCAkUN)

---

## 🤝 Contributing

Issues and pull requests are welcome!

- Fork the repo and create a feature branch
- Set up a development environment: `pip install -e ".[dev]"` (add `.[docs]` to build the docs), then run `pytest` (no Slurm needed)
- Add tests or examples if applicable
- Submit a pull request with a clear description

---

## 📜 License

MIT License. See [LICENSE](LICENSE) for details.
