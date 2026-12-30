# How CI runs

`python scripts/ci_times.py RUN_ID...` measures a run of `tests.yml` from GitHub's job and step times.

## Baseline before WP8B (measured 2026-12-28)

| Run | Jobs | Wall, min | Job minutes | Setup, min | Setup share | Most at once |
|---|---|---|---|---|---|---|
| 52118594123 (master) | 66 | 71 | 315 | 146 | 46% | 18 |
| 51932220809 | 67 | 51 | 336 | 153 | 45% | 17 |
| 51851780182 | 67 | 49 | 327 | 149 | 46% | 19 |

Median: 51 minutes and 327 job minutes. The last jobs to start are the macOS ones (43 to 67 minutes in) and, after all
others, `coverage` and `ci-summary`: the plan allows 20 jobs at once, 5 of them macOS.

## Caches

The Actions cache has a size limit. Pip downloads are cached by `.github/actions/python` (saved on `master` only, read
everywhere; installs still check hashes). Image layers live in the registry (`ghcr.io`, tags `buildcache-*`).
`ci-cache.yml` deletes unused entries weekly.

## Long jobs run in parts

`test-part` (Windows, three per Python version), `test-linux-part` (two) and the two `server-tests*-part` jobs run one
part each (`pytest --av-part 1/3`, `scripts/ci_split.py`). Whole files stay together, balanced by the times in
`tests/.durations.json` (`python scripts/ci_split.py update junit*.xml` refreshes them); the server tests are divided by
single test. The jobs with the old required names (`test`, `test-linux`, `server-tests`, `server-tests-windows`) are green
only when every part passed, and `coverage` fails when a collected test ran in no part or in two.

To add a test job: give it a budget in `.github/ci-budgets.yml`, a row in `infrastructure.md`'s CI Job Map and a place
in `ci-summary`'s `needs`; `tests/test_ci_map.py` checks all three.

## Text-only changes

The `scope` job runs `scripts/ci_scope.py`. For a pull request that changes only text (`docs/`, `website/`, issue
templates, Markdown outside what gets built), `checks` still runs (with the site, docs and README tests) and the other
jobs are left out; the summary jobs are then green. Anything unknown, a changed workflow, a push and a manual run run
everything.

## Adding a CI job

First look for a job with the same system and setup and add a named step there
(`if: ${{ !cancelled() }}`, so that it runs even when an earlier check failed). A new job needs:

1. `needs: scope` and `if: needs.scope.outputs.code == 'true'`, unless a text-only change can break it.
2. Its name in `ci-summary`'s `needs`, a row in the job map of `infrastructure.md` (all jobs are listed there)
   and a time budget in `.github/ci-budgets.yml`.
3. Python through `./.github/actions/python` (pinned version, package cache), installs with `--require-hashes`.
4. A name in `.github/required-checks.txt` only if it must block a merge; such a name must not disappear when jobs
   are split or combined: keep a small job under the old name that needs the new ones.

## The macOS mount step

One pass of `tests/driver/filesystem` takes about six minutes on the macOS runner (325 tests), so each core has its own
step with a 10-minute limit; before this phase both passes fitted in one. No test was left out.

## Compiling once per system was not built

On run 52317134135 a Windows install took 146 s: 101 s of packages (cached once the cache exists on `master`) and 54 s
of compiling. Build jobs for each system and Python version would cost about as much as they save and add a stage before
every job. The source files are compiled at once instead (`scripts/native_parallel.py`).

## One engine image for four jobs

`engine-image` builds the image once and hands it on as a file; `driver-k8s-live`, `compat-1-14`, `e2e-engine-smoke`
and `preview-env` load it (the four builds took 154, 167, 114 and about 197 seconds, run 51932220809). The four jobs
also start when the build failed, and fail at the download, so no required check turns into a skip.

## A job GitHub had no machine for

`ci-rerun.yml` starts the failed jobs of a `Release` or `Tests` run once more when one of them was "not acquired by
Runner" (seen on macOS). Only for the first attempt, and only while the branch or tag has not moved. It works once the
file is on `master`.

## CI times after WP8B (measured 2026-12-30, runs 52631100248 and 52591650026)

| | Before WP8B | Now | Goal |
|---|---|---|---|
| Wall time, median | 51 min | 45 min | 30 min |
| Job minutes, median | 291 to 336 | 437 | 220 |
| Jobs | 66 to 67 | 72 | - |

The goal is missed. The phase added tests and jobs (kernel module, plugins, migration), and at most 20 jobs run at once, so
jobs wait. The longest job was `driver-kmod-coverage` (33.5 min); it now keeps its compiled objects in `ccache`, not yet
measured.

A deliberately failing test (2026-12-30, commit 2bc4e3d4, reverted) turned every required check that runs the tests red,
among them each `test`, `test-linux` and `server-tests` part and the old names of the combined jobs. A text-only change
cannot be timed on this phase's pull request, whose changes include code; its 6-minute goal is not measured.
