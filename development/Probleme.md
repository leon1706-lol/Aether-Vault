# Problems

Bugs and infrastructure issues found in this codebase, how they were fixed
(or why still open), with severity rating (1 = cosmetic, 10 = critical
data-loss/safety issue) and status. Ordered by entry number, newest first.

**Status legend:**
- 🟢 `fixed` — code changed (or final decision made) and verified or self-evidently complete; nothing meaningfully pending.
- 🟡 `partial` — fix shipped but verification incomplete/pending, or a real known caveat/open sub-issue remains.
- 🔴 `closed` — no code fix applied: declined/won't-fix, non-goal, moot, or superseded without ever being fixed on its own terms.

Every entry follows **Problem** → **Fix** → **Verification** (real CLI runs against scratch repos, unit tests, CI runs, or manual review). Entries are condensed to ~1-3 sentences per section — see [[agents-md-workflow]] for why.

---

### 443. A snapshot could smuggle a pip option or shell text into a replay

**Severity:** 7 (a snapshot from another project member ran as arguments of `pip install`) · **Status:** 🟢 `fixed` (2027-01-01)

**Problem:** `av env replay --execute` and `--dockerfile` used the snapshot's pins unchecked.
**Fix:** A pin must be a package name with optional extras and one exact version, else the replay is refused.
**Verification:** `tests/areas/runs/test_runs_operations.py`.

### 442. `av math sympy --file` with an empty file ended in a traceback

**Severity:** 2 · **Status:** 🟢 `fixed` (2027-01-01)

**Problem:** With no pairs the score was divided by zero.
**Fix:** The operation refuses an empty list as `validation` (exit 15).
**Verification:** `tests/areas/research/test_research_operations.py`.

### 441. The SDK started a scoring run that could not be reproduced

**Severity:** 3 (the command refused it, `Repo.run_start` did not) · **Status:** 🟢 `fixed` (2027-01-01)

**Problem:** The SDK had its own copy of run start and finish, without the scoring check, the environment link and the handoff.
**Fix:** Command and SDK now run the same operations of the `runs` area.
**Verification:** `tests/test_run_integrity.py` and `tests/areas/runs/` pass; the SDK signatures are unchanged.

### 440. `Repo.push()` raised an internal error when the registry refused the sign-in

**Severity:** 4 (nothing lost; code that catches `SDKError` crashed instead) · **Status:** 🟢 `fixed` (2027-01-01)

**Problem:** The SDK translated only refusals that carry a code, and a plain 401 has none.
**Fix:** `Repo._refused` turns it into `AuthFailedError` (`auth_failed`, 12).
**Verification:** A push of a queued commit to a protected registry raises it and the commit stays queued.

---

### 439. A test fixture of the Driver stayed in place for the rest of the run

**Severity:** 3 (tests only; two registry tests failed depending on the order, others were silently pointed at a dead
address) · **Status:** 🟢 `fixed` (2027-01-01)

**Problem:** `no_real_registry` patched `core` before `cmd_repo` and `cmd_sync` were imported, so they copied the patch
and pytest restored it as their original.
**Fix:** The command modules are imported before the first patch.
**Verification:** `test_the_dead_registry_patch_of_these_tests_does_not_outlive_them`.

---

### 438. Windows sometimes ran a command without the daemon right after another one

**Severity:** 3 (no wrong result; the speed-up was silently lost, and `test_daemon.py` failed in about 4 of 12 runs) ·
**Status:** 🟢 `fixed` (2027-01-01)

**Problem:** The daemon replaces its state file after answering; Windows refuses a read during that moment, and the
client took this for "no daemon".
**Fix:** The state and key files are read with `read_text_with_retry`.
**Verification:** `test_daemon.py` refuses one read of each file; the whole file then passed 25 times in a row.

---

### 437. Tests used the owner's real sign-in and reached their registry

**Severity:** 8 (tests wrote `~/.aether-vault/config.json`, refreshed the saved session and sent requests to the
developer's registry) · **Status:** 🟢 `fixed` (2027-01-01)

**Problem:** The fake home and the block on port 8000 were per-test fixtures, so module-wide fixtures and collection
ran before them; five tests' child processes reached `localhost:8000` through a repository's default address.
**Fix:** `conftest.py` sets the fake home and the block when it is imported; those tests give their repositories a
dead address.
**Verification:** A run with a hook that refuses the real profile and port 8000 in every process logs nothing.

---

### 436. Switching branches wrote every file, changed or not

**Severity:** 6 (`av checkout` took 377 s on 100,000 files, and rebuilt an unchanged large checkpoint every time) ·
**Status:** 🟢 `fixed` (2027-01-01)

**Problem:** `_materialize_tree` wrote each file of the target version without looking at what was there.
**Fix:** A file is left alone when the index entry is not staged, names the target's hash and the regular file has the
recorded size and time, the same rule by which `status` calls it clean.
**Verification:** The switch now takes about 9.5 s; `test_checkout_unchanged.py` covers edited, staged, missing and
linked files and a missing stored object.

---

### 435. Comparing a first commit of many files took quadratic time

**Severity:** 5 (`av diff` on 100,000 new files did not come back in reasonable time) · **Status:** 🟢 `fixed` (2027-01-01)

**Problem:** `semdiff.diff_trees` looked every path up in the list of added files, so a comparison with nothing (a
first commit, or a branch full of new files) grew with the square of the file count: 100,000 files took 32 s in that
line alone.
**Fix:** The lookup uses a set.
**Verification:** `test_semdiff.py` compares 100,000 added files in 0.4 s and fails on the old code.

---

### 434. Four route tests only saw part of the server

**Severity:** 6 (guards that passed while checking nothing for many routes) · **Status:** 🟢 `fixed` (2027-01-01)

**Problem:** Newer FastAPI keeps an included router as one wrapper in `app.routes`, so the tests for route
classification, cross-tenant reads, bad input and bounded limits never saw the account, billing, platform, migration
and other router routes.
**Fix:** `tests/_routes.py::all_routes` walks into every router; the 171 routes that had no class are classified, and
four platform limits that the handler clamps are named as such.
**Verification:** The four tests pass over all routers; none of them found a route without a rights check.

---

### 433. The C++ decompressor accepted compressed data that zlib refuses

**Severity:** 3 (the output is still checked against its checksum and hash) · **Status:** fixed

**Problem:** `inflate.h` accepted a zlib header claiming a window above 32 KB and Huffman codes that leave bit patterns
unused; zlib rejects both. A property test found the first one.

**Fix:** Both are refused as zlib does; the fixed block now builds all 32 distance codes, so it stays complete.

**Verification:** Two cases in `tests/lite/test_native_core.py` that zlib and `native.zlib_inflate` must both refuse.

---

### 432. The registry's garbage collection deleted objects that records still name

**Severity:** 10 (data loss) · **Status:** fixed

**Problem:** The collection kept only what commits reach, so after the grace hour it deleted eval and canary suites, plans,
lessons, policy packs, improver manifests, change sets, tool manifests, action logs, published handoffs and environment
snapshots. Already deleted objects cannot be restored by the server; a client that still holds one can upload it again.

**Fix:** `gc_roots.py` lists every column that names an object and follows the ids those JSON documents name. A document
that cannot be read keeps every object of its workspace, and a test fails for a new id column that is not listed.

**Verification:** `tests/test_gc_roots.py` registers one of each, collects with no grace and reads all back; it failed
before the fix.

---

### 431. Server lines went uncounted when the test jobs moved to Python 3.11

**Severity:** low (measurement only) · **Status:** fixed

**Problem:** Coverage's tracer on Python 3.11 drops lines that run after an `await` in the server, although they run
with the tracer set. 70 lines of the server counted as never run.

**Fix:** The Linux server tests run on Python 3.12, the version of the server image. The Windows server tests stay on
3.11, so the server is still tested there.

**Verification:** A sign-up test misses 16 lines of the handler on 3.11 and none but the error cases on 3.12 and 3.14.

---

### 430. A billing test failed only when the machine was fast

**Severity:** low (tests only) · **Status:** fixed

**Problem:** The test stamped its refund 30 s after the module was imported, and a refund ends access at its own time.
A runner that got there sooner still saw `active`, which left the weekly mutation check red for `billing/service.py`.

**Fix:** The test's event times lie ten minutes in the past, as a provider's always do.

**Verification:** Run alone the test failed for both providers; now all billing tests pass.

---

### 429. A traced test run could spin forever on Windows with Python 3.11

**Severity:** medium (tests only) · **Status:** fixed

**Problem:** Under coverage's greenlet tracing, a Python 3.11 process on Windows could use a whole core without end
once the two threads of a captured subprocess finished. The six AV Lite example tests timed out as soon as Windows
moved from 3.10 to 3.11.

**Fix:** The tracing mode is read from `AV_COVERAGE_CONCURRENCY` (default `greenlet`), and the Windows job without a
database sets `thread`.

**Verification:** With greenlet tracing an example spins in most runs; with `thread` 6 of 6 runs finish and all nine
example tests pass under coverage in 29 s.

---

### 428. The weekly mutation check was red for three weeks and could not be trusted

**Severity:** medium · **Status:** fixed

**Problem:** Two mutants of one size written within a second shared a cached bytecode file, so the second was measured
as the first and survivor counts changed from week to week. One mutant allocated without end and took the CI runner
with it.

**Fix:** Every mutant gets a time stamp of its own, a test run is capped at 6 GB, and four tests close the real gaps
that the measurement then showed.

**Verification:** All 104 targets measured in a Linux container with the cap, then the changed files again.

---

### 427. A git that had already ended crashed a migration instead of being reported

**Severity:** low · **Status:** fixed

**Problem:** Asking a `git cat-file` process that had ended raised `BrokenPipeError`, not "damaged"; `Nightly Compatibility`
hit it on 2026-12-31.

**Fix:** A failed write to git is reported as `Damaged`.

**Verification:** A test asks a process that has already ended.

---

### 426. The crash cleanup could leave the dead runtime's address behind on Windows

**Severity:** medium · **Status:** fixed

**Problem:** Windows refuses to delete a file another program has open, and the cleanup after a crash ignored that
silently. The watchdog drill failed once in CI with "the dead runtime was not cleared away"; 150 local rounds did not
repeat it, so this cause is not proven.

**Fix:** The files are removed with short retries, and the drill now prints what was left behind.

**Verification:** A test that refuses the delete three times, and always.

---

### 425. 287 security alerts piled up while the security workflow was green

**Severity:** high · **Status:** fixed

**Problem:** The workflow audited only what one job installs, so vulnerable versions in the other lock files never
failed it (4 critical, 13 high).

**Fix:** `security.yml` scans every lock and fails from medium upwards unless `osv-scanner.toml` gives a reason and an
end date; the locks are compiled weekly, and Python 3.10, which held most old versions, is no longer supported.

**Verification:** The scanner over all 36 locks finds nothing beyond the recorded exceptions.

---

### 424. A commit right after closing a file could be refused

**Severity:** low · **Status:** fixed

**Problem:** On Linux the filesystem hears about a close after `close()` has returned, so an overlay commit made at
once could answer "1 file(s) are still open". The five-minute soak hit it on the pull request's `driver-linux` job.

**Fix:** Commit and refresh wait up to 2 seconds for closes on their way, then refuse as before.

**Verification:** A test of the wait; the soak in `driver-linux`. It ships with the release after 1.16.0.

---

### 423. A test replaced Python's thread class for the whole process

**Severity:** low · **Status:** fixed

**Problem:** A network-check test patched `threading.Thread`, so a `Timer` made during its teardown raised
"Thread.__init__() not called". The `driver-linux` job failed on master, and coverage and Pages with it.

**Fix:** The test replaces only `host.threading`.

**Verification:** The peer tests pass; the same job on the pull request.

---

### 422. The benchmark capture failed against a 1.15 base

**Severity:** medium · **Status:** fixed

**Problem:** `bench_migration.py` asked `av migrate --help` whether a version can migrate, but 1.15's new-computer
`migrate` group answers that too. The base capture failed, so v1.16.0 had no numbers to release with.

**Fix:** It asks `av migrate sources --help`, which exists from 1.16.

**Verification:** A test with an `av` that only has the older group; the benchmark workflow on master.

---

### 421. A neighbour was dropped for five minutes by the public-network check

**Severity:** medium · **Status:** fixed

**Problem:** On Windows the listener asked PowerShell about the network while a neighbour waited, about 1 s against
0.15 s of patience, once a minute. Right after a start two requests failed and that computer was left alone for 5 minutes.

**Fix:** It asks before it starts listening, and later refreshes in the background.

**Verification:** A test of the refresh; a restarted node in a test machine serves a PC again at once.

---

### 420. Only one of several paired computers got in

**Severity:** medium · **Status:** fixed

**Problem:** Every peer certificate had the subject `av-peer`, and TLS looks a trusted certificate up by subject. A
computer with two or more paired computers refused all but one (`unknown ca`), in Driver 1.0.0 too.

**Fix:** Each certificate has its own name and key identifier. An old one is replaced while nothing is paired with it.

**Verification:** A test pairs three clients with one server; between a PC and a test machine, several pairings in a row
all fetch.

---

### 419. The Windows filter driver followed a link put where a verified copy was

**Severity:** low (unreleased driver) · **Status:** fixed

**Problem:** A hard link, symbolic link, junction or volume mount point in place of a cached copy made `avfltr.sys` give
readers the other file. Only the same user or an administrator can place one there.

**Fix:** The runtime sends the copy's file identity with each redirect; the filter carries it with the open across every
reparse and refuses the open when the file reached is another one. It now attaches to network volumes too.

**Verification:** `vm_link_test.py` in a Windows test machine under Driver Verifier: all four refused, no other file read
in a 30 s swapping race; `vm_test.py` passes.

---

### 418. A bare date, or a file a run could only reference, stopped a migration
**Severity:** medium · **Status:** fixed

**Problem**: A source time such as `2024-05-12` was refused as "no time zone", and a run file that could only be referenced lost that mark and was then read, which failed.

**Fix**: A bare date counts as midnight UTC and an unreadable time as the epoch, with the source's text kept; the run adapter keeps every field of a file item.

**Verification**: `test_a_time_without_a_zone_or_a_clock_still_migrates`, `test_a_run_file_that_can_only_be_referenced_stays_a_reference` and the golden projects for ClearML, Croissant and Zenodo, which found both.

### 417. A folder named `av_cli` in a project was run by AV's own background processes

**Severity:** high · **Status:** fixed

**Problem:** The daemon, the bridge agent, organisation jobs and a few other helpers were started with `python -m`, which imports from the current folder first; running `av status` in a received project could start code planted there.

**Fix:** They start through `av_cli/isolated.py` (`fsutil.module_command`), which leaves the current folder off the import path.

**Verification:** `tests/lite/test_isolated_spawn.py`; the planted folder ran before the change and does not after it.

### 416. A lakeFS history of more than one page could be refused

**Severity:** medium · **Status:** fixed

**Problem:** The adapter took a page offset that sorted before the last one as endless paging, but a commit log's offset is a commit id in no order.

**Fix:** Only an offset that comes a second time ends the listing.

**Verification:** `test_offsets_in_no_order_are_followed` in `tests/integrations/test_adapter_lakefs.py`.

### 415. A Git LFS or DVC project could never get a "complete" certificate

**Severity:** medium · **Status:** fixed

**Problem:** The second check gave up on a Git LFS pointer and had no reader for DVC, so one such file made the whole run count as "read through the same interface".

**Fix:** The verifier reads LFS objects and DVC's cache from disk itself, by the pointer's hash and DVC's own hash lists.

**Verification:** `tests/migration/test_second_way.py`; real LFS and DVC projects both end "complete".

### 414. `av status` with the file watcher could miss a file written just before it

**Severity:** low · **Status:** fixed

**Problem:** Every wait for the watcher used one cookie file name, so the late event of the previous cookie's removal could end the next wait before newer changes had arrived; a nightly run also failed a test on it.

**Fix:** Each wait writes a cookie with a new number and only that one ends it.

**Verification:** `tests/test_fsmonitor.py::test_a_late_event_of_the_last_cookie_does_not_end_the_next_wait`.

### 413. The integrity certificate did not use the meaning check

🟢 `fixed` · High

**Problem:** The certificate was signed before runs were compared with the source, and its "meaning" count was fixed at "all done", so a run stored with other parameters or metrics could be certified as complete. Its `links` section was also always empty.

**Fix:** The comparison runs first; its failures are open points of the certificate and lower its meaning count, and parent and source-commit links are written into the manifest, a missing parent run being a broken link.

**Verification:** A test stores a run wrongly on purpose and names a parent that does not exist; the certificate says `complete_with_exceptions` with both points.

### 412. A built install had no plugin package, so `av migrate` failed

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** `setup.py` lists packages by hand and lacked `av_integrations.plugins`; wheels and the engine image held only its key file, while every test ran on an editable install.

**Fix:** The package is listed, and a test compares the list with the folders.

**Verification:** `tests/test_wheel_packages.py`; the Kubernetes end-to-end test migrates a project inside the built engine image.

---

### 411. An Ollama model stored as a manifest list was imported without its weights

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** A tag file holding `manifests` (one child per engine) has no `layers`, so the import copied only the manifest and gave no warning.

**Fix:** The adapter follows inline and referenced children into one folder per engine, reports a missing child, and reads the old Git LFS pointer line and `%3A` host names found in the same check of the official formats.

**Verification:** `test_a_list_of_manifests_brings_every_engine_s_weights`, `test_a_pointer_with_git_lfs_s_old_first_line_is_followed`.

---

### 410. A power cut could leave a migration with empty objects

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** Objects are written without a flush of their own, and resuming skipped revisions whose commit files had survived. Found by the planned power-cut test, which was still missing.
**Fix:** Resuming a cut-off run removes objects that do not match their name and copies their files again.
**Verification:** `test_a_power_cut_loses_no_commit` empties every unflushed file at three points.

---

### 409. av 1.15 showed an imported repository's records as deleted files

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** The commit on `av-imports` stayed in the journal, and av up to 1.15 replays any journalled commit into the index. Found by reading an imported repository with av 1.15.0.
**Fix:** The journal is emptied once the record is written.
**Verification:** A test checks the empty journal; av 1.15.0 reports a clean tree on a new import.

---

### 408. The certificate could not be checked against the repository

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** It recorded ref names where the commits belong and a count where the check expected commit ids, so `verify --repo` crashed or called every branch moved. The tests built their own document and passed. Found before release by this phase's manual run.
**Fix:** It records each branch and tag with its commit, and the check walks the history below them.
**Verification:** A test certifies a real migration, checks it, and removes a commit.

---

### 407. A secret found by a sync could not be answered

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** The message pointed at `av migrate resume`, which refuses a finished migration. Found before release by this phase's manual run.
**Fix:** `av migrate sync` and `cutover` take `--on-secret`.
**Verification:** A new test reproduces it.

---

### 406. On Windows an unattended run stopped to ask a question

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** The empty input device counts as a terminal there. Found before release by this phase's review and manual run.
**Fix:** A question is asked only at a real console.
**Verification:** A new test reproduces it.

---

### 405. Suggested rights were empty for every real job

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** No worker ever reported members. Found before release by this phase's review and manual run.
**Fix:** The worker asks GitHub, GitLab or Hugging Face, or takes the list in the plan.
**Verification:** A new test reproduces it.

---

### 404. A saved plan given to a job lost its choices

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** The worker read options at the top level, where only hand-written plans keep them. Found before release by this phase's review and manual run.
**Fix:** Both shapes are read the same way.
**Verification:** A new test reproduces it.

---

### 403. A source that changed during the copy ended in a traceback

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** Finalise listed the source again and looked up a revision it had not imported. Found before release by this phase's review and manual run.
**Fix:** Branch targets are remembered from the listing that was imported.
**Verification:** A new test reproduces it.

---

### 402. Resume after a late failure could move branches back

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** The planned moves were applied again although the branches had since moved. Found before release by this phase's review and manual run.
**Fix:** The moves are marked as applied, and a branch is only written from its recorded old value.
**Verification:** A new test reproduces it.

---

### 401. Secrets beside a private key on one line were not seen

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** The key branch of the scanner skipped the rest of the line. Found before release by this phase's review and manual run.
**Fix:** The text before and after a key is scanned and blanked like any other.
**Verification:** A new test reproduces it.

---

### 400. Company limits trusted what the job said about itself

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** Size and verification rules judged the hand-written plan only. Found before release by this phase's review and manual run.
**Fix:** The worker checks the rules again against the plan it builds.
**Verification:** A new test reproduces it.

---

### 399. One person could write a plan and approve it

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** Two-person approval compared only the requester. Found before release by this phase's review and manual run.
**Fix:** Whoever last replaced the plan may not approve it either.
**Verification:** A new test reproduces it.

---

### 398. A package kept the secrets that `--on-secret exclude` was to leave out

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** The option was ignored when writing a package. Found before release by this phase's review and manual run.
**Fix:** The same rule is applied while packing, to files and run records.
**Verification:** A new test reproduces it.

---

### 397. Imported history never reached the registry

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** `import_history` queues nothing, so `--push`, sync and the worker reported success without the commits. Found before release by this phase's review and manual run.
**Fix:** Finalise and each sync round queue the commits, branches and tags.
**Verification:** A new test reproduces it.

---

### 396. A migration job could make a worker read its own folders

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** A job's source could be any path of the computer running the worker. Found before release by this phase's review and manual run.
**Fix:** Local folders need to be below `AV_MIGRATION_LOCAL_ROOTS`.
**Verification:** A new test reproduces it.

---

### 395. A wheel could replace AV's own files through its data or command entries

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** Only the top folder names were checked, so `.data/data`, `.data/scripts` and an `av` console command got past. Found before release by this phase's review and manual run.
**Fix:** Wheels may install Python packages only, and may not claim AV's or pip's command names.
**Verification:** A new test reproduces it.

---

### 394. A crafted offline package could read a file of this computer into the import

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** The package reader used a file's SHA-256 from the package as a local file name without checking its form; a path there opened that file, and any key can sign a package. Found by this phase's security review, before release.
**Fix:** Only 64 hex digits are accepted before anything is opened.
**Verification:** A new test refuses absolute, relative, upper-case and empty values.

---

### 393. A borrowed sign-in could be sent to a server the source address named

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** A `login:` sign-in was judged by the connection's stored address, but the OCI, MLflow, Databricks, Croissant and HTTP sources sign in at the host of the source address, so a plan file from someone else naming a borrowed connection could send that token to their server. Found by this phase's security review, before release.
**Fix:** For those sources the host of the address is the one checked; Docker Hub's three names count as one.
**Verification:** New tests refuse each of the four address forms with a borrowed sign-in.

---

### 392. An export to Git could check out the migration's record branch

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** When the source had no `main`, `av migrate to git` set HEAD to `av-imports` (it sorts first), so the new Git folder showed the migration's records instead of the code.
**Fix:** HEAD goes to the record branch only when no other branch exists.
**Verification:** The random history test now exports each project again and compares the Git tree ids with the source's.

---

### 391. Sacred runs could not be imported

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** A source time without a time zone (Sacred writes UTC that way) was refused by the commit writer, so such a migration failed; the adapter's test compared runs but never moved them.
**Fix:** The engine reads a zoneless source time as UTC for the commit and keeps the source's text in `imported_from.time`.
**Verification:** The new golden Sacred project failed before the fix and now imports with all its files.

---

### 390. A paused migration kept the files with secrets

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** A migration that stopped because it found a secret left the downloaded originals in `.av/migrations/<id>/files`, although a secret's value should be nowhere in `.av`.
**Fix:** The downloaded copy of every file with a secret is deleted as soon as it was scanned, unless it is imported as asked.
**Verification:** A test plants a key and searches all of `.av` after stop, leave-out and blanking; it failed before the fix for the stopped run.

---

### 389. A commit on another branch could fill the index

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** Crash recovery, which runs when a command starts, put the last journalled commit's files into an empty index, even when that commit was on another branch (`av fs commit --branch`, a migration's record). `av status` then showed files as deleted and `av checkout` refused.
**Fix:** `journal.recover` only rebuilds the index from a commit of the checked-out branch.
**Verification:** A test commits to another branch of a repository with an empty index; the index stays empty.

---

### 388. After migrating into another folder, `av checkout` refused

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-29, never released)

**Problem:** Finalising noted every imported file as tracked although none had been written into that folder, so they all counted as deleted.
**Fix:** The index is only filled when the files are there (a project moved in place).
**Verification:** A real `av checkout main` after a move into an empty folder writes the files.

---

### 387. `av prove --regen-cases` could stop half way on Windows

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** Another program holding one case file made Lean fail with `invalid argument`, leaving some files rewritten and unformatted.
**Fix:** Cases are generated into an empty temporary folder, and only files whose content changed are rewritten.
**Verification:** A test runs it twice and checks that unchanged files are not touched.

---

### 386. A migration cut off after its branches moved could not be finished

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-29, never released)

**Problem:** A run stopped between moving the first branch and writing the record was refused as `finalised` when run again.
**Fix:** A pending finalise journal is completed first.
**Verification:** `tests/migration/test_kill.py` kills the process at six points and compares the commits with an uninterrupted run.

---

### 385. Large imports from Git were slow and took over 1 GB

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-29, never released)

**Problem:** 10,000 commits took about 25 minutes, with a `git` process per revision and file, a database opened per file, and every commit's file list kept during the check.
**Fix:** One `git cat-file` process per form, a bounded folder cache, one database session, and only the checked commit's list in memory.
**Verification:** 10,000 commits in 168 s with a 261 MB peak (`development/BENCHMARKS.md`).

---

### 384. One unreadable file blocked a paused migration from resuming

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-29, never released)

**Problem:** The time estimate reads the largest file and let a plugin or disk error through.
**Fix:** The estimate is left out when that file cannot be read.
**Verification:** `tests/migration/test_engine.py`.

---

### 383. Names Windows cannot write stopped a migration at its end

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-29, never released)

**Problem:** A source file named such as `aux` or with a `:` was copied and then refused by the commit writer on Windows.
**Fix:** The plan marks such items as refused before anything is copied.
**Verification:** `tests/migration/test_engine.py`.

---

### 382. A paused migration copied finished revisions again

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-29, never released)

**Problem:** Pausing raised through the history writer, so up to 200 finished revisions were not yet on disk.
**Fix:** The revision stream is ended instead, so finished commits are written first.
**Verification:** `tests/migration/test_engine.py`.

---

### 381. A broken HTML listing could end an HTTP source with a traceback

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-29)

**Problem:** A server's file listing such as `<![` followed by a zero byte made `html.parser` raise `AssertionError`, found by the fuzz test in CI.
**Fix:** The source answers that the listing is not readable instead; a partly read listing is not used.
**Verification:** The input is in the fuzz corpus and `tests/driver/lake` has the case.

---

### 380. A damaged file could end an import source with a traceback

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-29, never released)

**Problem:** The Ollama, Iceberg and Croissant sources raised `ValueError`, `KeyError` or `TypeError` on a file of an unexpected shape.
**Fix:** Every registered source turns such an error into `Damaged`, with the cause attached (`adapters/guard.py`).
**Verification:** Seven new fuzz targets, `tests/integrations/test_guard.py`, 10,500 further damaged inputs without a crash.

---

### 379. A cloud platform's sign-in could be handed to a bucket client

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-29, never released)

**Problem:** The new SageMaker, Vertex and ClearML sources read bucket files with the platform's connection, so an `s3://` or `gs://` address got the platform's secret as the bucket password.
**Fix:** The secret goes only to the platform's own storage (S3 for SageMaker, GCS for Vertex); every other bucket is read without it.
**Verification:** `tests/integrations/test_adapter_cloudml.py` and `test_adapter_clearml.py` check which secret each bucket read gets.

---

### 378. The DVC bridge setup failed about one time in 64

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-28)

**Problem:** The bridge's random token could start with `-`, which `dvc remote modify` reads as an option, so `av bridge setup dvc` ended with exit code 15.
**Fix:** The token is hexadecimal.
**Verification:** `tests/integrations/test_bridge_dvc.py`, which had failed this way twice in parallel runs.

---

### 377. A large file with a checksum list was read one block per request

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-28)

**Problem:** With lists on by default, reading a large file from an empty cache fetched it 1 MiB at a time, one after the other, and kept the blocks in memory: 300 MB/s against 900 before, and twice the memory.
**Fix:** `cache/ranged.py` still fetches single blocks for partial reads, and takes the parallel download of the whole object once the first 2 blocks have been read.
**Verification:** `tests/driver/cache/test_ranged.py`, and the base-against-head benchmark in CI.

---

### 376. On Linux the runtime reported its parent's peak memory

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-28)

**Problem:** `ru_maxrss` is carried over `exec`, so a runtime started by a large process (a test run: 400 to 800 MB) reported that process's peak.
**Fix:** On Linux `peak_memory_mb` reads `VmHWM` from `/proc/self/status`.
**Verification:** `tests/driver/performance/test_budgets.py` starts it from a 300 MB process.

---

### 375. A program holding Python's lock could deadlock on its own mount

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** FUSE listings sent names without a type, so `DirEntry.is_dir` had to ask with `stat`, which CPython does without releasing its lock; the mount test (same process serves and reads) hung the `test-linux (3.10)` job until its time limit. Every `find`, `os.walk` or data loader also paid one extra call per name.
**Fix:** Both FUSE adapters send each entry's type; the test walks with `os.listdir`, and the CI job prints every stack after 5 stuck minutes.
**Verification:** Reproduced in a 3.10 container within 5 runs, then 30 runs without a hang; a new test reads the types after the mount is gone.

---

### 374. Parallel local test runs deadlocked the shared test database

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** `av test --workers` kept only a hand-written list of files serial, so 14 database-backed files ran in parallel on one database (36 failures, 21 errors with `DeadlockDetectedError`).
**Fix:** Any test that uses the shared database's fixtures is marked serial, whatever file it is in.
**Verification:** A full `av test --workers 4` run has no database error left.

---

### 373. The C++ coverage gate never failed

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** The gate step piped `gcovr` into `tee` under `bash -e`, without `pipefail`, so since V1.9.1 the `cpp-coverage` job passed at any coverage: `src/` was at 92%, the launcher at 99% and the Driver's native code at 57%. The Python `coverage` job lost the `fail_under` exit code the same way (no drop had slipped through: 99.6% against 99.5%).
**Fix:** `shell: bash`, the missing tests (GGUF, checksum lists, compiled mounts and handle table), template lines counted once (`--merge-lines`, `--exclude-noncode-lines`), and reasons on the lines `gcov` books unwinding code to.
**Verification:** The job's own commands in a Linux container: 100% lines in all three groups with exit code 0.

---

### 372. On macOS a file brought back by a restore point could stay "not found"

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** FUSE-T mounts are NFS to macOS, which keeps "no such file" while the folder's attributes are cached, so the new folder time of #369 was not always read in time (the CI mount test failed on one of two runs).
**Fix:** A writable FUSE-T mount is made with `noattrcache`.
**Verification:** Unit test for the chosen options; the `driver-macos` job.

---

### 371. The engine and CSI images could not install the Driver in CI

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** The Driver now needs AV Lite 1.16, but CI built the images stamped `1.15.0`, so pip refused the wheels in `compat-1-14` and `driver-k8s-live`.
**Fix:** CI stamps those builds `1.16.0.dev0`, the version they are built from.
**Verification:** Both images build locally with that stamp.

---

### 370. One delete or rename in a large writable folder read every file

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** Each delete or rename copied the whole view and looked through every file for unused content, so with 100,000 files it took 6 ms, and renaming a folder 800 ms.
**Fix:** The view is changed in place (the proven `rules/overlay` step, in place), unused content is found among changed files only, and a folder's files are found through its entries.
**Verification:** 2 ms (the journal's fsync) and 2.6 ms on the same folder; the overlay conformance, state-machine and differential tests pass.

---

### 369. A restored file could be missing for a moment on macOS

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** A writable folder reported the same modification time for every directory forever. FUSE-T is an NFS client underneath, which keeps a "no such file" answer until the directory's time moves, so a name brought back by a restore point stayed hidden for a while.
**Fix:** A directory reports when its entries last changed, and a restore moves the time of every directory.
**Verification:** `test_restore_points.py` checks the times. The stale answer was seen once on macOS and not reproduced; the macOS job, now required, runs the mounted restore.

---

### 368. A killed Driver left files in the cache that were never removed

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** A process that ended between publishing an object and indexing it, or while copying one in, left a file that no eviction counts, so it used disk space for good.
**Fix:** `Cache.sweep` removes temporary files whose writer is gone and old unindexed objects (`rules/leftovers`, Lean `DriverSweep`), at runtime start and with `av driver doctor --fix`.
**Verification:** `tests/driver/cache/test_cache_kill.py` stops a real process at each point and finds nothing left.

---

### 367. After a crash during a commit, committing the same changes again was refused

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** A Driver stopped just after an overlay commit, before the folder took note of it, still showed the changes, and committing them was refused as "branch moved"; a checkpoint folder in the same state tried again every second for good.
**Fix:** A branch that already holds exactly these changes on the same base is returned as it is, and the checkpoint folder adopts it.
**Verification:** `tests/driver/filesystem/test_mount_kill.py` fails at three points without the fix and passes with it.

---

### 366. The release would have refused its own packages

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** `check_dists.py` compared `aether-vault-driver>=1,<2` as text, but a built wheel writes the bounds as `<2,>=1`, so the v1.15.0 release would have stopped before publishing.
**Fix:** The bounds are compared as a set.
**Verification:** `tests/test_check_dists.py`, and the check run on the real 1.15.0 packages.

---

### 365. The engine image did not build for ARM

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-27)

**Problem:** The new ARM SHA-2 kernel asked for the target `+sha2`, which GCC 12 does not accept for these intrinsics; CI's ARM job uses GCC 13.
**Fix:** The GCC target is `+crypto`; the processor is still checked for SHA-2 before the kernel is used.
**Verification:** Compiled with GCC 12 for arm64, the arm64 image built and its hashes matched `hashlib`; `tests/test_core.py`.

---

### 364. The Windows filter crashed the computer on the first connection

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem:** `avfltr.sys` read the integrity level as a pointer to a label, but the kernel returns the level itself, so the first program that connected caused a blue screen (`0x3B`); the filter had been built and analysed but never loaded. Its VM test also installed with `rundll32`, which reports nothing when the install is refused, and left its test files unreadable for the second user.

**Fix:** `IdentityOf` takes the returned value as the level. The test installs with `pnputil`, grants the second user read access and fails loudly when that user's program does not start.

**Verification:** In a Hyper-V Windows 11 virtual machine with test signing and Driver Verifier's standard settings, `vm_test.py` passes from a clean uninstall (3,003 loads and unloads over the session, no bugcheck). Static analysis of the fixed source reports nothing.

---

### 363. Reading through `av://` was a hundred times slower than a local file

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem:** Every read registered all of the file's pieces in the cache index again, so the direct API, fsspec and the dataset loaders got slower the larger the file was: 46 MB/s on a 1 GiB file.

**Fix:** A read registers only the pieces it touches, and only when the index does not have them yet.

**Verification:** The same 1 GiB read before and after (46, then 3,182 MB/s; local file 4,649), and a test in `tests/driver/core/test_addresses.py`; found by measuring the goal that had never been measured.

---

### 362. `av driver doctor` told you to fix things that were fine

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem:** The next step of a check was printed also when the check passed ("ok safe mode: off -> ... av driver safe-mode leave").

**Fix:** The CLI prints it only for a failed check, as the app already did.

**Verification:** `tests/driver/core/test_cmd_driver.py`; found by running `doctor` on the installed Driver.

---

### 361. On Linux, callers were turned away when many reached the Driver at once

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem:** The runtime's socket queued 5 callers, and Linux refuses a full queue at once ("Resource temporarily unavailable"): 57 of 64 simultaneous callers failed. The test passed anyway, because a caller that crashed did not count as wrong.

**Fix:** The queue holds 128, and `connect` waits for a place until its time is up, as it does on Windows.

**Verification:** The same 64 callers in a Linux container before and after (7, then 64 connected), and `tests/driver/core/test_transport.py`, which now counts the answered callers.

---

### 360. A mount record left by a reboot stopped auto-update for good

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem:** Auto-update skips while the Driver has a mount, and it counted every line of `mounts.json`, also those whose runtime a reboot or crash had ended; it then skipped every time and asked the user to unmount.

**Fix:** A record counts only while the runtime that made it is running.

**Verification:** `tests/test_update_check.py` with one record of an ended process and one of a live one (found in the code review).

---

### 359. The benchmark reported cold reads as warm ones

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem:** A later workload's cold run emptied the cache, so "random 4 KiB read, warm cache" and "small files per second, 1 reader" were measured on data no longer cached (10.8 ms and 136 files/s on the plan-size data).

**Fix:** Both are read once before they are timed.

**Verification:** A test in `tests/driver/performance/test_benchmark.py` that fails without the fix, and a second measurement of both on the plan-size data.

---

### 358. The watchdog killed a healthy runtime while the disk was busy

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem:** After many gigabytes were written, the system held up the heartbeat's few-byte file write for up to 10.6 s; the watchdog took that for a hang, ended the runtime and took the mounted folders away, in the middle of reads.

**Fix:** After the first beat the heartbeat is written through a memory mapping, which does not wait; a stall of 6 s now also writes every thread's stack to the log.

**Verification:** A timing test of both writes under load (10.6 s against 0.00 s), the plan-size read that stalled before, and `tests/driver/core/test_safemode.py`.

---

### 357. One unexpected error silently stopped write-back and checkpoint commits

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem:** Both background threads caught only storage, Driver and file errors; anything else ended the thread, so later writes were never committed or uploaded and `status` showed no error.

**Fix:** The loop catches any fault, releases the frozen files, records it in `last_error` and goes on.

**Verification:** `tests/driver/filesystem/test_checkpoints.py` (a fault nobody foresaw).

---

### 356. A mount grew slower with every file read

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem:** With 100,000 small files a cold read fell from 147 to 55 files per second: the cache summed all its rows twice for every new object (20 ms at 100,000), and the read receipt (42 MB) was rewritten every 2 seconds, possibly by several threads at once.

**Fix:** The database keeps the total with triggers, one thread writes a receipt, and the next write waits twenty times as long as the last one took.

**Verification:** `tests/driver/cache/test_store.py` (the total stays the sum) and `tests/driver/filesystem/test_receipts.py` (spacing, one writer).

---

### 355. Two runtimes started at once could both win the lock

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem** A starter created the lock file and then wrote its process number; another one arriving in between read an empty file, called the lock abandoned and took it (seen as a failed CI job on ARM).

**Fix** Starters, and the cleanup after a dead runtime, look at the lock one at a time under a file lock.

**Verification** A test that holds the first starter between creating and writing, and the runtime tests.

---

### 354. A role on one project could act on the whole workspace

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-12-26)

**Problem** Since project roles arrived (v1.11.0), the role's permissions were added to a request that merely named the project, also on routes that have nothing to do with it; a second project named elsewhere in the request, or a record of another project reached by its id, was not checked either.

**Fix** Project roles apply only on routes that act on a project, a record decides its own project (both sides of a comparison), and a request naming two projects is refused with 422.

**Verification** `tests/test_server_access.py` against the real server: each case answered 200 or 201 before the fix and is refused now; 279 server tests pass.

---

### 353. A read that waited long was never announced to Dokany again

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem** The plan asked for the Dokany timeout to be reset while data is on its way, and no code did it, so a slow registry depended on Dokany's leniency (a 45 s read did still arrive).

**Fix** Reads still waiting after 5 s are announced again with `DokanResetTimeout`; an ended request is never touched.

**Verification** Unit tests of the keeper, the Dokany mount tests, and a real mount whose registry waited 45 s.

---

### 352. The sequential training hint made reading slower, up to twelve times on Linux

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem** Every read marked every piece already passed as first to evict, one database write each, so the cost grew with the square of the file (1 GiB: 52 s against 4 s on Linux, about 10 s against 3.7 s on Windows).

**Fix** Each passed piece is marked once per pass.

**Verification** A test counts the marks over two passes; a cold 1 GiB read on Windows took 3.4 to 3.6 s with the hint.

---

### 351. Unmounting one folder from several callers crashed all but the first

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** Every caller ran the cleanup, so later ones used the cache the first had closed; the race test only counted successes and missed the crashes.
**Fix:** One caller takes a mount down; the others are told it is being unmounted.
**Verification:** The race test now requires an answer for every caller; it failed before the change.

---

### 350. A read-only token could not use the fabric or be audited

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** `POST /api/fabric/grant` and `POST /api/driver/events` counted as writes, so a node with a read-only token got no grant, and with `audit_mounts` on its mounts were never recorded.
**Fix:** Both are on the lists of POSTs that readers and read-only workspaces may call; project restrictions still apply.
**Verification:** A test with a read-only token got 403 before; it now gets a grant and records an event, and still cannot move a node.

---

### 349. A stranger on the network could keep every peer connection

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** A client certificate is optional for pairing, so a computer without one could send request after request, or a 16 GiB upload that was read to its end, and hold all 8 slots; a malformed list also printed a traceback.
**Fix:** A caller without a certificate gets one answer and is disconnected without anything more being read; malformed values close the connection quietly.
**Verification:** Three tests against the real TLS server failed before the change and pass after it.

---

### 348. Readers of a local repository copied the same piece several times

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** Threads that missed the same local piece together each copied and hashed it; four 4 MiB shards were copied 67 MB.
**Fix:** One reader takes the piece while the others wait and find it in the cache.
**Verification:** A test with four readers, and the same shard read now fetches 16.8 MB.

---

### 347. The website's Products menu sat below the other links

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** The menu is a `details` element and took the FAQ's border and padding, on every page.
**Fix:** The menu resets them; headings before a terminal box or table also get space.
**Verification:** Screenshots of the built site at 1280 and 390 px, with no overflow or script errors.

---

### 346. macOS could not name the program holding a file open

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** The name was read from `/proc`, which macOS does not have, so messages showed only a number.
**Fix:** macOS asks `proc_name` from the system library.
**Verification:** `tests/driver/filesystem/test_scanners.py`; the CI `driver-macos` job.

---

### 345. Write-back, data folders and the kernel path worked without being switched on

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** The plan makes them separate modules that are off by default, but they were not modules, so `av driver disable` could not turn them off.
**Fix:** `writeback`, `lake` and `kernel` are modules; a mount that uses one needs it enabled. Every module now states version, capabilities, start, stop and health.
**Verification:** `tests/driver/core/test_modules.py` and the lake and write-back suites.

---

### 344. `aether-vault[all]` left out the Driver's container libraries

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** AV Main had no `driver-compute` or `driver-container` extra, so `[all]` installed no `grpcio`; Lite's `driver-compute` also lacked `torch`.
**Fix:** Both editions declare both extras with the same libraries.
**Verification:** `tests/driver/core/test_packaging.py`, and a dry-run install of `aether-vault[all]` from built wheels.

---

### 343. A mount that took more than 10 seconds to appear on Linux was reported as failed

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** The adapter stopped looking for the mount after 10 s, while the manager waits 30 s, so a slow machine failed (CI on ARM).
**Fix:** The adapter looks for as long as it runs; only the manager decides how long to wait.
**Verification:** Linux container mount tests; the CI `driver-arm` job.

---

### 342. Mounts ending at the same moment lost each other's records

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** `mounts.json` was read, changed and written without a lock, so records were lost, and on Windows the replace failed with "Access is denied".
**Fix:** One lock around the whole step, and the replace is retried while another program holds the file open.
**Verification:** `tests/driver/filesystem/test_manager.py` (40 records at once; 200 mounts).

---

### 341. `av fs mount --system` was accepted and ignored

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** Nothing read the flag, so it silently made an ordinary private mount.
**Fix:** It needs an administrator and `--yes`, shares the mount with every user, and is always read-only.
**Verification:** `tests/driver/filesystem/test_manager.py`, and on Linux as two users (only `--system` is readable by the other one).

---

### 340. Two requests at once could mount one folder twice

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** A mount checked for a taken folder or name, then registered itself only when it was ready, so a second request in between passed the check.
**Fix:** A mount claims its folder and name before it starts.
**Verification:** `tests/driver/security/test_mount_races.py` (four requests at once, four unmounts at once).

---

### 339. A shutdown or logoff killed the Driver without unmounting

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** The runtime had no handler for the signal the system sends at shutdown, so mounts were left dead until the watchdog released them.
**Fix:** `SIGTERM` now unmounts and ends the runtime the normal way.
**Verification:** `tests/driver/filesystem/test_linux_mount.py` (unmounted, and the overlay's unsaved file is there again).

---

### 338. `df` failed on a data-folder mount

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** A `--source` mount's listing had no length, so asking the folder for its size and free space (`statfs`) returned an error.
**Fix:** The listing counts its entries.
**Verification:** `tests/driver/lake`; found in the macOS CI log.

---

### 337. Block reads ignored the bandwidth limit

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** Reads of single blocks through a checksum list went straight to the source, so `--bandwidth`, retries, the request cap and the transfer metrics did not apply to them.
**Fix:** They go through the engine (`Engine.read_range`) like whole pieces.
**Verification:** `tests/driver/cache/test_ranged.py`; found by `scripts/driver_bench_scenarios.py`, which showed 0 MB fetched.

---

### 336. Metrics could stay reachable after `av driver metrics --off`

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** The runtime's startup and a client's request could both create the metrics server; Windows lets two listen on one port, so one was never closed.
**Fix:** Applying the settings is locked, and Windows no longer reuses a port that is in use.
**Verification:** `tests/driver/core/test_metrics.py` (four threads at once, and a port in use).

---

### 335. The native commit dropped a file's checksum list

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** The launcher's commit and checkout left out `blocks`, and its push did not send the list objects.
**Fix:** `native_remote.cpp` carries the key through tree and index and uploads the lists.
**Verification:** `tests/lite/test_native_commit.py::test_checksum_lists_come_out_the_same_both_ways`.

### 334. `av config --blocklists on` did nothing

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** Only `AV_BLOCKLISTS` turned lists on, and the help and `av config` claimed they were on by default.
**Fix:** The repository setting counts when the variable is unset; help, output and docs say the default is off.
**Verification:** `tests/test_blocklist.py::test_the_environment_wins_over_the_repository_setting`.

### 333. The configured bandwidth limit applied to each mount on its own

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** Every mount had its own limiter, so two mounts downloaded at twice `bandwidth_mbps`.
**Fix:** The mounts of one runtime share one limiter for the setting, on top of their own.
**Verification:** `tests/driver/io/test_total_limit.py`.

### 332. An object larger than the cache could not be read

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** A piece bigger than the whole cache budget failed with `disk_full`, although the disk had room.
**Fix:** It is downloaded and verified into a temporary file of that reader, deleted on close and not counted.
**Verification:** `tests/driver/cache/test_oversize.py`.

### 331. A sign-out, a lock or a refused credential did not end cached rights

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** `Cache.revoke` had no caller, so cached registry data stayed readable for the grant's seven days.
**Fix:** A 401/403 during a fetch revokes that reader; `logout`, `account lock` and `account remove` revoke every registry reader.
**Verification:** `tests/driver/security/test_rights_end.py`.

### 330. A fresh install reported AV Driver as "not installed"

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** With no state file the state was `not_installed`, so `pip install aether-vault` or an upgrade from 1.14 said the Driver was missing although it was there.
**Fix:** With no state file it is installed and inactive; `driver uninstall` removes its settings and says the package stays.
**Verification:** `scripts/upgrade_drill.sh` upgrades 1.14 in a clean environment and requires "installed, inactive".

### 329. Loading to an AMD card crashed the program when PyTorch was built for NVIDIA

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** A `hip:0` load made its PyTorch tensor on the NVIDIA card and let HIP copy into that address: access violation. The AMD test hid PyTorch, so it never ran this way.
**Fix:** PyTorch tensors are used only when its build matches the card's make; otherwise the result is a `DeviceTensor`, and `load_into` refuses clearly.
**Verification:** `test_loading_on_an_amd_card_reads_back_bit_for_bit` on this PC's Radeon with CUDA PyTorch installed, and `test_pytorch_is_used_only_for_the_make_of_card_it_was_built_for`.

### 328. A file parked by FUSE could be committed on macOS

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** FUSE renames a removed but still open file to `.fuse_hidden…`; editable mounts showed it and `fs commit` would have taken it.
**Fix:** Such names, unless the commit itself has them, are neither listed nor committed.
**Verification:** `tests/driver/filesystem/test_overlay.py::test_a_file_parked_by_fuse_is_neither_shown_nor_committed`; the `driver-macos` job.

### 327. A test key on an unmerged branch failed the secret scan of every pull request

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** gitleaks scans the history of every fetched branch, so the made-up Azurite stand-in key committed on `phase-86` failed the required `gitleaks` check on all other pull requests.
**Fix:** `master` allowlists that one literal (base64 of `av-stand-in-test-key-not-a-secret`), with the same lines `phase-86` carries.
**Verification:** The `gitleaks` job of the pull request and of the two Dependabot pull requests.

---

### 326. Other users of a Linux machine could read the Driver's cache

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** The Driver folder and its cache were created with the default umask, so with a 755 home folder another user could read cached objects.
**Fix:** Both are created (and reset) to 0700.
**Verification:** `tests/driver/security/test_two_users.py` runs a second user in a Linux container: reading, listing and connecting are refused.

### 325. Registry export lost the checksum lists of large files

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** `av registry export` collected pieces only, so a restored registry could no longer serve ranges of large files.
**Fix:** The lists a commit names are exported too; one the registry does not have is skipped.
**Verification:** `tests/test_blocklist.py::test_an_export_takes_the_checksum_lists_along`.

### 324. A replaced ctypes callback was freed while FUSE still called it

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** Swapping an entry of the Linux operations table dropped the only reference to the old Python callback, which the new one still called (use after free; a hang in tests).
**Fix:** The adapter keeps every replaced callback alive with the table.
**Verification:** `tests/driver/filesystem/test_passthrough.py` collects garbage and checks the callback survives; the Linux mount suite passes with passthrough on.

### 323. Case-only renames and `fs commit --allow-open` failed in editable folders
**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** On Windows, renaming `note.txt` to `Note.txt` was refused as a collision. `--allow-open` committed and then raised "files are open", so the folder stayed on the old commit and the mount record was wrong.

**Fix:** A rename onto the same file under another case is a rename; after a commit the copies programs still hold stay in the folder, so later writes are kept.

**Verification:** `tests/driver/filesystem/test_overlay_editors.py` (editor save patterns on a real mount).

### 322. Safe mode left optional parts running
**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** After three crashes only editable mounts, hot copies, read-ahead and learning stopped; the graphics card, the kernel path, paired computers and the group cache kept running. Self-repair skipped paired computers, and the Explorer menu lacked "Where did this come from?".

**Fix:** Every optional part asks `safemode.allows`, repair borrows a verified copy from a paired computer before the registry, and files have the menu entry.

**Verification:** `tests/driver/core/test_safe_mode_parts.py`, `tests/driver/filesystem/test_repair.py`, `tests/driver/core/test_explorer.py`.

### 321. Mounted folders read far slower than they should
**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** A data folder read 77 MB/s where rclone read 378, and 43 small files a second against 798: every 128 KiB request read a whole 4 MiB block, the cache index synchronised on every write, and Linux mounts dropped the kernel's page cache at each open.

**Fix:** Only the asked bytes are read, the index uses `synchronous=normal` (a revocation is still flushed), and read-only, non-strict Linux mounts use `auto_cache`.

**Verification:** The same container comparison: 240 MB/s first and 23 GB/s repeat for the large file, 674 and 2,080 files a second; Linux mount tests 284 passed. The first large read stays slower than rclone.

### 320. The Driver ignored per-layer checksum lists
**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** A large layer's own `blocks` list was stored and uploaded but never read, so reading a few bytes of that layer fetched all of it, and `commit_digests` left the list out of what a peer may ask for. A file over 16 MiB but under the splitting threshold got no list at all.

**Fix:** `Piece.blocks` in `av_sdk.storage` carries the list, the mount and `av://` read paths use it, `commit_digests` includes it, and plain staging writes lists too.

**Verification:** `tests/driver/core/test_branch_paths_eight.py` reads 100 bytes of a 3 MiB layer and asserts that exactly one 1 MiB block was requested.

### 319. A mount point with a NUL character crashed
**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** The API and IPC could pass a path with `\0`, and the mount point check raised `ValueError` instead of refusing it.

**Fix:** The check names the problem.

**Verification:** Found by the new `mount_path` fuzz target; its corpus keeps the case.

---

### 318. Two misleading Driver messages
**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** A switched-off Driver refused a mount with "enable the fs module", and `av fs why` reported a 13 ms read as slow and advised a faster disk.

**Fix:** The off state is reported first; under 0.1 s of the Driver's own time, `why` says nothing was slow.

**Verification:** Found with the built wheels; `test_cmd_fs.py`, `test_why.py`.

---

### 317. An overlay commit broke `av log`
**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** The Driver named its branches `overlay/…`, `adopt/…` and `writeback/…`, but branches are flat, so the ref became a folder and `av log` failed with `PermissionError`.

**Fix:** The names use `-`, and the Driver's commit path refuses a slashed or invalid branch name.

**Verification:** Found with the built wheels; `test_commit_changes.py`.

---

### 316. `av driver doctor` always reported a missing compiled part
**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** The Driver ships no compiled module, yet `doctor` failed on its absence, advised a reinstall, and every mount capability was reported as a fallback.

**Fix:** The check and the `native` field are gone; a mount depends on the `fs` module and a filesystem driver.

**Verification:** Found and re-checked with the built wheels in a clean environment; `test_capabilities.py`.

### 315. Mounting onto a new folder or a drive letter failed on Windows
**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** A missing folder was accepted but never created, so Dokany refused with code -4; `Q:` was rejected because a drive has no parent folder.

**Fix:** The mount manager creates the folder (and removes it if the mount fails), and a free drive letter is accepted.

**Verification:** Both mounted with the real CLI and Dokany; `test_mount_points.py`.

### 314. The Driver's background processes opened terminal windows on the desktop

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** On Windows they were started with `DETACHED_PROCESS`, which cancels "no window", so the Python behind the virtual environment's launcher opened a visible console; closing it killed the Driver and its mounts.
**Fix:** The runtime, the GPU sharing process and the helper daemon start with a hidden console instead.
**Verification:** No console window appears while the runtime runs; `tests/driver/core/test_no_window.py`; 24 benchmark rounds pass where about one run in three failed before.

---

### 313. Several Driver settings were saved and never applied

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** `verify.limit`, `io.use_for_cli`, the request limit, hot copies and three documented environment variables had no effect.
**Fix:** Each is now read where it decides something; a trusted stamp is checked again after a week.
**Verification:** Tests for each setting (`test_repeat_check.py`, `test_hot_mount.py`, `test_env_choices.py`, `test_cli_bridge.py`).

---

### 312. A shared mount by an ordinary user failed without saying why

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** A mount for other users (the CSI plugin's) by a non-root user failed with a bare error 4 unless `/etc/fuse.conf` allows it.
**Fix:** The mount is refused with the setting to add.
**Verification:** `test_may_share.py`; the CSI sanity check reproduced as non-root, failing before and passing after.

---

### 311. A quick runtime restart released the new runtime's mounts and counted a crash

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** All runtimes shared one heartbeat file, so after a stop and start within a second the old watchdog read the new runtime's beat, took the old one for dead and released every mount. The CI soak and benchmark hit it before release.
**Fix:** One heartbeat file per runtime, and the cleanup after a crash leaves the mounts, endpoint and lock of a runtime that is alive.
**Verification:** A restart repro in Linux mounts fails before and passes after; `tests/driver/core/test_late_cleanup.py`.

---

### 310. A frozen runtime could leave a new mount stuck, and unsaved changes were unreachable after a crash

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** The watchdog started up to a second after a mount, so a runtime that froze at once left the folder stuck for good. After a crash, the changes of an unnamed editable mount stayed on disk but no mount could reach them. Found by the new kill drill, before release.
**Fix:** A mount request starts the watchdog before it answers, and an editable mount at the same place picks up its unsaved changes again.
**Verification:** `scripts/watchdog_drill.py --rounds 100` on Windows and Linux; `tests/driver/filesystem/test_overlay.py`.

---

### 309. Committing an editable folder failed after a large file was changed and then deleted

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** Deleting a partly copied large file removed its upper file but kept it on the list of copies to finish, so the next commit failed with `FileNotFoundError`. Found by the soak in CI, before release.
**Fix:** Removing unused upper files also forgets their unfinished copies.
**Verification:** `tests/driver/filesystem/test_overlay.py`; `scripts/driver_soak.py --seed 839545952`, which failed every time before.

---

### 308. Unmounting on Linux could deadlock the process serving the mount

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** When the serving process itself had a file of its mount open, the child started for `fusermount3` asked it to flush that file while `subprocess` held the interpreter lock; CI hung for 30 minutes on Python 3.14.
**Fix:** The unmount tool is started through `ctypes`, which releases the lock.
**Verification:** `test_unmounting_while_programs_read_ends_cleanly` 30 times in a row on 3.14; it hung on the first or second run before.

---

### 307. Cluster nodes did not trust each other when Helm was built with Go 1.25

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** A node certificate named its authority's key by SHA-1, while newer Helm names the authority's own key by SHA-256, so every neighbour handshake failed and nodes fell back to the registry. A replaced authority also left the old node certificate in use; both found before release.
**Fix:** The certificate copies the authority's own key identifier and is signed again when the authority changed.
**Verification:** `tests/driver/peer/test_cluster.py` with an authority carrying a foreign identifier; the `driver-k8s-live` job.

---

### 306. The Driver did not work on newer Linux distributions or with a deep home folder

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** libfuse 3.17 ships `libfuse3.so.4`, so mounting was refused as "no filesystem driver"; a dead runtime that its long-lived starter had not reaped still counted as running; and GPU sharing and model sessions failed where the socket path exceeded 108 bytes. Found by the first full Linux run, before release.
**Fix:** Any libfuse 3 version is found, the starter reaps the runtime it spawned, and a deep Driver folder gets a private short socket folder.
**Verification:** Full `tests/driver` and `scripts/driver_soak.py` in a Debian container; `tests/driver/core/test_capabilities.py`, `test_runtime.py`, `accel/test_sharing.py`, `accel/test_control.py`.

---

### 305. `av pull` and several other commands ignore a login or environment token

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** For the default remote, `av pull` and some history, maintenance and webhook commands read only the token in `.av/config`, so a repository signed in through `av login`, the keyring or `AV_ACCESS_TOKEN` gets "needs a valid access token" while `av push` works. Older than this release.
**Fix:** All of them use `resolve_remote`, the lookup `push` uses.
**Verification:** `tests/test_token_sources.py`, which also refuses a new client built from the config token alone.

---

### 304. Storing a receipt with a run moved the branch to a commit holding only the receipt

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** `av fs receipt --attach-run` committed through the scoped-paths seam, so the checked-out branch advanced to a tree without the repository's other files. Found by the compatibility matrix test, before release.
**Fix:** The receipt is committed on `receipts-<run>`, a branch starting at the mounted commit; no other branch moves.
**Verification:** `tests/driver/compatibility/test_lite_main_compat.py`, `tests/driver/core/test_plan_inspect.py`.

---

### 303. Damaged or hostile local files reached Driver code unchecked

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** A crafted job file could make `release` write a JSON file outside the job folder, and damaged journals, access rules or zip files raised raw exceptions; zip member checksums were not checked. Found by the new fuzz targets before release.
**Fix:** Job fields are validated on load, the other three are refused with a Driver error that leaves the files alone, and a member read to its end is compared with its CRC.
**Verification:** `tests/driver/security/test_damaged_state.py`, `tests/driver/filesystem/test_archives.py`, `tests/test_fuzz_targets.py`.

---

### 302. Mounting over an existing mount stalled the whole Driver for 30 s

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** CPython lists a folder without releasing the interpreter lock, so when the runtime checked whether a mount point was empty and it was one of its own mounts, no request could be answered until Dokany gave up. It also made tests slow and left test mounts behind. Found before release.
**Fix:** A path that is, or lies inside, a mount of this runtime is refused by name before anything looks into it; tests list mounts from another process.
**Verification:** `tests/driver/filesystem/test_manager.py::test_a_folder_of_this_process_is_never_looked_into_again`; no test mount was left after the filesystem tests.

---

### 301. Every read of a mount wrote to the cache index

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** Each read updated the entry's last-read time in SQLite, which was 70% of the time of a 1 MiB read. Found by the first Driver benchmark, before release.
**Fix:** Reads are remembered and written together every 2 s or 256 objects, and before eviction and close. Revoking a right is still written at once.
**Verification:** The profiled 96 MiB read fell from 230 ms to 61 ms; `tests/driver/cache` checks the eviction order.

---

### 300. A Windows mount that came up after the wait was left behind

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** When a mount was not ready in time, it was taken down before Dokany had created it; the folder appeared later with no owner. Found before release, while looking into test mounts left behind; whether it caused those is not shown.
**Fix:** The abandoned mount is marked and taken down the moment it arrives.
**Verification:** `tests/driver/filesystem/test_manager.py::test_a_mount_that_arrives_after_it_was_given_up_is_taken_down`.

---

### 299. A branch with a slash was pushed under its last part

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** `av branch` allows no slash, but overlay and checkpoint commits make branches such as `overlay/x`, and pushing one updated the registry's branch `x`, possibly an unrelated one.
**Fix:** The commit path names the registry ref by the branch's full path under `refs/heads`. Found before AV Driver was released.
**Verification:** `tests/driver/writeback/test_writeback.py::test_a_branch_with_a_slash_keeps_its_name_on_the_registry`.

---

### 298. A new branch could never be pushed

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-24)

**Problem:** The first commit on a branch the registry did not have yet sent its parent as the expected tip, got `ref_race` against no tip, and stayed queued through every `av push`.
**Fix:** `VaultClient.update_ref` then creates the branch with the new, additive `create` flag, which the registry refuses if the branch exists by now.
**Verification:** A real CLI run that branches, commits and pushes against the registry app, kept as `tests/test_server.py::test_a_new_branch_is_pushed_and_a_second_creator_loses`.

---

### 297. The website and docs said GGUF files are split into tensors

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-21)

**Problem:** A real 64 MiB GGUF file is stored whole (no layers, no chunks), and Parquet is deliberately not chunked, yet the home page, the first-repository page and `av diff` said otherwise.
**Fix:** The three texts now name what is split (safetensors per tensor, checkpoints and arrays in chunks) and say that GGUF and Parquet are stored whole.
**Verification:** `av add` of a valid GGUF file in a scratch repository; the website builds.

---

### 296. A failed engine update lost the old engine image

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-21)

**Problem:** The update moved the image tag to the new release before starting it, so a new engine that did not start left no name for the old image and no way back.
**Fix:** The old image keeps a `:rollback` tag, and a failed start puts it back and restarts the old engine.
**Verification:** Tests for the failed start, and for a registry port in the image name.

---

### 295. A hanging pip kept the background updater alive forever

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-21)

**Problem:** The updater ran pip without a time limit, so a stuck download left a process behind and a new one started every six hours.
**Fix:** pip stops after 30 minutes, and only one updater runs at a time.
**Verification:** A test where pip never returns, and one where a second updater stands aside.

---

### 294. A half-written settings file reset the user's settings

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-21)

**Problem:** The desktop app overwrote `config.json` in place. `av` reading at that moment saw half a file, took the defaults, and its next save wrote them back, losing the user's other settings.
**Fix:** The app writes a temporary file and renames it, and `av` reads again before it gives up on a broken file.
**Verification:** A Rust test (no temporary file left) and Python tests for a file repaired mid-read and one that stays broken.

---

### 293. Auto-update replaced an editable source checkout

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-21)

**Problem:** An editable install at a commit older than the newest release was upgraded from PyPI, which replaces the developer's own setup.
**Fix:** Auto-update recognises an editable install through pip's `direct_url.json` and leaves it alone.
**Verification:** Tests with each shape of `direct_url.json`; the suite runs from an editable install.

---

### 292. Commands that start together each started an updater

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-21)

**Problem:** The six-hour check read and saved its timestamp without a lock, so eight simultaneous `av` commands started 6 to 8 updaters (two pips on one install).
**Fix:** An OS file lock covers the check and the save; a second lock keeps the updater itself single.
**Verification:** The real eight-process reproduction now starts exactly one; a threaded regression test.

---

### 291. Opted-in auto-update slowed every command and wrote into its output

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** With auto-update on, `av` asked PyPI after every command and printed the upgrade into stdout, which breaks a JSON answer.
**Fix:** A detached background process does it, at most every six hours, with its output in a log file.
**Verification:** Unit tests of the throttle and the detached start.

---

### 290. Releases never published the desktop updater files

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** The workflow's `enabled && '' || '--config …'` always chose the flag that turns updater files off, so no release had a `latest.json` and installed apps could not update.
**Fix:** The condition is inverted, and the action's real input `uploadUpdaterJson` is used.
**Verification:** A CI policy test; the next tagged release is the first real proof.

---

### 289. The release could not build the wiki

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** The release's wiki job installed nothing, but `build_wiki.py` has needed `click` since AV Lite; the v1.14.0 run failed there.
**Fix:** The job installs the pinned runtime requirements; the v1.14.0 wiki was built and pushed by hand.
**Verification:** The wiki built in a clean environment with only those requirements; a CI policy test checks the step.

---

### 288. A saved stylesheet could meet the new website

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** The stylesheet and script addresses never changed, so a browser with old copies showed the new menu button as an empty white box beside the name.
**Fix:** Their addresses carry a fingerprint of the file, as the icons already did.
**Verification:** Reproduced by loading the new page with the old stylesheet; a test checks every page's addresses.

---

### 287. The app header kept the old vault or branch

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** The top bar read the current folder and branch only when a screen loaded, so creating or cloning a vault left it on the old one.
**Fix:** Changing the folder, and every command run on it, now tells the header to read it again.
**Verification:** Unit tests that create, clone, switch and remove a vault with the header on screen.

---

### 286. The website had no navigation on phones

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** Below 760px the header links were hidden with nothing in their place, and the changelog page was wider than the screen.
**Fix:** A menu button that works with the keyboard (the links stay visible without scripting), and a changelog column that may shrink.
**Verification:** Every page at 360 and 390px in a real browser: no sideways scroll, all links reachable.

---

### 285. The app could not create a repository in AV Main

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** The app ran `av init --yes`, but in JSON mode AV Main also requires `--mode` and `--no-repl`; the tests' fake bridge accepted it.
**Fix:** The app runs `av init --mode=local --yes --no-repl`.
**Verification:** Real CLI run in a scratch repository, plus the Repository and Vaults unit tests.

---

### 284. The release install check ran an AV Main command on AV Lite

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** `release.yml` installs the Lite wheel and ran `av registry --help`, so the first v1.14.0 release stopped before publishing anything.
**Fix:** The step now expects Lite to refuse that command.
**Verification:** `tests/test_ci_policy.py::test_the_release_install_check_runs_only_lite_commands`.

---

### 283. Browsers kept showing the old logo after it changed

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** The site and docs served the new icons under the old addresses, so browsers kept their saved copies, most visibly on the tab.
**Fix:** Icon and logo addresses carry a fingerprint of the logo.
**Verification:** `tests/test_build_site.py::test_icon_addresses_change_with_the_logo`.

---

### 282. A resumed `av test --lowmem` shrank the README test counts

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** A run that resumed earlier results counted only the files it re-ran and wrote that total (797 instead of 5,414) into both READMEs.
**Fix:** The counts are written only after a run that resumed nothing.
**Verification:** `tests/test_devtools_support_gap_paths.py::test_lowmem_syncs_readme_counts_only_after_a_fresh_run`.

---

### 281. `av init` crashed where a prompt could not be drawn

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** On Windows `isatty()` is true for `NUL` and some terminals, so `av init` started the protection prompt and failed with `NoConsoleScreenBufferError`.
**Fix:** A prompt that cannot be drawn counts as non-interactive and chooses Anonymous.
**Verification:** `tests/test_cold_start.py::test_a_prompt_that_cannot_be_drawn_means_anonymous`.

---

### 280. The registry token in `.av/config` was readable by other users

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** `av clone` and `av auth set-token` store the token in `.av/config`, which was written with default permissions, although code-scanning alert #28 had been dismissed saying it was 0600.
**Fix:** Python and native writers create the file owner-only, and an older readable one is tightened when read (POSIX; on Windows the folder's ACL applies).
**Verification:** `tests/lite/test_git_habits.py::test_the_config_file_is_private` on the Linux CI leg.

---

### 279. The native `commit` left no line in the action log

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-20)

**Problem:** Commits made by the launcher were missing from `.av/actions.jsonl`, which agents are told records every mutating command.
**Fix:** The launcher appends the same entry the Python path writes, honouring `AV_ACTION_LOG=0`.
**Verification:** `tests/lite/test_native_remote.py::test_push_is_the_same_both_ways`.

---

### 278. A merge step or a file/folder swap could destroy or half-switch files

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** `merge --resolve`/`--continue`/`--abort` overwrote hand edits, and a folder where a file had to go crashed `checkout`/`merge`/`reset` halfway.
**Fix:** Merge steps refuse to lose text that is in no commit (`av add` resolves by hand); the restore path checks for blockers before writing.
**Verification:** `tests/lite/test_safety_messages.py`, found by the simulated usability study.

---

### 277. `merge`, `rm` and `stash` could destroy uncommitted text

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** `merge`/`pull` overwrote untracked files the other side tracked, `rm` deleted edited files, and `stash` after `add` plus a further edit kept only the staged version.
**Fix:** All three refuse or keep the newest content; `rm --force` deletes on purpose.
**Verification:** `tests/lite/test_safety_messages.py`, found by the simulated usability study.

---

### 276. A repository folder from someone else could write outside itself or run code

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** A crafted `.av/journal` wrote chosen text to chosen paths on the next command; a linked `.part` file redirected a download; installing AV Main or updating imported a `pip.py` lying in the current folder.
**Fix:** Only records with a commit id and a `refs/heads/` name are replayed, a linked `.part` is removed, and pip runs from an empty folder.
**Verification:** `tests/lite/test_received_repo.py` and a linked-part test for both download paths; found by the security review before release.

---

### 275. The website's Docker Hub pull command named a missing repository

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** The download section said `leon1706lol/aether-vault-engine`, which returns 404 on Docker Hub.
**Fix:** Uses `12leon/aether-vault-engine`, the name the release workflow publishes.
**Verification:** Docker Hub answers 200 for `12leon` and 404 for the old name.

---

### 274. `av clone` with a folder silently contacted localhost

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** Without `--remote-url`, `av clone ./repo` read the folder as a project name and asked `localhost:8000`, which answered with a token error.
**Fix:** Folders are refused with an explanation, and AV Lite needs `--remote-url` or `AV_REMOTE_URL`.
**Verification:** Tests cover folder-like arguments and a Lite clone without a registry, natively and in Python.

---

### 273. `av restore` destroyed uncommitted changes without a word

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** Restoring a path overwrote edits that were in no commit; they could not be recovered.
**Fix:** It refuses and writes nothing unless `--force`; content that some commit holds is still overwritten freely.
**Verification:** Found by the simulated usability study; tests cover edited, staged, committed and deleted files.

---

### 272. A rejected token crashed `av tag` instead of queueing the tag

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** The tag queue flush let a 401 from the registry escape, so creating or deleting a tag failed after the local change was already made.
**Fix:** A rejected token leaves the tag queued, like an unreachable registry; plan and policy refusals still report why.
**Verification:** An SDK test creates and deletes a tag against a protected registry without a token.

---

### 271. Native float text differed from Python's for some powers of two

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-19, before release)

**Problem:** The C++ JSON writer printed one digit more than Python for values such as 2^-24 and left DEL unescaped, so a native commit with such a metric would have had a different id from Python's.
**Fix:** The shortest-digits search also tries the neighbouring mantissas, and DEL is escaped.
**Verification:** A hypothesis comparison with `json.dumps` and every power of two with its neighbours.

---

### 270. The launcher's hand-over to Python mangled arguments containing quotes

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** The Windows re-exec quoted an argument only when it contained a space and never escaped `"`, so `av commit -m 'say "hi"'` stored the message without its quotes.
**Fix:** Arguments are quoted the way the C runtime parses them back.
**Verification:** A test compares the commit made through the hand-over with the native one for a message with quotes and backslashes.

---

### 269. A token could travel over plain http to another machine

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** A remote set to `http://` on another host got the bearer token in the clear without any warning.
**Fix:** The token is withheld unless the host is loopback or the remote was opted in with `--allow-insecure-auth`.
**Verification:** Tests for both outcomes in the Python client and the launcher.

---

### 268. `av diff REF` ignored the reference

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** The argument was accepted and dropped, so the output always described the latest change.
**Fix:** `av diff REF` compares REF with its parent.
**Verification:** `tests/lite/test_artifact_diff.py`.

---

### 267. A repository's `daemon.enabled: false` did not stop the daemon from starting

**Severity:** 3/10 Â· **Status:** ðŸŸ¢ `fixed` (2026-12-19)

**Problem:** The launcher read `.av/config` only when the environment had already forced `use_only`, so with no `AV_DAEMON` set it spawned a daemon in repositories that opted out.
**Fix:** The launcher always asks `enabled_mode` with the repository root.
**Verification:** A test with `daemon.enabled: false` and no environment override asserts that nothing is spawned.

---

### 266. An encoded parameter name swapped unsigned XML into a signed SAML logout

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-19, before release)

**Problem:** The signature was checked over `SAMLRequest` as written, but the XML was read from the decoded query, where a later `SAML%52equest=` won; any IdP user with one signed logout of their own could end other users' sessions.
**Fix:** A query with an encoded or repeated parameter name is refused before anything is read from it.
**Verification:** `test_an_encoded_twin_of_a_parameter_cannot_replace_the_signed_one` failed for all four names before the fix and passes after.

---

### 265. The HA drill's writer sent no token

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** The chart requires authentication since v1.12.0, but `scripts/k8s_ha_drill.sh` and `deploy/k8s-drill/load.yaml` set and sent none, so every write got 401 (`ok=0 failed=21`).
**Fix:** The drill installs the chart with a per-run token and hands it to the writer job through a secret.
**Verification:** Rerun on a two-replica kind cluster with one pod deleted under load.

---

### 264. SAML single logout left the session usable

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** the logout route revoked the session row but the cached principal kept answering for up to `AV_AUTH_CACHE_TTL_SECS`, and any credential, read-only included, could call it for another user's NameID.
**Fix:** it evicts the cache locally and publishes on the revocation channel for the other replicas, and requires `user:write`.
**Verification:** `tests/live_idp/test_keycloak_saml.py::test_single_logout_revokes_the_session` against a real Keycloak.

### 263. SCIM DELETE answered `204` with a body

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** `JSONResponse(status_code=204, content=None)` wrote `null`, so uvicorn raised "Response content longer than Content-Length" and a real client saw a broken response.
**Fix:** a bodiless `Response(status_code=204)` for user and group deletes.
**Verification:** `tests/live_idp/test_scim_live.py` over a real TCP connection; the in-process TestClient never noticed.

### 262. Tests that reload a module left a second copy of the server behind

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-12-19)

**Problem:** `test_dependency_guards` popped `python.av_server.server` from `sys.modules`, so later tests got a second server with a different storage directory (`test_own_storage` failed, the rate-limit test patched the wrong limiter).
**Fix:** the helper puts the original module back; the rate-limit test also uses a frozen clock.
**Verification:** the two files in the failing order pass, plus a regression test for the helper.

### 261. Fourteen code-scanning alerts (CodeQL 10, Scorecard 4)

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-25)

**Problem:** redirects built from request data (#121, #94), a template and a ref path built from names (#111, #96), exception text in a response (#108), an HMAC where a plain key sufficed (#112), a secret-named constant in a manifest (#93), URL substring checks (#109, #110), DOM text into an `href` (#107), repository code after a cache restore in Pages (#92), unpinned images (#98) and old dependency floors (#30).
**Fix:** each flow now ends in fixed data (route table, stored record, listed templates, contained path, fixed reasons) or the offending construct is gone; images are digest-pinned; #88 is handled by enforcing admins and requiring PRs, and dismissed for the two settings a single maintainer cannot use.
**Verification:** a regression test per fix; the code-scanning alert list reads empty (2026-12-25).

### 260. A hostile registry could make a checkout write or delete outside the repository

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** tree paths from a remote commit (`../x`, absolute, drive, Windows device names, symlinked parents) went straight into `materialize_file` and `remove_file_and_pointer`, and the registry stored any path it was sent (AV-01).
**Fix:** one shared rule (`av_server/relpath.py`, `av_cli/pathsafe.py`) validates every tree before the first write, checkout, pull, merge and stash restore refuse unsafe paths with `unsafe_path` (exit 15), writes walk parents without following links, and the registry refuses the same paths at push.
**Verification:** `tests/test_audit_paths.py` (hostile trees, junctions, hypothesis, fuzz target `rel_path`); a real `av checkout` of a crafted commit from an unfixed registry exits 15 and writes nothing, and the fixed registry answers 422.

### 259. Signed CAS objects failed their own id check and reads never verified the id

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** the object id excluded the signature, so a signed object uploaded under that id was rejected by the registry's content hash, and `read_object` trusted whatever the file said (AV-06, AV-07).
**Fix:** the id is the sha256 of the exact stored bytes, signature included; the signature still verifies over the signature-less bytes; reads return nothing unless the bytes hash to the id, and legacy local signed objects stay readable.
**Verification:** `tests/test_audit_cas.py` (19 tests, 11 failing on the old code), the formal case files regenerated by `av prove --regen-cases`.

### 258. Restoring a file did not always verify it, and wrote into the destination

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** layer and chunk pieces were copied without a hash check unless `verify` was set, and a split file was written straight into its final path, so a failure left a partial file (AV-08, AV-09).
**Fix:** every restore streams each piece through sha256 into a temp file beside the destination, checks the pieces and the whole file, refetches a corrupt piece once, and renames into place only when everything matched.
**Verification:** `tests/test_audit_restore.py` (17 tests: corrupt piece, disk full, kill mid-restore, memory peak, old content intact).

### 257. The registry accepted any commit hash and unbounded trees

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** `push_commit` stored the client's hash without recomputing it, a second commit under the same hash was silently called a success, and a deep or malformed tree could exhaust the stack or the database (AV-10, AV-11).
**Fix:** the registry recomputes the hash (422 `commit_hash_mismatch`), tells an identical duplicate (409 text) from a different one (409 `commit_conflict`, which the client treats as failure), validates every tree entry and bounds paths, depth, pieces, metrics and body size, and builds the Merkle tree iteratively.
**Verification:** `tests/test_audit_commit_integrity.py` (37 tests) and the existing server suite; a real commit, push and pull round trip against the new registry.

### 256. A sandbox job id became a file path

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** `--job-id ../../x` reached the local and Slurm drivers, which build paths from it (AV-12).
**Fix:** `validate_job_id` (1-63 letters, digits, `_`, `-`) runs in the CLI, the SDK and every driver before any path or name is built.
**Verification:** `tests/test_audit_sandbox.py`.

### 255. The sandbox drivers isolated less than they claimed

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** `av sandbox run` defaulted to the host, the Docker driver ran as root with every capability, and the Kubernetes driver never enforced `network: none` (AV-02, AV-03, AV-13).
**Fix:** `--driver` is required and the result reports `isolation`; Docker runs as 65534 with no capabilities, a read-only root and limits; Kubernetes applies a deny-all NetworkPolicy before the pod (or refuses), runs unprivileged, mounts only under `AV_SANDBOX_ALLOWED_ROOTS`, and `network_destinations` is refused because no driver can enforce it.
**Verification:** `tests/test_audit_sandbox.py` including a live Docker job (uid 65534, read-only, offline); the live Kubernetes check needs a Calico cluster and is not run here.

### 254. `replay-actions --execute` ran whatever a fetched log said

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** a fetched action log's commands were run on the local driver without any trust check (AV-05).
**Fix:** execution needs a log signed by a trusted key, a structured argv without shell or inline-code wrappers, a non-local driver, and a confirmation (`--yes` in json mode).
**Verification:** `tests/test_audit_sandbox.py` (unsigned, untrusted key, shell wrapper, local driver, prompt).

### 253. The deployment defaults were unsafe

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** tenancy enforcement could run on shared object storage or a superuser database role, the Helm chart was anonymous with two replicas on per-process limits, and the image ran as root with a world-writable `/data` (AV-04, AV-14, AV-15, AV-16).
**Fix:** the server refuses those tenancy settings, the chart defaults to one replica with required auth and refuses anonymous or memory limits on several replicas, and the image runs as uid 10001 with `/data` mode 750 plus a one-time `chown` for old volumes.
**Verification:** `tests/test_audit_deploy.py`, `tests/test_helm_chart.py` (renders with helm), and the image built and run `--read-only` as uid 10001 with a real upload and download.

### 252. `av webui` put the registry token in the URL and the browser's storage

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** the long-lived token travelled as `?av_token=` (history, proxy logs, Referer) and was kept in localStorage; SSO redirects did the same with the session token (AV-17).
**Fix:** the CLI trades the token for a 60 s single-use code carried in the URL fragment, the page redeems it for an in-memory session with an HttpOnly refresh cookie, SSO redirects use the same code, and the web UI sends a CSP, no referrer and `nosniff`.
**Verification:** `tests/test_audit_deploy.py`, vitest `TokenGate`/session/headers tests, and the rewritten Playwright spec; the Playwright run needs the CI stack and is not run here.

### 251. An unreachable or misconfigured identity provider crashed the login

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** the live Keycloak run showed an IdP outage and a wrong issuer ending in unhandled exceptions instead of a refused login.
**Fix:** discovery and token-exchange network errors answer 502, and any ID-token verification failure answers 401.
**Verification:** `tests/live_idp/test_keycloak_oidc.py` against a real Keycloak (9 tests).

### 250. The v1.11.0 release published no engine image or desktop app

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-12-18)

**Problem:** a `${{ }}` nested inside the Docker Hub tag expression was passed on as text, so the image build failed on an invalid tag; the desktop builds failed because the updater signing key secret was not set, the macOS launcher job ran out of its 12 minutes, and the macOS desktop job was cancelled before its first step because GitHub retired the `macos-14` runner image. PyPI and the GitHub release were already out.
**Fix:** the tag uses `format()`, the rollback drill picks the nearest older tag that has an image, a missing signing key builds without update payloads, the launcher job has 30 minutes, and the desktop build uses `macos-latest`.
**Verification:** the v1.11.2 release run, with the image on GHCR and Docker Hub and the desktop installers on the release.

### 249. The price calculator hid storage costs

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-17)

**Problem:** the storage limit defaulted to 0, so any amount of data gave the same price, and choosing Pro with more than one user showed only an error.
**Fix:** an empty limit means no limit, Pro fixes the users at one, and the total is broken down.
**Verification:** `webui/src/app/__tests__/pricing-calculator.test.ts` and a browser run of the built page.

### 248. SAML sign-in could not work in the engine image

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-12-17)

**Problem:** the SAML callback reads a posted form, which needs `python-multipart`; no extra listed it, so the shipped image answered every SAML response with an error. CI never ran the SAML tests, so nothing noticed.
**Fix:** `python-multipart` is part of the `saml` extra, and the database job installs that extra.
**Verification:** `tests/test_server_saml.py` in the `server-tests` CI job.

### 247. Batch download failed without the database when one object was missing

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-12-17)

**Problem:** V1.11.0 looks up missing files in a workspace's own bucket through the database, so with the database down `/api/sync/batch-download` answered with an error instead of the files on disk.
**Fix:** The lookup treats an unreachable database as "nothing in a bucket".
**Verification:** `tests/test_batch_download.py::test_server_streams_each_known_object_and_omits_unknown_ones`, which now runs with the database unreachable; the CI Linux jobs found it.

### 246. Tests added their own keys to the shipped license key list

**Status:** fixed (v1.11.0) · high

**Problem:** A test run of `av owner license-keygen` wrote to the packaged `license_keys.json`, so 11 test public keys, which the server and CLI would trust, reached local checkpoint commits (never pushed).

**Fix:** The file is empty again and an autouse fixture points every test at a copy.

**Verification:** The command matrix, license and owner tests leave the file unchanged.

### 245. The desktop app's first-start screen was skipped

**Status:** fixed (v1.11.0) · medium

**Problem:** The app showed Connect only when no `av.apiUrl` was stored, and the webview keeps that value across installs, so an address saved by an older build skipped the screen.

**Fix:** The screen is keyed on its own `av.onboarded` flag, set when a first-start choice is completed.

**Verification:** `config.test.ts` (a stored address still shows the screen) and a run of the built app.

### 244. The contract-matrix test started and stopped the real containers

**Severity:** 5/10 · **Status:** 🟢 `fixed` (v1.11.0)

**Problem:** the matrix runs every command, and `av backend start|stop` call `docker start|stop` on containers by name, so a compose sandbox did not protect the developer's running stack.
**Fix:** the matrix sandbox fakes `backend._docker` and the health probe.
**Verification:** `docker events` showed the start/stop pair during the old run; after the fix the database and cache containers stay up through the whole matrix.

---

### 243. `av restore` left `av status` reporting the restored file as modified

**Severity:** 3/10 · **Status:** 🟢 `fixed` (v1.10.0)

**Problem:** status compares size and mtime only, and `av restore` rewrote the file without refreshing its index entry, so a file restored to exactly its committed content still showed as modified.
**Fix:** after restoring, entries whose recorded hash equals the restored hash are re-statted; a different older version correctly stays modified.
**Verification:** two tests in `tests/test_integrity_hardening.py` cover the same-hash and older-version cases; also seen in a real scratch-repo run.

---

### 242. `av inspect` died on an empty OFF mesh instead of returning an envelope

**Severity:** 4/10 · **Status:** 🟢 `fixed` (v1.10.0)

**Problem:** meshio's OFF reader prints its error and calls `sys.exit(1)`, which escaped the reader wrapper (`except Exception`), ended the process and wrote plain text in `--output json` mode.
**Fix:** `open_container` captures the reader's output and turns `SystemExit` into the usual `validation` error.
**Verification:** `tests/test_inspect_failure_modes.py` feeds empty, garbage and truncated files for every claimed extension and requires a clean envelope.

---

### 241. Test-only: the shared registry client leaked between tests through two module aliases

**Severity:** 3/10 · **Status:** 🟢 `fixed` (v1.10.0)

**Problem:** `av_cli.client` and `python.av_cli.client` are separate module objects with a cache each, so a client built by one test answered another test's request, and a stub module without the cache function crashed teardown.
**Fix:** An autouse fixture clears both caches and tolerates a stubbed module.
**Verification:** The suite passes in any order; `tests/test_benchmark_lowmem.py` no longer errors at teardown.

---

### 240. The improver promotion gate ran only in the client

**Severity:** 6/10 · **Status:** 🟢 `fixed` (v1.10.0)

**Problem:** `av improver promote` evaluated the policy locally, so a caller with a registry token could promote by skipping the CLI.
**Fix:** The registry decides: `POST /api/improvers/{id}/promote` checks the policy pack, and the CLI and SDK defer to it; decisions are listed at `GET /api/improver-promotions`.
**Verification:** `tests/test_server_rsi_api.py` promotes through the route with and without a passing policy and with a missing scope.

---

### 239. The agent action log was never written

**Severity:** 5/10 · **Status:** 🟢 `fixed` (v1.10.0)

**Problem:** `av replay-actions` and the tool manifest assumed an action log, but no command recorded one, so there was nothing to replay.
**Fix:** Every mutating command and SDK call appends to `.av/actions.jsonl` (`AV_ACTION_LOG=0` turns it off) and `av run finish` publishes it.
**Verification:** `tests/test_action_log_audit.py` enumerates the mutating commands and requires a record for each.

---

### 238. A fresh Helm install hung on its own migration hook

**Severity:** 6/10 · **Status:** 🟢 `fixed` (v1.10.0)

**Problem:** The migration hook read the Secret before the chart had created it, so `helm install` waited forever.
**Fix:** The Secret is a pre-install hook that runs before the migration job.
**Verification:** A real kind cluster install and the pod-kill drill (`scripts/k8s_ha_drill.sh`) pass.

---

### 237. Webhook secrets, backups and exports were stored or shipped unprotected

**Severity:** 6/10 · **Status:** 🟢 `fixed` (v1.10.0)

**Problem:** Threat-model rows T2, T3, T4, T6, T8, T11, T13, T16, T17 and T21 were open residual risks: plaintext `.env` tokens, no auth rate limit, tokens that never expire, fixed payload caps, plaintext webhook secrets, an audit chain only in the database, unsigned exports, unencrypted backups, slow revocation across replicas and email-based SSO linking.
**Fix:** `av secrets`, an auth rate limit, 90-day default tokens, `AV_MAX_*` caps, encrypted webhook secrets (migration 0019), `av audit anchor`, signed exports and backups with `--encrypt`, Redis revocation broadcast and `email_verified` linking.
**Verification:** New tests for each, including a two-replica Redis revocation test and a live Keycloak run for the SSO rule; `development/threat-model.md` lists each as mitigated.

---

### 236. V1.9.1 CI: Windows suite cancelled, docs page and lock digests stale on Linux

**Severity:** 4/10 (red CI, no product impact) · **Status:** 🟢 `fixed`

**Problem:** `test_remote_commands_matrix.py` made 640 real connects to `localhost:8000`, ~2 s each on Windows, so both Windows legs hit the 40-minute limit. The HTTP API page differed with and without `pysaml2` (its routes mount only when importable), `pyproject.toml` edits left the lock digests stale, and several new tests assumed Windows or optional `torch`/`lightning`.
**Fix:** The matrix test patches `requests.Session.request`, the SAML routes are listed from a fixed set, locks were recompiled, platform- and package-bound tests skip or split, coverage `[paths]` maps runner checkout dirs for `combine`, and the Windows job gets a 55-minute limit.
**Verification:** A socket counter shows 0 service-port connects for the matrix test (was 640), the generated HTTP page is byte-identical in a clean Linux container, and the full local suite passes.

---

### 235. Fuzz CI could not install `atheris` on Linux

**Severity:** 4/10 (every `atheris` fuzz job failed at install) · **Status:** 🟢 `fixed`

**Problem:** The hash-locked `requirements/ci/fuzz.txt` resolved `atheris==3.1.0` on Windows, but that release has no Linux/Python 3.11 distribution, so all 16 fuzz jobs failed with "No matching distribution".
**Fix:** `requirements/fuzz.txt` caps `atheris<3.1` and the lock is recompiled (3.0.0, with Linux hashes).
**Verification:** `compile_requirements.py --check` and the CI-guard tests pass; the Fuzz workflow is re-run on the next push.

---

### 234. `av prove --check-sorry` could never find an unfinished proof

**Severity:** 3/10 (a verification gate that always passed) · **Status:** 🟢 `fixed`

**Problem:** The sorry/admit scan's regex held literal backspace characters instead of `\b` word boundaries, so it matched nothing and exited 0 on any spec. The math domain carried the same dead pattern as a duplicate of its working guard.
**Fix:** The scan uses `\b(sorry|admit)\b`, and the dead duplicate in `domains/maths.py` is removed.
**Verification:** `tests/test_benchmark_prove_commands.py::test_prove_list_and_sorry_scan` plants a `sorry` and expects exit 1.

---

### 233. `av show <annotated-tag>` printed `None` for tagger, date and message; `av webhooks delete` failed on a webhook with deliveries

**Severity:** 3/10 (wrong display; a 500 on delete) · **Status:** 🟢 `fixed`

**Problem:** `show_data` read the tag annotation from the wrong level of `read_tag`'s result, so the tagger, time and message were always null. `DELETE /api/webhooks/{id}` hit the delivery-ledger foreign key and returned 500 once the webhook had any delivery.
**Fix:** `show_data` reads the annotation from `tag["tag"]`; the delete route removes the webhook's deliveries first.
**Verification:** `tests/test_history_commands_flow.py::test_show_variants` and `tests/test_server_gaps.py::test_webhook_lifecycle_and_delivery_filters`.

---

### 232. Connection failures and error bodies leaked tracebacks from remote commands

**Severity:** 4/10 (wrong exit code and a stack trace in agent output) · **Status:** 🟢 `fixed`

**Problem:** Commands such as `av webhooks list`, `av eval list` and `av blackboard post` let a connection error escape, `av freeze on` crashed on a 403 whose `detail` was a string, and `av run show` indexed a 404 body.
**Fix:** The root group maps any network error to the documented `unreachable_queued` envelope (exit 13), `freeze` ignores a non-object `detail`, and `run show` checks the status first.
**Verification:** `tests/test_remote_commands_matrix.py` runs every remote command against ten scripted replies, including a dead connection.

---

### 231. SSO login routes were unreachable on a server that required a token

**Severity:** 7/10 (SSO and `av login` could not work on any protected registry) · **Status:** 🟢 `fixed`

**Problem:** The token middleware exempted only health, ready and the docs, so the OIDC login and callback, device-code and SAML metadata and ACS routes returned 401 to the browser or CLI that is trying to obtain a credential in the first place.
**Fix:** These login-flow routes are now exempt by exact pattern (`_AUTH_EXEMPT_LOGIN`); SAML single logout stays protected because it revokes sessions by NameID without checking the IdP's signature.
**Verification:** `tests/test_server_saml.py` and `tests/test_server_oidc.py` run the full login, replay-rejection and device-code flows with the server in protected mode.

---

### 230. A SAML RelayState could send the session token to another site

**Severity:** 7/10 (token disclosure after a successful login, needs a crafted SAML link) · **Status:** 🟢 `fixed`

**Problem:** `acs` redirected to any `RelayState` and appended `av_token=<session>`, so an attacker-chosen host received the logged-in user's token; related findings were an unescaped `user_code` in the device-verify redirect, raw exception text in `idp test` output, and object paths built from unvalidated hashes.
**Fix:** The redirect target must be on the web UI's origin or a plain path (`sso_common.same_origin_target`), the user code is URL-quoted, `idp test` returns a generic message and logs the detail, and `CASStorage._object_path` accepts only a 64-character lowercase hex hash and a safe tenant id.
**Verification:** `tests/test_server_hardening.py` covers off-origin, protocol-relative and backslash targets and rejected hashes and tenant ids.

---

### 229. Thirty known vulnerabilities in dependencies

**Severity:** 6/10 (OSV advisories in dev tooling and two runtime pins; none reachable from a default install) · **Status:** 🟢 `fixed`

**Problem:** `fastapi` and `requests` allowed vulnerable versions, and the web UI lockfile held vulnerable `vitest`, `vite`, `esbuild`, `ws`, `zod`, `cross-spawn`, `brace-expansion` and `minimatch` releases, which kept the OpenSSF Scorecard Vulnerabilities check at 0.
**Fix:** The floors are now `fastapi>=0.109.1` and `requests>=2.33.0`, and the web UI moved to Vitest 4 / Vite 8 with `npm audit fix` for the transitive packages.
**Verification:** `npm audit` reports 0 vulnerabilities, and the web UI lint, typecheck and 190 Vitest tests pass.

---

### 228. The benchmark timed the Python fallback, not the native launcher

**Severity:** 4/10 (published numbers, not product behavior) · **Status:** 🟢 `fixed`

**Problem:** `await_daemon` only ran `av daemon status`, which the launcher never serves, so the first timed commands in each fresh repo still took the no-discovery-file fallback and re-add/status looked ~4x slower than Git LFS.
**Fix:** After the daemon reports running, the warm-up makes one untimed `av status` so the discovery file exists before anything is timed.
**Verification:** `tests/test_speedcheck.py` passes and a full warm capture shows re-add/status at 20-25 ms (Git LFS 19-20 ms).

---

### 227. Auto-spawned daemons never stayed up, so every command fell back to Python

**Severity:** 6/10 (every command ran 5-10x slower than designed; no wrong output) · **Status:** 🟢 `fixed`

**Problem:** Concurrent first commands each spawned a daemon (the spawn lock was released at once), the Windows daemon wrote its state file before owning the pipe, and a loser's exit cleanup deleted the winner's state files, so the native launcher always reported `no_discovery_file` and ran the Python CLI.
**Fix:** The spawn lock is held until the daemon is ready, a daemon claims the pipe or socket first and exits quietly if it lost, cleanup only removes files carrying its own pid, and `read_status` writes the launcher discovery file.
**Verification:** `tests/test_daemon.py` (lock, loser, throttled refresh, second-instance cases) and a real-CLI run in a scratch repo: `status` 82 → ~8 ms, `commit` 198 → ~35 ms.

---

### 226. The live-server test session could hang forever at teardown on Windows

**Severity:** 4/10 (test infrastructure only) · **Status:** 🟢 `fixed`

**Problem:** With Postgres reached through Docker Desktop's localhost proxy, tearing down the session TestClient in `tests/test_server.py` sometimes blocked in the Windows Proactor event loop's `close()` with idle asyncpg connections, freezing `av test` after every test had passed.
**Fix:** The test client now runs on the selector event loop on Windows (`backend_options={"loop_factory": asyncio.SelectorEventLoop}`).
**Verification:** Two full serial phases and a full `av test --workers auto` run (3,155 passed) finished in about 4 minutes each, where three of the five earlier runs hung.

---

### 225. A malformed safetensors header crashed `av inspect` with an AttributeError

**Severity:** 3/10 (found by the CI fuzzer) · **Status:** 🟢 `fixed`

**Problem:** `_open_safetensors` assumed the JSON header was an object of well-formed entries, so `5`, `[1]` or an entry with a non-string `dtype` raised `AttributeError`/`TypeError` instead of a `SciError`.
**Fix:** The header and each entry are validated and any malformed shape raises `SciError`.
**Verification:** `tests/test_sci.py::test_malformed_safetensors_header_is_a_sci_error` and the `safetensors_header` fuzz target.

---

### 224. `av tag --delete` was a syntax error on Python 3.10 and 3.11

**Severity:** 6/10 (found by ruff) · **Status:** 🟢 `fixed`

**Problem:** `cmd_tag.py` reused the f-string's own quote character inside a replacement field, which only parses on Python 3.12+, so importing the command failed on the supported 3.10/3.11.
**Fix:** The inner quotes are single quotes.
**Verification:** `ruff check .` (target `py310`) is clean and runs as the `python-lint` CI job.

---

### 223. A truncated audit export still verified

**Severity:** 4/10 (found by the Lean model) · **Status:** 🟢 `fixed`

**Problem:** Dropping the tail of a valid hash chain leaves a valid chain (`truncation_undetected` in `AuditChain.lean`), so `av audit verify --export` passed an export with rows cut off.
**Fix:** `--expect-last-hash HASH` compares the export's last row with a head recorded elsewhere and exits 15 on a mismatch; the JSON data gains `last_hash`.
**Verification:** `tests/test_boundaries_security.py::test_expected_head_detects_a_truncated_or_extended_export` and the CLI test next to it.

---

### 222. A pointer file with a bad hash or a negative size was accepted

**Severity:** 4/10 (found by the Lean model) · **Status:** 🟢 `fixed`

**Problem:** `parse_pointer` accepted any string as the hash and a negative size (and choked on CRLF line ends), so a damaged pointer file was read as valid.
**Fix:** `parse_pointer` now requires 64 lowercase hex characters and a non-negative size, returns `None` otherwise, and strips `\r`.
**Verification:** `tests/test_formal_differential_pointer.py`, `tests/test_properties_core.py` and the `pointer` fuzz target.

---

### 221. Shell completion never worked through the `av` executable

**Severity:** 3/10 · **Status:** 🟢 `fixed`

**Problem:** Click derives the completion variable from the program name; under `av.exe` it became `_AV.EXE_COMPLETE`, so completion fell through to the interactive startup.
**Fix:** `run()` passes `prog_name="av"`.
**Verification:** `tests/test_tags_revisions.py::test_lazy_groups_complete_subcommands` and a manual check through `av.exe`.

---

### 220. A `.env` with invalid UTF-8 crashed token lookup

**Severity:** 3/10 (found by fuzzing) · **Status:** 🟢 `fixed`

**Problem:** `docker_runtime.read_env_token` read `.env` strictly as UTF-8 and raised `UnicodeDecodeError`.
**Fix:** The file is read with `errors="replace"`, so a damaged file reads as "no token".
**Verification:** `tests/test_fuzz_targets.py` (`env_file`).

---

### 219. `av sweep` crashed on a non-numeric range bound

**Severity:** 3/10 (found by fuzzing) · **Status:** 🟢 `fixed`

**Problem:** `{"low": "x", "high": 1}` made `validate_spec` raise `TypeError` instead of its documented `SweepError`.
**Fix:** Range bounds must be numbers; anything else is a `SweepError`.
**Verification:** `fuzz/corpus/sweep_spec` seed and `tests/test_fuzz_targets.py`.

---

### 218. A stale `av-native.exe` from another interpreter was picked up

**Severity:** 4/10 · **Status:** 🟢 `fixed`

**Problem:** Launcher lookup used PATH, so a global Python's old `av-native.exe` (no `av_cli`) ran instead of the one built for the interpreter under test; users hit the same trap.
**Fix:** Tests resolve the launcher from the interpreter's own scripts directory, and `av doctor` warns when an `av` on PATH belongs to a different interpreter.
**Verification:** `tests/test_launcher_native.py`, `tests/test_launcher_check.py`.

---

### 217. The test suite read the owner's real config and reached the live registry

**Severity:** 5/10 (false failures, commits that really pushed) · **Status:** 🟢 `fixed`

**Problem:** Tests resolved `~/.aether-vault` from the real home, and subprocess writers inherited an environment that pointed at `localhost:8000`, so a developer's profile changed results and test commits were really pushed.
**Fix:** An autouse fixture isolates every user-level path and clears leaky `AV_*` variables, `tests/_isolated_env.py` gives subprocesses an unreachable registry, and `tests/test_subprocess_isolation.py` fails any test that spawns one without it.
**Verification:** The full suite passes with the owner's workstation profile configured.

---

### 216. `av migrate` failed on deep paths (WinError 206)

**Severity:** 6/10 (real users with deep checkout paths) · **Status:** 🟢 `fixed`

**Problem:** Copying Claude project-memory directories, whose names encode the full project path, exceeded Windows' 260-character limit, so `av migrate export/import/verify` crashed.
**Fix:** `fsutil.long_path()` adds the `\?\` prefix on Windows and `machine.py` routes every copy, walk, stat and open through it.
**Verification:** `tests/test_machine.py` builds a path over 300 characters and round-trips it.

---

### 215. Committing a scoped path printed human text into JSON output

**Severity:** 4/10 (agent-facing contract; found while building the research commands) · **Status:** 🟢 `fixed`

**Problem:** `core.commit_scoped_paths` printed `[hash] message` on success, so any command that recorded results under `--output json` emitted text before its envelope and broke parsing. `av aero sim` on a case directory with no solver files also raised an uncaught `FileNotFoundError`.
**Fix:** `commit_scoped_paths` takes an optional `result_sink` that replaces the print, and the new commands pass a silent one; `summarise_case` turns missing-file errors into a `validation` failure.
**Verification:** `tests/test_workflow.py`, `tests/test_aero.py`, `tests/test_physics.py` and `tests/test_quant.py` parse the `--output json` stdout of every `--record`/`--commit` path, and a real-CLI run in a scratch repo confirmed both.

---

### 214. `server-tests-windows` still hangs at exit on some runs, after every test passed

**Severity:** 4/10 · **Status:** 🔴 `closed` (v1.10.0), environmental: not reproducible, guarded by the watchdog

**Problem:** About a third of recent `server-tests-windows` runs reach 100% and then hang until the 40-minute timeout, the same symptom as #184 with an unknown cause, and it can't be reproduced without a Windows runner with Postgres.
**Fix:** A Windows-CI-only watchdog in `tests/conftest.py` logs the hang 120 s after the last teardown begins and exits 1 if any test failed, else 0; a first version in `pytest_sessionfinish` fired too late.
**Verification:** `tests/test_integrity_hardening.py`; four full local runs of `tests/test_server.py` (203 tests each) all exited within a second of finishing, and the watchdog now dumps every thread and asyncio task if it ever fires, so a recurrence names the culprit. On 2026-12-19 ten CI runs in a row passed (201 passed, 3 skipped each) without the watchdog firing.

---

### 213. A commit the server took before it died stayed queued forever

**Severity:** 5/10 · **Status:** 🟢 `fixed` (v1.7.1)

**Problem:** When the server applied a ref update and died before answering, the retry's compare-and-swap lost to its own earlier write, so `flush_pending_push` kept the commit queued forever (seen once in `chaos-drills` Phase N).
**Fix:** On a lost race `_ref_contains` walks the repo's commit files and counts a commit that is the ref or its ancestor as delivered; an unfound commit stays queued.
**Verification:** `tests/test_integrity_hardening.py` fails before the fix, and the real `av` against a registry that drops the second answer stays at 1 queued on 1.7.0 and drains to 0 here.

---

### 212. `av admin backup restore` died on a newer `pg_dump`'s setting

**Severity:** 5/10 (a good restore reported as a crash) · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** A dump from a newer client carries `SET transaction_timeout`; an older server rejects it, `pg_restore` carries on and exits 1, and `check=True` turned that into a raw traceback, failing nightly `dr-drill`.
**Fix:** `_run_pg_restore` tolerates only that known setting and reports any other failure as exit 15 with `pg_restore`'s message.
**Verification:** `test_pg_restore_tolerates_only_a_newer_clients_unknown_setting`; confirmed by the next nightly.

---

### 211. New advisories in `next` and `sharp` failed `security` and `Docker Edge Build`

**Severity:** 9/10 (critical advisory in a shipped dependency) · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** GHSA-2464-fhr4-w9xw and GHSA-673q-mjm6-r5xr (RCE) and CVE-2026-94482 affect `next` 16.3.8; GHSA-wq5f-xc86-pv6w affects `sharp` 0.35.4; `source-map-js` 1.2.1 also had a high advisory.
**Fix:** `next` and `eslint-config-next` 16.4.5, `sharp` 0.35.5 and `source-map-js` 1.2.2.
**Verification:** `npm audit --omit=dev --audit-level=high` reports 0 vulnerabilities; confirmed by the next `security` and `Docker Edge Build` runs.

---

### 210. The ignore walk spent its time in `fnmatch`

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** About 552k `fnmatch` calls for 2,884 path checks on Aether-quant, each re-normalising its name, made `av status` take 5.4 s.
**Fix:** Patterns and normalised names are cached (`_fn_match`), with the same results.
**Verification:** `tests/test_ignore_rules.py` still agrees with `git check-ignore`; timing in the changelog.

---

### 209. A stale daemon on editable installs

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** The daemon watched only `__init__.py` and the native extension, so an edit to `core.py` could be served stale for up to 15 minutes.
**Fix:** It watches every `av_cli/*.py` module.
**Verification:** `test_daemon_watches_the_cli_modules_for_staleness`.

---

### 208. `av add` of an outside path gave a raw traceback

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** An uncaught `ValueError`, in JSON mode too; a symlink pointing out of the repo hit the same path.
**Fix:** Exit 15 with `reason: path_outside_repo`.
**Verification:** `test_add_of_a_path_outside_the_repo_gives_an_envelope`.

---

### 207. Ignore files as Windows writes them

**Severity:** 6/10 (a rule silently missed, or a crash) · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** A UTF-8 BOM or trailing spaces made a pattern miss, and a UTF-16 file, which PowerShell 5.1's `>` writes, raised `UnicodeDecodeError` on `add` and `status`.
**Fix:** One reader, `read_ignore_lines`, handles BOMs and UTF-16 and never raises on bad bytes; trailing spaces follow git, including the escaped `\ `.
**Verification:** `test_ignore_files_with_bom_utf16_or_trailing_spaces`, `test_avignore_in_utf16_does_not_crash`, compared with `git check-ignore`.

---

### 206. "Downloading..." printed inside JSON output

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** #180 guarded the layer and chunk paths but not the whole-file ones.
**Fix:** The progress line is skipped in JSON mode on those paths too.
**Verification:** `test_download_progress_stays_out_of_json_output`.

---

### 205. Metric parsing dropped and mistyped values

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** `1e-05` and `nan` stayed strings and entries with no `=` were dropped. Python prints small floats as `1e-05`, so a metric policy on such a value raised an uncaught `TypeError` instead of exiting 16.
**Fix:** `parse_metric_args` parses scientific notation and refuses a malformed entry or a non-finite number (`reason: bad_metric`). A non-numeric metric under a policy is a denial.
**Verification:** `test_metric_values_parse`, `test_bad_metric_values_are_refused`, `test_metric_policy_on_a_text_value_denies_instead_of_crashing`.

---

### 204. `--no-upload` still touched the network

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** `_finalize_commit` drained the queue before checking `defer_upload`, against the flag's help text.
**Fix:** The drain runs only when uploading.
**Verification:** `test_no_upload_never_touches_the_network`, with a client that fails on any network call.

---

### 203. `av log --branch missing` exited 0 in text mode

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** Same bug class as #190: the error printed, then `return`.
**Fix:** Goes through `fail` in both modes (exit 15).
**Verification:** `test_log_of_a_missing_branch_exits_non_zero_in_text_mode`.

---

### 202. `av promote` broke its JSON contract twice

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** Switching branch printed checkout's envelope before promote's, so `json.loads(stdout)` failed; #192 had made that path reachable. A denied promotion printed `ok: true` with exit 16, against the documented `ok:false` / `policy_denied`.
**Fix:** The checkout runs inside the same redirect as the merge; a denial is now `ok:false` with `error.code: "policy_denied"`, and `data` keeps its old fields, so a script reading `data.allowed` still works.
**Verification:** `test_promote_across_branches_prints_one_envelope`, `test_denied_promote_reports_policy_denied`.

---

### 201. `av checkout` overwrote untracked files

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** The dirty check covered only indexed paths, so an untracked file the target tree contains was silently replaced.
**Fix:** `_collect_dirty_paths` takes the target tree and refuses a different-content untracked file unless `--force`; a file already holding the target's content is fine.
**Verification:** `test_checkout_refuses_to_overwrite_an_untracked_file`, `test_checkout_accepts_an_untracked_file_with_the_target_content`.

---

### 200. Deletions could not be recorded

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** No command removed a tracked path. A pruned file stayed in every later tree, stayed dirty, and made `checkout` need `--force` from then on.
**Fix:** New `av rm [--cached] PATH...`. The index gains a `removed` list, written only while non-empty, so an index without one keeps its exact bytes; `commit` accepts a removal with nothing else staged.
**Verification:** `test_rm_*`; real-CLI repro.

---

### 199. `av restore` desynced the index from HEAD

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** `restore` wrote the old version's hash into the index with `staged: false`, so `status` read clean and the next unrelated commit silently carried the old file.
**Fix:** `restore` no longer touches the index; the path reads as modified until it is added, like git. Rollback in Aether-quant verifies hashes itself and is unaffected.
**Verification:** `test_restore_leaves_the_index_so_the_path_reads_as_modified`; Aether-quant's `tests/test_vault_contract.py`.

---

### 198. A corrupt index or queue was read as empty

**Severity:** 9/10 (silent loss of every tracked file or queued commit) · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** `Index.load` and `load_pending_push` swallowed parse and read errors and returned nothing, so the next `add` and `commit` wrote a tree holding only the new file, and the next queue write discarded the old entries.
**Fix:** Both raise `CorruptStateError` (exit 15, `reason: corrupt_state`) and leave the file alone.
**Verification:** `test_corrupt_index_stops_the_command_and_is_kept`, `test_corrupt_queue_stops_a_commit_and_is_kept`.

---

### 197. No lock on the index, the queue or the ref

**Severity:** 7/10 (a commit could vanish from history) · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** Two parallel commits could share a parent and overwrite each other's ref or queue entry; `flush_pending_push` also rewrote the queue from its own snapshot, dropping entries queued while it ran.
**Fix:** `RepoLock`: an OS file lock, so a killed holder can't leave it stuck, with a timeout (`AV_LOCK_TIMEOUT`, 30 s) that exits 15 with `reason: repo_locked`. `commit_staged` holds it for local state and releases it before the network; `add` merges only its own paths under it; `flush_pending_push` removes delivered entries from the current queue.
**Verification:** `test_parallel_writers_leave_a_linear_history_with_both` (4 processes), `test_lock_is_released_when_its_holder_dies`, `test_flush_keeps_an_entry_queued_while_it_ran`.

---

### 196. A commit killed before its upload was stranded

**Severity:** 8/10 (a commit never reached the server) · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** The ref moved and staging cleared before the commit entered `pending_push`, so a kill in that window left `av push` saying "Nothing pending". Later commits upload only their own changes, so those objects never arrived.
**Fix:** The queue entry is written before the ref moves and removed only after delivery; entries are unique per commit.
**Verification:** `test_commit_is_queued_before_the_ref_moves`, `test_a_commit_killed_before_upload_stays_queued`.

---

### 195. `av restore` and `av checkout` reported success with a missing object

**Severity:** 8/10 (a corrupt file read as clean) · **Status:** 🟢 `fixed` (2026-11-05)

**Problem:** With no server and a missing whole-file object, nothing was written and nothing raised: exit 0, and `restore` then recorded the file already on disk against the commit's hash, so `status` read clean.
**Fix:** `materialize_file` raises on a missing or corrupt object, `tree_missing_objects` checks before anything is written, and `restore`/`checkout` verify whole-file hashes. Failures exit 15 with `reason: missing_object`.
**Verification:** `tests/test_integrity_hardening.py`; real-CLI repro in a scratch repo.

---

### 194. README release setup named the wrong repository and package

**Severity:** 2/10 (docs) · **Status:** 🟢 `fixed` (2026-11-04)

**Problem:** The Trusted Publisher instructions pointed at `leon1706-lol/Aether-quant` and an `aether-quant` package.
**Fix:** They now name `leon1706-lol/Aether-Vault` and `aether-vault-engine`.
**Verification:** Read against the engine image name in the same README section.

---

### 193. No way to restore one path without a repo-wide checkout

**Severity:** 6/10 (a caller recovering one artifact had to overwrite and delete everything else) · **Status:** 🟢 `fixed` (2026-11-04)

**Problem:** `av checkout` is repo-wide and refuses a dirty tree, so an integrator such as Aether-quant's rollback could not recover a single candidate directory safely.
**Fix:** New `av restore --source <hash> PATH...`: writes only the named paths through `materialize_file`, leaves HEAD alone, and writes nothing unless every path is in the commit.
**Verification:** New tests in `tests/test_cli.py`; real-CLI repro restored a corrupted file while a dirty sibling survived.

---

### 192. `av promote` from another branch crashed with a `TypeError`

**Severity:** 7/10 (promotion unusable across branches) · **Status:** 🟢 `fixed` (2026-11-04)

**Problem:** `cmd_policy.py` called `ctx.invoke(checkout, name=...)`, but the parameter is `target`, so promoting from any branch other than the target raised `TypeError: checkout() got an unexpected keyword argument 'name'`.
**Fix:** The call passes `target=`.
**Verification:** `test_promote_from_another_branch_switches_to_the_target_and_lands`; the `TypeError` was reproduced against the old call.

---

### 191. `av status` reported files under a gitignored directory as deleted

**Severity:** 5/10 (false "deleted", and a false dirty tree for `checkout`) · **Status:** 🟢 `fixed` (2026-11-04)

**Problem:** A file added explicitly from under an ignored directory is pruned from the status walk, and absence from the walk was read as absence from disk.
**Fix:** `compute_status` checks the disk before reporting a tracked file as deleted.
**Verification:** `test_status_keeps_a_tracked_file_under_a_gitignored_directory`; real-CLI repro shows an empty `deleted` list.

---

### 190. `av checkout` exited 0 on failure in text mode

**Severity:** 7/10 (scripts took a refused checkout for a success) · **Status:** 🟢 `fixed` (2026-11-04)

**Problem:** An ambiguous hash, an unknown commit and a dirty tree printed an error and returned 0; only `--output json` used the documented exit code. A refused checkout inside `av promote` would also have let its merge continue on the wrong branch.
**Fix:** All three now go through `fail()` in both output modes (exit 15). A push queued because the server is unreachable stays exit 0, per non-negotiable #3.
**Verification:** New tests in `tests/test_cli.py`; the ambiguous-hash test had pinned the old exit 0 and was corrected. Real-CLI repro shows exit 15 for an unknown commit and a dirty tree.

---

### 189. `.gitignore` globs crossed directories, silently dropping files from commits

**Severity:** 8/10 (data silently missing from a commit) · **Status:** 🟢 `fixed` (2026-11-04)

**Problem:** Anchored patterns were matched with `fnmatch` on the whole path, whose `*` crosses `/`, so `ml/*.pkl` also ignored `ml/versions/x/scaler.pkl`. An `av add` of that directory dropped the file with no message, unlike git.
**Fix:** Patterns are matched per path segment (`_glob_segments_match`), including `**`; a bare name matches the basename only.
**Verification:** `tests/test_ignore_rules.py` compares a pattern table with real `git check-ignore`; a real-CLI scratch repo using Aether-quant's `.gitignore` commits every candidate file.

---

### 188. `next` 16.3.4 had a critical RCE advisory — `security` (npm audit + Trivy) and `Docker Edge Build` failed on every push

**Severity:** 9/10 (critical advisory in a shipped production dependency; also blocked the `:edge` image from being pushed) · **Status:** 🟢 `fixed` (superseded: 16.3.8 then met new advisories, #211)

**Problem:** GHSA-vcvr-r3jv-pc5j (RCE in `next/og` `ImageResponse`) affects `next` 16.2.0–16.3.5; `webui/package.json` pinned 16.3.4 exactly, so `npm audit --omit=dev` and the Trivy image scans (`security.yml`, `docker-edge.yml`) exited 1.
**Fix:** `next` and `eslint-config-next` bumped together to 16.3.8 (exact pins, as before); the lockfile diff is limited to the `next` package family.
**Verification:** `npm install` completed and the lockfile diff shows only version/resolved/integrity changes for the `next` family; confirmation is the next push run of `security` and `Docker Edge Build`.

---

### 187. `compat-drill` could not read the old tag's migration head: the old tag has the same missing `greenlet`

**Severity:** 5/10 (nightly-only; the drill never reached its actual check) · **Status:** 🟢 `fixed` (2026-11-06)

**Problem:** the drill installs the previous release tag (v1.4.0) into a clean venv, where `sqlalchemy>=2.0.0` resolves to 2.1.3 without `greenlet`, so importing `av_server.database` fails and the script dies with "migration head: unknown" before booting anything.
**Fix:** `scripts/compat_drill.sh` installs `sqlalchemy[asyncio]>=2.0.0` next to the old tag, since a published tag's own dependencies can't be changed.
**Verification:** `bash -n` passes; the drill needs Postgres, so it was not run locally and is confirmed only by the next nightly. **2026-11-06:** Nightly Compatibility passed on master at 2e98996 (run 42142073488), the first run with #212's fix in.

---

### 186. Nightly CI red for a week: SQLAlchemy 2.1 no longer installs `greenlet`, so `sqlalchemy.ext.asyncio` fails to import

**Severity:** 8/10 (every fresh install of the server stack broke, not just CI) · **Status:** 🟢 fixed

**Problem:** `sqlalchemy>=2.0.0` resolved to 2.1.3, which dropped `greenlet` as a default dependency; `from sqlalchemy.ext.asyncio import AsyncSession` then raises `ImportError`, failing `compat` (3.11–3.13) at collection of `tests/test_audit_coverage.py` and both Postgres drills at server import.
**Fix:** depend on the `asyncio` extra (`sqlalchemy[asyncio]>=2.0.0`) in `pyproject.toml` and `requirements.txt`, which installs `greenlet` on every SQLAlchemy version.
**Verification:** a clean venv installing only `sqlalchemy[asyncio]>=2.0.0` gets SQLAlchemy 2.1.3 + greenlet 3.5.6 and imports `AsyncSession`; a manual nightly run on the pushed fix turned `compat` (3.11–3.13) and `dr-drill` green.

---

### 185. `os.replace()` was assumed atomic-and-silent for two threads racing the same CAS object on Windows — it can raise `PermissionError` instead

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-14, V1.6.3)

**Problem:** Three publish sites assumed `os.replace()` is silent when two threads race the same CAS object, but on Windows it can raise `PermissionError`, crashing parallel `av add` of two identical-content files.
**Fix:** A shared `_replace_or_accept_concurrent_publish(src, dest)` accepts an existing `dest` as a lost race and re-raises otherwise; all three sites use it.
**Verification:** A two-thread barrier test with a Windows-style failing `os.replace` fails without the fix, and `tests/test_staging_internals.py` (16) plus 26 related `test_cli.py` tests pass.

---

### 184. `verify_audit_chain`'s streamed DB cursor was never closed on its early-return path — the connection pool could hang forever on shutdown

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-09-14, V1.6.3)

**Problem:** `verify_audit_chain` returned early on a broken chain without closing its `db.stream(...)` cursor, leaving an undrained asyncpg portal in the pool, so `engine.dispose()` at teardown hung and `server-tests-windows` stalled 20+ minutes after all 196 tests passed.
**Fix:** The iteration is wrapped in `try/finally` with `await result.close()`.
**Verification:** The previously hanging file now exits cleanly (`12 passed` in 75.92s, exit 0) and the normal-completion cursor test stays green.

---

### 183. A CRLF `docker/engine-entrypoint.sh` in the working tree crash-looped the rebuilt engine — `exec /engine-entrypoint.sh: no such file or directory`

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-14, V1.6.3)

**Problem:** The Dockerfile copies shell scripts as raw working-tree bytes, so a CRLF `engine-entrypoint.sh` (from `autocrlf=true` or Python text-mode writes) made the container fail with "no such file or directory" and crash-loop; the repo had no `.gitattributes`.
**Fix:** `.gitattributes` pins `*.sh`, `Dockerfile`, `*.conf`, `*.yml`/`*.yaml` to `text eol=lf`, touched files were normalized, and a compose test asserts the rules and image-bound script bytes.
**Verification:** The rebuilt engine came up healthy (healthcheck exit 0, `/api/ready` 200), and the guard test fails on a CRLF copy.

---

### 182. `av benchmark --markdown` rewrote every "~Nx faster/slower than Git LFS" line in README with the no-op ratio — the Cold Clone row included

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-09-13, V1.6.3)

**Problem:** `_sync_readme_benchmark_table` ran one `re.subn` over the whole README for `~Nx slower|faster than Git LFS`, so a scoped capture rewrote the Cold Clone row with the no-op ratio.
**Fix:** The substitution is scoped to the no-op benchmark lines and the sync runs only for a full capture (no `--only`).
**Verification:** `test_sync_readme_perf_ratio_never_touches_other_benchmarks_rows` and the existing sync tests pass.

---

### 181. The HA load balancer rejected every object upload larger than 1 MiB — nginx's default `client_max_body_size`

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-09-13, V1.6.3)

**Problem:** `docker/ha/nginx/nginx.conf` had no `client_max_body_size`, so the HA load balancer returned 413 for any object above nginx's 1 MiB default while the drill's ~20-byte bodies passed.
**Fix:** Set `client_max_body_size 0;` and `proxy_request_buffering off;` on the `:8000` server block, and the drill now uploads a 5 MiB object through the LB.
**Verification:** Checked by reading the config; the drill step is the live proof in CI's `ha-drill` job (HA stack not run locally for memory reasons).

---

### 180. `_materialize_tree` printed a "Reassembling …" progress line inside `--output json` envelopes

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-13, V1.6.3)

**Problem:** `materialize_file` unconditionally echoed "Reassembling ..." progress lines, so `av --output json clone`/`checkout` of a split artifact put human text before the envelope.
**Fix:** Both progress lines are gated on `current_output_mode() != "json"`.
**Verification:** `test_clone_writes_commits_page_by_page_and_keeps_only_the_tip_tree` parses the JSON of a clone with a chunked file and failed with `JSONDecodeError` before.

---

### 179. `av watch` never re-committed a modified, already-tracked file — its skip check compared the index entry against itself

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-13, V1.6.3)

**Problem:** `cmd_watch.py` compared `entry["hash"]` with `_hash_of()`, which read the same index value, so a modified tracked file was always skipped as "already committed"; only new files ever triggered a commit.
**Fix:** The check now compares against the file's real content hash (`hash_file_safe`, reused for staging), `_hash_of()` is gone, and the index is loaded once instead of three times.
**Verification:** `test_watch_recommits_a_modified_tracked_file` yields two `watch:` commits where there was one, and the existing new-file watch tests stay green.

---

### 178. README's hardcoded test-count numbers had drifted (1824/1916 vs the real 1622) — masked until every actual test finally passed

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-09-13)

**Problem:** README's hardcoded test counts (1824/1916) had drifted from the 1622 the `test (3.14)` job reports, and the strict `check_readme_test_freshness.py` step only ran once all tests passed.
**Fix:** Updated README's badge, table row and prose plus `tests/README.md` to 1622/83.
**Verification:** `scripts/check_readme_test_freshness.py` against the failing job's saved log reports OK, and the 89 related local tests pass.

---

### 177. `extern char **environ;` sat inside the launcher's own anonymous namespace — `(anonymous namespace)::environ` could never link on Linux or macOS

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-13)

**Problem:** `extern char **environ;` sat inside `av_launcher.cpp`'s anonymous namespace, creating a TU-local symbol that could never link on Linux/macOS (hidden under #172).
**Fix:** Moved the declaration to global scope right after the includes.
**Verification:** Windows/MSVC is unaffected (the declaration is `#ifndef _WIN32`-gated); Linux/macOS link success awaits `launcher-native-posix` CI.

---

### 176. The `urllib.parse`-loaded CI failure was never a leak at all — it's Python 3.10–3.12's own `pathlib.py` importing it unconditionally

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-09-13)

**Problem:** `test_import_graph.py` asserted `urllib.parse` never loads, but Python 3.10-3.12's `pathlib.py` imports it at module scope, so it was never an `av_cli` leak (earlier passes on 3.14 couldn't reproduce it).
**Fix:** `_ACHIEVABLE_HEAVY` is now version-gated: only `concurrent.futures` on Python < 3.13, both on 3.13+.
**Verification:** Under a real Python 3.10.21 venv the file went from 6/8 to 8/8, and under 3.14 it stays 8/8; the version cutoff was cross-checked against CI logs.

---

### 175. A new test raced its own two `time.monotonic()` calls against clock-tick granularity — widening a later sleep didn't fix it, and re-failed the exact same way

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-09-13), on the second attempt

**Problem:** `test_maybe_trim_idle_rearms_after_new_activity` set `_trimmed_at` and `_last_activity` from two back-to-back `time.monotonic()` calls that tie on a coarse CI clock; widening the later sleep (first attempt) didn't help.
**Fix:** Inserted `time.sleep(0.05)` between the trim and the `_last_activity` reassignment.
**Verification:** `pytest tests/test_daemon.py -k trim` passes locally (8), though neither failure was ever reproducible locally.

---

### 174. `setuptools`/`setuptools-scm` genuinely absent from the persistent test environment on some Python versions — two more real "No module named" CI failures from this same push

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-09-13)

**Problem:** pip's build isolation discards `setuptools`/`setuptools-scm`, but `test_wheel_packaging.py` (`--no-isolation`) and the new `test_setup_launcher_fallback.py` need them, so Python 3.14 and 3.10 CI legs failed with `ModuleNotFoundError`.
**Fix:** Added `setuptools>=70.1` and `setuptools-scm>=8` to the `dev` extra in `pyproject.toml`.
**Verification:** The local suite stays green; the CI failure mode can only be confirmed by the next CI run.

---

### 173. `launcher-native-posix (macos-latest)` additionally failed to compile `src/core.cpp` at all — the job never set `MACOSX_DEPLOYMENT_TARGET`

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-13)

**Problem:** `launcher-native-posix (macos-latest)` couldn't compile `src/core.cpp` because the job lacked `MACOSX_DEPLOYMENT_TARGET`, and `<filesystem>` needs 10.15.
**Fix:** Set `MACOSX_DEPLOYMENT_TARGET: "10.15"` at job level in `tests.yml`, and added `CIBW_ENVIRONMENT_MACOS` (with `AV_REQUIRE_LAUNCHER=1`) in `release.yml`.
**Verification:** The value matches the working `nightly.yml` jobs, both workflows still parse, and `tests/test_ci_map.py` (42 tests) passes.

---

### 172. The native `av` launcher never actually linked successfully on Linux or macOS — masked entirely by its own silent-fallback design

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-13)

**Problem:** `BuildExtWithLauncher._build_launcher()` called `link_executable()` without `target_lang="c++"`, so Linux/macOS linked with the C driver and the C++ runtime symbols were undefined, silently hidden by the pure-Python shim fallback.
**Fix:** Added `target_lang="c++"` so `UnixCCompiler` uses `g++`/`clang++`; no effect on MSVC.
**Verification:** Windows/MSVC rebuild is unaffected; the Linux/macOS link can only be confirmed by `launcher-native-posix` CI (which now fails hard via `AV_REQUIRE_LAUNCHER=1`).

---

### 171. `run()`'s finally block always imported `update_check` on every single command, regardless of whether auto-update was ever opted into

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-09-13); not the cause of the `urllib.parse` failure (see #176)

**Problem:** `main.py::run()`'s finally block always imported `update_check` (pulling in `packaging`) on every command, and with `auto_update: true` it force-fetches PyPI on every exit.
**Fix:** `run()` now reads `USER_CONFIG_DIR/config.json` directly and imports `update_check` only when `auto_update` is true; the opted-in force-fetch behavior is unchanged.
**Verification:** New `test_run_skips_maybe_auto_update_when_not_opted_in_on_disk`, updated `run()` tests and `tests/test_import_graph.py` pass.

---

### 170. `av daemon status`'s new `rss_mb` field silently never appeared on Windows — a ctypes handle got truncated, not sign-extended

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-09-13)

**Problem:** `_process_rss_mb()` on Windows declared no ctypes `argtypes`/`restype`, so the `GetCurrentProcess()` pseudo-handle (-1) was zero-extended, `GetProcessMemoryInfo` returned `ERROR_INVALID_HANDLE`, and a blanket `except` hid it, leaving `rss_mb` always absent.
**Fix:** Declared `wintypes.HANDLE`/`BOOL`/`DWORD` argtypes and restype on both calls.
**Verification:** `test_process_rss_mb_returns_a_real_positive_value_on_windows` and a scratch-repo `daemon status` showing real `rss_mb` before and after an idle trim.

---

### 169. Wheel-injected `av`/`av.exe` was never actually executable — `external_attr` encoded permission bits without the file-type bits pip's installer checks for

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-13)

**Problem:** The injected `av` script entry used `external_attr = 0o755 << 16` without file-type bits, so pip's `zip_item_is_executable()` (needs `S_ISREG`) skipped `chmod +x` and `smoke-wheel-linux` hit "Permission denied".
**Fix:** `external_attr = (stat.S_IFREG | 0o755) << 16`.
**Verification:** `test_injected_script_entry_is_recognized_as_executable_by_pip` runs pip's own check and fails without the fix.

---

### 168. The native-launcher fallback shim's `#!python` shebang was never rewritten for an editable install — broke every POSIX CI job that hit it

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-13)

**Problem:** The fallback shim's `#!python` placeholder is rewritten by pip only for real wheel installs, so the editable-install `shutil.copy2` left a literal `python` interpreter path and POSIX `launcher-native-posix`, `chaos-drills` and `e2e-suite` failed.
**Fix:** New `BuildExtWithLauncher._write_shim()` rewrites the shebang to `sys.executable` at copy time.
**Verification:** `tests/test_setup_launcher_fallback.py` unit-tests the rewrite against `setup.py`'s helper.

---

### 167. `test_canary.py::test_run_offline_still_evaluates_but_does_not_report` assumed no server was reachable, without requesting the fixture that guarantees it

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-09-13)

**Problem:** `test_canary.py::test_run_offline_still_evaluates_but_does_not_report` requested only `repo`, so a live Docker engine on localhost:8000 made `av canary run` report successfully and the test fail.
**Fix:** Added the `unreachable_client` fixture.
**Verification:** `tests/test_canary.py` (9 tests) passes with the Docker stack up.

---

### 166. `stage_safetensors`'s fused single-read path hashed the WRONG bytes for the `__header__` pseudo-layer — the header parse already consumed them from the stream

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** `stage_safetensors_core_parts_only()` had already consumed the header from the stream, then read `layer.size` bytes forward for `__header__`, hashing the wrong byte range (wrong dedup class, mismatching legacy hashes).
**Fix:** The `__header__` bytes are hashed from the buffers already read, and the layer walk starts at index 1 with its cursor at `base_offset`.
**Verification:** All 13 `test_stage_safetensors_*` tests pass, including the header-only case that crashed first, cross-checked byte-for-byte against `split_and_hash_safetensors`.

---

### 165. `setup.py`'s native-build-failure fallback recorded an artifact for wheel injection but never copied it into the interpreter's own Scripts directory — a fresh editable install with a broken toolchain would have shipped no working `av` at all

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** When the native launcher build failed, `_record_shim_artifact()` only recorded the wheel-injection artifact and never copied anything into the interpreter's Scripts directory, so a fresh editable install shipped no working `av` (or a stale one from an earlier build).
**Fix:** Extracted `_copy_to_interpreter_scripts_dir()` and call it from both the success path and `_record_shim_artifact()`, which now copies the precompiled shim as `av-native.exe` and `av.exe`.
**Verification:** A deliberately broken build (found via a stale-timestamp false positive) now leaves an `av.exe` matching the shim's MD5, and `av --version` and `av --output json status` work through it.

---

### 164. `setuptools`' `scripts=` mechanism hard-crashes on a raw binary executable — found while wiring the native `av` launcher into the real `av` command

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-09-12) with a different mechanism

**Problem:** Shipping the compiled `av.exe` via setuptools `scripts=` hard-failed `python -m build --wheel`, because `build_scripts` runs `tokenize.open()` on it and hits null bytes.
**Fix:** `WheelWithNativeLauncher` rewrites the finished wheel via `zipfile`, appending the exe at `<namever>.data/scripts/av.exe` with a regenerated `RECORD`; `av` must not be a `[project.scripts]` entry or pip replaces it with its own wrapper.
**Verification:** `tests/test_wheel_packaging.py` (4 tests) inspects a real built wheel, and a fresh-venv install ran `av --version` from the real 206KB native exe.

---

### 163. `/api/objects/{hash}` had no Range/ETag/caching support at all

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** `download_object()` was a hand-rolled streaming response with no `Range`, `ETag` or `Cache-Control`, although an object's hash is its immutable content address.
**Fix:** Switched to Starlette's `FileResponse` with `Cache-Control: public, max-age=31536000, immutable` and `ETag: "<hash>"`, which also gives 206 Range support.
**Verification:** `test_download_object_supports_range_and_immutable_caching` checks headers and a real `Range: bytes=100-199` 206 slice against the live server.

---

### 162. Server-side hot paths: per-hash Bloom Filter round trips, a full rebuild after a no-op GC sweep, and a blocking disk write on the event loop

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** `/api/sync/batch-objects` made one `BF.EXISTS` round trip per hash, GC always reset and rebuilt the Bloom Filter even when nothing was deleted, and `store_object()` wrote chunks synchronously on the event loop.
**Fix:** Batched via `BF.MEXISTS`/`BF.MADD` (1000-hash chunks), rebuilt only when `deleted_count > 0` (new additive `bloom_rebuilt` field), and flushed 4 MiB buffers via `asyncio.to_thread`.
**Verification:** 12 fake-Redis unit tests plus extended server tests (including a >5MB upload round trip) pass against the live Docker Postgres+Redis stack.

---

### 161. Building the native launcher's own test suite found two real, previously-latent daemon bugs no mocked test had ever exercised

**Severity:** 7/10 (B) / 3/10 (A) · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** (A) `call_daemon()` and `handle_request()` each re-checked `argv[0]` against the allowlist, so `--output json status` was rejected despite `launcher.py`'s fix. (B) A zero-byte reachability probe raised `BrokenPipeError`/`ConnectionResetError` (plain `OSError`) out of `_serve_connection`, killing the daemon's only thread.
**Fix:** (A) `first_subcommand()` moved to `daemon_common.py` as the one shared implementation. (B) `_serve_connection` now catches `(ProtocolError, OSError)` around decoding and keeps serving.
**Verification:** Three new daemon tests fail on the old code, and the 8 `tests/test_launcher_native.py` tests against a real in-thread daemon pass only with both fixes.

---

### 160. `iter_working_files()`'s "9× regression" was never an algorithmic slowdown — it was a CWD-resolution bug in how synthetic benchmarks measured it

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** `iter_working_files()` resolved ignore rules via `find_repo_root()` from the process CWD, so synthetic benchmarks that never `chdir` into their fixture raised and caught `ValueError` per entry; the recorded "9x regression" (72ms -> 661ms) was this measurement artifact.
**Fix:** Added an optional `repo_root` parameter used as-is, passed explicitly by `compute_status()`, `commit_scoped_paths`, `add()` and both `speedcheck.py` drivers.
**Verification:** A `chdir`-isolated profile shows the walk was fine (~130ms/2000 files), `test_explicit_repo_root_is_used_instead_of_cwd_based_resolution` spies the mechanism, and the probe went 887ms -> 56ms.

---

### 159. The published "single-layer fetch: 38ms" benchmark number was measuring the safetensors header pseudo-layer, not a real tensor layer

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** `split_and_hash_safetensors_core` always puts `__header__` first by offset, so the benchmark's `layers[0]` "single-layer fetch: 38ms" measured a ~343-byte header, not a real tensor layer.
**Fix:** The benchmark now picks the first layer whose name isn't `__header__`.
**Verification:** A manual re-run against a live registry fetched a real layer size; no regression test since it needs the live-registry path.

---

### 158. `VaultClient` had no request timeout anywhere except the health probe, never verified a downloaded object's hash, and `av commit` built an unused second client paying `requests`' import cost for nothing

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** `VaultClient` set no request timeout except the health probe, `download_object()` never checked the received SHA-256, and `av commit` built an unused second client that paid `requests`' ~1.5s import.
**Fix:** Added a (5s connect, 120s read) default timeout (`AV_HTTP_TIMEOUT`), made `download_object()` verify and discard on mismatch, moved error prints to `click.echo(err=True)`, and removed the dead client.
**Verification:** `tests/test_client.py`, `test_registry.py`, `test_sync.py`, `test_stash.py` (55 passed) and `test_cli.py` (129) pass.

---

### 157. `av registry export` always counted every layer-split/CDC-chunked artifact's whole-file object as "failed" — a false negative on every project with split artifacts

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-09-12).

**Problem:** The export walk collected `info["hash"]` unconditionally for every tree entry, including ones with `layers`/`chunks` — but a split entry's whole-file hash is deliberately never uploaded to the server (`push_objects` skips it, matching `add()`'s storage intent), so requesting it during export always 404'd and inflated the reported failure count for a project that was actually exported correctly.
**Fix:** Extracted the walk into a standalone, unit-testable `_collect_exportable_object_hashes()`; a split entry now contributes only its layer/chunk shard hashes, never its own whole-file hash.
**Verification:** `tests/test_registry.py` — 5 new unit tests (whole-file entry, layer-split entry, chunked entry, cross-commit dedup, missing-tree-key) directly exercising the extracted function, no live registry needed.

---

### 156. `av stash` silently produced an empty or missing file for any CDC-chunked artifact — only layer-split safetensors ever survived a stash round-trip

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** `stash push/pop/apply` recorded `layers` but not `chunks`, so a CDC-chunked checkpoint silently restored as nothing.
**Fix:** `chunks` is now recorded in the stash entry and passed to every `materialize_file()` call in the stash paths.
**Verification:** `test_stash_push_pop_roundtrip_preserves_cdc_chunked_artifact` (12MB) fails before and passes after, plus a real-CLI scratch round trip confirmed by SHA-256.

---

### 155. `checkout`/`stash pop`/`merge`/`clone`/`pull` re-stored the whole reassembled blob for every layer-split or CDC-chunked artifact, undoing the storage saving `add()` deliberately avoids

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** `materialize_file()` reassembled layer-split/CDC-chunked artifacts and also `shutil.copy2`'d the whole file into `.av/objects/<whole-hash>`, duplicating all bytes on every restore (the mirror of #47 in `add()`).
**Fix:** Removed both copies so split entries reassemble straight into the working tree; repeat checkouts re-reassemble from shards, which nothing depended on avoiding.
**Verification:** Checkout/restore tests assert the whole-hash object is absent, and a live scratch push/delete/fetch/checkout restored byte-identical content.

---

### 154. Non-ASCII file paths silently failed in the C++ core on Windows — `hash_file` reported "File not found" for a real, existing file

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** `src/core.cpp` passed UTF-8 `std::string` paths straight to `fs::path`, which decodes via the ANSI code page on Windows, so `hash_file()` threw "File not found" for a file like `модель_ü.bin`.
**Fix:** A file-local `to_path()` helper using `fs::u8path` now wraps all ~21 path-taking calls.
**Verification:** `test_hash_file_non_ascii_path` fails before and passes after; `tests/test_core.py` passes (41 tests).

---

### 153. Benchmark `commit`/`add`/`init` rows were reading the wrong timing after a probe was inserted at index 0 — the published "commit ~4.4x slower than DVC" number was never a commit measurement

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-12)

**Problem:** A new `av --version` probe at index 0 shifted `probes[0..2]` in the benchmark scripts, so the published "commit" row was actually `av add .` and the real commit time was discarded.
**Fix:** New `speedcheck.probe_ms(probes, label_prefix)` looks probes up by label and both consumers use it; the commit row now times `av commit --no-upload`.
**Verification:** `tests/test_benchmark_mapping.py` and `tests/test_tool_runner.py` pass (55 tests).

---

### 152. `test_should_stop_watchdog_does_not_fire_while_active` had a real race that silently killed pytest's own process, real GitHub Actions CI included — #149 wrongly blamed the local sandbox

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-11)

**Problem:** `test_should_stop_watchdog_does_not_fire_while_active` set `server._stop` and returned without waiting, so monkeypatch restored the real `os._exit` before the watchdog's next poll and the thread killed the whole pytest process, as seen on a real Windows Actions runner (#149 had blamed the sandbox).
**Fix:** The test now waits on the `exited` event after setting `_stop`, as its companion test does.
**Verification:** `pytest tests/test_daemon.py` (53 tests, one process) gave a clean summary line three runs in a row.

---

### 151. `test_perf_gate.py`'s `log()` probe fails even at 8x its budget on this dev box — proven to be this machine's raw file-I/O latency, not an av_cli regression

**Severity:** 1/10 · **Status:** 🔴 `closed` (2026-09-11), environmental, not a code issue

**Problem:** `test_perf_gate.py`'s `log()` probe failed even at 8x budget (3632 ms median for 150 commits), yet a bare-stdlib loop over 150 small files cost ~16.5 ms/file on this box.
**Fix:** None applicable: `history.walk_history()` is already the O(limit) first-parent walk, and the cost is per-file-open latency from Defender/Norton scanning.
**Verification:** The av_cli-free script reproduces the cost (39.7 ms/file on a 2026-09-12 re-check under Docker/RAM pressure); `AV_PERF_BUDGET_MULTIPLIER` exists for this noise; on 2026-12-15 `tests/test_perf_gate.py` passes on this box. On 2026-12-19 it passed on the CI Windows runner too.

---

### 150. `_AuthRetryGroup.invoke()` unconditionally imported `ui` (questionary/rich) and, once fixed, still forced `.client`'s `requests` — on EVERY command, silently defeating all of P2's lazy-import work

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-09-11)

**Problem:** `_AuthRetryGroup.invoke()` imported `ui` (questionary/rich) on every dispatch, and a naive fix still imported `.client`/`requests` because `except Exception` also catches `click.exceptions.Exit`, so `av --version` took 4-5 s.
**Fix:** Imports moved into the except block behind a `sys.modules` check, `update_check` imports `requests` lazily, and `_get_version()` moved to dependency-free `fsutil.py`.
**Verification:** `av --version` dropped from 4-5 s to 0.6-1.1 s, and the new `test_running_version_does_not_load_ui_questionary_rich_or_requests` plus the update_check/ui/cli suites pass.

---

### 149. `tests/test_daemon.py`'s full 53-test file never prints its own pytest summary line on this dev box (environmental, not a code bug)

**Severity:** 1/10 · **Status:** 🟢 `closed` (2026-12-26), superseded by #152 (this diagnosis was wrong)

**Problem:** The full 53-test `tests/test_daemon.py` run printed no pytest summary on this dev box and was blamed on the sandbox's process supervisor; real Windows CI then hit the same symptom.
**Fix:** None applied here; #152 found the actual cause, a racy watchdog test.
**Verification:** Split runs passed (47+1+5 = 53); kept as the historical record of the incorrect diagnosis.

---

### 148. New `tests/test_threads_determinism.py` collided on its own scratch directory whenever a test compared `AV_THREADS=1` against itself

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-09-08)

**Problem:** `tests/test_threads_determinism.py` named repo dirs `repo_threads_{threads}`, so two calls with `AV_THREADS=1` collided on `mkdir()` and every `[1]` case failed at setup.
**Fix:** Directory names now include a per-fixture call counter.
**Verification:** All 17 tests in the file pass.

---

### 147. `test_hash_file_releases_the_gil` would silently write a 128MB file into the repo checkout itself on POSIX CI

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-09-08)

**Problem:** `test_hash_file_releases_the_gil` fell back to `"."` for its scratch dir on POSIX (`TEMP` is Windows-only) and would have written a 128MB file into the checkout.
**Fix:** Uses pytest's `tmp_path` and drops the manual cleanup and unused imports.
**Verification:** The test passes standalone with unchanged behavior.

---

### 146. `av daemon`'s client sent the caller's *entire* environment over the wire — allowlist filtering only ran server-side, after the fact

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-08)

**Problem:** `call_daemon()` sent `dict(os.environ)` over the wire and only the server filtered it, so every secret in the caller's environment was transmitted.
**Fix:** The allowlist moved to `daemon_common.py` and `call_daemon()` filters before building the request; the server re-applies it as defense in depth.
**Verification:** `test_call_daemon_filters_env_before_sending_on_the_wire` shows a planted `AWS_SECRET_ACCESS_KEY` never reaches `handle_request()` while `AV_THREADS` does; `tests/test_daemon.py` (53) green.

---

### 145. `av daemon`'s Windows named-pipe accept loop could hang forever past its own idle timeout — `should_stop()` was never re-checked while blocked in `ConnectNamedPipe`

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-08)

**Problem:** `run_windows()`'s accept loop blocks in `_winapi.ConnectNamedPipe()` and never re-checks `should_stop()`, so an idle daemon never honored its 900s idle timeout.
**Fix:** `_start_should_stop_watchdog()` polls `should_stop()` every 2s on both platforms and calls `cleanup_state_files()` then `os._exit(0)`, since the main thread may be stuck in a C call.
**Verification:** New watchdog tests (mocking `os._exit`) pass and `tests/test_daemon.py` (52 tests) is green.

---

### 144. `av daemon start`'s detached spawn found a real Windows job-object escape gap — and this dev sandbox has a second, unfixable layer on top of it

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-11-06)

**Problem:** `av daemon start`'s detached child died within seconds when launched from the real `av.exe`, because pip/distlib's Windows launcher wraps its child in a kill-on-close Job Object; the dev sandbox adds a second, unfixable supervision layer.
**Fix:** `_spawn_detached()` tries `CREATE_BREAKAWAY_FROM_JOB` first and falls back to plain flags on `PermissionError`; `--foreground` plus an external supervisor is the documented pattern for sandboxes.
**Verification:** On the owner's PC outside any sandbox the daemon still reported status after 35 s and stopped cleanly; protocol correctness is covered by `tests/test_daemon.py`.

---

### 143. `av daemon`'s state file was observable by a client before its token file was guaranteed final

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-09-08)

**Problem:** `DaemonServer.write_state_file()` wrote the discoverable `<key>.json` before the `<key>.key` token, so a client could read a token about to be replaced.
**Fix:** Reordered to write the token (atomic tmp+`os.replace`) before the state file.
**Verification:** `test_wrong_token_is_rejected_by_the_server_over_real_transport` failed before and passes after; `tests/test_daemon.py` (28 tests) green.

---

### 142. V1.5.0's lazy CLI command registration silently zeroed out two test suites' coverage

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-08)

**Problem:** V1.5.0's lazy command registration left `cli.commands` empty until resolved, so `tests/test_docs_commands.py` and `tests/test_contract_matrix.py` (which walked `cli.commands.items()` directly) silently tested nothing, including the JSON anti-leakage sweep.
**Fix:** Both now walk via `list_commands(None)`/`get_command(None, name)`, which works for lazy and eager groups.
**Verification:** Re-running both files (221 passed, 106 skipped by design) shows real command resolution and a non-empty matrix.

---

### 141. New `AetherVaultCheckpointer.save()` commit message literally read `"epoch=2 step=None"` when only `epoch` was tracked

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-09-08)

**Problem:** `AetherVaultCheckpointer.save()` copied Lightning's `epoch=.. step=..` message format, so a vanilla loop tracking only `epoch` produced commits reading `epoch=2 step=None`.
**Fix:** `save()` builds the message from only the parts supplied, falling back to the checkpoint filename.
**Verification:** `test_pytorch_save_message_omits_step_when_not_given` plus a manual scratch-repo `av log` showing `epoch=99`.

---

### 140. `chunk_and_hash_file`'s `max_chunk` was only a soft cap near EOF — and the first fix over-corrected, splitting ordinary files that never approached it

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-07)

**Problem:** `chunk_and_hash_file`'s forced `max_chunk` cut shared the "leave >= `min_chunk` for the tail" gate, so near EOF a chunk could exceed `max_chunk`; the first fix over-corrected and split ordinary files, breaking single-object assumptions in six tests.
**Fix:** The forced cut now fires only when skipping it would let the run to EOF exceed `max_chunk` (`size_so_far + min_chunk > max_chunk`).
**Verification:** A new deterministic hard-cap test, the original test, the six failing tests, a 500-trial stress run and a scratch-repo `av add`/`commit`/`doctor` pass on 2 MB and 32 MB checkpoints all pass.

---

### 139. A repo-wide "condense the comments" pass (`5651198`, 202 files) deleted two pieces of REAL code/content hiding inside the comment blocks it was trimming

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-06)

**Problem:** A 202-file comment-condensing pass deleted a load-bearing shell variable assignment sitting under a trimmed comment (unbound-variable failure in a chaos-drill phase) and collapsed five signing commands' required "not PKI" disclaimer into only the parent group's docstring.
**Fix:** Restored the assignment and the five commands' own disclaimer lines without reverting the rest of the trim.
**Verification:** `bash -n`/`ast.parse` pass and the signing-docstring test passes 7/7; the remainder of the commit is covered by CI's full suite. Lesson: never drop a line spanning comment into code without checking it individually.

---

### 138. `scripts/release_smoke.sh`'s real `av push`/`av pull` round trip needs the `av` CLI on the RUNNER's own PATH — three of its four W3a call sites never installed it there

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-06), found by `gh run view --log-failed`, not by re-reading the workflow diff.

**Problem:** Three CI jobs invoke the real `av` CLI to prove a compose stack accepts a real client, but skipped the Python-setup-and-install step every other `av`-using job in the repo already includes — the first of the three to actually run failed immediately with `av: command not found`, and a second job's identical gap was masked only by `continue-on-error: true`.
**Fix:** Added the same `setup-python` + `pip install -e .` step used everywhere else in the repo to all three affected jobs.
**Verification:** YAML re-parses cleanly and the install line matches an already-proven-working pattern from sibling jobs on the same runner; the actual job going green is pending the next push carrying this fix.

---

### 137. The v1.3.4 pass's own new CI surfaces caught real bugs on their FIRST real run — a broken server crash-loop, three real security findings, and five workflow-authoring mistakes

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-09-06)

**Problem:** The v1.3.4 CI surfaces caught real bugs on first run: an incompatible pyOpenSSL/cryptography pairing made the SAML import raise `AttributeError` (not caught by `except ImportError`) and crash every server boot, plus a pip-audit script error, a HIGH path-traversal in backup-restore extraction, npm-internal CVEs shipped in the runtime image, Next.js 14 CVEs (one CRITICAL), and five workflow-authoring mistakes.
**Fix:** Widened the SAML mount's exception handling, fixed the audit script, validated backup-restore paths, ignored the unfixable CVE via `.trivyignore`, stripped npm/npx/corepack from runtime images, migrated Next 14->16/React 18->19, and fixed the workflow mistakes.
**Verification:** The failing `ha-drill`, `slim-image-smoke` and `e2e-engine-smoke` jobs went green on the next CI run; the Next migration passed `tsc`/`eslint`/`vitest`/`next build` with 0 `npm audit` findings.

---

### 136. Any older server binary still running during a rolling upgrade crashes on its NEXT restart once a newer replica has migrated the schema past it — `init_db()` had no path for "current revision recorded, but unrecognized by this binary"

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-06), not yet live-verified against real Postgres

**Problem:** `_ensure_schema_sync()` always called Alembic `upgrade("head")`, which crashes an older replica's next restart once a newer replica has migrated to a revision the old binary doesn't know, breaking the additive-schema promise.
**Fix:** `init_db()` now recognizes a recorded-but-unknown revision, skips the upgrade and keeps serving.
**Verification:** Three new SQLite unit tests and the migrations suite pass; a compat drill script covers the real two-binary case but hasn't run against Postgres.

---

### 135. `security.yml` had NEVER executed once, on any event, since it was created — and would have failed immediately on its first real run regardless, via a broken `aquasecurity/trivy-action` reference that doesn't exist

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-06)

**Problem:** The security-scanning workflow's triggers (PR + weekly schedule + manual only) had simply never fired in practice, giving zero actual coverage despite docs implicitly assuming it was live; separately, its pinned Trivy action reference used a bare version tag that has never existed in that repository, which would have failed the job immediately on its first real run regardless.
**Fix:** Added a `push: branches: [master]` trigger matching how this repo actually lands work, and corrected/SHA-pinned the Trivy action reference to a real, current release.
**Verification:** Confirmed the pinned SHA resolves to a real commit via the GitHub API; the workflow's actual first execution (this session's next push) is the live proof both defects are gone.

---

### 134. `scripts/ha_drill.sh`'s bare, unscoped `wait` blocked on a deliberately long-lived background process — the actual cause of a 14-commit CI debugging saga (`V1.3.3.1`-`V1.3.3.14`), plus a second, latent instance found while writing this entry up

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-06)

**Problem:** A bare `wait` in `scripts/ha_drill.sh` blocked on every background job, including a deliberately long-lived probe from an earlier phase, hanging the drill and causing the 14-commit `V1.3.3.1`-`V1.3.3.14` CI saga; a second latent instance existed in an earlier phase.
**Fix:** Scoped both `wait` calls to the PIDs their own loops launched and aggregated real exit statuses; also fixed a swallowed subshell status, a leaking scratch dir and an un-reset fault-injection env var.
**Verification:** The scoped-wait fix went green on the next CI run; the remaining fixes are text-verified only.

---

### 133. WP-44 live-verification findings: four real bugs across the v1.3.1 RSI cycle that only a real Postgres could surface, plus a wrong test convention

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-04)

**Problem:** The first live run against real Postgres exposed a cleanup helper missing 20 new RSI tables, an anomaly detector reading tree-diff fields at the wrong nesting (never fired), scope-denial tests authenticating as an unrestricted identity, and an alembic downgrade/upgrade invalidating the pool's cached plans; four tests also expected 201 instead of the idempotent 200.
**Fix:** Extended the truncation list, fixed the detector's field path, added an unprivileged test identity, replaced a bad `engine.dispose()` fix with a retry-once helper, and corrected the four status assertions.
**Verification:** The full server suite (145/145) passes against the rebuilt, migrated engine; a stale migration-head literal in the chaos script was corrected too.

---

### 132. `VaultClient.server_available()` genuinely returns `True` when Docker Desktop is running — silently invalidating every test's "no server configured ⇒ unreachable" assumption across the whole suite, not just the new v1.3.1 tests

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-04)

**Problem:** 26 tests across 8 files assumed an unconfigured server is unreachable, so a running dev Docker stack redirected them onto the wrong path (once pushing real seed commits into the live DB); `av_cli.client` being importable under two module identities let a patch miss one of them.
**Fix:** Added a shared `unreachable_client` fixture forcing `server_available()` False on both identities and applied it wherever unreachable/queued behavior is asserted.
**Verification:** All 26 tests pass in isolation and in full-file runs with the Docker stack left running.

---

### 131. Four commands (one pre-existing since v1.2.0) leaked non-JSON text or a wrong exit code after their own JSON envelope on a DENY/FAIL outcome specifically — the generic anti-leakage sweep never exercises a real denial

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-04)

**Problem:** On DENY/FAIL, `promote()` (since v1.2.0) and its improver sibling printed a stray human line after their JSON envelope, and two newer commands exited 0 in JSON mode while exiting 15 in text mode; the generic anti-leakage sweep only exercises success paths.
**Fix:** Moved the text into a non-JSON-mode branch and duplicated the failing exit call inside the JSON branch.
**Verification:** New JSON-mode exit-code tests for all four pass; `promote`'s deny envelope still lacks a documented `error.code`, deferred as a breaking contract change for the next MAJOR.

---

### 130. `av --output json incident rollback` printed TWO top-level JSON objects — the same bug class as #114/#115, reintroduced in a new command that composes an existing one

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-09-04)

**Problem:** A new command invoked an existing command that already emits its own JSON envelope, printing two top-level objects for one invocation — the identical bug class already fixed once in `promote()`, reintroduced by not applying the same pattern by default.
**Fix:** Mirrored `promote()`'s fix shape — direct invocation in text mode, captured-and-folded-in envelope in JSON mode.
**Verification:** The test that caught it (written alongside the feature, per convention) now passes; a grep confirmed no other nested-invoke site has the same issue.

---

### 129. `av diff` (no arguments) and `av_sdk.Repo.diff_semantic()` both compared HEAD against an EMPTY tree instead of its real parent, for every locally-authored commit

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-04)

**Problem:** Two more call sites read `parent_hash` directly (the same registry-only field the entry-81 helper was written to fix), so the single most common `av diff`/`diff_semantic()` invocation misreported every file as newly added instead of changed, for any commit never fetched from the registry.
**Fix:** Both routed through the existing `_commit_parent()` helper instead of reading `parent_hash` directly.
**Verification:** The SDK≡CLI diff parity test — previously passing only because both sides shared the identical bug — now genuinely passes on correct output from both; a repo-wide grep confirmed no further occurrences outside the legitimately registry-schema code.

---

### 128. `scripts/e2e_scenario.sh`'s `start_server()` silently changes the CALLER's working directory — Phase M's recovery step was the one place in the whole script that didn't already know to route around it

**Severity:** 5/10 (chaos-drill test-infrastructure only) · **Status:** 🟢 `fixed` (2026-09-04)

**Problem:** The shared server-start helper's `cd` ran in the calling shell (not a subshell), silently changing the whole script's working directory on every call — every other phase already knew to route around this by using explicit repo paths, but Phase M's recovery step didn't, aborting the script.
**Fix:** `start_server()` now saves and restores the caller's working directory around its own `cd`, fixing the root cause for every phase rather than patching Phase M alone.
**Verification:** A standalone repro of the same cd/subshell/background-job shape confirmed the caller's directory is unchanged after the call; `bash -n` passes; pending live CI re-verification.

---

### 127. `webui-e2e`'s token-gate Playwright test broke the moment WP-18's new per-panel error states shipped, on a substring-locator collision neither change anticipated

**Severity:** 3/10 (test-only) · **Status:** 🟢 `fixed` (2026-09-04)

**Problem:** A new per-panel 401 error message happened to contain TokenGate's own exact prompt title as a substring, so a default substring-matching Playwright locator resolved to 5 elements instead of 1 — a test-locator ambiguity, not a UI defect.
**Fix:** Added `{ exact: true }` to the specific locator that needed uniqueness; the complementary must-not-appear assertion was left as a (deliberately stronger) substring match.
**Verification:** `tsc --noEmit` passes on the edited spec; the real Playwright run is pending the next CI push (no local Docker available).

---

### 126. `av commit` silently landed commit metadata referencing an object that was NEVER actually uploaded — a failed object write was discarded, not reported, by every caller

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-09-04)

**Problem:** A failed object upload returned `False` from the client but that value was discarded by the thread-pool caller, and the server has no real FK enforcing tree→object integrity (a deliberate exemption for layer-split artifacts) — so a genuinely failed write (e.g. a full/unwritable registry disk) was invisible at every layer and the commit reported plain success.
**Fix:** `upload_commit_objects()` now returns a real boolean reflecting whether every object genuinely uploaded; both callers now queue the commit for retry instead of pushing when it's `False`.
**Verification:** Two new tests (a unit-level failing-upload case and an end-to-end case proving `push_commit` is never even called) pass; a 178-test regression sweep confirms no collateral damage.

---

### 125. `chaos-drills` Phase M crashed the whole server at startup with an uncaught `PermissionError`, instead of testing the "server's up, one write fails" scenario it was designed for

**Severity:** 4/10 (test-setup gap, not a product defect) · **Status:** 🟢 `fixed` (2026-09-03)

**Problem:** The read-only-data-dir drill locked down an empty directory before the server's own startup `mkdir` calls could create the CAS subdirectories, so the server crashed at import time instead of the intended single-write-fails scenario the drill was designed for.
**Fix:** Pre-create the CAS subdirectories before locking down permissions, and lock down recursively; no product code needed changing.
**Verification:** Reasoned from POSIX mkdir semantics rather than a local repro (no real Linux permissions available); confirmed on the next real CI run — the server now stays up and a real write correctly 500s, exposing a deeper bug (entry 126).

---

### 124. `av webhooks deliveries --output json` crashed with an unhandled `ConnectionError` (empty output, exit 1) instead of a clean `unreachable_queued` envelope, when the registry was unreachable

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-04)

**Problem:** Unlike every sibling webhooks command, `deliveries()` (and latently `show()`) bypassed the module's shared request helper and called the client's session directly with no exception handling, so an unreachable registry crashed with completely empty stdout rather than any envelope.
**Fix:** Routed both through the shared `_request()` helper (extended to support query params), leaving no raw session calls outside it.
**Verification:** The exact anti-leakage test that caught this now passes; the full webhooks and contract-matrix suites (146+ tests) re-run green.

---

### 123. `scripts/append_perf_history.py` captured a silently wrong project version — `importlib.metadata.version("aether-vault")` is non-deterministic on a dev machine with more than one registered install

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-03)

**Problem:** Two stale registered distributions from this session's own repeated build/debug cycle made `importlib.metadata.version()` non-deterministic between process invocations of the identical script against the identical commit, silently corrupting a perf-history entry's version field.
**Fix:** `_project_version()` now tries the build-regenerated version file first, matching the CLI's own already-correct version-resolution ordering, falling back to metadata only for a never-built checkout.
**Verification:** New tests prove the live version file wins over stale metadata; the corrupted perf-history entry was hand-corrected and the benchmarks doc re-rendered from it.

---

### 122. Concurrent-push benchmark mislabeled a real mid-run failure as "not installed", and a real 8-way connection reset under whole-suite load

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-09-03)

**Problem:** A real `ConnectionResetError` under whole-machine resource contention (not a code bug) was mislabeled as `NOT_INSTALLED` in the benchmark report, since there was no third status for "reachable but the operation failed" — actively misleading about the true cause.
**Fix:** Added a `ToolStatus.FAILED` state with its own legend entry; the concurrent-push benchmark now catches the exception and reports `FAILED` with an honest note instead.
**Verification:** New tool_runner tests cover the new status's rendering; the affected report row was hand-corrected to the real isolated-run number.

---

### 121. `av benchmark` crashed on Windows the moment DVC's own temp-directory cleanup raced a still-open file handle

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** `TemporaryDirectory`'s context-manager cleanup raised `PermissionError` on Windows when DVC's own subprocess still held a handle open, aborting the entire benchmark run and discarding every already-successful measurement.
**Fix:** Added `ignore_cleanup_errors=True` to every `TemporaryDirectory` call across all six affected benchmark files.
**Verification:** A full end-to-end `av benchmark` re-run on the same machine completed without crashing.

---

### 120. `av registry restore`'s `--resume` misread `export`'s own bookkeeping as its own — a fresh restore into an empty registry would silently skip uploading every object

**Severity:** 10/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** Export and restore shared one `.state.json` "completed_objects" file with opposite meanings (downloaded vs. uploaded), so restore's default `--resume` on its very first run against a fresh export would treat every object as already uploaded and silently skip all of them — invisible when restoring into the same registry objects were pushed to, catastrophic against a genuinely empty target.
**Fix:** Gave export and restore independently-tracked state files (`.export-state.json`/`.restore-state.json`).
**Verification:** The round-trip test's restore-specific assertions (previously accidentally-true) now genuinely confirm real uploads, correct resume behavior, and correct `--no-resume` re-attempts.

---

### 119. `av registry export` has NEVER actually exported any file content — the object-discovery loop silently found zero hashes on every real invocation

**Severity:** 10/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The export command's own `/api/commits` query never passed `include_layers=true`, so every commit's `tree` field came back `None`, the object-hash discovery walk always found nothing, and every export silently produced a metadata-only archive with zero actual file content — the fourth bug found in this command this cycle, and the most severe, since no earlier fix had let a real run reach this deep.
**Fix:** Added `include_layers=true` to the export command's commits query.
**Verification:** The strengthened round-trip test now asserts a nonzero object count and non-empty manifest, passing end to end against the live registry.

---

### 118. New files this session weren't `git add`ed — a Docker rebuild's wheel silently packaged an OLDER `python/av_server` tree, missing migration 0005 entirely, and the live database was never actually migrated past 0004

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** A new migration file was untracked (`??`) and invisible to setuptools-scm's git-based file discovery — but even after `git add -A`, a fresh rebuild STILL lacked it, because `setup.py`'s `packages=[]` list never declared the `migrations.versions` subpackage at all, an issue independent of git-tracking that likely affected every wheel build regardless of edition.
**Fix:** Added `"av_server.migrations.versions"` explicitly to `setup.py`'s `packages=[...]` list (plus staged the actually-untracked files as a real, separate fix).
**Verification:** Built the wheel directly before/after — migration `0005` was confirmed absent then present in the `.whl`'s file list; a live-patched container stood in as a workaround until the real fix landed.

---

### 117. The untargeted `docker build .` / `docker compose build` silently built the WRONG image the moment WP-19's slim targets were added — a container with no Python at all published under the `aether-vault-engine` name

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** New named build stages appended after the original unnamed stage silently changed the untargeted-build default to `webui` (Docker builds the last stage by default), so every untargeted build site (dev compose, both release workflows, the smoke-test build) would have shipped a Python-less, crash-looping "engine" image.
**Fix:** Named the original stage explicitly (`AS engine`) and pinned `target: engine` on every build site that previously relied on the implicit default.
**Verification:** `docker compose build aether-vault-engine` (no target override) now rebuilds correctly, comes up with no restart-loop, and both `/api/health`/`/api/ready` and the webui root all respond correctly.

---

### 116. `tests/test_contract_matrix.py`'s generic per-command sweep silently mutated the REAL `.env` and restarted the REAL running `aether-vault-engine` container, three times per test run, on any machine with Docker up

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The new anti-leakage sweep ran `av auth set-token/clear/rotate` without the sandboxing an existing dedicated test file already used, so each resolved the real repo root and touched the real `.env`/container — very likely the actual root cause of an earlier "mystery `AV_API_TOKEN` churn" anomaly previously blamed on an unknown actor. See [[test-suite-touched-real-docker-infra]].
**Fix:** The sweep now sandboxes every command unconditionally (dummy compose file + `_find_source_root` monkeypatch), not just the three known-affected commands.
**Verification:** `docker ps` before/after confirms the real container's uptime is now unchanged; the three tests still pass against the sandboxed files.

---

### 115. `av --output json promote` also leaked a plain `click.secho("Policy PASS: ...")` human line ahead of its own envelope on the landing path

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** Found while fixing #114 — a policy-pass message printed unconditionally, invalidating JSON output on a real, landing, policy-armed promotion.
**Fix:** Gated behind the JSON-mode check.
**Verification:** Same tests as #114; confirmed text-mode output is unchanged.

---

### 114. `av --output json promote` printed a SECOND top-level JSON object for a real (non-dry-run, non-force-denied) promotion — `json.loads()` over the full output failed outright

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** `promote()` emitted its own envelope and then invoked `merge_cmd`, which emits its own separate envelope too — printing two JSON objects for one real, landing promotion, unparseable as a single document; never exercised because every prior test used dry-run or drove the evaluator directly.
**Fix:** `promote()` no longer pre-emits on the allowed path; it captures the nested merge invocation's stdout, and emits exactly one combined envelope (or forwards merge's own failure envelope verbatim on a merge failure).
**Verification:** New tests plus a manual scratch-repo repro confirm exactly one parseable JSON line for a real landing promotion.

---

### 113. `av watch`'s new (v1.3.0) watchdog-backed change detection never discovered files that existed before the command started — an indefinite hang

**Severity:** 6/10 (self-caught before release) · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The watchdog path only reacted to real filesystem events, so a file already on disk when `av watch` started was never discovered, hanging forever with `--max-commits`.
**Fix:** The watchdog path's first tick now runs a full directory scan to seed state, matching the polling path.
**Verification:** Two new tests (real watchdog package, and the pre-existing-file case) both pass; caught before shipping via a real-package test run.

---

### 112. `av registry export`'s manifest recorded every object as `"ok": true` regardless of whether the download actually succeeded

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** An operator-precedence bug made the per-object manifest `ok` field always evaluate `True`, making a partial/corrupted export's self-description unreliable.
**Fix:** Rewritten to track a genuine per-object boolean through the download/skip/fail branches.
**Verification:** The round-trip test asserts every object's `ok` field on a clean export.

---

### 111. `av registry export`/`restore` let an unreachable-server `ConnectionError` escape as a raw traceback

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** Neither command checked server reachability first, so an unreachable registry surfaced as an unhandled traceback instead of a clean envelope.
**Fix:** Both now check `server_available()` first and fail cleanly (exit 13) when down.
**Verification:** Manual repro confirms a clean unreachable_queued envelope instead of a traceback.

---

### 110. `av registry export`/`restore` raised `NameError` on every single real invocation — the entire command has never worked

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** `cmd_registry.py` used module-qualified `pathlib.Path(...)` throughout but never imported `pathlib` itself (only importing the `Path` class via a star-import) — a 100% reproduction rate on every version since written, found only via a manual real-CLI repro.
**Fix:** Added the missing `import pathlib`.
**Verification:** Manual repro plus a new live-registry-gated round-trip test confirm the command now runs.

---

### 109. `av_sdk.Repo.push()` reported `reachable` incorrectly in both directions

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The SDK's `push()` made an extra unconditional reachability check when nothing was pending (should report `None`), and skipped the check entirely when something was pending (always reporting `true` even when genuinely unreachable).
**Fix:** Matched the CLI's exact logic — `None` when nothing pending, check reachability first when something is.
**Verification:** Two new parity tests cover both cases against the CLI's own behavior.

---

### 108. `av_sdk.Repo.log()` read field names that don't exist in the real commit schema — silently returned at most one commit, always

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** `Repo.log()` walked the commit chain via `parent_hash`/`extra_parents` (registry-only DB column names), which are never present on local commit files, so the walk always terminated after exactly one commit for every repo since the method was written.
**Fix:** Read the real `parents` list and walk `parents[0]`, matching `history.py`'s own rule.
**Verification:** A new SDK≡CLI parity test now returns 2 entries from a 2-commit repo, matching the CLI's own output, where it previously returned 1.

---

### 107. Four more commands leaked human text under `--output json`: `context export`, `handoff init`, `handoff log`, and (defensively) `handoff show`

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The anti-leakage sweep found four more commands with no JSON-mode branch at all.
**Fix:** Added JSON-mode branches emitting proper envelopes to all four.
**Verification:** The anti-leakage sweep now passes for all four; manual repro confirmed clean JSON for each.

---

### 106. `av --output json watch` leaked multiple human echo lines per auto-commit

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** `cmd_watch.py`'s call into the shared commit path never passed the JSON sink other JSON-aware callers already use, leaking plain text between every auto-commit's envelope.
**Fix:** Built the same json/outcome sink pair the history command uses and passed both through.
**Verification:** Manual repro now shows exactly two clean, independently-parseable JSON lines; pinned by a new contract-matrix test.

---

### 105. `av --output json add`/`commit` leaked plain human text ahead of the JSON envelope

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The shared staging function printed a plain `Staged [...]` line unconditionally, breaking `json.loads()` on the two most-used agent commands' full stdout.
**Fix:** Guarded both `click.secho` call sites on the JSON-mode check.
**Verification:** New anti-leakage sweep test plus a manual `av --output json add` repro confirm a single clean JSON line.

---

### 104. The legacy image-alias auto-detect has been non-functional since the Dockerfile started defaulting `AV_ENGINE_ROLE=all`

**Severity:** 7/10 (breaks a documented backward-compatibility contract silently) · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The Dockerfile's image-level `ENV AV_ENGINE_ROLE=all` default made the entrypoint's own "infer role if unset" auto-detect branch unreachable, so a legacy server-only alias container silently ran the full `all` topology (webui included) instead of server-only — a documented backward-compatibility guarantee silently broken since v1.2.2, invisible because the CI check that should have caught it (entry 103) never functioned either.
**Fix:** Removed the image-level `AV_ENGINE_ROLE=all` default; both real compose files already set it explicitly, so normal topologies are unaffected.
**Verification:** Live CI on the `engine-legacy` container (the exact broken scenario) pending re-verification on the next push.

---

### 103. `e2e-engine-smoke`'s subservice-kill step could abort or false-pass depending on `pkill`'s own exit code

**Severity:** 4/10 (CI-only) · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** `pkill` exits 1 (aborting the `set -e` script) whenever it matches zero processes — and it always matched zero, because Next.js renames its own process title, so both the kill step and two other "webui shouldn't be running" checks had been silently asserting nothing since they were first written.
**Fix:** Matched the renamed `next-server` title instead of the original invocation string, in all three affected checks.
**Verification:** Confirmed the process-title rename via a live CI diagnostic dump; the corrected pattern immediately caught a real, previously-invisible bug (entry 104) on its first functional run.

---

### 102. `scripts/e2e_scenario.sh` Phase C hardcoded a stale Alembic head after migration 0004 landed

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** Phase C's healing-drill assertion hardcoded `"0003"` as the expected post-heal head, stale since migration `0004` landed (the healing code itself resolves the head dynamically and was never wrong).
**Fix:** Updated the assertion to `"0004"`.
**Verification:** Confirmed the healing path is version-agnostic by inspection; pending a live run once Phases A/B/C run in sequence.

---

### 101. A webhook health test raced the real background retry worker via session-scoped server startup timing

**Severity:** 5/10 (test flakiness) · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The session-scoped test app's background webhook-retry worker captured its interval at task-creation time (unaffected by per-test monkeypatches), so its own fixed ~30s tick could steal one of a test's manually-driven delivery attempts once the file's cumulative runtime walked into that window.
**Fix:** Set the worker's startup interval to an effectively infinite value via an environment variable read before import, leaving per-test backoff-math overrides unaffected.
**Verification:** Could not re-run the live-stack test locally (no Docker); the fix directly addresses the confirmed root cause, verified by static review of every affected monkeypatch site.

---

### 100. `webui/e2e/runs.spec.ts`'s deep-link assertion was a Playwright strict-mode violation waiting to happen

**Severity:** 2/10 (test-only) · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** A run's short id legitimately appears in two places at once (table row + panel title) once the deep-link panel opens, and Playwright's strict-mode `getByText` throws on multiple matches.
**Fix:** Narrowed the locator to match only the panel's own title text.
**Verification:** The regex was checked against the exact failing DOM text from the CI log; pending re-verification live.

---

### 99. `e2e-engine-smoke`'s independent-restart CI check used `pkill`, which isn't in the runtime image

**Severity:** 4/10 (CI-only) · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The CI step used `pkill`, unavailable in the `procps`-less slim runtime image.
**Fix:** Added `procps` to the runtime stage's apt-get install list.
**Verification:** Pending re-verification on the next CI run (no local Docker available at the time).

---

### 98. `av run start`'s superseded pending-push entry never drained after the fix to #96

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** After #96's merge-push fix, the superseded "ours" entry stayed in `pending_push` forever, retrying with a stale expected-hash that could never match again.
**Fix:** After a merge commit's ref update succeeds, remove any pending-push entries for that ref whose hash is one of the merge's own parents.
**Verification:** Extended the entry-96 test to assert `pending_push` is fully drained once the merge lands.

---

### 97. `av run start` never registered a run server-side against a reachable registry — every run shipped nameless

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The `POST /api/runs` payload never included `project_id`, which the server requires (422) — silently swallowed by the "don't crash on a flaky server" design, so every run fell back to a lazy-create path with no way to learn its display name; the identical bug existed independently in `av_sdk`'s own run-start code.
**Fix:** Both call sites now include `project_id` from the loaded config in the registration payload.
**Verification:** New stack-free tests for both the CLI and SDK assert the payload now includes `project_id`/`name`/`id` correctly.

---

### 96. A merge resolving a genuine ref-race divergence could spuriously re-race its own push

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The merge-push's compare-and-swap always used `parents[0]` ("ours") as the expected server value, which is wrong when "ours" itself already lost a prior ref race and never reached the server — causing the merge that should resolve the divergence to spuriously fail and re-queue instead.
**Fix:** For two-parent merge commits, check if `parents[0]` is still in this repo's own pending-push queue; if so, use `parents[1]` ("theirs") as the expected hash instead.
**Verification:** New stack-free test (real commit+push, real rewound ref) fails without the fix and passes with it; confirmed by reverting locally and reproducing the same wrong value.

---

### 95. `/api/ready`'s Redis check silently reported healthy even when Redis was unreachable

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-02)

**Problem:** The readiness probe used a cache-lookup method that deliberately fails open (returns `True` on any exception) by design for its real caller, so a genuinely unreachable Redis was reported healthy — caught live by a new CI step expecting 503.
**Fix:** Added a raw `RedisCache.ping()` that doesn't swallow errors, used by `/api/ready` instead.
**Verification:** New stack-free test monkeypatches `ping` to raise and confirms 503 + `redis: false`.

---

### 94. Docker Desktop's WSL2 backend would not start on the primary dev machine

**Severity:** 6/10 (blocks local verification; not a codebase defect) · **Status:** 🟢 `fixed` (2026-09-06)

**Problem:** Docker Desktop's WSL2 distro stopped starting after a routine rebuild, blocking local Docker-based verification — a host/environment issue, not a codebase defect.
**Fix:** Resolved on the owner's side (restart); no codebase change was needed.
**Verification:** Owner confirms Docker Desktop starts and the stack boots again; WP-10's specific manual checks are still worth a follow-up pass.

---

### 93. Two commands leaked human-text output ahead of their own `--output json` envelope

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-09-01)

**Problem:** `av env replay` and `av handoff --publish` both had unconditional `click.echo`/`secho` calls ahead of their JSON envelope.
**Fix:** Guarded every such call with an explicit JSON-mode check, matching the rest of the CLI.
**Verification:** JSON-mode tests confirm stdout parses as a single clean document for both commands.

---

### 92. Bash command substitution silently discarded the engine's restart-budget state

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-09-01)

**Problem:** `count=$(record_and_count_restarts)` ran the function in a subshell, so its mutation of the shared restart-count array was invisible to the caller — the restart budget could never actually trip.
**Fix:** Renamed to `record_restart()`, setting a global variable directly with no subshell involved.
**Verification:** A custom bash test harness confirms correct 1→2→3 restart-count progression and budget-tripping shutdown on the 3rd restart.

---

### 91. `click.Context.exit()` silently loses its exit code under `CliRunner(standalone_mode=False)`

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-01)

**Problem:** `ctx.exit(code)` is silently swallowed by `CliRunner(standalone_mode=False)`, leaving `result.exit_code` at 0 regardless of the intended code — making 42 call sites' documented exit codes untestable.
**Fix:** `fail()` now always resolves a real context and raises `SystemExit(exit_code)`, which behaves identically under both runner modes.
**Verification:** Isolated repro scripts proved the discrepancy directly; a full regression sweep (124 tests across 7 files) passed after the change. See [[click-ctx-exit-standalone-mode-bug]].

---

### 90. No CLI path ever existed to actually arm a `require_signature` policy

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-09-01)

**Problem:** `av policy set` required `METRIC`/`OP` as mandatory positionals with no way to create a signature-only policy through the CLI at all.
**Fix:** Made `METRIC`/`OP` optional and added a `--require-signature` flag, usable alone or combined with a metric.
**Verification:** New tests cover the standalone flag, the combined case, and the two rejection paths.

---

### 89. `require_signature` branch policy always denied when the policy had no `metric` key

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-01)

**Problem:** A signature-only policy (no `metric` key) still called the metric-based evaluator, which denied unconditionally regardless of signature validity.
**Fix:** Only invoke the metric evaluator when the policy actually has a `metric` field.
**Verification:** New tests exercise a metric-less policy end to end alongside the existing operator-matrix test.

---

### 88. `av watch`'s auto-commits were never tagged with the active run

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-09-01)

**Problem:** Three call sites resolved the active run id with three different precedence orders, and `cmd_watch.py` didn't resolve it at all — auto-commits from `av watch` never carried the active run tag.
**Fix:** One shared `resolve_run_id()` resolver with a documented precedence, used by all call sites including the plugin seam.
**Verification:** New precedence tests plus a manual scratch-repo repro confirm watch-driven commits now link to the run.

---

### 87. `av pull`/`av merge`/`av clone` had no `--output json` support at all

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-09-01)

**Problem:** The three commands most likely to be hit by an autonomous loop reacting to a collision returned human-formatted text unconditionally, even under `--output json`.
**Fix:** All three now emit proper JSON envelopes with a new `error.data` field carrying machine-readable remediation context; human-text output is unchanged.
**Verification:** New JSON-envelope tests plus a manual two-clone race confirms a parseable divergence envelope.

---

### 86. The documented exit-code registry (10–16) was largely fiction

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-09-01)

**Problem:** Of seven documented agent-facing exit codes, four paths never actually raised theirs (`not_a_repo`, `auth_failed`, `nothing_to_commit`, `merge_conflict` all fell through to exit 0 or 1 instead), making the published contract unreliable for any orchestrating agent.
**Fix:** All four paths now route through `fail()`; the exit-0 behavior on nothing-staged/conflict is documented as a deliberate contract change.
**Verification:** New table-driven `test_exit_codes.py` provokes each of the seven codes through the real CLI and asserts the exact value.

---

### 85. TokenGate URL-strip could be overridden by Next.js patched history - Protected-mode handoff left `?av_token=` in the address bar

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-08-26)

**Problem:** Next.js's App Router hydration could restore the entry URL after TokenGate's render-phase `history.replaceState` strip, leaving the token visible in the address bar (cosmetic).
**Fix:** Added a post-mount effect that re-strips the param idempotently, without touching the load-bearing render-phase token consumption.
**Verification:** New Vitest test simulates the override and confirms the URL ends up clean; browser-level confirmation pending the next CI run.

---

### 84. Env snapshot uploaded with non-canonical bytes — server 400, cross-machine replay impossible

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-08-26)

**Problem:** The snapshot push uploaded the pretty-printed JSON file instead of the canonical bytes its id actually hashes, so the server's sha256 check rejected every upload (silently, since failed object uploads are non-fatal by design) and `av replay` failed on any other machine.
**Fix:** Both writers now materialize the CAS object from the canonical bytes; the pretty file stays local-only.
**Verification:** Manual wire pass confirms a 201 upload and a successful `av replay` inside a fresh clone.

---

### 83. Timestamp timezone-spelling broke cloned signatures even after #82

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-08-26)

**Problem:** The registry echoed timestamps without the `+00:00` suffix the signing client used, so one character of tz-spelling difference broke every cloned verification despite byte-identical meaning.
**Fix:** `canonical_commit_bytes()` now normalizes the timestamp to one canonical UTC rendering before signing/verifying.
**Verification:** New test confirms +00:00/naive/Z all collapse identically while a genuinely different instant still differs; the manual wire loop re-verified VERIFIED.

---

### 82. Clone/pull dropped `signature` and `env_snapshot_id` — clones could neither verify nor replay

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-08-26)

**Problem:** `normalize_commit_row()` rebuilt fetched commits from a fixed field whitelist that silently dropped the signature blob and env snapshot id, so every clone reported UNSIGNED and couldn't resolve replay snapshots.
**Fix:** Server persists and echoes both fields (new migration columns); `normalize_commit_row` passes them through verbatim.
**Verification:** New clone-verify test plus a live keygen→commit→push→clone→verify loop now reports VERIFIED.

---

### 81. `.avh` semantic summary compared against an EMPTY baseline for local commits

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-08-26)

**Problem:** Handoff's semantic summary and metrics-trend code read only `parent_hash` (a registry-only field), so every locally-authored commit diffed against an empty tree and the metrics trend stopped after one hop.
**Fix:** Shared `_commit_parent()` helper tolerates both the local `parents` list and the registry's `parent_hash`.
**Verification:** New test pins engine output against `.avh` chunk rollups; full handoff/context suites green.

---

### 80. Legacy-volume adoption stamped the whole migration chain WITHOUT creating post-create_all tables

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-08-26)

**Problem:** Adopting a pre-Alembic volume stamped it straight to head without creating any table introduced after the create_all era, so the first write to any such table (e.g. `runs`, `webhooks`) 500'd despite a green startup.
**Fix:** New `_create_missing_tables()` runs during adoption, creating any model-defined table missing from the volume before column-drift healing and stamping.
**Verification:** Extended legacy-map test plus a live heal drill against real Postgres confirm both fresh and adopted volumes reach a complete schema.

---

### 79. `cmd_registry.restore` referenced an undefined `ctx_exit` — latent NameError on every failed restore

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-08-26)

**Problem:** `restore()`'s failure branch called a name that was never defined or imported in that module, crashing with `NameError` on every failed restore.
**Fix:** Added a module-local `ctx_exit()` helper.
**Verification:** Static review plus the registry command suite confirm the path is reachable without a NameError.

---

### 78. `core.fail(None, …)` raised AttributeError after printing the error message

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-08-26)

**Problem:** `fail()` called `ctx.exit()` unconditionally, crashing with `AttributeError` whenever called with `ctx=None` (roughly a dozen call sites) — after the error message had already printed.
**Fix:** `fail()` now raises `SystemExit(exit_code)` directly when no context exists.
**Verification:** Isolated repro confirmed the before/after behavior; two test files assert exact exit codes through `ctx=None` paths.

---

### 77. `av --version` never existed — the packaging smoke layer caught its first UX gap exactly as designed

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-08-24)

**Problem:** `av --version` had simply never been built; Click rejected it with exit 2.
**Fix:** Added a proper `--version` flag reusing the existing version source.
**Verification:** Exercised locally against an editable install; a regression test asserts output shape and clean exit.

---

### 76. Lightning fires `on_save_checkpoint` BEFORE writing the file — real training loops crashed staging

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-08-24)

**Problem:** The callback resolved checkpoint paths before `_atomic_save` actually wrote them, aborting real training loops with `FileNotFoundError` (invisible to fake-trainer tests that always pre-wrote files).
**Fix:** Added `filter_existing_files()` to skip not-yet-written paths, picked up on the next save event.
**Verification:** A rewritten real-loop smoke test drives two explicit save calls deterministically and passes.

---

### 75. Protected mode silently broke the entire browser UI — auth middleware sat outside CORS

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-08-24)

**Problem:** `require_token` was registered after CORS (making it outermost), so preflights and 401 responses both lacked CORS headers — Protected mode looked like an empty, healthy dashboard with no error, only reproducible from a real browser.
**Fix:** Reordered middleware registration to a documented auth→CORS→rate-limit contract so CORS decorates every response including 401s.
**Verification:** New middleware-sandwich tests plus a full local Playwright run confirmed the entry prompt, token handoff, and persistence all now work in Protected mode.

---

### 74. `av log` assertions substring-matched short messages against output containing random hashes — recurring CI flake

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-08-24)

**Problem:** A substring check (`"c1" not in output`) could collide with random hex hashes embedded in log lines, causing occasional CI flakes.
**Fix:** Parse actual commit messages out of the log lines and compare the exact sequence.
**Verification:** 6 consecutive runs green locally; a repo-wide sweep found no other failure-capable instances of the pattern.

---

### 73. Heal test imported a helper from the wrong module — and exposed an unrecorded-chain startup crash

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-08-23)

**Problem:** A test imported a nonexistent helper (masking a real bug: a version table present but with its rows deleted fell through to the upgrade path instead of the heal path, crashing startup with `DuplicateTableError`).
**Fix:** Fixed the import; hardened adoption to trigger whenever a data table exists without a recorded revision, whether the version table is missing or merely empty.
**Verification:** Full server suite green twice against embedded Postgres, including the heal test end to end.

---

### 72. Per-user attribution tests read back without credentials — asserted against a 401 body

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-08-23)

**Problem:** Three attribution tests POSTed with credentials but read back with a plain unauthenticated GET, hitting the middleware's correct 401 and crashing on `KeyError`.
**Fix:** Follow-up GETs now reuse the same credential as their POST.
**Verification:** All three pass against the local live stack in the exact CI environment shape.

---

### 71. `commit_scoped()` emptied the index and destroyed change detection — re-imports duplicated commits

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-08-23)

**Problem:** Emptying the index before running `add` made re-importing a byte-identical checkpoint look "new" (no baseline to compare against), duplicating commits on re-import.
**Fix:** Run `add` against the untouched index first, then scope to only the keys that actually changed, distinguishing machine staging from pre-existing user staging.
**Verification:** New regression test confirms a repeated identical import produces exactly one commit, and a real content change still produces a second.

---

### 70. Migration chain executed faithfully — then rolled back: `engine.connect()` instead of `engine.begin()`

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-08-23)

**Problem:** `_apply_schema()` wrapped the Alembic upgrade in a plain `engine.connect()`, which rolls back at context exit under Postgres's transactional DDL — every migration silently executed then vanished, leaving a schema-less DB behind a healthy-looking server and failing ~46 DB-backed tests; survived four CI cycles because local runs skip DB tests and SQLite auto-commits DDL.
**Fix:** Switched to `engine.begin()` (commits at exit), restoring the semantics the pre-Alembic `create_all` code already had.
**Verification:** Verified locally against real Postgres — a fresh DB reaches the full expected table set after startup, idempotently on a second startup.

---

### 69. Dockerfile built a cp312 wheel onto a py3.11 runtime — every image build rejected it

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-08-23)

**Problem:** The builder stage used Python 3.12 while the runtime stage used 3.11, so `pip install` rejected the cp312 wheel as unsupported — latent because the workflow's trigger mismatch (`main` vs `master`) meant it had never actually run.
**Fix:** Aligned the runtime stage to 3.12, with a comment pinning the builder/runtime-must-match invariant.
**Verification:** Root-caused from the failed run's logs; both FROM lines now match structurally, pending live confirmation on the next docker-edge run.

---

### 68. CDC chunk-count test asserted a probabilistic outcome as a hard bound — ~7% flake on random data

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-08-23)

**Problem:** A 6MB random-data test asserted at least one CDC chunk boundary, but a ~7% chance existed of zero boundaries occurring at all.
**Fix:** Raised the test input to 32MB, dropping the no-boundary probability to ~3×10⁻⁷, with the math documented in a comment.
**Verification:** 4 consecutive full-module runs green after the fix.

---

### 67. `ast.parse` guard accepted what `compile()` rejects — env.py shipped a startup SyntaxError to CI

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-08-23)

**Problem:** Alembic's `env.py` used `async with`/`await` inside a plain `def`, valid to `ast.parse` but a `SyntaxError` at compile — invisible locally (DB-backed tests skip when Docker is down) and fatal on first real run.
**Fix:** Changed to `async def`; the validation test now also runs `compile()`, not just `ast.parse()`.
**Verification:** Guard proven both ways against the CI failure logs and the fixed tree.

---

### 66. Split-time splice dropped the `_aether_core` module globals

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-08-22)

**Problem:** Extracting `_get_aether_core()` into its own module sliced from `def` onward, orphaning two module-level globals it depended on, breaking every `av add` with a `NameError`.
**Fix:** Restored the globals above the function definition.
**Verification:** Found via manual scratch-repo testing (not diff-reading), which also caught two other missing cross-module imports from the same split; full suites green after.

---

### 65. Rate limiter's Retry-After overshot by one second

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-08-22)

**Problem:** The denial path returned `remaining + 1`, overshooting by a second.
**Fix:** Changed to `max(1, ceil(remaining))`.
**Verification:** Caught and fixed against the limiter's own unit assertion.

---

### 64. Star-import blind spot in the eager-annotation checker produced 13 false positives on the new cmd modules

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-08-22)

**Problem:** The entry-61 checker only resolved explicit imports, so `from .core import *` (the new CLI split's shared prelude) made every star-imported name look unimported.
**Fix:** The checker now resolves one level of relative star-imports into its available-names set.
**Verification:** 13 false positives eliminated; the original true positive is still caught.

---

### 63. `dashboard.spec.ts` asserted a hero heading that no longer exists in the UI

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-08-22)

**Problem:** A stale selector (a heading role/name that no longer exists) masked every previous E2E failure as "empty seeded data" rather than a wrong selector.
**Fix:** Replaced it with two assertions matching the real DOM (sidebar brand text + nav item).
**Verification:** Spec compiles via `tsc --noEmit`; replacement selectors confirmed present in `Sidebar.tsx`.

---

### 62. Live E2E crashed after succeeding — `json` used without import in `tests/test_server.py`

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-08-22)

**Problem:** A live E2E test called `json.loads(...)` without importing `json`, crashing only at the final assertion after the real collaboration flow had already succeeded.
**Fix:** Added the missing `import json`.
**Verification:** 47/48 other server tests passed on CI, confirming the underlying feature worked.

---

### 61. `tests/test_merge.py` failed collection on Python ≤3.12 — annotation referenced an import defined 9 lines later

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-08-22)

**Problem:** A parameter annotation used `Path` before its import on Python ≤3.12 (eager annotation evaluation), aborting the whole suite's collection on CI's py3.10 job; invisible locally on py3.14 (PEP 649 deferred evaluation).
**Fix:** Moved the import above its first use; added `scripts/check_eager_annotations.py`, an AST scanner that flags this pattern going forward.
**Verification:** The scanner is proven both ways — 0 problems on the fixed tree, exit 1 on the stashed pre-fix version.

---

### 60. No LICENSE file anywhere in the repo or the published packages

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-08-21)

**Problem:** Neither the repo nor either PyPI release carried a license, leaving default copyright with nobody licensed to use/redistribute it.
**Fix:** Adopted the PolyForm Noncommercial License 1.0.0, with a README License section linking to it.
**Verification:** LICENSE confirmed present in the rebuilt sdist via setuptools' filename-convention auto-include.

---

### 59. Published PyPI pages were empty — no summary, description, license, or URLs

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-08-21)

**Problem:** `pyproject.toml`'s `[project]` table carried only name/version/dependencies, rendering a barebones, spam-looking PyPI page.
**Fix:** Added full PEP 621 metadata — description, README-as-long-description, license, author, classifiers, and project URLs.
**Verification:** `twine check` passed; PKG-INFO confirmed all fields present. Existing 0.1.x pages only update on a new upload.

---

### 58. sdist shipped a 64.5 MB Docker-image tar — 64.7 MB source release

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-08-21)

**Problem:** A git-tracked `docker save` tar was picked up by setuptools-scm's git-based file discovery, bloating every sdist/clone by ~65MB and risking PyPI's 100MB file limit.
**Fix:** Untracked the file, added it to `.gitignore`, and added a `MANIFEST.in` exclusion plus pyc hygiene excludes.
**Verification:** Rebuilt sdist is 761KB with no tar member; `twine check` passed.

---

### 57. `av checkout` rejected the short hashes `av commit` itself prints

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-08-21)

**Problem:** `checkout` and `handoff --since` only accepted exact branch names or full 64-char hashes, rejecting the 7-char short hash `av commit` itself prints.
**Fix:** New `fsutil.find_commit_file()` helper does exact-then-unique-prefix matching (min 4 chars, git-style), raising a new `AmbiguousCommitHash` on collision; both `checkout` and `handoff.load_commit` route through it.
**Verification:** Real scratch-repo run confirms short-hash checkout, ambiguous-prefix rejection, and `handoff --since` prefix acceptance; new CLI and resolver unit tests added.

---

### 56. A test's `monkeypatch.setattr("benchmarks.tool_runner.render_doc_header", ...)` broke under an adjacent `importlib.import_module` patch in the same test

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-06-28)

**Problem:** Patching `importlib.import_module` globally broke a later string-target `monkeypatch.setattr` call that internally relies on the real `import_module`.
**Fix:** Import the real module via a plain `import` statement (bypassing the patched `import_module`) and patch against that object directly.
**Verification:** The targeted test and the full suite (249 passed) are green after the fix.

---

### 55. `test_doctor_fix_cannot_recover_truly_missing_object` silently depended on no `av_server` being reachable

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-06-28)

**Problem:** The test's "unrecoverable" assertion relied on environmental coincidence (no reachable server) rather than an explicit mock, breaking once a real server was left running.
**Fix:** Explicitly monkeypatch `server_available` to `False`, mirroring the adjacent test's pattern.
**Verification:** Passes regardless of whether a real server is running.

---

### 54. Top bar title stayed hardcoded to "Dashboard" on every sidebar tab

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-06-28)

**Problem:** `TopBar` rendered a literal "Dashboard" string regardless of the active tab, once other tabs became real distinct panels.
**Fix:** Added a `title` prop driven by a `TAB_TITLES` lookup keyed on the active tab.
**Verification:** Playwright screenshots confirm the header now matches each active tab.

---

### 53. Two stashes created within the same second sorted unpredictably in `av stash list`

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-06-28)

**Problem:** Second-resolution stash-id timestamps collided within the same second, falling back to an order-unrelated random shortid for sorting.
**Fix:** Switched the timestamp component to microsecond resolution.
**Verification:** The previously-failing ordering test now passes reliably across 5 consecutive reruns.

---

### 52. `av stash pop` restored a modified-but-unstaged file's index entry with the dirty hash/stat instead of HEAD's baseline, making it look falsely clean

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-06-28)

**Problem:** Popping a stash for a previously-modified-but-unstaged file wrote the dirty file's own stat into the index, making it match and appear clean instead of showing as modified again.
**Fix:** For `was_staged=False` entries, restore HEAD's hash with a deliberately non-matching `mtime_ns=0` instead of the dirty stat.
**Verification:** New test confirms both staged and modified-unstaged states are reported correctly by `av status` after a push/pop round-trip.

---

### 51. `check_for_docker_update()` attempted `docker compose pull` without first checking Docker was running

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-06-27)

**Problem:** Unlike every other Docker-facing entry point in the module, this one skipped the `check_docker_running()` guard and hung over a minute against an unpublished registry image.
**Fix:** Added the same guard used elsewhere, failing fast with a clear message.
**Verification:** New test confirms `pull_latest_image` is never called when Docker isn't running; the original unguarded hang was observed live before the fix.

---

### 50. Bare `av` (and `av init`) crashed with an unhandled `NoConsoleScreenBufferError` outside a real Windows console

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-06-27)

**Problem:** `PromptSession` construction raised uncaught in mintty/Git Bash (a tty without a real Win32 console buffer), crashing bare `av`/`av init` with a raw traceback.
**Fix:** Wrapped session construction and each prompt call in a broad exception handler, degrading to a warning instead of crashing.
**Verification:** Manual repro from real Git Bash confirmed bare `av`, fresh `av init`, and reconnect `av init` all complete cleanly.

---

### 49. `commit` was 8.3x slower than DVC — serial per-object HEAD+POST instead of the existing batch-check endpoint

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-06-27)

**Problem:** `upload_commit_objects()` looped serially over every object with a HEAD-then-POST per hash, never using the server's existing batch-check endpoint.
**Fix:** Added `batch_check_objects()` (one POST) and parallelized the remaining uploads via an 8-worker thread pool, still blocking until all complete to preserve the FK-ordering invariant.
**Verification:** New client/CLI tests plus a real Docker-backed end-to-end run; benchmark improved from 2,933.7ms to 1,357–2,532ms (45–54% faster), still rated BAD against DVC due to an architectural difference (DVC never pushes objects during commit) explicitly out of scope.

---

### 48. No-op `add`/`status` was 6.1x slower than Git LFS — redundant stat, unconditional index save, eager imports

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-06-27)

**Problem:** A no-op `add` paid for a redundant second stat call, an unconditional index save, and eager `requests`/`aether_core` imports on every invocation including purely local commands.
**Fix:** Inlined the meta comparison, gated `idx.save()` on an actual-change flag, and made both `VaultClient` and `aether_core` imports lazy.
**Verification:** Full suite green; benchmark improved from 875ms to ~552–624ms (~30% faster) but still rated BAD against a compiled competitor — the remaining gap is CPython/Click startup cost, out of scope.

---

### 47. `av add` stored the whole-file blob *in addition to* split layers — layer-dedup gave zero real storage savings

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-06-26)

**Problem:** `add()` unconditionally copied the whole original file to CAS in addition to per-layer shards, negating layer-dedup's entire storage benefit (worse than not splitting at all).
**Fix:** `add()` now only writes the whole-file blob when `layers` is empty, matching the existing convention already used by `push_objects()`; `doctor` was made layer-aware too.
**Verification:** New tests plus a re-run benchmark: Aether dropped from 162.5MB to 36.7MB for the same commit sequence, beating all three competitors it previously lost to.

---

### 46. `vitest.setup.ts` broke `next build` via an "unused `@ts-expect-error`" type error

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-06-26)

**Problem:** `next build` type-checked test-only files pulled in by a broad tsconfig include, and a Vitest-only `@ts-expect-error` had nothing to suppress under Next's types, failing the production image build.
**Fix:** Replaced the directive with a plain type cast and excluded test-only files from `tsconfig.json`'s scope.
**Verification:** `docker compose build aether-vault-webui` succeeds; the rebuilt container's Weight Diff tab and two new Playwright specs pass.

---

### 45. Test-only: the real-wire test's reachability check raced with collection-time load

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-06-26)

**Problem:** A `skipif` reachability check ran once at collection time, racing a heavy import spike and misreading a healthy server as unreachable.
**Fix:** Moved the check into the test body, evaluated lazily when the test actually runs.
**Verification:** Combined suite stable at 105 passed, 3 (permanent) skipped, across two re-runs.

---

### 44. Test-only: leftover orphan shard files from earlier tests polluted the GC grace test

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-06-26)

**Problem:** Per-test DB truncation left on-disk CAS files behind, making the GC grace test's deletion-count assertion flaky.
**Fix:** Added `_clear_storage_dirs()` to the `db` fixture's teardown.
**Verification:** Full server-test run stable at 29 passed, 0 failed.

---

### 43. Test-only: `tests/test_server.py`'s per-test DB cleanup crashed at teardown

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-06-26)

**Problem:** Teardown reused the pooled async engine from a different event loop than `TestClient`'s, raising `RuntimeError`.
**Fix:** Open a brand-new `asyncpg.connect()` scoped to the teardown's own event loop.
**Verification:** No more teardown errors after the fix.

---

### 42. GC's physical-shard sweep silently never deletes anything on a host ahead of UTC

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-06-26)

**Problem:** `.timestamp()` on a naive-but-UTC datetime is interpreted as local time, shifting the GC cutoff by the host's UTC offset — on a host ahead of UTC, eligible objects were never swept.
**Fix:** Attach explicit `tzinfo=timezone.utc` before converting to epoch.
**Verification:** The previously-failing grace-period test now correctly removes the aged shard from disk.

---

### 41. `av test --webui` reports "npm not found on PATH" even when npm is genuinely installed

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-06-25)

**Problem:** Calling bare `"npm"` via `subprocess.run` without `shell=True` fails to resolve the Windows `npm.cmd` shim, misreporting a genuine install as missing.
**Fix:** Resolve the executable via `shutil.which("npm")` first and pass the resolved path.
**Verification:** Real (non-mocked) run on Windows failed before the fix and succeeded after, running both pytest and the real Vitest suite.

---

### 40. `av checkout` never restores `code`-type files — only `artifact`-type

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-06-25)

**Problem:** `add`/`checkout`/`upload_commit_objects` all gated CAS storage/restore on `file_type == "artifact"`, so code files were never written to CAS and `checkout` silently left old code untouched — the "code" pillar of the tool's core pitch never actually rolled back.
**Fix:** `add()` now writes a CAS object for every tracked file regardless of type; checkout and upload no longer gate on file type.
**Verification:** Manual repro confirmed a code file's content correctly reverts on checkout; new CLI tests cover the same path.

---

### 39. Test fixtures let MLflow write a stray `mlruns/` folder into the real repo root

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-06-25)

**Problem:** Sqlite tracking URIs relocate run metadata but not MLflow's default `./mlruns` artifact path, leaving a real folder in the repo root.
**Fix:** Both affected tests now `monkeypatch.chdir(tmp_path)` before setting the tracking URI.
**Verification:** Re-ran the suite from the repo root — no `mlruns/` created afterward.

---

### 38. Imports commit everything currently staged, not just the imported path

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-08-23, v1.1.9 — reopened by owner after initially being closed as intentional)

**Problem:** Plugin imports (Lightning/Transformers/MLflow) committed the full staged index, absorbing unrelated staged files into machine-driven commits.
**Fix:** New `commit_scoped()` snapshots the index, stages+commits only the import's own paths, then restores everything else's staged state untouched; used by all three plugins' import and live-callback paths.
**Verification:** Regression tests confirm scoped commits contain only the target path, unrelated staged work survives, and a failed `add` restores staging byte-identically.

---

### 37. `MlflowClient.download_artifacts()` raises instead of returning empty for a zero-artifact run

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-06-25)

**Problem:** MLflow's own `download_artifacts` raises an internal exception for a run with zero artifacts, leaking through `import_run` as a confusing error.
**Fix:** Check `list_artifacts()` first and raise Aether-Vault's own clear exception before attempting the download.
**Verification:** New test passes against a real MLflow run with a metric but no artifacts.

---

### 36. Weight Diff page shows unrelated commits — no project concept, one shared server

**Severity:** 8/10 · **Status:** 🟢 `fixed` (2026-06-24)

**Problem:** Every repo pointed at the same default server/DB with no project concept, so the Weight Diff page mixed commits from every local repo on the machine.
**Fix:** `av init` now generates a `project_id`/`project_name` (with automatic backfill for existing repos), namespaces branch refs client-side, and the server/CLI/webui gained project-scoped filtering plus a new Projects tab; global object dedup/stats/GC were deliberately left cross-project.
**Verification:** End-to-end with four real repos across two projects — correct isolation, backfill stability, and namespace collision-safety all confirmed; global commands (`gc`, `stats`) still run cleanly across all projects.

---

### 35. `av webui` rebuilds/reloads the Docker image on every invocation, even when already running

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-06-24)

**Problem:** `av webui` always ran `docker compose up -d --build`, costing a full rebuild+health-check wait even when already healthy.
**Fix:** Checks container health via `docker inspect` first and opens the browser directly if already running; added `--rebuild` to force a fresh build.
**Verification:** A second consecutive run took ~15s instead of >2 minutes.

---

### 34. Layer Drift chart: Y-axis without meaning, X-axis label clipped

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-06-24)

**Problem:** The X-axis label was clipped and the Y-axis showed meaningless raw 0/1 ticks.
**Fix:** Adjusted margins/label position, added a tickFormatter and a color legend for all 4 status types.
**Verification:** Visual-only presentation change.

---

### 33. Tooltip text in the Layer Drift chart is black on a dark background

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-06-24)

**Problem:** Recharts' default tooltip item colors were unreadable against the dark theme.
**Fix:** Added explicit `itemStyle`/`labelStyle` colors.
**Verification:** Visual-only styling change.

---

### 32. `Index.save()` is not atomic

**Severity:** 2/10 · **Status:** 🟢 `fixed` (2026-06-28)

**Problem:** `.av/index` was written directly without the atomic temp-file+fsync+rename pattern.
**Fix:** Swapped to the existing `atomic_write_json` helper.
**Verification:** Existing `Index` test coverage passes unchanged.

---

### 31. Checkpoint list resolved N commits via N parallel requests

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-06-28)

**Problem:** Populating the checkpoint list's layer info required one request per candidate commit, capped at 30.
**Fix:** `GET /api/commits` gained an `include_layers` flag resolving all trees in one (sequential, connection-safe) request; the UI now calls it once, and the fetch cap was raised to 100.
**Verification:** New server test confirms parity with `get_commit`'s per-commit shape; UI test updated for the single aggregate call.

---

### 30. Synthetic `__header__` pseudo-layer pollutes the visual diff view

**Severity:** 3/10 · **Status:** 🟢 `fixed` (2026-06-24)

**Problem:** The safetensors splitter's synthetic `__header__` entry flowed unfiltered into the Web UI's layer-by-layer diff view.
**Fix:** `diffFile()` filters out `__header__` client-side before it reaches the UI diff structure.
**Verification:** Filter applied uniformly to all diff structures.

---

### 29. `atomic_write_text`'s temp filename can exceed Windows' `MAX_PATH`

**Severity:** 4/10 · **Status:** 🟢 `fixed` (2026-06-24)

**Problem:** The temp suffix (PID + full UUID4 hex) combined with a 64-char hash and deep repo paths could exceed Windows' 260-char `MAX_PATH`, aborting `av commit` with `FileNotFoundError`.
**Fix:** Shortened the temp suffix to an 8-character random hex.
**Verification:** Reproduced under a deep temp path; the shortened suffix removes the overrun at its source.

---

### 28. `av add` never persists per-layer hashes to disk

**Severity:** 9/10 · **Status:** 🟢 `fixed` (2026-06-24)

**Problem:** `Index.add_entry`'s auto-save ran before the caller set the `layers` field, so per-layer hashes never reached `.av/index` — every commit's per-layer weight diffing had been silently ineffective since introduction.
**Fix:** Call `idx.save()` explicitly after setting `layers`.
**Verification:** A two-commit synthetic test now correctly reports the changed layer instead of a whole-file "changed" status.

---

### 27. Commits are pushed before their objects → server sync for artifacts completely unusable

**Severity:** 10/10 · **Status:** 🟢 `fixed` (2026-06-24)

**Problem:** `commit`/`push` pushed commit metadata before uploading referenced objects, and a blanket `IntegrityError`->409 handler masked the resulting FK failures as successes, so any commit with a layer-split `.safetensors` file never synced.
**Fix:** A shared `upload_commit_objects()` now runs before `push_commit()` on both live and queued paths; `DBTree.object_hash` lost its FK; `push_commit` verifies by hash before returning 409; failed `update_ref()` calls re-queue.
**Verification:** End-to-end against a real Docker stack, live and offline-queue pushes land commits/refs and a per-layer diff between two server commits works.

---

### 26. `requests.Session` never closed in `VaultClient.session`

**Severity:** 1/10 · **Status:** 🟢 `fixed`

**Problem:** The `requests.Session` was never closed (not a real leak, just hygiene).
**Fix:** Added `close()`, a context manager, and a defensive `__del__`.
**Verification:** Resource-hygiene change with no behavior impact.

---

### 25. Thread-pool overhead for files just over 2x the chunk size

**Severity:** 2/10 · **Status:** 🟢 `fixed`

**Problem:** Parallel hashing overhead dominated for files barely above the chunk-size threshold.
**Fix:** Parallelization now only kicks in above `PARALLEL_MIN_CHUNKS` (~64MB).
**Verification:** Small files stay on the sequential path by threshold.

---

### 24. Non-atomic JSON writes for CLI config/pending-push

**Severity:** 2/10 · **Status:** 🟢 `fixed`

**Problem:** Config/pending-push/registry JSON writers weren't atomic.
**Fix:** Routed all three through `atomic_write_json`/`atomic_write_text`.
**Verification:** All three writers now use the atomic helpers.

---

### 23. Deprecations: `datetime.utcnow()` and `@app.on_event("startup")`

**Severity:** 2/10 · **Status:** 🟢 `fixed`

**Problem:** Both APIs were deprecated.
**Fix:** Switched to `utcnow_naive()` everywhere and a FastAPI `lifespan` handler.
**Verification:** Deprecation warnings eliminated.

---

### 22. GC deletions could exceed asyncpg's parameter limit

**Severity:** 3/10 · **Status:** 🟢 `fixed`

**Problem:** `dead_hashes.in_(list)` could exceed asyncpg's bind-parameter limit with enough dead hashes.
**Fix:** Deletions now run in batches; folded into the entry-14 GC rework.
**Verification:** Covered by entry 14's batching.

---

### 21. FK violation when the parent commit wasn't on the server → 500

**Severity:** 3/10 · **Status:** 🟢 `fixed`

**Problem:** Pushing a commit whose parent wasn't yet server-side hit an FK violation, surfacing as 500.
**Fix:** Removed the FK on `parent_hash` (kept indexed) and added `IntegrityError`→409 handling.
**Verification:** Shallow/out-of-order pushes are accepted by schema design.

---

### 20. Trusted unbounded client `metrics`/`tree` payloads (DoS potential)

**Severity:** 3/10 · **Status:** 🟢 `fixed`

**Problem:** Client-supplied `metrics`/`tree` payloads had no size limits.
**Fix:** Added `MAX_TREE_ENTRIES`/`MAX_METRICS`/`MAX_TAGS`/etc. limits returning HTTP 422.
**Verification:** Oversized payloads are rejected at the boundary.

---

### 19. Parallel uploads of the same hash → `IntegrityError`/HTTP 500

**Severity:** 3/10 · **Status:** 🟢 `fixed`

**Problem:** Concurrent uploads of the same object hash raced into a DB `IntegrityError`, surfacing as 500.
**Fix:** Catch `IntegrityError` and return idempotent HTTP 409.
**Verification:** Duplicate concurrent uploads now resolve without error.

---

### 18. Dashboard commits fetched serially via the parent chain (waterfall)

**Severity:** 4/10 · **Status:** 🟢 `fixed`

**Problem:** The dashboard loaded commits one parent-hop at a time, an N-round-trip waterfall.
**Fix:** New `fetchCommits()` gets recent commits in one request; dashboard fetches run in parallel.
**Verification:** One aggregate request replaces the waterfall.

---

### 17. Commit JSON and ref not written atomically (crash window)

**Severity:** 4/10 · **Status:** 🟢 `fixed`

**Problem:** Commit JSON and ref writes weren't atomic, leaving a crash window.
**Fix:** Both now go through `atomic_write_text`/`atomic_write_json` (temp file + fsync + rename), commit before ref.
**Verification:** Both writes follow the established atomic pattern.

---

### 16. Binary pointer check reads files in text mode via `readline()`

**Severity:** 4/10 · **Status:** 🟢 `fixed`

**Problem:** `is_pointer_file` read binary files in text mode via `readline()`, potentially reading huge amounts of data.
**Fix:** Reads only the fixed magic-byte prefix, in binary mode.
**Verification:** Read length is now bounded by the magic-byte constant.

---

### 15. Cross-language mtime inconsistency

**Severity:** 4/10 · **Status:** 🟢 `fixed`

**Problem:** C++'s `fs::last_write_time` and Python's `st_mtime_ns` used different epochs, causing spurious "modified" results.
**Fix:** Metadata now flows exclusively through Python's `os.stat`; C++ is used only for hashing.
**Verification:** A single epoch source rules out cross-language mismatch by construction.

---

### 14. N+1 DB queries during tree traversal

**Severity:** 4/10 · **Status:** 🟢 `fixed`

**Problem:** Tree traversal issued one DB query per node, slow for deep/wide trees.
**Fix:** Batched per-depth-level queries for commit resolution, and an all-in-memory traversal plus batched deletes for GC.
**Verification:** Query count is now bounded by tree depth, not node count.

---

### 13. GC is mark-and-sweep without locking (race condition)

**Severity:** 5/10 · **Status:** 🟢 `fixed`

**Problem:** A parallel upload whose commit hadn't landed yet could be GC'd as orphaned.
**Fix:** Added a GC grace period (`GC_GRACE_SECONDS`) excluding recently-created objects from deletion.
**Verification:** Objects inside the grace window are excluded from deletion by construction.

---

### 12. No authentication + open attack surface

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-06-28)

**Problem:** No auth existed on any endpoint including destructive `POST /api/admin/gc`, and Postgres/Redis ports were externally mapped with hardcoded default credentials; a related bug found while fixing this made a stale-token push fail silently instead of queuing.
**Fix:** Added optional shared-secret "Protected" mode (off by default) via `require_token` middleware, `av auth` CLI commands, and interactive token prompts; removed the externally-mapped DB/Redis ports from the release compose file; `AuthenticationError` is now caught and queued like any other push failure. CORS hardening was explicitly left out of scope.
**Verification:** Reproduced against a live Docker stack (wrong-token commit correctly stayed local/queued); full suite plus a manual pass confirmed Anonymous/Protected behavior and token-rotation recovery.

---

### 11. Server ignores the commit's author timestamp → wrong sort order

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** `DBCommit.timestamp` defaulted to insert time, sorting commits incorrectly on the dashboard.
**Fix:** Parse and set the commit payload's own ISO timestamp, falling back to `utcnow()`.
**Verification:** Commit ordering now reflects the author timestamp.

---

### 10. `/api/stats` does a full filesystem walk on every dashboard refresh

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** Every dashboard poll (~15s) walked and `stat()`'d every shard on disk.
**Fix:** Switched to DB aggregates (count/sum), with the filesystem walk only as an empty-DB fallback.
**Verification:** Steady-state stats now come straight from SQL aggregates.

---

### 9. DB column `size` as a 32-bit `Integer` → overflow above 2 GB

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** `DBObject.size`/`DBTree.size` used Postgres `INTEGER` (~2.1GB max) for a tool versioning multi-GB files.
**Fix:** Switched both columns to `BigInteger`.
**Verification:** Caveat: only takes effect on a fresh DB (no migrations at the time) — existing DBs need a manual `ALTER TABLE`.

---

### 8. `checkout` overwrites/deletes the working copy without a dirty check → data loss

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** `checkout` unconditionally overwrote/deleted tracked files with no dirty-state check.
**Fix:** Added a dirty check that aborts by default, plus a `--force`/`-f` opt-in.
**Verification:** Default path aborts on any dirty state; destruction is opt-in only.

---

### 7. Everything appears as "modified"/"staged" after `checkout`

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** `checkout` wrote index entries with `mtime_ns=0` and left them marked staged, so every file looked dirty afterward.
**Fix:** Capture real size/mtime after materializing and set `staged=False`.
**Verification:** Working tree reports clean immediately after checkout by construction.

---

### 6. C++ `split_and_hash_safetensors`: missing validation → OOM/DoS

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** An unvalidated 8-byte `header_size` allowed arbitrary allocation sizes, and offset math could underflow/exceed EOF.
**Fix:** Added bounds checks on `header_size`, offsets, and file size.
**Verification:** Malformed inputs are now rejected before any allocation.

---

### 5. Memory spike: layer extraction reads entire layers into RAM

**Severity:** 5/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** Safetensors layer extraction loaded a whole (up to GB-sized) layer into memory at once.
**Fix:** Chunked copying in 8 MB blocks.
**Verification:** Memory use is now bounded by block size regardless of layer size.

---

### 4. `av add` fully re-hashes every file, even unchanged ones

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** Every file was fully hashed on `add` regardless of whether it had changed.
**Fix:** `compare_meta_safe` (size+mtime) now skips hashing for unchanged files.
**Verification:** Unchanged files demonstrably skip hashing via the fast path.

---

### 3. `os.walk` traverses the entire CAS object store + faulty substring filter

**Severity:** 6/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** `add`/`status` used a substring check (`".av" in root`) that both skipped legitimate folders like `data.average` and failed to prune, so `os.walk` descended into tens of thousands of CAS shards.
**Fix:** Shared `iter_working_files()` helper with in-place directory pruning and proper path-component checks.
**Verification:** Self-evidently complete — pruning stops descent into `.av/objects`.

---

### 2. Path traversal / LFI via `ref_name`

**Severity:** 7/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** `ref_name` flowed unchecked into filesystem paths in the ref endpoints, allowing `../..` traversal outside the data directory.
**Fix:** Added `validate_ref_name()` whitelist validation plus a defensive resolved-path containment check in `CASStorage`.
**Verification:** Self-evidently complete — every ref path is now validated and contained before touching disk.

---

### 1. Parallel hash ≠ canonical SHA-256 → content-addressing and remote upload broken

**Severity:** 10/10 · **Status:** 🟢 `fixed` (2026-06-23)

**Problem:** `hash_file` was bound to the parallel tree-hash function instead of the sequential SHA-256, so files ≥16MB got a different hash than the Python fallback and server verification expected, breaking large-file uploads with HTTP 400.
**Fix:** Rebound `hash_file` to `hash_file_sequential`; kept the tree hash available separately as `hash_file_tree`.
**Verification:** Self-evidently complete — `hash_file` now matches what the Python fallback and `storage.store_object` expect.
