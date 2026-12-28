# sworkflow

[![PyPI](https://img.shields.io/pypi/v/sworkflow-hpc)](https://pypi.org/project/sworkflow-hpc/)
[![CI](https://github.com/siligam/sworkflow/actions/workflows/ci.yml/badge.svg)](https://github.com/siligam/sworkflow/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/badge/docs-online-blue)](https://siligam.github.io/sworkflow/)

Run Slurm jobs that depend on each other. You write down which job waits for which, in YAML or Python, and `sworkflow`
checks it, submits the jobs in the right order and keeps track of them.

**Documentation: <https://siligam.github.io/sworkflow/>**

## Why

With plain `sbatch` you pass the job IDs along yourself:

```bash
jid_pre=$(sbatch --parsable preprocess.sh)
jid_train=$(sbatch --parsable --dependency=afterok:$jid_pre train.sh)
sbatch --dependency=afterok:$jid_train postprocess.sh
```

With `sworkflow` you use names, in a file `workflow.yaml`:

```yaml
dependency:
  train: afterok:preprocess
  postprocess: afterok:train

jobs:
  preprocess: preprocess.sh
  train: --mem=40G train.sh
  postprocess: postprocess.sh
```

Typos and circular dependencies are found before anything is submitted. After a failure, one command submits what is left.

## Install

```bash
pip install sworkflow-hpc
```

The package is called `sworkflow-hpc` because `sworkflow` belongs to a different project on PyPI. The command and the
Python import are `sworkflow`. It needs Python 3.10 or newer, and Slurm with accounting (`sacct`) for `status` and `resume`.

## Use

```bash
export SFILE=workflow.yaml      # or add -f workflow.yaml to each command

sworkflow vis                   # show the graph
sworkflow submit --dry-run      # show the sbatch commands
sworkflow submit                # submit all jobs
sworkflow status                # how is it going?
sworkflow resume                # submit what failed, and what depends on it
sworkflow cancel                # cancel what is waiting or running
```

`vis` prints the graph as text, or writes a PDF with `--pdf`:

```text
preprocess
    train  <- preprocess
        postprocess  <- train
```

`status` shows what failed and where to look:

```text
preprocess  1234  COMPLETED  00:02:29
train  1235  FAILED  00:00:12
    exit code 1  /work/project/slurm-1235.out
postprocess  1236  PENDING
```

Fix the problem, and `resume` does the rest:

```text
keep    preprocess  COMPLETED
submit  train  FAILED
replace postprocess  PENDING
```

The job IDs of each run are kept in `workflow.runs/`, next to your workflow file, which is never changed.

## Use from Python

```python
import sworkflow

suite = sworkflow.Suite(
    dependency={"train": "afterok:preprocess"},
    jobs={"preprocess": "preprocess.sh", "train": "train.sh"},
)
suite.visualize()
suite.submit()
suite.update_status()
```

## More

- [Quick start](https://siligam.github.io/sworkflow/quickstart/)
- [All commands and the dependency syntax](https://siligam.github.io/sworkflow/cli/): several conditions, job arrays,
  delays, jobs that are already in Slurm
- [Examples](https://siligam.github.io/sworkflow/examples/): branches, job arrays, a job that only runs after a failure
- [Changelog](https://siligam.github.io/sworkflow/changelog/)
- Talk: [Workflow management with sworkflow](https://pad.gwdg.de/s/UYOiCAkUN) (GoeHPCoffee)

## What it is not

`sworkflow` is a thin layer on top of Slurm, and nothing keeps running after `submit`. It doesn't look at your files to
decide what is up to date, doesn't retry on its own and doesn't work across clusters. If you need that, have a look at
[Snakemake](https://snakemake.github.io/) or [Nextflow](https://www.nextflow.io/).

## Contributing

Issues and pull requests are welcome. The tests don't need Slurm:

```bash
pip install -e ".[dev]"
pytest
```

## License

[MIT](https://github.com/siligam/sworkflow/blob/main/LICENSE)
