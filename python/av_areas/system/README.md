# system

This computer, its background parts and the installed software: edition and upgrade, hardware and device,
quiet mode, the workspace bucket, the local backend and its Docker start-up, the daemon, `watch`, `doctor`, `ask`, the AV Driver commands (`command/driver/`, one file per group, and `command/fs.py`), docs
maintenance, completion, help, the code graph (`graph`), the dashboard (`webui`) and, for a source checkout,
`test`, `benchmark` and `prove` (these three act on the checkout, not on a vault, so they declare no operation).
The daemon's own process stays in `av_cli/daemon.py`: it is the command line running commands.
The Driver's and `av update`'s work is in `service/driver_*.py` and `service/update.py`; their commands only take
options, ask and print, and hand in what only the command line has (the Driver's API, the terminal, PyPI).

Example: `av hardware profile --set lowmem` lowers memory use; `av capabilities` shows what can be used here.

Needs: nothing from other areas.
