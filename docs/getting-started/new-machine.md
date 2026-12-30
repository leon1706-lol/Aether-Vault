# Moving to a new developer machine

This is the path from an old machine to a working Aether-Vault checkout on a new one, built
for a workstation (Ryzen 9 9950X3D, 32 GB DDR5, RTX 5080) but valid for any Windows box. It
is the same shape as aether-quant's `aq migrate`: git carries the history, `av migrate`
carries everything git does not, and every copied file is checked against a sha256 manifest.

What moves and what does not:

| Carried by | What |
|---|---|
| git (`repo.bundle`, then GitHub) | every commit, branch and tag |
| `av migrate` area `repo` | ignored and untracked files: `.av/`, `.claude/`, `.env` (with `--include-secrets`), the Obsidian vault, `bench-warm.json` |
| `av migrate` area `av_home` | `~/.aether-vault/` user config (and the login session with `--include-secrets`) |
| `av migrate` area `claude` | Claude Code memory and plans for this project, remapped to the new path |
| rebuilt on the new machine | `venv/`, `build/`, compiled `*.pyd`, `webui/node_modules/`, `_version.py` |
| not carried | Docker volumes and images (a fresh stack; see below), the NVIDIA driver, `.wslconfig` |

This carries an AV project to another computer. It is not the same as moving from another tool, which is
[`av migrate PATH`](../integrations/migrate.md).

## 1. On the old machine

Commit everything first: the bundle carries commits only (`--allow-dirty` copies modified
tracked files as plain files instead).

```
av migrate export --dest D:/ --dry-run
av migrate export --dest D:/
av migrate verify --manifest D:/av-transfer/manifest.json
```

`export` writes `D:\av-transfer\` (`repo.bundle`, `manifest.json`, `README.txt` and the
copied files by area). An interrupted export resumes: identical files are skipped. Secrets
are left out and listed as "copy by hand"; add `--include-secrets` only for a drive you
control, and wipe `av-transfer` after the import.

A FAT32 stick cannot hold a file of 4 GiB or more: `export` refuses before copying anything.
Use NTFS or exFAT for large checkpoints, or `--only` to leave them out.

If the registry stack is running and you want its data too, add `--registry-backup`: it
wraps `av admin backup create` against the compose containers. Without Docker the export
says so and goes on; a fresh registry is rebuilt by `av push` from any clone.

## 2. On the new machine

```
powershell -File scripts\new_pc_setup.ps1
powershell -File scripts\new_pc_setup.ps1 -InstallTools
powershell -File scripts\new_pc_setup.ps1 -Project -RepoPath D:\aether-vault -FromBundle E:\av-transfer\repo.bundle
```

`-Check` (the default) reports what is missing. `-InstallTools` installs it with winget and
asks you to accept each license (it never installs the GPU driver: use nvidia.com/drivers,
R595 or newer for the CUDA 13.2 build of torch). `-Project` clones the bundle, points
`origin` at GitHub, builds `venv`, installs torch from the CUDA index, installs the project
with every research extra (this compiles the C++ core, so Visual Studio Build Tools with the
C++ workload must be present) and runs `av doctor` and `av hardware show`.

Then, from the new checkout:

```
av migrate import --source E:/ --repo D:/aether-vault --yes
av migrate verify --manifest E:/av-transfer/manifest.json --repo D:/aether-vault
```

`import` re-hashes every file first and writes nothing if any is missing or corrupt. Claude
Code's memory is written under the new path's project key with the old paths rewritten; the
old key's folder is kept as it was. `verify` re-hashes all three areas in place.

## 3. Prove the machine

```
av hardware show
av hardware verify --save
av hardware profile --set workstation
```

`hardware verify` checks that every native SHA-256 backend (scalar and SHA extensions)
returns the same digest as `hashlib` for the same buffer, that CUDA is visible with the right
architecture (`sm_120` on the RTX 5080), that a 2048x2048 GPU matmul matches the CPU's, that a
bf16 autocast step is finite, and that array comparison agrees on both devices. It exits 15
(`validation`) if any check fails; without a GPU the CUDA checks are skipped, not failed.
`--save` writes `~/.aether-vault/hardware/<host>-verify.json`.

`hardware profile --set workstation` makes the workstation profile the default for every `av`
command on this machine (see "Performance profiles" in `development/infrastructure.md`).

## 4. Tests and the registry stack

```
av test --workers auto
av benchmark
```

`--workers auto` runs the suite in parallel pytest-xdist workers (min of physical cores and
RAM GB // 2) and then runs the tests marked `serial` alone. The registry stack uses a
workstation memory preset:

```
copy docker\workstation.env.example .env
docker compose up -d
```

Set `[wsl2] memory=16GB` in `%USERPROFILE%\.wslconfig` first (then `wsl --shutdown`).

## 5. Last check

Open Claude Code in the new folder and confirm its memory loaded (`MEMORY.md` index). If it
did not, the project key under `~/.claude/projects/` does not match the new path: re-run
`av migrate import` with the right `--repo`.
