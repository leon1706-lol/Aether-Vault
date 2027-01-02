# system

This computer, its background parts and the installed software: edition and upgrade, hardware and device,
quiet mode, the workspace bucket, the local backend and its Docker start-up, the daemon, `watch`, `doctor`, `ask`, the AV Driver commands (`command/driver/`, one file per group, and `command/fs.py`), docs
maintenance, completion and help.
The daemon's own process stays in `av_cli/daemon.py`: it is the command line running commands.

Example: `av hardware profile --set lowmem` lowers memory use; `av capabilities` shows what can be used here.

Needs: nothing from other areas.
