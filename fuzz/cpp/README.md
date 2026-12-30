# fuzz/cpp

libFuzzer harnesses for the native core, built and run by the `libfuzzer-cpp` job in `.github/workflows/fuzz.yml`.

| Harness | Property |
|---|---|
| `sha256_fuzz.cpp` | the digest does not depend on how input is split across `update()` calls, and the dispatched backend agrees with the scalar one |
| `http_fuzz.cpp` | the HTTP/1.1 response parser and chunked decoder parse within the body limit or throw, for any read sizes |
| `inflate_fuzz.cpp` | the zlib decompressor inflates within its cap or throws |
| `relpath_fuzz.cpp` | a path the rules accept has no absolute, backslash, `.`, `..` or empty component |
| `readplan_fuzz.cpp` | the AV Driver's read planner covers exactly the asked bytes, or refuses because one is missing |
| `mount_index_fuzz.cpp` | the AV Driver's mount index reader reads inside its bytes, or refuses |
| `ipc_frame_fuzz.cpp` | the C client's frame decoding answers, refuses or throws, and reads a payload only when signed |
| `cdc_fuzz.cpp` | every cut from `src/cdc.h`'s `CdcCutter` respects min/max (the final chunk stays below max + min), cuts are strictly increasing and inside the input, and a second pass reproduces them |

```bash
clang++ -std=c++17 -O1 -g -fsanitize=fuzzer,address,undefined -Isrc fuzz/cpp/sha256_fuzz.cpp src/sha256*.cpp -o fuzz_sha256
clang++ -std=c++17 -O1 -g -fsanitize=fuzzer,address,undefined -Isrc fuzz/cpp/cdc_fuzz.cpp -o fuzz_cdc
./fuzz_cdc -max_total_time=60 corpus-cdc/
# http, inflate, relpath: same command, plus the sources the harness calls and -pthread
clang++ -std=c++17 -O1 -g -fsanitize=fuzzer,address,undefined -Isrc fuzz/cpp/http_fuzz.cpp src/net_http.cpp src/sha256*.cpp -o fuzz_http -pthread
```

Clang is required (it is not available on the Windows dev box); CI runs them for two minutes each.
