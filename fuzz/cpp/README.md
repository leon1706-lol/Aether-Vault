# fuzz/cpp

libFuzzer harnesses for the native core, built and run by the `libfuzzer-cpp` job in `.github/workflows/fuzz.yml`.

| Harness | Property |
|---|---|
| `sha256_fuzz.cpp` | the digest does not depend on how input is split across `update()` calls, and the dispatched backend agrees with the scalar one |
| `cdc_fuzz.cpp` | every cut from `src/cdc.h`'s `CdcCutter` respects min/max (the final chunk stays below max + min), cuts are strictly increasing and inside the input, and a second pass reproduces them |

```bash
clang++ -std=c++17 -O1 -g -fsanitize=fuzzer,address,undefined -Isrc fuzz/cpp/sha256_fuzz.cpp src/sha256*.cpp -o fuzz_sha256
clang++ -std=c++17 -O1 -g -fsanitize=fuzzer,address,undefined -Isrc fuzz/cpp/cdc_fuzz.cpp -o fuzz_cdc
./fuzz_cdc -max_total_time=60 corpus-cdc/
```

Clang is required (it is not available on the Windows dev box); CI runs them for two minutes each.
