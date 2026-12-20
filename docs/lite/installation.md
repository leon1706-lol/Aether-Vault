# Install AV Lite

```bash
pip install aether-vault-lite
```

You need Python 3.10 to 3.14 on Windows, macOS or Linux. It is free for noncommercial use (PolyForm Noncommercial);
for work use, read [the license](../about/license.md) first.

Install into a virtual environment, so an older `av` elsewhere on the computer cannot get in the way:

```bash
python -m venv venv
source venv/bin/activate        # Windows PowerShell: venv\Scripts\Activate.ps1
```

## The three ways to install

| You want | Command |
|---|---|
| AV Lite | `pip install aether-vault-lite` |
| AV Lite and AV Main | `pip install aether-vault` |
| Everything, with all integrations | `pip install "aether-vault[all]"` |

## Check what you have

```bash
av edition
av --help
```

`av edition` says which edition is active. `av --help` lists only the commands you can use.

## What gets installed

AV Lite installs the engine and a small set of libraries. It installs no web server and no database library. The
exact list, with hashes, is in `requirements/lock/lite.txt` in the source repository. Use it when you need the same
install every time:

```bash
pip install --require-hashes -r requirements/lock/lite.txt
```

## Upgrading from 1.13 or older

Version 1.14 split the package in two. Remove the old one first, once:

```bash
pip uninstall -y aether-vault
pip install aether-vault
```

Use `aether-vault-lite` in the second line if you only want AV Lite. If `av` stopped working after an upgrade,
repair it:

```bash
pip install --force-reinstall --no-deps aether-vault-lite
```

## Uninstall

```bash
pip uninstall aether-vault-lite
```

Uninstalling never touches your repositories. The `.av` folder in each project stays as it is.

## How light is it?

Measured on one desktop (AMD Ryzen 9 9950X3D, 32 GB, NVMe, Windows 11), median of five runs. Your numbers will differ.

| What | Measured |
|---|---|
| Installed size, with dependencies | 49 MB |
| `av --version` | 5 ms |
| `av status`, 1,000 files | 30 ms (first run 41 ms) |
| Background processes | none |
| Peak memory of add and restore | 61 MB |
| Add and commit a 2 GB checkpoint | 3.4 s |
| Restore it | 2.8 s |
