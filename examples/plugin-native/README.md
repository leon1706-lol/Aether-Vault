# A source plugin in C++

A plugin does not have to be written in Python. This one is a program that answers the process protocol
(`python/av_cli/schemas/plugin-protocol-1.0.schema.json`) on standard input and output and hands file bytes over through
the folder it is started in.

```bash
c++ -std=c++17 -I ../../src folder_source.cpp -o folder_source
```

`-I` names the folder that holds `json.hpp` (nlohmann/json, MIT). The manifest's `entry` is the file name of the program
(`folder_source.exe` on Windows), and a plugin that starts a program has to ask for the `subprocess` permission.
`tests/plugin_sdk/test_native_example.py` builds it and runs the same conformance tests every Python adapter passes.
