# Changelog

## Unreleased

**Fixed**

- `resume` and `status` notice array tasks that `sacct` leaves out. In an array with `aftercorr`, `sacct` lists only one of the waiting tasks, and never one that was cancelled before it started. Such an array looked complete, and `resume` could submit the next job on incomplete results. Now `status` shows these tasks as `PENDING` or `MISSING`, and `resume` submits the array again. The tasks of an array are recorded with each run; for runs from older versions this only works if `--array` is in the workflow file, not in the script.

## 0.3.2

**Fixed**

- `flow.yaml` and `flow.yml` in the same folder no longer mix up their runs. Before, `status`, `resume` and `cancel` used the last run of either file. They still share the folder `flow.runs/`, but each run now names its workflow file. Runs from older versions don't, and count for both.

## 0.3.1

**Fixed**

- `resume` looks at the single task when a job waits for one task of a job array, e.g. `afterok:A_1`. Before, it only looked at the whole array: while other tasks were still running, it submitted the job with a dependency on a task that was already over, which Slurm can reject. Found and first fixed by [@OpenDeernet](https://github.com/OpenDeernet) in [#18](https://github.com/siligam/sworkflow/pull/18).
- `resume` could submit a job although its old one was still active: when the job was renamed or removed in the workflow file, when it started just before it was cancelled, when Slurm had put it back into the queue by itself, or when `resume` ran twice at the same time.
- `resume` cancels the last job of a chain first. Before, a job with `afterany` could start as soon as the one before it was cancelled.
- `resume` ran a job with an either/or dependency (`afterok:A?afterok:B`) again although one of the conditions was already met.
- `resume` replaces a waiting job if its dependency in the workflow file has changed. Before, it kept waiting for the old one.
- `resume` cancels waiting jobs that can't start any more. Before, other jobs could end up waiting for them forever.
- `resume` refuses, before it cancels anything, if Slurm doesn't know an existing job named in a dependency, or if a job array doesn't have the task a job waits for.
- A job submitted with `sbatch --wait` is recorded even if it fails.
- A `--parsable` among the arguments of a job script no longer keeps sworkflow from adding its own, and a shortened `--depend=` in a command is noticed.

## 0.3.0

**New**

- `sworkflow cancel` (`Suite.cancel()`) cancels the jobs of the last run that are waiting or running.
- `status` shows the run time, and for failed jobs the exit code and the log file. In Python they are in `Suite.tasks`.
- `resume` points out kept jobs whose command in the workflow file has changed since they were submitted.

## 0.2.1

New author email in the package metadata, no other changes.

## 0.2.0

**New**

- `sworkflow resume` (`Suite.resume()`) submits only what failed or is missing in the last run, and what depends on it. See the [CLI reference](cli.md#sworkflow-resume).

**Changed**

- Job IDs are no longer written into the workflow file. Each run gets its own file in `<workflow-name>.runs/`. Files with `job_ids` from 0.1 still work with `status` and `resume`.
- `status` counts the tasks of a job array by full state, e.g. `2 CANCELLED, 1 COMPLETED`. Before, this was shown as `3C`.
- `vis` no longer asks Slurm for the job states; use `status --vis`.
- Needs Python 3.10 or newer; tested up to 3.15.

**Fixed**

- A dependency on a job called e.g. `member_1` was read as task 1 of a job array `member`. A job with that name now wins.
- A dependency on a job with a dot in its name, e.g. `pre.v1`, crashed after the first job was submitted.
- Mistakes in a dependency are found before anything is submitted: unknown conditions (`aftrok:A`), a condition without a job, and `,` mixed with `?`.

**Removed** (Python only)

- `Suite.prepare_jobs()` and `Suite.job_template`; use `Suite.submit(dry_run=True)` to see the commands.
- The parsing helpers in `sworkflow.utils` (`as_dict`, `as_tuple`, `as_placeholder`, `task_ordering` and others); use `Suite.workflow()`.

## 0.1.0

First release on PyPI, as `sworkflow-hpc`.
