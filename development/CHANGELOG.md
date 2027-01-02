# Changelog

Notable changes per release, newest first. Problems found along the way are logged in [Probleme.md](Probleme.md).

## v1.17.0 — 2027-01-02 · Phase 88
One architecture for every feature, one client and output layer, and a garbage collection fix.

### Added
- **Scaffolds and a page for new features.** `scripts/new_area.py` and `new_operation.py` make the files with a first
  failing test, and `docs/development/add-a-feature.md` builds one from start to end; a test runs its commands.
- **Checks that keep it tidy.** CI fails on a break of the architecture, on a copied function, and when AV Lite leaves
  its limits against 1.16.0 (wheel size, required packages, commands, start time).

### Changed
- **A base package `av_core`.** The object codec, canonical bytes, signing, path and ref rules, public-address rules and the
  audit chain moved out of the command-line and server packages; every 1.16 import path still works.
- **The vault moved into `av_engine`.** Index, object store, staging, commit, restore, offline queue, sync, the registry
  client and sign-ins left the command-line package; `core.py` keeps the command frame, and old import paths still work.
- **One way to talk to the registry.** Commands build their client, check that the registry answers and turn a refusal
  into an exit code through `av_engine.remote`. Every request now has a time limit, and a listing with a rejected
  token says so instead of coming back empty.
- **`av aero` reports an unreadable input file as `validation`**, like the other research heads.
- **One way to answer.** Commands print their JSON envelope through `output.finish`, and sizes read the same everywhere
  (1 KB = 1024 bytes), also in `av stats` and `av migrate`.
- **Large repositories are faster.** With 100,000 files, `av checkout` of another branch takes about 10 s instead of
  6 minutes because it writes only the files that differ, and `av status` takes 0.75 s instead of 1.1 s.
- **Engine and Driver share one C++ header for Windows text** (`src/common/`); the Driver's source package carries it.
- **AV Driver mounts start up to 0.1 s sooner:** a starting runtime is checked every 10 ms instead of every 100 ms.
- **`aether-vault` can carry features AV Lite does not install.** An area declares which wheel it ships in, and AV Lite
  answers `edition_required` for its command and SDK methods; everything 1.16 had in AV Lite stays there.
- **Features live in areas** (`python/av_areas/`), one per feature: a command and the SDK
  run the same operation (the AV Driver's included), and the command table comes from a generated registry.
- **`Repo.run_start` and `run_finish` do what `av run` does:** a scoring run needs an environment and a code revision,
  the environment snapshot is linked, and finishing writes the handoff.
- **`Repo.quant_metrics(record=True)` writes the same report file as `av quant metrics`.**
- **The SDK's refusals carry the command's message** (with the HTTP status) in evaluation, budget, review and the
  agent methods, and an exhausted budget names the stopped runs.
- **A plan or lessons file that is not JSON is refused as `validation`** instead of ending in a traceback.
- **The SDK's calls do what the commands do:** they take the repository lock, honour `AV_COMMIT_UPLOAD`, go into the
  action log and raise typed errors; `push()` also syncs a cloud remote, and `fetch()` needs a remote and refuses
  paths outside the repository.
- **Every SDK call that changes a repository made by a newer `av` raises `format_unsupported`,** not only the vault's.
- **Small differences after the move:** an error from deep inside a command names that command in the JSON envelope
  instead of `cli`, and `av import-*` without its framework exits 15 (`validation`).
- **AV Lite starts `av --help` about 30% faster than 1.16** because listing the commands imports none of them. Its wheel
  is about 9% larger than 1.16's and ships its Python files without comments, with every line where it was.

### Fixed
- **The registry serves its routes as fast as before the split.** Each part's routes sit on the application itself, because a
  layer per part cost `/api/refs` a fifth of its throughput.
- **The registry's garbage collection no longer deletes objects that records name.** Suites, plans, lessons, policy packs,
  improver and tool manifests, change sets, action logs, handoffs and environment snapshots survive `av gc`.
- **The C++ decompressor refuses what zlib refuses:** a window above 32 KB and incomplete Huffman codes.
- **A rejected access token exits 12 (`auth_failed`)** also when nothing else had loaded the client module.
- **`Repo.push()` raises `AuthFailedError`** instead of an internal error when the registry refuses the sign-in.
- **`av math sympy --file` with an empty file** is refused instead of ending in a traceback.
- **`av env replay` refuses a snapshot whose pins are not plain package versions**, so a pin can no longer pass an
  option to pip or add a line to the Dockerfile.
- **Comparing a first commit of many files** took quadratic time (32 s for 100,000 files, now under 2 s).
- **Windows: a command right after another one could skip the daemon** while its state file was being replaced.

## v1.16.0 — 2026-12-30 · Phase 87
AV Driver 1.1.0, migration from other tools with history and a signed certificate, a Plugin Store and new integrations.

### Added
- **AV Driver 1.1.0.** A memory-mapped mount index, a compiled core with Python as fallback and checker, direct reads, checksum lists on by default, `av fs commit --into` and a two-segment cache.
- **Migration.** `av migrate PATH` reads another tool's project, shows a plan and moves its history, runs and models, resumably and with every file checked; the source is only read. All of it is in AV Lite.
- **Sources.** Git, Git LFS, git-annex, DVC, lakeFS, experiment trackers, Hugging Face, registries, buckets, table formats, labelling tools, model apps and cloud ML platforms; each has a guide, says how it was tested and warns about versions it does not know.
- **Proof.** A second, independent check and a Migration Integrity Certificate, signed and checkable without Aether-Vault, plus offline packages and a secret and personal-data scan.
- **The smoother move.** One plan for a whole project, a scan of the computer, Git LFS, DVC and MLflow storing in AV, setup changes as a patch and existing sign-ins.
- **Out again.** Export to folders, Git, DVC, buckets, Hugging Face, MLflow and registries, incremental and two-way sync, and a cutover check.
- **Plugin Store and SDK.** A signed index, `av plugin`, the Apache-2.0 `aether-vault-plugin-sdk` and a submission workflow; installed source plugins run in their own process, in any language, and their dependencies are checked for known faults every week.
- **Framework and workflow plugins (AV Main).** Keras, JAX, Accelerate, PEFT, TRL, scikit-learn, XGBoost, LightGBM, Jupyter, Airflow, Prefect, Dagster, Ray Train and tracker links, plus a GitHub Action and a GitLab template.
- **Driver sources.** `hf://`, `lakefs://`, `oci://` and `ollama://` mount as folders without migrating.
- **Organisation migration and governance (AV Main).** Batches, approvals, workers, suggested roles, rules, regions, named approvers for sensitive projects, project order by dependency, dry runs, savings reports and a legal hold that no delete path gets past. Each job runs in its own process, and a worker needs AV Main.
- **Desktop and website.** A Migrate screen and a Plugin Store screen; new Migrate and Plugin Store pages and a rebuilt Integrations page.

### Changed
- **CI runs its long jobs in parts.** Small jobs are combined, pure text changes skip the heavy ones and image layers are cached in the registry; the goal of 30 minutes was not reached.
- **Lite depends on `aether-vault-plugin-sdk`,** and the engine image now ships `git` and `git-lfs` for the migration worker.

### Fixed
- **A commit right after closing a file works on Linux** (after the 1.16.0 packages). Commit and refresh wait a moment for the close to arrive instead of refusing.
- **Security updates and two small faults** (after the 1.16.0 packages). Every lock file is on patched versions and scanned in CI; the source now needs Python 3.11 or newer. A git that ended early is reported, crash cleanup on Windows retries and the weekly mutation check measures reliably.
- **The migration benchmark runs against a 1.15 base.** It took the older `av migrate` group for migration and failed the benchmark capture the release needs.
- **A folder named `av_cli` in a project can no longer be run by AV.** Background processes started there, since the daemon arrived in 1.5, no longer import from the current folder.
- **Secrets no longer stay behind.** A paused migration deletes the downloaded originals of files with secrets.
- **The file watcher no longer misses a file written just before `av status`.**
- **A Git LFS or DVC project can get a "complete" certificate,** and the certificate uses the meaning check.
- **Imports no longer fail on bare dates, long lakeFS histories or files that can only be referenced.**

- **A neighbour on Windows is no longer dropped once a minute.** Checking for a public network made it wait too long.
- **Peer sharing lets every paired computer in.** Only one of several got through. With two or more paired under 1.0.0, run `av driver peer revoke` on each and pair again.
- **Windows filter driver follows no link.** It opens only the very file the runtime offered; unreleased, as before.
## v1.15.0 — 2026-12-27 · Phase 86
AV Driver 1.0.0, an optional layer that shows any version as a folder, with on-demand verified reads, a shared cache and GPU loading.

### Added
- **AV Driver.** Own package `aether-vault-driver`, installed with `pip install aether-vault` (inactive until enabled) or as `aether-vault-lite[driver]`; guide in `docs/driver/`.
- **Mounts.** `av fs mount` on Windows (Dokany, ProjFS), Linux (FUSE) and macOS (preview), with overlays committed through the normal commit writer, write-back, data folders, difference and all-version folders.
- **Compiled read path.** Mount reads of verified bytes no longer run Python, which doubled 64 KiB reads through Dokany (about 940 to 1,850 MB/s here); the Driver wheel is now built per platform.
- **FUSE passthrough.** With `CAP_SYS_ADMIN` the kernel reads whole cached files itself (`fs.passthrough`, chart value `node.passthrough`); 1,900 to 14,000 MB/s with the cache on tmpfs.
- **Faster data paths.** Verified cache, one scheduler, 1 MiB block checksums for large files, GGUF tensor layers and index, CPU tuning and CUDA/HIP loading with in-place version switching.
- **Containers and Kubernetes.** `av driver container run`, a CSI driver and per-pod workload credentials on the registry (migrations 0026-0027).
- **Sharing.** Paired computers and a group cache (`fabric`), both off by default, and an optional GPL-2.0 Linux kernel module.
- **Long reads and hints.** Windows mounts tell Dokany that a slow read is still alive, and the sequential training hint no longer slows a large file down.
- **Large trees mount faster.** 100,000 files mount in about 1.1 s instead of 1.7 s.
- **Quiet mode.** `av quiet` keeps background work out of the way during games, presentations and battery use.
- **Desktop.** A Driver screen, a quiet switch and options to stop an idle local registry; the website has an AV Driver page.
- **Ranges of compressed objects.** Objects are written as one zstd frame per 4 MiB block, so a range is read without decoding what lies before it, locally and as a `206` from the registry; av 1.14 still reads them.
- **Formal specifications** for the Driver's decision rules, compared with the Python by generated cases.

### Changed
- **Website**: AV Lite, AV Main, AV Driver and Integrations each have a page of their own, pricing is rebuilt in the same style, and installing is offered in one place instead of under the headline.
- **One install, three packages.** `aether-vault` now depends on `aether-vault-driver`; `av update` upgrades all of them together.
- **Committing to the checked-out branch** from a tree change is allowed when the working folder is clean.
- **Registry export** takes the checksum lists of large files along, so a restored registry keeps serving ranges.
- **`/api/health`** reports `driver` features and `others_idle_seconds`.
- **Workload token exchanges are rate limited** per client (300 a minute, `AV_WORKLOAD_TOKEN_LIMIT`), since the route takes no credential.
- **Website:** AV Driver has its own section on the home page and a rebuilt page; the Products menu lines up again.

### Fixed
- **Security: project roles stay inside their project.** A role on one project could be used on routes about the whole workspace, and on another project's records; update a shared registry that uses project roles.
- **Cluster logins:** one tenant's issuer can no longer disturb the key lookup of another's.

## v1.14.0 — 2026-12-19 · Phase 85
AV Lite, a local-first edition on the same engine and repository format, plus native commit, clone, pull and fetch.

### Added
- **Vault-first app.** One sidebar and search across every screen of the web UI and desktop app, with new Vaults, Models & Checkpoints and Lineage screens. Old links keep working.
- **Auto-update for everything.** `av update --enable-auto-update` keeps `av`, a running local engine (after a database dump) and the desktop app current in the background.
- **Benchmark reports in the app.** Metrics & Benchmarks opens the file `av benchmark --save-json` writes and marks what got worse against an earlier one.
- **A menu on phones.** Below 760px the website's links fold behind a button instead of disappearing.
- **Stash, undo, clone, runs, promotion and reviews in the app.** The common commands have screens of their own instead of only generic forms, and repair shows a dry run first.
- **The Git habits participants reached for.** `av switch`, `av checkout -b`, `av commit -a`, `av push origin`, `av restore FILE` without `--source`, `av stash -u`, and `av config --author`.
- **Conflict markers on request.** `av merge --markers` writes both versions into conflicting text files with a three-way line merge; a conflicting merge without it still changes nothing.
- **Native `av push`.** Queued commits are sent by the launcher without starting Python; any answer other than success hands over to Python.
- **AV Lite.** `pip install aether-vault-lite` installs local versioning and a remote client with no server, account or background service; `pip install aether-vault` adds AV Main. `av edition --set lite|main|auto`, `av capabilities` and `av upgrade check/apply` move between them without converting anything.
- **Local integrity and housekeeping.** `av fsck` and `av gc --local`.
- **Merge conflicts can be resolved** with `av merge --resolve PATH --ours|--theirs`, `--continue` and `--abort`.
- **Artifact comparison in `av diff`.** `av diff [[A] B] [-- PATHS]` shows per-tensor changes, reused chunks and stored bytes.
- **Resumable, verified transfers.** Downloads continue from a `.part` file, and pulled commits are checked against their hashes (migration 0025).
- **Native commit, clone, pull and fetch.** The launcher does the ordinary case in C++ with the OS TLS library and hands anything else to Python; `AV_NO_NATIVE_NET=1` turns it off.
- **Commit journal.** A commit is durable after one fsync instead of three or four.
- **Lite desktop workflow and website.** A Repository screen covers the local workflow, and the website has an AV Lite page and three install options.
- **`av restore --force`** (and `force=True` in the SDK, a checkbox in the desktop app).
- **Native `status` without a daemon** (AV Lite, or the daemon turned off): about 30 ms for 1,000 files instead of 130 ms.
- **`av diff --working`** compares your files as they are now with the last commit, added or not.
- **`av benchmark --lite`** measures AV Lite's footprint, speed and memory against budgets in `benchmarks/lite_budgets.json`.
- **SDK.** `Repo` gained init, restore, checkout, branches, verify, local GC and compare.

### Changed
- **A calmer top bar and homepage.** The connection is a dot that opens to the address; the homepage merges two card sections, drops two repeated features and replaces the license figure.
- **The app starts on Overview** in AV Lite too, and success, warning and error are green, amber and red again.
- **Merge and pull keep unrelated edits.** Only a staged change, or an edit to a file the merge changes, is in the way.
- **Stash keeps deletions**, and `av rm --cached` refuses to drop an added version that the file no longer holds.
- **The website address is GitHub Pages** until a domain is bought.
- **A roomier homepage** with screens of the real desktop app, one terminal window style with highlighting and copy buttons, and small hover, press and reveal effects; reduced-motion settings turn the movement off.
- **The web and desktop app look like the website:** black, white and orange, the same fonts and buttons, and tidier Repository and Commands screens.
- **A new logo** replaces the old one on the website, docs, app, installers and README, with its wordmark and exact colours.
- **The slogan sits under the website's wordmark**, and a banner for the repository's social preview is in `development/brand/`.
- **Shorter AV Lite page.** Its questions are in the main FAQ and installing is left to the homepage; the navigation says Home instead of the unclickable Products label and AV Main, and no homepage card grid ends in empty boxes.
- **Two packages.** Upgrading from 1.13 or older needs `pip uninstall -y aether-vault` first; if the install is already broken, `pip install --force-reinstall --no-deps aether-vault-lite` repairs it.
- **No token over plain http** to another machine unless the remote is set with `--allow-insecure-auth`.
- **Exit codes** 25 `format_unsupported`, 26 `integrity_failed`, 27 `edition_required`.
- **Benchmark gate** compares base and candidate on the same runner instead of a stored baseline from another one.

### Fixed
- **Safer auto-update.** One updater at a time, no upgrade over an editable checkout, a time limit on pip, and a failed engine update puts the old engine back. The desktop app now writes `config.json` in one step.
- **Storage claims corrected.** The website, the first-repository page and `av diff` no longer say GGUF files are split into tensors; they are stored whole.
- **The desktop app can update itself:** releases had switched the updater files off.
- **Creating a repository from the app** failed in AV Main, because `av init` in JSON mode needs `--mode` and `--no-repl` too.
- **The header follows the current vault** after creating, cloning, switching or changing branch, without a reload.
- **The website never pairs a new page with an old stylesheet**, which showed the menu button as a white box.
- **A click on the background closes the app's search window.**
- **The changelog page fits a phone** instead of scrolling sideways.
- **Native commits are in the action log** again, and `.av/config`, which can hold the registry token, is readable by its owner only.
- **The layer drift chart** no longer cuts off its "unchanged" label.
- **A new logo shows up at once:** icon addresses carry its fingerprint, so browsers drop their saved copy.
- **A resumed `av test --lowmem`** no longer writes partial test counts into the READMEs.
- **The app ships its fonts** instead of asking Google for them, which its own content security policy blocked.
- **Faster cold start:** `av` no longer imports modules most commands never use, and a multi-file `add` needs neither `logging` nor `concurrent.futures`.
- **`av init` no longer crashes** when the terminal claims to be interactive but has no console to draw a prompt on.
- **Three more ways to lose uncommitted text are closed**: `merge`/`pull` no longer replace untracked files, `rm` needs `--force` for content in no commit, and `stash` keeps edits made after `add` (`status` now lists such a file as staged and modified).
- **A conflicting merge keeps your edits**: `--resolve`/`--continue`/`--abort` need `--force` to overwrite text in no commit, `av add` resolves a file by hand, `status` shows the merge and `stash` waits for it.
- **A version that was added and then edited again** survives `stash pop` and `rm`; `commit` and `checkout` wait for an open merge.
- **`stash pop` no longer replaces a file changed since the stash** without `--force`.
- **A touched or copied file** (`touch`, `cp -r`) no longer reads as modified; a same-size file is compared by content once.
- **A file and a folder trading places** no longer leaves a half-switched tree; blockers are named before anything changes.
- **A repository from someone else** could write outside its folder (journal, linked `.part`) or run a planted `pip.py`; all three are closed.
- **`av stash pop` / `apply` no longer overwrite uncommitted changes** without `--force`.
- **`av restore` no longer overwrites uncommitted changes**; content that is in no commit needs `--force`.
- **Clearer first use**: `av clone` refuses folders and, in AV Lite, needs `--remote-url`; `diff` names the commits; `log` shows metric values; `show` lists files; new staged files read `staged:`.
- **Website**: the Docker Hub pull command named a repository that does not exist, and the example used `--metrics`.
- **The secret scan no longer fails every pull request** over a made-up storage stand-in key committed on an unmerged branch.
- **The HA drill no longer fails when its request burst crosses a minute boundary** and so gets two rate-limit budgets.
- **The live Kubernetes sandbox job waits for cluster DNS** before it runs, so the networked pod no longer fails at random.
- **A web UI test no longer fails at random** when the shell's health check answered after the test DOM was gone.
- **`av status` lists files in a stable order**; untracked files changed order between runs.
- **Large safetensors files stage about 20% faster**; the whole-file hash runs beside the per-layer work.
- **`av diff REF` ignored the reference**; it now compares REF with its parent.
- **The Windows launcher dropped quotes** from arguments it handed to Python.
- **A rejected token no longer crashes `av tag`**; the tag stays queued.

## v1.13.0 — 2026-12-19 · Phase 84
Hardening close-out: the 14 code-scanning alerts, object compression, live SAML/SCIM and Kubernetes tests, and the Phase 83 leftovers.

### Added
- **Object compression, optional and off by default.** Zstd with byte grouping (about 1.4x on bf16 weights, nothing on random data) for objects of 1 MiB or more; ids, commits and dedup are unchanged. Turn it on with `av config --compression on`, `--compress` on `init`, `clone`, `commit`, `push`, `pull`, `fetch`, `checkout`, `merge` and `watch`, or `AV_COMPRESS=1`; `av gc --compress/--decompress` converts a repo.
- **Compressed transfers and registry storage.** A compressing client uploads and downloads the `avz1` form; `AV_SERVER_COMPRESS=1` also stores it compressed on the registry's disk.
- **Live tests against real systems.** Keycloak SAML (login, replay, tamper, RelayState, logout), SCIM 2.0 over a real server process, and a `network: none` sandbox pod on kind + Calico (`sandbox-k8s-live`).
- **IdP-initiated SAML single logout.** A LogoutRequest signed by the provider ends its user's sessions without a credential; signature, destination, age and replay are all checked.
- **A formal spec and fuzz targets for path safety** (`PathSafe.lean`, `tree_validate`, `read_object`, `objcodec_decode`).
- **Branch hygiene.** PR branches are deleted after merge; `master` requires a PR, checks and linear history for administrators too.

### Changed
- **Faster `init` and fetch.** `rich` loads only when something draws with it and the `init` banner appears only in a terminal, which makes `init` about 20 ms faster; a download is now hashed while the next block arrives.
- **Daemon journal without `fsync`.** It only guards against the daemon process dying, so a commit through the daemon forces four files to disk instead of five.
- **SSO redirects come from fixed data.** The web UI route is picked from a table, the device verify link from the stored record, the mail template from a listed set, and failed object moves report fixed reasons instead of exception text.
- **Supply chain.** `cryptography>=49`, the `semver` lock, container images pinned by digest with Dependabot entries, and the Pages badge job no longer runs repository code after a cache restore.
- **Benchmark capture.** Recaptured locally on Linux with compression off: `commit`, `clone + pull` and both whole-checkpoint fetches stay BAD, and `init` is BAD on the CI runner though OK locally. The Python-API fetch spends its 37 ms receiving, writing and verifying 20 MB, so it is left as is.
- **Benchmarks.** The regression gate is its own job so a failing gate still opens the capture PR; `av init` and `av clone` write the config once.
- **Web UI.** Browser-only values (registry address, desktop shell) are read after mount, which removes the hydration error, and the screens show a hint instead of links that bounce before the first connection.

### Fixed
- **SAML single logout did not end the session** until the principal cache expired; it now evicts it on every replica, and only a token with `user:write` may call it.
- **SCIM `DELETE` answered 204 with a body**, which real HTTP clients reject.
- **Two order-dependent test failures** (a reloaded server module split its storage from its routers) and a flaky rate-limit test (now a frozen clock).
- **The Kubernetes HA drill wrote without a token**, so every write got 401 once the chart required authentication; it now creates a throwaway token for the run.

## v1.12.0 — 2026-12-18 · Phase 83
Audit release: the 20 findings of the December review are fixed, with fail-closed security defaults.

### Added
- **One path rule for every checkout.** `pathsafe` validates a remote tree before the first write (traversal, absolute, drive, device names, links) and the registry refuses the same paths at push.
- **Single-use browser sign-in.** `av webui` and SSO open `#handoff=<code>`; the page trades it for an in-memory session and an HttpOnly refresh cookie, and the web UI sends a CSP.
- **Sandbox isolation you can see.** Results carry `isolation`; Docker runs unprivileged, Kubernetes applies a per-job deny-all NetworkPolicy and `AV_SANDBOX_ALLOWED_ROOTS`; `replay-actions --execute` needs a trusted signature and a non-local driver.
- **Hosted IdP tests.** Okta and Entra checks run when their secrets exist; the Keycloak drill covers an outage, a wrong issuer and a rejected secret.
- **A decision record for licensing** (`LICENSING.md`) and a benchmark PR job (`bench/update-*`, never merged by CI).

### Changed
- **The registry verifies what it is sent.** It recomputes the commit hash, bounds paths, depth, pieces and body size, builds the Merkle tree without recursion, and answers 409 `commit_conflict` for a different commit under a known hash.
- **CAS objects are addressed by their stored bytes** (signature included) and reads verify the id; restores stream every piece through sha256 into a temp file and rename only when the whole file matches.
- **Safer defaults.** `--driver` is required, the Helm chart defaults to one replica with required auth, tenancy enforcement refuses shared storage or a superuser role, and the image runs as uid 10001.

### Fixed
- **An unreachable or misconfigured IdP no longer crashes the login** (502 and 401 instead of an unhandled error).
- **The local sandbox driver validated its job id only after running the command.**
## v1.11.2 — 2026-12-18 · Phase 82
Release fix: the macOS desktop app of 1.11.1 was never built.

### Fixed
- **The macOS desktop build runs again.** GitHub retired the `macos-14` runner image, so the job was cancelled before its first step; it now uses `macos-latest`.

## v1.11.1 — 2026-12-18 · Phase 82
Release fixes: the engine image and the desktop app of 1.11.0 never got published.

### Fixed
- **The engine image is published again.** A nested expression in the Docker Hub tag made the build fail; the rollback drill now compares against the nearest older release that has an image.
- **The desktop app builds without the signing key too.** A missing updater key skips the update payloads with a warning instead of failing the release.
- **The macOS launcher check has enough time** (30 minutes, each test step limited separately).

## v1.11.0 — 2026-12-17 · Phase 82
Accounts, plans, billing (switched off), an owner and admin side, teamwork features and the whole CLI in the desktop app.

### Added
- **Accounts**: several per computer with a 4-digit PIN, email or GitHub/Google sign-in, two-step codes, a free three-person Cooperation on your own server; new exit codes 23 (`plan_required`) and 24 (`account_locked`).
- **Plans and billing**: six plans from one catalog, a 14-day Team trial, Stripe and Paddle behind one interface, license keys, storage quotas and usage, `av owner price` to change every price, `av owner launch-check` before live keys are accepted.
- **Owner, admin and support**: an admin key written to the Desktop, admin and developer roles, support tickets with time-limited content access, an admin dashboard.
- **Plan features**: trash, comments and feed, alerts, company rules, a signed compliance pack, `av ask`, own S3 or Azure storage with cold storage, public model pages, savings and referral, academic and startup programs.
- **Desktop and web**: account, admin, device and command screens with forms for every command, an account switcher and a command palette.
- **Cloud package** (`deploy/cloud/`), not hosted: HTTPS through Caddy, nightly encrypted backups and a restore test.
- **Website**: pricing page with a calculator, waitlist, open-problem filters and legal drafts.

### Changed
- **`status` and `add .` without changes** are answered by the native launcher from a stat record, about twice as fast as before; any change goes to Python.
- **Licensing**: PolyForm Noncommercial plus a draft exception for companies of up to three people and a draft commercial license; CI fails on a GPL or AGPL package in what is shipped.

### Fixed
- **SAML sign-in works in the Docker image.** A library it needs to read the response was missing.
- **The price calculator shows storage costs.** An empty limit no longer hides them, Pro no longer shows only an error, and the total is broken down.
- **The cloud waitlist can be reached.** Links in the website's header, footer and teams section and on the web UI's account page.
- **Batch download works without the database again.** A missing object made the request fail instead of being left out.
- **Security**: tenant routes are platform-only, a grant cannot exceed the granter's rights, readers cannot push, project roles apply to their project only, webhook and OIDC addresses cannot reach internal hosts, objects are cached privately, the ref route checks tenancy, the last admin is protected and audit pruning keeps the chain verifiable.
- **Tests can no longer add trusted license keys**: the suite works on a copy of the shipped key list.
- **Code scanning**: stored provider ids in sign-in cookies, one plain containment check for storage paths, keyed hashing of cached client tokens, owner-only backup files and an allow-listed download address on the website.

## v1.10.0 — 2026-12-15 · Phase 81
One Docker image, a desktop app, the aether-vault.app site and a security and agent-loop pass.

### Added
- **Desktop app**: the web UI as a Tauri app for Windows, macOS and Linux that connects to any registry and updates itself from GitHub Releases; run, improver and connect pages work in the static export.
- **Backend control**: the desktop app starts the local backend at launch when it is not running; `av backend start|stop|status|autostart on|off` and the app's Backend menu turn that off or on.
- **Website and wiki**: aether-vault.app (landing page, changelog, problems) and a GitHub wiki are generated from the repo on every release (`scripts/build_site.py`, `scripts/build_wiki.py`).
- **`av docs sync`**: refreshes every computed number, the CLI reference and the benchmark tables in one command; `--check` fails when something is stale.
- **Agent control plane**: idempotent daemon commits (`intent_id`), an automatic action log with `av replay-actions`, `av lessons search`, budget auto-stop and `av incident rollback --all`.
- **RSI gates**: the registry decides improver promotions against the policy pack (`POST /api/improvers/{id}/promote`).
- **Enterprise**: per-tenant entitlements (`av tenant entitlements`), an OpenTofu reference module, a Keycloak live-IdP drill, a Kubernetes HA drill, licensing and SLA runbook pages.
- **Security hardening**: `av secrets`, auth rate limiting, 90-day default token expiry, encrypted webhook secrets, `av audit anchor`, signed exports and encrypted, signed backups, instant revocation across replicas and verified-email SSO linking.
- **Research heads**: tutorials, tiny golden example inputs in `examples/`, a recorded-metrics reference and failure-mode tests for every inspect format.
- **Daemon file watcher**: `AV_FSMONITOR=1` narrows `status` to changed directories, verified against a full scan.
- **Performance tooling**: a warm registry client, median-of-5 captures and a two-capture regression gate.

### Changed
- **Docker**: one `aether-vault-engine` image; the `server-*` and `webui-*` tags, role auto-detection, `av doctor --compose` and the migration page are gone.
- **Releases**: the tag also builds the desktop installers and the wiki; `webhooks` auto-disable defaults to 20 failures.
- **CHANGELOG and Probleme**: rewritten as short entries, newest first.
- **Dependencies**: all open Dependabot updates are applied and CI installs from hash-locked requirements.

### Fixed
- **Security alerts**: storage path validation, SSO redirect and cookie handling, SCIM error bodies and the pinned CI dependencies behind the CodeQL, Dependabot and Scorecard findings.
- **Bugs found on the way** (Probleme #237-243): a fresh Helm install hung on its own hook, the action log was never written, the improver gate ran only in the client, a mesh reader's `sys.exit` killed `av inspect`, and `av restore` left restored files showing as modified.

## v1.9.1 — 2026-12-13 · Phase 80
A daemon that stays up, a leaner README, supply-chain hardening and coverage at 99%+.

### Added
- **OpenSSF Best Practices tooling**: `scripts/best_practices.py` generates `.bestpractices.json` and `docs/operations/best-practices.md` for all 67 passing-level criteria, and `scripts/set_best_practices_badge.py <id>` adds the badge. SECURITY.md and CONTRIBUTING.md gained the missing policies.
- **Scorecard hardening**: container images pinned by digest, CI installs from hash-locked `requirements/ci/*.txt` (`scripts/compile_requirements.py`), and releases carry a downloadable `.intoto.jsonl` attestation. `scripts/apply_repo_settings.py` and `scripts/backfill_attestations.py` (dry-run by default) prepare rulesets and past-release attestations.
- **Coverage gate**: measurement spans `python/` and `scripts/` with branch coverage; a new `coverage` CI job combines every platform and gates at `fail_under = 99`. `scripts/coverage_lines_gate.py` fails CI on any missing line, the native launcher is gated at 100%, and AGENTS.md rule 6 now requires 100% after every phase.
- **Benchmarks**: the MLflow comparison gained a CLI row and a Python API row, and the fetch benchmark takes the median of three. README and docs tables hold the 2026-12-13 warm capture; the Python API fetch row still loses to MLflow (140 vs 23 ms) and is published as is.

### Changed
- **Daemon startup**: concurrent first commands no longer spawn rival daemons or delete each other's state files, so the native launcher reaches the daemon instead of falling back to Python. Warm `status` and re-add run in ~8-25 ms and `commit` in ~35 ms.
- **Faster paths**: `add` publishes small files inline and checks pointers with one stat, `gc` is served by the daemon, the prompt library and HTTP client import lazily, and `av doctor` warns when the native launcher is older than the CLI.
- **README**: 1,330 lines became ~350 of short bullets, with the CLI reference moved to the generated `docs/reference/`; release and registry diagrams live in `VERSIONING.md` and the remotes guide.
- **Dependencies**: `fastapi`/`requests` floors and the web UI toolchain (Vitest 4, Vite 8) clear every known advisory.
- **Coverage**: combined line coverage rose from 69.7% to 99.1% via ~540 behavior tests (plus fake-daemon tests for the native launcher); web UI (1061/1061 lines) and the C++ core are at 100%.

### Fixed
- **Bugs found by the new tests** (Probleme #230-234): SSO login routes are reachable behind the token middleware, connection failures exit 13 instead of leaking tracebacks, `av show <tag>` prints the tag annotation, deleting a webhook with deliveries no longer returns 500, and `av prove --check-sorry` now finds an unfinished proof.

## v1.9.0 — 2026-12-10 · Phase 79
Tags, remotes, revision syntax, formal verification and a docs site.

### Added
- **Tags and revisions**: `av tag` (create, list, show, delete; annotated and signed with `-m`, protected by `av policy set 'tag:<glob>' --protect-tag`) syncs on push/pull/fetch/clone and queues offline in `.av/pending_tags`. One resolver (`resolve_rev`) gives every rev-taking command tags, `HEAD~N`, `REV^` and short hashes.
- **History commands**: `av show`, `av revert` (`--no-commit`, `--mainline`), `av reset --soft|--mixed|--hard`, `av reflog`, `av ls-files`, `av ls-tree`.
- **Remotes**: `av remote add|list|remove|rename|set-url|show`; `push`, `pull`, `fetch`, `clone` take `--remote`, and queue entries record their remote (old queues read as origin).
- **Shell**: `av completion bash|zsh|fish|powershell` and `av help` with suggestions; the top-level `add-user`, `list-users`, `remove-user` aliases are deprecated until v2.0.0.
- **Enterprise**: `av tenant list|show|update|suspend|resume`, `av user show|delete`, `av role show|create`, migration 0018 and a pure `av_server.authz` module. Additive contracts: `tag-1.0`, `show-1.0`, `reflog-1.0` schemas and extra `push`/`fetch` fields.
- **Formal proofs**: Lean 4 + Mathlib specs in `formal/` model gates, merge, ignore rules, authorization, rate limiting, the audit chain, signing, CAS forms, revision parsing, semantic diff, the daemon frame, GC marking, the CDC chunker and research numerics. Generated cases feed differential tests of the real code and `av prove` builds it all.
- **Test layers**: hypothesis property tests, a stateful repo model, 17 fuzz targets (`fuzz/`), C++ libFuzzer harnesses, ASan/UBSan/TSan builds (`AV_SANITIZE`), and `scripts/mutation_check.py` (5 tolerated survivors, each explained). The suite is isolated from the owner's config, and `av test` gained `--formal --meta --properties --impacted --new --where --repeat --slowest --light-hypothesis --junitxml`.
- **Docs**: a strict MkDocs Material site, a CI-fed badge block, `REPRODUCIBILITY.md`, REUSE licensing and a PR checklist.
- **CI and tooling**: workflows for formal proofs, fuzzing, mutation, Pages, Scorecard, Dependabot and a secret-gated Docker Hub mirror (`12leon/aether-vault-engine`), plus `python-lint`, `typecheck`, `docs`, `meta-guards`, `formal-differential` and `cpp-sanitizers` jobs. ruff is clean and `mypy --strict` passes on the SDK and pure modules; `.devcontainer/`, `.githooks/pre-commit` and `scripts/clean_checkout_test.ps1` were added.
- **Audit exports**: `av audit verify --export FILE --expect-last-hash HASH` fails (exit 15) when the export ends anywhere but at the recorded head; `last_hash` is added to the JSON data (a truncated chain still verifies, a proved limitation).

### Changed
- **Benchmark displays update themselves**: a full warm `av benchmark --markdown` capture rewrites the README and docs comparison tables from measured numbers, with DVC and MLflow measured in the same run. Benchmarks time the `av` of the running interpreter, not the first `av` on `PATH`.
- **`av test` no longer rewrites the README badge.**

### Fixed
- **CI shakedown**: Windows CRLF drift in the generated-docs check, a Linux-only data-dir crash in `build_docs`, a Python 3.10 `os.name` test leak, the macOS socket-path limit, the webui coverage dependency and the docs-link check for the git-ignored vault. The live-server test session no longer hangs at teardown on Windows, and Tests no longer run twice per Dependabot branch.
- **Fuzzer finds**: a malformed-safetensors crash; the docs-command test also found a wrong README `init` example.

## v1.8.0 — 2026-12-08 · Phase 78
A new machine, workstation speed and a research toolkit.

### Added
- **New-machine migration**: `av migrate export|import|verify` moves the checkout (git bundle, untracked files, `~/.aether-vault`, Claude project memory with path remapping) with sha256 manifests, a FAT32 4 GiB guard and secrets skipped by default. `av hardware show|verify|profile` checks every SHA backend, CUDA and bf16; `scripts/new_pc_setup.ps1` and `docs/new-machine.md` cover the other end.
- **Workstation performance profile**: `workstation|default|lowmem` supply the lowest-precedence defaults for thread pools, staging buffers, test workers and device (`AV_PROFILE`, `AV_NATIVE_THREADS_MAX`). `av test --workers N|auto` runs pytest-xdist and `docker/workstation.env.example` presets the compose stack.
- **General research tools**: `av inspect` reads safetensors/npz/HDF5/NetCDF/CGNS/FITS/VTK/Parquet (also at `REF:path`), `av diff --content` compares numbers inside changed arrays and diffs notebooks by cell, and `av units` checks `<key>__unit` metrics.
- **Experiments and reproducibility**: `av sweep` (grid/random, parallel child runs), `av compare runs|commits`, `av card model|data`, `av repro capture|check`, `av_sdk.repro` and an additive `precision` block in `env snapshot`, with matching SDK methods.
- **Domain heads `av aero|physics|math|quant`** (one pip extra each, `--flags` on the verb): atmosphere and solver-output indexing, surrogate validation and UQ, Lean/SymPy eval adapters, and quant metrics with purged/walk-forward CV, deflated Sharpe and PBO. `--record` writes policy-gateable `physics.*`/`quant.*`/`sim.*` metrics.

### Changed
- **AGENTS.md**: a phase is one major commit (the fourth number, `V1.8.0.N:`, marks only post-push follow-ups) and domain tools group under their head command.
- **Benchmarks unchanged**: default hashing, staging and commit paths are untouched and the profile is opt-in, so tables are not re-captured.

## v1.7.1 — 2026-11-06 · Phase 77
### Fixed
- **A commit the server took before dying no longer stays queued forever** (Probleme #213): its retry lost the ref's compare-and-swap to its own earlier write, so `av push` exited 0 with the queue unchanged. A lost race now checks whether the commit is the ref or an ancestor in the repo's own history; otherwise it stays queued.
- **The Windows server-tests job can't read as cancelled** (#214): a shutdown hang after every test passes now ends 120 s after the last test with pytest's own result; the hang's cause is still unknown.

## v1.7.0 — 2026-11-05 · Phases 73–76
Data-integrity hardening, `av rm`, Aether-quant compatibility and a green CI.

### Added
- **`av rm [--cached] PATH...`** (#200): additive; the index's `removed` list appears only while a deletion is staged.
- **`av restore --source <hash> PATH...`** (#193): recovers selected paths without moving HEAD or touching other files. With `av rm` this makes a MINOR release past the v1.5.0-v1.6.3 sections VERSIONING.md already holds (last tag was v1.4.1).
- **HOL Guard integration** (Phase 73): the external `command.aether-vault` extension reviews `av commit`, `push`, `gc`, `checkout --force`, `promote`, `stash drop` and `audit prune` (hol-guard PR #2935); README gained an Integrations section. No Aether-Vault behavior changed.

### Changed
- **`av checkout` failures exit non-zero in text mode** (#190): an ambiguous hash, unknown commit or dirty tree exits 15, as JSON mode already did; a queued push stays exit 0.
- **Contract fixes** (#202-#206, #208): `promote` prints one envelope and a denial is `ok:false` / `policy_denied`, `log --branch missing` exits non-zero, `--no-upload` never touches the network, metrics parse `1e-05` and refuse malformed or non-finite values, progress stays out of JSON output, and an outside path gets an envelope.
- **Windows and speed** (#207, #209, #210): ignore files with a BOM, UTF-16 or trailing spaces work, the daemon notices edits to any CLI module, and cached patterns speed up the ignore walk.
- **Release docs corrected** (#194).

### Fixed
- **Silent loss in commits** (#189): `.gitignore` globs are matched per path segment like git, including `**`, so `ml/*.pkl` no longer drops `ml/versions/x/scaler.pkl`.
- **`av status` false "deleted"** (#191): tracked files under a gitignored directory are checked on disk first.
- **`av promote` across branches** (#192): a wrong keyword raised `TypeError`; a refused checkout now also stops the promotion before its merge.
- **Silent success and loss** (#195, #198, #199, #201): `restore` and `checkout` fail on a missing or corrupt object before writing anything, a corrupt index or queue stops the command, `restore` no longer desyncs the index from HEAD, and `checkout` refuses to overwrite an untracked file.
- **Stranded or orphaned commits** (#196, #197): a commit is queued before its ref moves, and one OS file lock (released if its holder dies) guards index, queue and ref writes.
- **CI** (#211, #212): `next` 16.4.5 and `sharp` 0.35.5 clear the advisories failing `security` and `Docker Edge Build`; `av admin backup restore` no longer crashes on a newer `pg_dump`'s `transaction_timeout`.
- **Nightly** (Phase 74, #186-#188): SQLAlchemy 2.1 stopped installing `greenlet`, so the requirement is now `sqlalchemy[asyncio]` (also in `scripts/compat_drill.sh`); `next`/`eslint-config-next` pinned to 16.3.8 for GHSA-vcvr-r3jv-pc5j.

## v1.4.1 — 2026-09-15 · Phase 72
Tags `master` (everything through Phase 71) as the next version after the last live release, v1.4.0; v1.5.0 through v1.6.3 were never separately tagged.

### Fixed
- **Stale doc-freshness guard**: `test_benchmark_docs_freshness` never skipped the `## Claim status` section added to `BENCHMARKS.md` in V1.6.0, so any regeneration tripped a false "10 sections vs. 9 benchmarks" failure on every stack-free job.

## v1.6.3 — 2026-09-14 · Phase 71
Footprint: bounded memory everywhere, measured, and the suite and benchmarks runnable on a 3.9 GB box again. Before/after in `development/memory-baseline-v1.6.2.json` vs `development/memory-scoreboard-v1.6.3.json`.

### Added
- **Memory measurement**: dependency-free RSS/peak/free probes covering the whole process tree, `scripts/rss_scoreboard.py` (16 rows), an `av peak RSS` benchmark column, an opt-in `AV_MEMORY_GATE=1` test and a warn-only `memory-budget` CI job.
- **Small-box tooling**: `av doctor --resources`, `av benchmark --lowmem` (one benchmark per fresh process behind a free-RAM floor), and `av test --lowmem` (one pytest subprocess per file, resumable). README "Low-memory mode" and `development/MEMORY.md` document it.
- **Stack limits**: all compose files interpolate every knob from `.env` with per-service memory limits, Postgres tuning and Redis `--maxmemory`; `av doctor --compose` writes the interpolated form. A role-aware `docker/engine-healthcheck.sh` replaces the python + node fork per tick, plus a node heap cap and Helm resource presets.
- **Server limits**: `AV_MAX_UPLOAD_BYTES` (413), `AV_UVICORN_LIMIT_CONCURRENCY`, and `av_process_rss_bytes`/`av_process_peak_rss_bytes` gauges on `/api/metrics`.

### Changed
- **CLI and daemon bounds**: one `Index` parse per command with streamed saves (byte-identical file), staging workers capped by free RAM (`AV_STAGE_RESERVE_MB`, `AV_STAGE_WORKERS_MAX`), the C++ pool released after daemon `add`, and `log --all`, `clone` and `registry export/restore` streaming instead of loading everything.
- **C++ core**: safetensors header held once instead of three copies plus the DOM, hex-table digests, and `hash_file_tree` keeps at most `min(pool, 4)` chunk tasks in flight with unchanged output.
- **Server**: every `limit` has a maximum, whole-table endpoints and `/api/refs` page, audit export and verify stream over cursors, and GC marks reachability over streamed tuples.
- **WebUI**: `usePolling` pauses when hidden and backs off on failure.
- **Measured**: staging peak 161 MB to 97 MB (`AV_STAGE_WORKERS_MAX=2`) to 33 MB (`AV_STAGE_BUFFER_MB=8`); a 1 GiB safetensors `add` peaks at 63 MB, same as 256 MiB; `commit` 53 to 45 MB. The opt-in memory gate and the 32 MiB default buffer stay as is, since peak RSS varies 10-20% across allocators.

### Fixed
- **Four live-found bugs** (Probleme #179-#182): `av watch` never re-committed a modified tracked file, `_materialize_tree` printed human text in `--output json` for chunked artifacts, the HA nginx LB refused uploads above 1 MiB, and the README benchmark sync rewrote the Cold Clone row.
- **CRLF entrypoint** (#183): no `.gitattributes` let a CRLF `engine-entrypoint.sh` crash-loop the engine with a misleading "no such file"; it is now pinned to LF with a guard test.
- **Audit-chain cursor leak** (#184): `verify_audit_chain`'s early-return path never closed its cursor, hanging `server-tests-windows` teardown for 20+ minutes.
- **Parallel staging race on Windows** (#185): two workers publishing identical content raced `os.replace()` and crashed `av add` with `PermissionError`; a shared helper now accepts the concurrent publish. `BENCHMARKS.md` was recaptured clean (re-add 3,846 to 468 ms, status 2,029 to 567 ms).

## v1.6.1 — 2026-09-13 · Phase 70
Closes v1.6.0's five flagged gaps, then fixes every CI job the v1.6.0 push broke.

### Added
- **Daemon idle-trim watchdog**: `AV_DAEMON_TRIM_SECS` (default 30) idle triggers `aether_core.release_pool()`, `gc.collect()` and (glibc Linux) `malloc_trim(0)` once per idle stretch. `av daemon status` gained `rss_mb`/`uptime_s`/`requests_served`/`trimmed`; `development/architecture.md` gained a Memory envelope section with measured numbers (15-18 MB idle).

### Changed
- **One canonicalizer**: the commit hash reuses `signing.canonical_commit_bytes()` instead of a second `json.dumps`, byte-identical but no longer able to drift.
- **Fewer redundant ops**: `Index.remove_entry()` gained `auto_save=False`, and `av merge` loads the index once instead of three times.
- **Clone/pull round trips**: `av clone` skips `fsync` on commit-file writes (`durable=False`), commit pages are pipelined, and `av pull` resolves new commits through the paginated listing instead of one GET per commit.
- **`WindowRateLimiter`** prunes expired buckets every 5 minutes instead of growing forever.
- **Docker**: every stage runs `apt-get upgrade -y` so base-image security patches (two `libpcre2-8-0` HIGHs) are picked up.
- **Test import guard** (#176): Python 3.10-3.12 `pathlib` imports `urllib.parse` at module scope, so the "heavy stdlib" assertions are now version-gated; the earlier suspicion of `update_check` (#171) was wrong, though its own fix (no unconditional import in `run()`) stands.

### Fixed
- **Windows `rss_mb`**: `GetProcessMemoryInfo` rejected the pseudo-handle without explicit `wintypes.HANDLE` argtypes, so `rss_mb` never appeared.
- **Native launcher on POSIX** (#172, #173, #177): the link step lacked `target_lang="c++"`, `environ` was declared inside an anonymous namespace, and the macOS leg lacked `MACOSX_DEPLOYMENT_TARGET`; the `#!python` placeholder shim also never got a real shebang.
- **Wheel executable bit**: the injected `av` lacked `stat.S_IFREG` bits, so pip skipped `chmod +x` and the installed command was non-executable.
- **Test environment** (#174, #175, #178): `setuptools`/`setuptools-scm`/`build` added to the `dev` extra, a clock-tie race in an idle-trim test fixed, and README test counts corrected to the real CI number.
- **CI**: three `test_server.py` assertions hardcoded migration head `0016` after `0017` landed.

## v1.6.0 — 2026-09-13 · Phase 69
Performance closure: hardware SHA-256, fused staging, `av fetch`, a native launcher and daemon default-on.

### Added
- **Native `av` launcher** (Windows and POSIX, one shared implementation): a small C++ executable speaks the daemon protocol directly with zero Python startup for allowlisted commands, and falls back to the Python CLI for everything else. It is injected into the wheel as the real `av` (`av-py` is the permanent Python entry point); a precompiled Windows shim covers a broken local toolchain, and CI job `launcher-native-posix` builds and tests the POSIX branches.
- **`av fetch [PATH...] [--layer NAME]... [--all]`** (+ `Repo.fetch()`): downloads the objects a path needs at HEAD into `.av/objects` without touching the working tree.
- **Fused single-read staging**: `aether_core.stage_cdc` and `stage_safetensors` (`AV_STAGE_FUSED`, default on; `AV_STAGE_BUFFER_MB`, default 32) hash and publish in one pass instead of three, cross-checked against `hashlib` and the legacy paths. Overlapping safetensors layers or any fused failure fall back to the legacy path.
- **SHA-256 hardware dispatch**: runtime CPUID/HWCAP detection with a mandatory self-test falls back to scalar on mismatch (`AV_SHA256_BACKEND`, `aether_core.hash_backend()`, reported by `av doctor`). The x86 SHA-NI kernel is not execution-verified on real hardware and the ARM kernel is deferred.
- **Benchmark methodology**: label-based probes, `--repeat` median-of-N, a `status` row, per-result `claim_scope` and a machine-derived claim table with `Faster in every published domain: YES/NO` (#153).
- **Server hot paths** (#162, #163): batched Bloom checks (`BF.MEXISTS`/`BF.MADD`), GC skips the Bloom rebuild when nothing is deleted (`bloom_rebuilt` field), buffered uploads, `FileResponse` with ETag and `Range` on `/api/objects/{hash}`, a cached health version, and `AV_DB_POOL_SIZE`/`AV_DB_MAX_OVERFLOW`/`AV_UVICORN_WORKERS`.

### Changed
- **Daemon auto-spawn is the default** (`AV_NO_DAEMON=1` opts out): the allowlist grew to add, status, commit, push, fetch, unstage, log, diff, context and run, with every backing module statically verified never to prompt.
- **`VaultClient` hardening** (#158): `(5s, 120s)` timeouts (`AV_HTTP_TIMEOUT`), SHA-256 verification of downloads, and errors on stderr.
- **Startup and no-op paths**: config cache keyed by mtime/size, a clean `av add .` does zero opens, and heavy stdlib imports were deferred out of `core.py`.
- **`_materialize_tree`** batch-checks and parallel-downloads every referenced object up front.
- **VERSIONING.md** gained its "v1.6.0 additive surfaces" section.

### Fixed
- **`--output json <cmd>` never reached the daemon** (#161): the launcher, client and server each had a separate positional allowlist check; one shared `first_subcommand()` replaces them.
- **Daemon killed by a zero-byte connect** (#161): `BrokenPipeError` from a bare reachability check terminated the accept loop.
- **Non-ASCII paths** (#154): C++ passed UTF-8 into `fs::path` as ANSI; all ~21 call sites use `fs::u8path`.
- **Split-artifact restore** (#155, #156): checkout/stash/merge/clone/pull re-stored the whole blob on top of shards, and `av stash` dropped CDC `chunks` so popping a chunked checkpoint produced nothing.
- **`av registry export`** (#157): requested never-uploaded whole-file hashes and counted the 404s as failures.
- **`iter_working_files()` "9x regression"** (#160): `find_repo_root()` resolved from the process CWD, not the `root` argument; re-measured 887 to 56 ms.
- **Test sweep** (#167): `test_canary` assumed no server on localhost:8000 without the `unreachable_client` fixture.

## v1.5.0 — 2026-09-11 · Phase 68
Performance: import graph, default ignores, deterministic threading, C++ core work and an opt-in daemon. Measurement showed the two worst benchmark rows were never architectural.

### Added
- **`av daemon`** (opt-in): a warm background process serving `add`/`status`/`commit` through the same click commands, over a Unix socket or named pipe with a per-daemon HMAC handshake; a new `av_cli/launcher.py` entry point keeps the client-side decision cheap. See the Daemon Contract in `development/architecture.md`.
- **Default ignores**: `venv`, `.venv`, `node_modules`, `build`, `dist`, `.tox`, `site-packages`, ... (opt out with `AV_NO_DEFAULT_IGNORES=1`) plus a root-only `.gitignore` reader. `av status` on this repo went from 49.2 s to under a second.
- **Deterministic parallel `av add`**: `--threads`/`AV_THREADS`/`.av/config` threads, with identical index, objects and tree hash for any thread count and atomic CAS writes.

### Changed
- **Import graph**: `main.py` loads command modules lazily, so `av commit` imports only `cmd_history`; mechanical guard tests prevent regression.
- **C++ core**: the GIL is released around scalar bindings, one shared lazily-sized thread pool (`aether_core.set_max_threads`) replaces per-call pools, and `SHA256::update()` uses a bulk-copy fast path with bit-identical output.
- **Commit path**: single-read hash-and-copy (`aether_core.hash_and_copy()`), uploads scan only changed paths, a 1 s `server_available()` cache, and `commit_scoped_paths()` threads one in-memory `Index`.

### Fixed
- **`_AuthRetryGroup.invoke()` import cost** (#150): it imported `questionary`/`rich` on every invocation, defeating the import work; `av --version` went from 4-5 s to 0.6-1.1 s.
- **Nine more bugs** (Probleme #142-149): lazy loading zeroed two suites' coverage, a daemon state/token write race, a Windows job-object escape, a named-pipe accept loop that could outlive its idle timeout, the whole environment sent over the daemon wire, and three test defects. #151 was closed as environmental.
- **Measured**: no-op `status`/`add` 63x to ~6.7x slower than Git LFS, commit 10.5x to ~4.4x slower than DVC; cold clone ~2.2-3.6x faster than DVC/Git LFS, single-layer fetch 38 ms, all 9 benchmark rows captured in `development/BENCHMARKS.md`.

## v1.4.0 — 2026-09-08 · Phase 67
### Added
- **Vanilla PyTorch plugin**: `av_plugins.pytorch`'s `AetherVaultCheckpointer` (an explicit `save()`/`start()`/`finish()` object and context manager, since plain PyTorch has no callback system) commits checkpoints through the shared scoped-commit seam. `load_checkpoint()`/`latest_checkpoint()` resume a run and `av import-pytorch <path> [--tag]` backfills existing checkpoints, with the same no-op-on-unchanged guarantee as the other import commands.
- **`pytorch` extra** (`torch>=2.0`); CI's `plugin-tests` pre-installs the CPU-only wheel.

### Fixed
- **Commit message format** (#141): copied from Lightning's `epoch=e step=s`, so a loop tracking only `epoch` committed `"epoch=2 step=None"`; only given parts are included.
- **Benchmarks unchanged**: only `av_plugins` was touched; `perf-history.json` gained a 1.4.0 entry.

## v1.3.7 — 2026-09-07 · Phase 66
### Fixed
- **Release gate truncated check-runs**: `check_required_checks_green()` made one unpaginated API call, so required checks on page 2 read as missing; it now follows `Link: rel="next"`.
- **Gate raced CI**: it checked once at tag time while `tests.yml`/`security.yml` had barely started; it now polls (every 30 s, up to `--wait-timeout-minutes`, default 30) and fails fast on a definitive failure, with the job timeout raised to 40 min. A `tags-ignore` attempt on `tests.yml` suppressed branch-push runs and was reverted.
- **README test-count drift**: the new test pushed the suite to 1277 and the freshness checker failed `test (3.14)`; counts were corrected by hand to CI's own number (also Probleme #133's local perf flake).

## v1.3.6 — 2026-09-07 · Phase 65
### Fixed
- **`max_chunk` was only a soft cap near EOF in CDC chunking**: the forced cut shared a "leave enough for the tail" gate that never recovered near EOF, so a chunk could exceed `max_chunk`. The first fix over-corrected and split ordinary small files; the final fix forces a cut only when skipping it would exceed `max_chunk`, with a deterministic edge-case test and a documented hard-bound invariant.

## v1.3.5 — 2026-09-06 · Phase 64
### Fixed
- **Three CI jobs never installed `av`**: `staging-smoke` failed with "command not found" on its first real run.
- **Windows test timeout** raised from 25 to 40 minutes after runner variance cancelled a run at 95%.
- **Comment-condensing regressions**: a repo-wide comment-trimming pass (202 files) deleted a shell variable definition and a compliance disclaimer duplicated across five command docstrings; both restored.
- **Audit**: every `Probleme.md` entry (139 then) was verified to carry a severity and status.

## v1.3.4 — 2026-09-06 · Phase 63
CI/CD to 10/10: supply-chain lockdown, OS-parity coverage, release-gate depth and operational drills.

### Added
- **Supply chain**: every third-party action SHA-pinned (including the PyPI publisher), secret-scanning and CodeQL workflows, least-privilege permissions, Trivy as a gate on the real image, and a standing test that fails on unpinned actions/images. Wheels, sdist and the engine image carry signed build-provenance attestations.
- **Tests and drills**: a Linux coverage-gated test job, per-revision migration upgrade/downgrade drills, a nightly macOS wheel-install smoke, a staging smoke against the just-pushed edge image by digest, a rollback drill (previous, this, back) and a per-job duration-vs-budget summary.
- **Engine/Docker**: baked-in versions, OCI labels, real healthchecks and a multi-arch release image; a release-smoke script boots the actual release compose file.
- **Release gates**: a tag is refused when its CHANGELOG entry doesn't name it or its benchmark capture is stale on a MINOR release, and the required-checks logic now covers every required context instead of matching "test".
- **Drift detection**: the CI job map, migration "five places" and exit-code "six places" checklists, and a deprecation registry with overdue detection are now mechanical.

### Fixed
- **Rolling-upgrade crash**: an older replica restarting after a newer one advanced the schema crashed on `alembic upgrade head`; it now detects this and skips with a warning.
- **Security scanning never ran**: a PR-only trigger on a repo without PRs, and an image-scan step referencing a nonexistent tag.
- **Dead SSO/SAML dependencies** in every shipped image, and a release compose file missing the config var that keeps a non-superuser DB role.
- **Doc drift**: stale project URLs, a Helm chart pointing at the wrong org and three docs still describing SSO/SCIM, `/api/metrics` and subservice restart as unbuilt.
- **Not verified here**: Docker-dependent scripts were text-verified only (no daemon), and two repo-settings changes need owner access.

## v1.3.3 — 2026-09-05 · Phases 61–62
Audit chain, metrics, per-tenant CAS, SSO and SCIM.

### Added
- **Audit hash chain**: every audit row chains to the previous one via one canonical formula, serialized by an advisory lock, with optional ed25519 signing and `av audit verify` including a fully offline export check.
- **`/api/metrics`**: hand-rolled Prometheus exposition as the outermost middleware, so it also sees 401s and 429s.
- **Per-tenant CAS isolation** (opt-in, default off): isolated mode threads a tenant id through existence checks, storage paths and the Bloom filter, with a legacy flat-path fallback and mode-aware GC.
- **OIDC login**: authorization-code + PKCE with full ID-token validation, opt-in JIT provisioning and IdP group-to-role mapping shared with SAML.
- **Device-code flow**: `av login` uses a single-use approval instead of a browser redirect; `av init --mode enterprise` now works through the same seam, replacing the "coming soon" stub.
- **SAML 2.0** via `pysaml2` with a Redis replay guard for IdP-initiated logins, and **SCIM 2.0** Users/Groups CRUD where deprovisioning suspends and revokes sessions and a repeat POST returns 409.
- **CLI**: `av login/logout/whoami`, `av idp add/list/show/test/remove`, `av scim status`, `av scim token create/revoke`; no new migration.
- **Exit 21 `login_required`**: activated for the device-code timeout, updating all six places that must agree.

### Fixed
- **Group permissions never expanded**: a group-typed role binding applied only when the subject was a group, never a logged-in member, silently disabling SSO group mapping and SCIM group sync; fixed in both grant and revoke directions.
- **Device-code JSON leak**: the URL and user code were printed unconditionally, breaking the one-envelope contract for `av login --output json`.
- **Schema-heal import**: the heal step again used the test-only module spelling instead of the installed package's.
- **Not verified here**: a run against a real external IdP (Keycloak/Okta/Entra).

## v1.3.2 — 2026-09-05 · Phase 60
Enterprise identity and tenancy: RBAC, hard multi-tenancy, HA and DR. SSO and SCIM were not yet started (they landed in v1.3.3).

### Added
- **Identity and tenancy schema**: eleven tables (tenants, projects, users, groups, roles, bindings, tokens, SSO providers, sessions) with a default tenant and six built-in roles expressed in the existing scope vocabulary.
- **Remote-administrable identity**: `av token create` mints access on a server that never touched `.env`; six previously-unscoped admin routes now require the `admin` scope (the one deliberate non-additive change).
- **Hard multi-tenancy**: `tenant_id` on 28 tables with fail-closed row-level security behind an off-by-default flag. A non-superuser `av_app` role now serves requests, since Postgres exempts superusers from RLS and the default role was one.
- **HA**: `SKIP LOCKED` webhook claiming, an opt-in Redis rate limiter, a Postgres + Redis primary/replica compose topology with a passing drill, and a Helm chart (schema-verified, not drilled on a cluster).
- **DR and support**: `av admin backup create/verify/restore` (a destroy-and-restore drill passed), `av support-bundle` with credential masking, a security-scanning workflow and runbooks for incident response, failover, DR restore and upgrade/rollback.

### Fixed
- **Live-found bugs**: `av token create` failed on an Anonymous server, Alembic offline mode crashed on two ORM patterns, Postgres rejects bind parameters in `CREATE POLICY`, legacy-volume healing lacked `tenant_id` entries, and schema healing imported the test-only module spelling.
- **Migration incidents** (disclosed): a `downgrade()` dropped a cluster-wide role and poisoned the pool, and migrating the real dev DB under a running engine served stale results. A manual `av auth set-token` repro also wrote into the real `.env` and was fully reverted.
- **Deferred**: Kubernetes HA drill, audit-log signing and per-tenant physical storage (the latter two shipped in v1.3.3).

## v1.3.1 — 2026-09-04 · Phase 59
RSI control plane: from autonomous training substrate to recursive-self-improvement governance. Shipped as v1.3.1 by owner decision.

### Added
- **Self-change made explicit**: `av improver register/propose/review/apply/rollback/promote`, `av canary`, `av freeze` and `av incident rollback`, with a signed, hash-chained policy-as-code log separate from the model-gate policy.
- **Protect the objective**: `av eval register/freeze/score` with frozen suites rejecting mutations server-side and a computed train/eval gap (two harder integrity signals are honestly stubbed).
- **Research control**: hypothesis/budget/stop-rule plans as CAS objects, `av budget`, declarative branch policies and plateau/divergence/NaN auto-stop.
- **Multi-agent and strategy memory**: run lineage linking, structured run search (no LLM) and a reviewer/critique gate where self-review is rejected server-side.
- **Hard isolation**: a pluggable sandbox package (`local`/`docker` implemented, `kubernetes`/`slurm` contract-tested) with fail-closed tool permission manifests and a replayable action log; scoped server tokens enforce the held-out eval vault.
- **Product surfaces**: ~35 new `av_sdk.Repo` methods, four server-side anomaly detectors on the webhook fan-out, a deterministic reference agent (`examples/rsi_loop/agent.py`) and 6 new JSON Schemas.

### Fixed
- **Foundations**: two wrong-parent-field reads in local commit walks, and a canonical-JSON content-addressing module underneath every new artifact.
- **Found in verification**: a double JSON object in `av incident rollback`, four commands disagreeing on exit codes on a deny, a reachability check that reported the server configured whenever Docker Desktop ran, and four live-stack bugs (stale truncation list, wrong nested field, wrong test tokens, stale statement plan).
- **Deferred**: a chaos-kill drill for sandboxed jobs, and Protected mode on the dev stack for 3 webui E2E tests.

## v1.3.0 — 2026-09-03 · Phase 58
Depth to 10/10: every surface contract-enforced. Numbered v1.3.0 because it removes the legacy image aliases, a breaking change only allowed at a MINOR boundary.

### Added
- **Contracts and parity**: four new published JSON Schemas, full `--output json` on the last five commands, and a table-driven contract-matrix test over every command, mode and exit code.
- **Ops and trust**: `av auth doctor`/`rotate`, and the first real round-trip test of `av registry export`/`restore`.
- **Autonomous loop**: `.avh` validates on every write and read, `av watch` gained an optional filesystem-event backend, semdiff gained byte-level dedup stats, and webui weight-diff got shareable links and progressive layer loading.
- **Production hardening**: migration `downgrade()`s executed for the first time, chaos-drill CI phases (Redis outage, unwritable data dir, SIGKILL mid-push), and a release `gate` job blocking publishes behind green tests, a perf-history entry and a signed-off CHANGELOG marker.

### Changed
- **Env replay** defaults to a clean isolated venv instead of installing into the running interpreter.
- **Server diff summary** reached schema parity with the client's.
- **Sub-READMEs** audited against code; an encoding mishap that corrupted badges and arrows in `Probleme.md` was fixed.

### Fixed
- **Export dropped all content**: `av registry export` had silently exported zero object content on every real invocation, and restore misread export's own resume bookkeeping.
- **Dockerfile default target** had become the webui-only image instead of the all-in-one engine (caught by a crash-looping verification rebuild).
- **Test sweep mutated the real `.env`** and restarted the real container, the root cause of an earlier "mystery token"; a migration missing from the wheel package list left a DB stuck below head; a Windows temp-dir cleanup crash hit six benchmark scripts; and a webhooks command crashed offline instead of returning an envelope.
- **Known**: one perf-gate probe fails locally on this machine's disk I/O; `AV_PERF_BUDGET_MULTIPLIER` is the documented escape hatch.

## v1.2.5 — 2026-09-01 · Phase 57
Depth pass: the ten V1.2 gap areas closed.

### Added
- **Engine supervision**: graceful drain, independent per-subservice restart with a budget, and a `/api/ready` readiness check.
- **Env snapshot and replay**: a hashed `env` and unhashed `observed` split so equivalent machines share an id, `--execute` resolves the real interpreter, and `--validate` and multi-stage `--dockerfile` output.
- **Dataset CDC**: chunkable extensions grew from 8 to 15, plus a `.avattributes` `chunk` flag to force CDC.
- **Audit depth**: the last unaudited mutating routes record (a static test fails CI for future ones), with filterable cursor-paginated listing, export and prune.
- **Signed commits**: key rotation, a `require_signature` policy gate and detached out-of-repo verification.
- **WebUI run detail**: a single-request run-summary endpoint, a deep-linkable panel and optional `av handoff --publish`.
- **Webhooks**: per-webhook failure tracking with auto-disable, exponential backoff and delivery-ledger replay commands.

### Changed
- **Perf gates** use median-of-N sampling and a CPU/disk budget split.
- **Plugins** share one run-id resolver (also used by `av watch`) and no longer call `os.chdir`.
- **Conflict UX**: the exit-code registry is actually wired up, `pull`/`merge`/`clone` gained JSON mode and ref-update races queue for retry.

### Fixed
- **Verification finds** (Probleme #86-93): the exit-code registry didn't match reality, three commands had no JSON mode, `av watch` never tagged its run, a signature-only policy always denied, `click.Context.exit()` loses its code under the test runner, a subshell discarded restart-budget state, and two commands leaked text ahead of their envelope.
- **Open**: one manual Docker restart/drain repro was blocked by the verifying machine's Docker Desktop.

## v1.2.2 — 2026-08-26 · Phase 56
### Added
- **Single engine image**: the split server/webui images became one multi-stage `aether-vault-engine` supervising both runtimes with a dual healthcheck; legacy `-server`/`-webui` aliases kept for one cycle.
- **Env snapshot/replay**: content-addressed snapshots ride the push flow, and `av env replay`/`av replay` rebuilds one from a run, commit or snapshot id across machines.
- **Audit depth**: every mutation records its HTTP outcome, with filterable listing and retention pruning.
- **Signed commits**: an optional `[sign]` extra adds ed25519 keys and best-effort auto-signing; `av verify` checks signature-first with a legacy HMAC fallback and an honest "unsigned" verdict (tamper evidence, not a trust network).
- **Smaller items**: dataset CDC test matrix plus a dedup-efficiency ratio in `.avh`, a webui run detail from already-fetched data, a stricter perf-gate budget and a webhook retry ledger with dead-lettering.

### Changed
- **Shared scoped commit**: plugin commit logic moved into `core.commit_scoped_paths()`, calling the commit seam directly.
- **Pull** divergence messages attribute both tips to their runs.

### Fixed
- **Seven bugs** (Probleme #78-84): a traceback on a `None` failure path, an undefined variable, legacy-volume adoption skipping newer tables, `.avh` diffing against an empty baseline, clones dropping signature and env-snapshot fields, a timestamp-spelling mismatch breaking cloned signatures, and a snapshot uploaded with non-canonical bytes.
- **CI**: an engine-image smoke job proves `role=all|server|webui` and legacy auto-detect boot; a full benchmark re-run was deferred.

## v1.2.1 — 2026-08-25 · Phase 55
### Added
- **Deferred items closed**: `av context diff`, hash-verified idempotent `av registry restore`, a full `av webhooks` CLI and a published `.avh` v2 JSON Schema.

### Changed
- **`av_sdk.Repo`** calls the internal commit/status seam directly instead of shelling out, so relative paths resolve against the repo.
- **Dependabot removed** by owner decision; all 16 open PRs closed.

### Fixed
- **`TokenGate` race**: it consumed the one-time `?av_token=` param in a `useEffect`, after child effects had already fetched unauthenticated; consumption moved to the render phase.

## v1.2.0 — 2026-08-25 · Phase 54
Autonomous Loop: agent plumbing, runs, `.avh` v2 context memory and guardrails.

### Added
- **Agent plumbing**: global `--output json` with one envelope shape and a documented exit-code registry.
- **`av_sdk`** (`from av_sdk import Repo`): a context-managed handle over status/add/commit/push/log/diff/run tracking.
- **Runs**: a `runs` concept linking commits to a run, with server CRUD, metric summaries, an append-only event stream and signed webhooks on push/run events.
- **`.avh` v2**: run lineage, a semantic diff summary against the parent, a replay recipe and append-only notes, with `av context note/show/diff/export`; a new `semdiff.py` powers it and `av diff`.
- **Loop hardening**: `.av/policies.json` promotion policies (`av promote`/`av policy`), an audit trail on all mutations and `av watch`, a stdlib polling auto-committer.
- **WebUI**: a Runs tab with status colors, metric summaries and a live activity badge.

### Fixed
- **Found in verification**: an un-awaited async event flush and orphaned delivery sessions with zero webhooks.

## v1.1.13 — 2026-08-24 · Phase 53
### Added
- **`av --version`**: the wheel-smoke job revealed the flag never existed.
- **Branch protection**: `master` requires all 11 Tests jobs and forbids force-push and delete; the 16 open Dependabot PRs were rebased.

### Fixed
- **Lightning checkpoints** landed outside any `av` repo on CI; the smoke test pins a `default_root_dir` inside the repo.

## v1.1.12 — 2026-08-24 · Phase 52
The first CI run of the deep e2e layer caught two real product bugs.

### Fixed
- **Protected mode broke the browser UI (severity 7)**: auth middleware ran after CORS, so preflights 401'd without CORS headers and the dashboard stayed empty; middleware order is now explicit (rate-limit, CORS, auth).
- **Lightning checkpoint callback** fires before the file is written, so the plugin crashed staging a missing path; it now filters to existing files and picks up stragglers on the next save.
- **Release-smoke jobs** used relative paths after `cd`; switched to absolute paths.

## v1.1.11 — 2026-08-24 · Phase 51
### Added
- **`e2e-suite` job**: five real scenarios against live Postgres + Redis: clone/diverge/conflict/merge, offline-queue-then-drain, legacy-volume healing, Protected-mode onboarding and a zero-grace GC drill.
- **Windows live layer**: the server suite also runs against native Windows Postgres/Redis, and smoke jobs install the real wheel/sdist into clean venvs for an offline round trip.
- **Real framework wiring**: plugin tests run a genuine one-epoch Lightning loop.

### Fixed
- **Test flake**: a substring collision with a random hash in an assertion; a repo-wide sweep found no others.

## v1.1.9a — 2026-08-24 · Phase 50
### Added
- **Embedded PostgreSQL 15** lets the full server suite (56 tests) run live locally for the first time.

### Fixed
- **Scoped-import no-op**: `commit_scoped` emptied the index before `add`, erasing the baselines that make an unchanged re-import a no-op; it now keeps the baseline and scopes from what the add touched.
- **Test defects**: three attribution tests 401'd themselves, and a schema-heal test had never run due to a wrong import, exposing a partially-restored `alembic_version` that replayed migrations against live tables (now detected).

## v1.1.9 — 2026-08-23 · Phase 49
### Added
- **Scoped plugin imports**: `commit_scoped()` snapshots the index and commits only the import's own paths, so imports and checkpoint callbacks no longer sweep human-staged files into machine commits.

### Fixed
- **Schema-less server behind a green health check (severity 9)**: `_apply_schema()` ran Alembic in a non-committing connection, so every `CREATE TABLE` was rolled back; it now uses `engine.begin()` with a source-level guard test.
- **Docker Edge build**: a cp312 wheel on a 3.11 runtime image; the runtime is now 3.12.

## v1.1.8 — 2026-08-23 · Phase 48
### Added
- **Per-user access tokens**: `AV_AUTH_USERS` (a `{username: token}` map) authenticates alongside the owner secret and stamps the commit author; `av auth add-user/list-users/remove-user` manage it. Single-token and Anonymous modes stay byte-compatible.
- **Merge visualization**: the commit graph draws one edge per parent so merges no longer look linear.
- **Stack-free migration proof**: the full Alembic chain rendered in offline SQL against a Postgres dialect.

### Fixed
- **CDC test flake** (~7%): small random inputs can legitimately give one chunk; the input is now deterministic.
- **`.env` was not gitignored.**

## v0.x — Phases 1–47
Pre-versioned build-out, oldest first. Phases 37–42 were the v1.1.1 cycle.

- **Phase 1 — C++ hashing core**: a thread-safe SHA-256 engine with parallel tree hashing over 8MB chunks.
- **Phase 2 — CLI and LFS pointers**: a `.av/index` staging manager and LFS-style `.av-pointer` files for large objects.
- **Phase 3 — Content-addressable storage**: SHA-256 dedup with atomic writes and FastAPI streaming upload/download and branch endpoints.
- **Phase 4 — Database and cache**: a PostgreSQL commit DAG/branch/metadata schema with `redis-stack-server` caching.
- **Phase 5 — Safetensors and Merkle trees**: per-layer hashing of `.safetensors` (up to 99% saved when only heads change) and a Postgres Merkle-tree DAG.
- **Phase 6 — Scalability and GC**: a RedisBloom filter for O(1) existence checks and mark-and-sweep GC over Merkle trees.
- **Phase 7 — Experiment tracking**: `--tag`/`--metric` bind tracking data into atomic commits.
- **Phase 8 — Codebase visualization**: `av graph` maps AST calls, dependencies and docstrings into an Obsidian vault.
- **Phase 9 — Web UI dashboard**: a Next.js dashboard with an SVG commit DAG, Recharts metrics and a 15 s auto-refreshing API, shipped as its own Docker service via `av webui`.
- **Phase 10 — Integrity and offline resilience**: `av add` only restages changed hashes, and offline commits queue in `.av/pending_push` for `av push` and auto-retry.
- **Phase 11 — Agent context handoff**: the `.avh` JSON snapshot and `av handoff` (with `--diff-weights` per-layer change reports, `log`/`show`) for a successor agent.
- **Phase 12 — Hardening**: a GC grace period for in-flight uploads, batched Merkle resolution (no N+1), `os.stat`-only change detection, atomic crash-safe writes, idempotent 409 pushes and out-of-order push handling.
- **Phase 13 — Visual weight diffing**: a client-side per-layer heatmap tab, plus a fix for commits with layer-split files never syncing (objects now upload before the commit) and for layer hashes never persisted to the index.
- **Phase 14 — Per-project registry**: a stable `project_id`/`project_name` namespaces branch refs, with a Projects tab, `av config --remote-url` and a no-rebuild `av webui`.
- **Phase 15 — Framework plugins**: `AetherVaultCallback`/`AetherVaultTrainerCallback` for Lightning and Transformers as optional extras.
- **Phase 16 — Dataset auto-logging and imports**: opt-in `dataset_paths`, an MLflow `import_run()` and `av import-lightning|transformers|mlflow`; an empty MLflow run now gives a clear error.
- **Phase 17 — Test suite and diagnostics**: a 45-test pytest suite, read-only `av doctor`, dev-only `av test` and a CI workflow; `av checkout` now restores `code` files, which `av add` never stored.
- **Phase 18 — `av doctor --fix`**: repairs orphaned pointers, interrupted-write leftovers and unrecoverable queue entries, with `--dry-run` previews.
- **Phase 19 — Coverage gaps closed**: `av_server` tests, a Vitest suite and a `plugin-tests` CI job; `av test --webui` now resolves `npm.cmd` on Windows.
- **Phase 20 — Plugin tests against real libraries**: the always-skipped plugin tests ran for real (88 passed, 20 skipped).
- **Phase 21 — Server tests on live Docker**: 17 server tests ran against Postgres + Redis, fixing a GC cutoff computed from a naive UTC datetime read as local time.
- **Phase 22 — Combined test maximum**: venv plus live stack ran together (105 passed, 3 permanent skips) and a collection-time reachability race became a lazy check.
- **Phase 23 — Webui component and E2E tests**: 27 RTL tests and Playwright E2E against a real compose stack, plus a `next build` fix for a Vitest-only type suppression.
- **Phase 24 — Speed fixes**: per-file index saves, duplicate ref reads, whole-ref stats and webui rebuilds fixed, with `av doctor --speed`, dev-only `av test --speed` and a Git LFS/DVC comparison script.
- **Phase 25 — Benchmark suite**: `av benchmark` (`--only`/`--vs`/`--markdown`) with 8 benchmarks vs Git LFS, DVC and MLflow in `BENCHMARKS.md`; `add()` no longer stores the whole file alongside layers (162.5MB to 36.7MB), and cold clone honestly read N/A without `clone`/`pull`.
- **Phase 26 — Performance pass**: no-op `add` ~875 to ~550-625 ms via lazy imports, and `commit` ~2,934 to ~1,357-2,532 ms via a batch existence check and parallel uploads.
- **Phase 27 — Init UX, packaging, auto-update**: a `rich`/`questionary` `av init`, an interactive REPL, setuptools-scm versioning with cibuildwheel and a tag-triggered PyPI + GHCR release, and `av update` with a 12 h-cached check; the REPL no longer crashes on Git Bash.
- **Phase 28 — Docker auto-update**: a release compose file for pip users, `av update --docker` that removes only the superseded image by ID, and rolling `:edge` builds on push (`:latest` only on tags).
- **Phase 29 — Init polish, ignore, stash**: `.avignore` with `av file --avignore`, `av unstage` and `av stash push/list/pop/apply/drop` (fixing a stash-pop baseline bug and same-second ordering).
- **Phase 30 — Webui theme and panels**: a real logo, a single neon-orange accent, dedicated Commits, Branches, Metrics and Storage panels and per-tab titles.
- **Phase 31 — Test-count badge**: `av test` parses pytest's summary to rewrite the README badge on full runs only.
- **Phase 32 — Benchmark regression tracking**: `--save-json`/`--baseline` with a 1.5x threshold, a `gc_throughput` benchmark, a regenerated report preamble and six new test files.
- **Phase 33 — Protected access token**: an optional shared-secret mode (`av auth set-token/clear/status`) with a webui `TokenGate`, a fix for commits with a stale token never queueing, a one-call weight-diff endpoint and an atomic `Index.save()`.
- **Phase 34 — Auto-update wired up**: a new `run()` entry point actually calls `maybe_auto_update()` once per process (still off by default) and checks the upgrade's return code.
- **Phase 35 — Short-hash checkout**: `av checkout` and `av handoff --since` accept unique commit prefixes, with a clear ambiguity error.
- **Phase 36 — LICENSE and PyPI metadata**: a PolyForm Noncommercial LICENSE, real PyPI metadata, and an sdist slimmed from 64.7 MB to 761 KB.
- **Phase 37 — `av log`** (v1.1.1 cycle): offline git-style commit history (`--limit`, `--branch`, `--all`).
- **Phase 38 — Enterprise hidden from init** (v1.1.1 cycle): interactive `av init` always picks Local; `--mode enterprise` still falls back to Local.
- **Phase 39 — `av clone` / `av pull`** (v1.1.1 cycle): self-sufficient clone and fast-forward-only pull (`--force`) that stores diverged commits locally, via a shared `_materialize_tree()`.
- **Phase 40 — `av merge`** (v1.1.1 cycle): three-way merge with two-parent commits (new `extra_parents` column) and `--ours`/`--theirs`, aborting on conflicts; the Web UI graph showed merges as linear until Phase 48.
- **Phase 41 — CDC chunk dedup** (v1.1.1 cycle): C++ gear-hash content-defined chunking (512KB-8MB) for `.pt`/`.pth`/`.ckpt`, with checkout/pull/merge/doctor/GC made chunk-aware.
- **Phase 42 — `.avattributes`** (v1.1.1 cycle): per-path `no-chunk` and `no-layer-split` directives, written by `av file --avattributes`.
- **Phase 43 — CI green again**: pytest `pythonpath`, an explicit `AV_DATA_DIR` for webui-e2e, Node-24 action majors and a README in every top-level folder.
- **Phase 44 — Governance**: CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, templates, VERSIONING.md (deprecation policy since v1.1.1) and per-tag GitHub Releases.
- **Phase 45 — CI-caught test defects**: a 3.10 eager-annotation crash, a missing `json` import and a stale Playwright selector fixed, plus `scripts/check_eager_annotations.py`.
- **Phase 46 — Hardening cycle**: Alembic-owned schema with legacy-volume healing, a webui-origin CORS default and a GC rate limiter, cp310-cp314 wheels, a `main.py` split into `core.py` plus eight `cmd_*.py` modules and a pytest skip-reason summary.
- **Phase 47 — Shell banner and `env.py` fix**: a framed logo banner with an auto version corner, and an `async`-in-`def` SyntaxError in the migration runner that broke every DB-backed test (the guard test now `compile()`s the source).
