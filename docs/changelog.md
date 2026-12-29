# Changelog

## Unreleased

**Fixed**

- `resume` looks at the single task when a job waits for one task of a job array, e.g. `afterok:A_1`. Before, it only looked at the whole array: while other tasks were still running, it submitted the job with a dependency on a task that was already over, which Slurm can reject. Found and first fixed by [@OpenDeernet](https://github.com/OpenDeernet) in [#18](https://github.com/siligam/sworkflow/pull/18).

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
