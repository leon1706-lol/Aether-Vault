"""`hf://`, `lakefs://`, `oci://` and `ollama://` as folder sources, against the servers of the adapters' own tests."""
import hashlib
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

import test_adapter_huggingface as hf
import test_adapter_lakefs as lake
import test_adapter_oci as oci
from av_integrations import remotes_io
from av_integrations.remotes_io import SourceError
from av_integrations import mount_source
from av_plugin_sdk import errors


def serve(handler, **state):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    for name, value in state.items():
        setattr(server, name, value)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def server(request):
    made = []

    def start(handler, **state):
        found, host = serve(handler, **state)
        made.append(found)
        return host

    yield start
    for one in made:
        one.shutdown()
        one.server_close()


def whole(source, entry):
    return b"".join(source.read(entry.path, entry.version, n, 7) for n in range(0, entry.size, 7))


def refused(reason, url, env=None):
    with pytest.raises(SourceError) as caught:
        remotes_io.open_source(url, True, env or {})
    assert caught.value.reason == reason, caught.value


@pytest.fixture(autouse=True)
def _commit_id(monkeypatch):
    monkeypatch.setattr(hf.Hub, "info", {**hf.Hub.info, "sha": hf.C2})


def test_a_hub_revision_is_a_folder(server):
    env = {"HF_ENDPOINT": "http://" + server(hf.Hub)}
    source = remotes_io.open_source("hf://ann/tiny", True, env)
    files = list(source.entries())
    assert files and not source.writable
    for entry in files:
        data = whole(source, entry)
        kind, _, value = entry.version.partition(":")
        assert len(data) == entry.size and mount_source._digest(kind, data) == value
        assert source.stat(entry.path) == entry and source.read(entry.path, entry.version, 0, 0) == b""
        assert source.content_hash(entry.path, entry.version) == (value if kind == "sha256" else None)
    assert source.stat("nothing") is None
    with pytest.raises(SourceError, match="changed"):
        source.read(files[0].path, "sha256:" + "0" * 64, 0, 1)
    with pytest.raises(SourceError):
        source.put("a", None, None)
    with pytest.raises(SourceError):
        source.delete("a", "v")
    refused("invalid", "hf://a/b/c/d/e", env)
    refused("not_found", "hf://ann/missing", env)


def test_a_wrong_small_file_is_refused(server, monkeypatch):
    env = {"HF_ENDPOINT": "http://" + server(hf.Hub)}
    source = remotes_io.open_source("hf://ann/tiny", True, env)
    small = next(e for e in source.entries() if e.version.startswith("git-blob:"))
    monkeypatch.setattr(source, "_fetch", lambda item, start, length: b"x" * length)
    with pytest.raises(SourceError, match="does not match"):
        source.read(small.path, small.version, 0, small.size)


def test_a_lakefs_branch_below_a_prefix(server):
    env = {"LAKECTL_SERVER_ENDPOINT_URL": "http://" + server(lake.Handler, state=lake.world()) + "/api/v1",
           "LAKECTL_CREDENTIALS_ACCESS_KEY_ID": "a", "LAKECTL_CREDENTIALS_SECRET_ACCESS_KEY": "b"}
    source = remotes_io.open_source("lakefs://repo/main/data", True, env)
    names = [e.path for e in source.entries()]
    assert names == ["a.bin", "multi.bin"] and source.revision == "m1"
    a = source.stat("a.bin")
    assert a.version == f"md5:{lake.MD5}" and whole(source, a) == lake.DATA
    multi = source.stat("multi.bin")
    assert multi.version == f"m1:{len(lake.DATA)}" and whole(source, multi) == lake.DATA
    refused("invalid", "lakefs://repo", env)
    refused("invalid", "lakefs://repo/main")
    refused("not_found", "lakefs://repo/nowhere", env)
    by_id = "f" * 64
    assert remotes_io.open_source(f"lakefs://repo/{by_id}", True, env).revision == by_id


def test_an_oci_tag(server):
    host = server(oci.Registry)
    env = {"AV_OCI_PLAIN_HTTP": "1"}
    source = remotes_io.open_source(f"oci://{host}/team/model:v1", True, env)
    model = source.stat("model.gguf")
    assert whole(source, model) == oci.WEIGHTS
    assert source.content_hash("model.gguf", model.version) == hashlib.sha256(oci.WEIGHTS).hexdigest()
    refused("invalid", f"oci://{host}/team/model:all", env)
    refused("not_found", f"oci://{host}/team/model:gone", env)
    refused("invalid", "oci://nope", env)


def test_a_local_ollama_model(tmp_path):
    weights = b"GGUF" + bytes(100)
    digest = hashlib.sha256(weights).hexdigest()
    (tmp_path / "blobs").mkdir()
    (tmp_path / "blobs" / f"sha256-{digest}").write_bytes(weights)
    folder = tmp_path / "manifests" / "registry.ollama.ai" / "library" / "tiny"
    folder.mkdir(parents=True)
    (folder / "latest").write_text(json.dumps({"layers": [{"mediaType": "application/vnd.ollama.image.model",
                                                           "digest": f"sha256:{digest}", "size": len(weights)}]}))
    source = remotes_io.open_source("ollama://tiny", env={"OLLAMA_MODELS": str(tmp_path)})
    assert {e.path for e in source.entries()} >= {"manifest.json"}
    blob = next(e for e in source.entries() if e.version == f"sha256:{digest}")
    assert whole(source, blob) == weights
    refused("not_found", "ollama://other", {"OLLAMA_MODELS": str(tmp_path)})
    (tmp_path / "blobs" / f"sha256-{digest}").unlink()
    with pytest.raises(SourceError):
        source.read(blob.path, blob.version, 0, 4)


class _Stream:
    def __init__(self, error):
        self.error = error

    def __enter__(self):
        raise self.error

    def __exit__(self, *args):
        return False


def test_a_failing_download_says_why(server, monkeypatch):
    source = remotes_io.open_source("hf://ann/tiny", True, {"HF_ENDPOINT": "http://" + server(hf.Hub)})
    large = next(e for e in source.entries() if e.version.startswith("sha256:"))
    for error, reason in ((errors.AuthError("no"), "denied"), (ConnectionResetError("gone"), "unavailable")):
        monkeypatch.setattr(source._adapter, "open", lambda item, offset, error=error: _Stream(error))
        with pytest.raises(SourceError) as caught:
            source.read(large.path, large.version, 0, 4)
        assert caught.value.reason == reason


def test_the_private_address_switch_and_a_short_download(server, monkeypatch):
    env = {"HF_ENDPOINT": "http://" + server(hf.Hub), "AV_SOURCE_ALLOW_PRIVATE": "1"}
    source = remotes_io.open_source("hf://ann/tiny", env=env)
    large = next(e for e in source.entries() if e.version.startswith("sha256:"))
    assert source.read(large.path, large.version, 0, large.size + 100) == whole(source, large)


def test_a_store_that_cannot_be_read_is_unavailable(tmp_path, monkeypatch):
    from av_integrations.adapters.modelapps import OllamaSource

    def broken(self, revision):
        raise PermissionError("locked")

    monkeypatch.setattr(OllamaSource, "files", broken)
    refused("unavailable", "ollama://tiny", {"OLLAMA_MODELS": str(tmp_path)})


def test_an_unreachable_server_is_unavailable():
    refused("unavailable", "hf://ann/tiny", {"HF_ENDPOINT": "http://127.0.0.1:9"})
