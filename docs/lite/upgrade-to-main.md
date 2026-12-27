# Upgrade to AV Main

Upgrading adds software. It does not migrate your repository.

## What never happens

- No commit, object, branch or tag is rewritten.
- Your project identity does not change.
- You do not export or import anything.
- You do not need a server to keep working locally.

## Upgrade

```bash
av edition --set main
```

`av` shows the `pip` command and asks before it runs it. In scripts, add `--yes`.

## Check first

```bash
av upgrade check
```

The check lists what your repository contains and ends with `No repository conversion needed.` `av upgrade apply`
does the same install and then adds the format number if it is missing.

## Switch back

```bash
av edition --set lite
```

This hides the AV Main commands. It removes nothing. `av edition --set auto` follows what is installed.

## AV Driver

Upgrading brings the Driver with it, still inactive. Going back to Lite keeps it installed and working.
