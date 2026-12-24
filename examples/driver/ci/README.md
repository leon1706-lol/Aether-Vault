# examples/driver/ci/

A CI job whose inputs are sealed: the files are pinned and verified once, the job can read only those, and the run leaves a
receipt that can be checked later, also on another computer.

| File | Shows |
|---|---|
| `sealed_job.py` | `seal`, `run`, `verify`, `release` as one step. Run as `python sealed_job.py REPO COMMIT COMMAND...` |
| `github-actions.yml` | The same as a workflow step, keeping the job file and receipt as build artifacts |

The command finds the files in `AV_JOB_MOUNT` (also written as `{mount}` in its arguments). A runner needs AV Driver enabled
and a filesystem driver (FUSE on Linux, Dokany or ProjFS on Windows). Create a signing key with `av registry keygen` if the
job file travels to another computer: without one, a change there cannot be noticed.
