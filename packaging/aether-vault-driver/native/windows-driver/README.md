# avfltr.sys

A file system minifilter: in an AV Driver mount with `--guarantee complete`, opening a file for reading goes to its
verified local copy, for Dokany and ProjFS mounts alike. **Not released** and not part of any package: it has no
signature. Everything works without it.

- `avfltr.c`, `avfltr.h`: the filter and its messages. `av_driver/kernel_windows.py` is the client.
- `build.py --wdk <kit> --out <folder> --analyze`: builds it unsigned with the compiler's static analysis. The kit can be
  the unpacked NuGet package `Microsoft.Windows.WDK.x64` (no administrator needed).
- `tests/vm_test.py`: run only inside a disposable Windows virtual machine.

The filter opens only the very file that was offered: a link put where a copy was is refused, not followed.

A redirection applies only to the same user, not to a more privileged program of that user, ends with the connection that
made it, and never affects an open that could change the file.
