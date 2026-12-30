# Writing a plugin

A plugin is a Python package (or a program that speaks the process protocol) with a `plugin.json`. The SDK needs only
the standard library and is Apache-2.0, so your plugin keeps the licence you choose. (Draft, waiting for legal review.)

```bash
pip install aether-vault-plugin-sdk
av plugin new my-source --publisher "Your Name"
cd my-source
av plugin test .             # manifest and conformance tests
av plugin docs .             # write its README from the manifest
```

## The contract

| Class | Methods |
|---|---|
| `Source` | `detect`, `inspect`, `revisions`, `files`, `open`, `runs`. None may change the source |
| `Destination` | `check`, `put`, `finish`. It never replaces what is there without being told to |

The conformance tests (`av_plugin_sdk.testing.SourceConformance`) check that detecting changes nothing, parents come
first, the order is stable, a run resumes after a given revision, files can be read from an offset, unknown metadata is
kept and bad paths are refused. AV's own sources pass the same tests.

```python
import pytest
from av_plugin_sdk.testing import SourceConformance

class TestMySource(SourceConformance):
    @pytest.fixture(autouse=True)
    def sample(self, tmp_path):
        self.folder = tmp_path      # build a small source here

    def make_source(self, context):
        return MySource(context)

    def location(self):
        return str(self.folder)
```

## The manifest

`plugin.json` names the id, version, SDK range, kind, entry, permissions, licence, publisher and how it was tested
(`live`, `local-server`, `emulator` or `recorded`). The schema is `plugin-1.0` in the
[JSON schemas](../reference/json-schemas.md). Unknown fields are ignored; an unknown `manifest_version` is refused.

## Other languages

AV talks to a plugin over JSON lines on standard input and output (`plugin-protocol-1.0`); file bytes go through a
private folder. An entry may be an executable; a C++ example is in `examples/plugin-native/`. A second Python example
is `examples/plugin-csv-registry/`.

The answer to `hello` carries the protocol version and, optionally, the mapping table as `mapping`; without it AV
cannot say in a report what such a plugin keeps or loses.
