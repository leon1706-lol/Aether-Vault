# Quiet mode

```bash
av quiet status
av quiet on --for 2h
av quiet off
av quiet auto --add game.exe     # the default, with your own programs
```

In `auto`, quiet mode is active while a full-screen program or presentation is in front (Windows), one of your listed
programs runs, free memory is under 1 GB, or the computer runs on battery; it stays for 60 seconds after the last trigger.
It is part of AV Lite and works without the Driver.

While quiet: nothing is fetched ahead, the Driver's memory cache is emptied, background uploads wait (unless half the room
for unsent data is used), the weekly self-check is skipped, an unused runtime ends within seconds, and the `av` helper
process ends and is not started again. The runtime also lowers its priority: below normal on Windows, batch scheduling and idle disk access on Linux. On macOS only the work pauses. Reads and everything you start
yourself go on; nothing is stopped and nothing is lost. A program's own graphics memory stays the program's.

`av driver off` is the stronger switch: it ends the Driver completely. Unsaved overlay changes stay on disk.
