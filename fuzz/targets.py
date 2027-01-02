"""Fuzz targets: each takes arbitrary bytes and may raise only its documented validation
errors. `fuzz/run_fuzz.py` drives them with Atheris on CI (Linux); `tests/test_fuzz_targets.py`
drives the same functions with hypothesis everywhere. Add a target here, give it >= 4 seeds in
`fuzz/corpus/<name>/`, and `tests/test_fuzz_targets.py` picks it up."""
from __future__ import annotations

import io
import contextlib
import itertools
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging" / "aether-vault-plugin-sdk"))


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _json(data: bytes):
    try:
        return json.loads(_text(data))
    except (ValueError, RecursionError):
        return None


def pointer(data: bytes) -> None:
    from av_engine.pointer import create_pointer, parse_pointer

    parsed = parse_pointer(_text(data))
    if parsed and "original_path" in parsed and len(parsed["hash"]) == 64:
        try:
            again = parse_pointer(create_pointer(Path(parsed["original_path"]), parsed["hash"], parsed["size"]))
        except ValueError:
            return
        assert again and again["hash"] == parsed["hash"] and again["size"] == parsed["size"]


def gitignore(data: bytes) -> None:
    from av_engine import ignore

    rules = ignore._parse_gitignore_lines(_text(data).splitlines())
    for path in ("a", "a/b.txt", "dir/sub/f.pt", ".hidden"):
        ignore._is_gitignored(path, path.rsplit("/", 1)[-1], False, rules)


def avignore(data: bytes) -> None:
    from av_engine import ignore

    patterns = [line.strip() for line in _text(data).splitlines() if line.strip() and not line.startswith("#")]
    for name in ("a.pt", "dir", "x.tmp"):
        ignore._matches_avignore(name, patterns)


def avattributes(data: bytes) -> None:
    from av_engine import attributes

    rules = []
    for line in _text(data).splitlines():
        parts = line.split()
        if parts and not line.lstrip().startswith("#"):
            rules.append((parts[0], set(parts[1:]) & attributes.KNOWN_FLAGS))
    for path in ("m.safetensors", "a/b/c.parquet", "x"):
        attributes.flags_for(rules, path)


def daemon_frame(data: bytes) -> None:
    from av_engine import daemon_protocol as proto

    stream = io.BytesIO(data)
    try:
        proto.decode_frame(stream.read)
    except proto.ProtocolError:
        return


def handoff_avh(data: bytes) -> None:
    from av_engine import handoff

    doc = _json(data)
    if not isinstance(doc, dict):
        return
    handoff._validate_handoff_structural(doc)
    upgraded = handoff.upgrade_handoff(json.loads(json.dumps(doc)))
    assert handoff.upgrade_handoff(json.loads(json.dumps(upgraded))) == upgraded


def json_envelope(data: bytes) -> None:
    import jsonschema

    from av_engine.contracts import load_contract_schema

    doc = _json(data)
    try:
        jsonschema.validate(doc, load_contract_schema("envelope-1.0"))
    except jsonschema.ValidationError:
        return


def commit_json(data: bytes) -> None:
    from av_core import signing

    doc = _json(data)
    if isinstance(doc, dict):
        try:
            signing.canonical_commit_bytes(doc)
        except (TypeError, ValueError):
            return


def casobj_verify(data: bytes) -> None:
    from av_engine import casobj

    doc = _json(data)
    if isinstance(doc, dict):
        casobj.object_id(doc)
        casobj.verify_object(doc)


def audit_export_verify(data: bytes) -> None:
    from av_areas.governance.rules import verify_export

    rows = [r for r in (_json(line) for line in data.splitlines()) if isinstance(r, dict)]
    verify_export(rows, None)


def policy_pack(data: bytes) -> None:
    from av_engine import casobj

    doc = _json(data)
    if isinstance(doc, dict):
        assert casobj.object_id(doc) == casobj.object_id(json.loads(json.dumps(doc)))


def sweep_spec(data: bytes) -> None:
    from av_areas.runs.service import sweeps

    try:
        sweeps.validate_spec(_json(data))
    except sweeps.SweepError:
        return


def scim_filter(data: bytes) -> None:
    from av_areas.accounts.server.scim import _parse_filter

    try:
        _parse_filter(_text(data))
    except ValueError:
        return


def env_file(data: bytes) -> None:
    from av_cli import docker_runtime

    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / ".env").write_bytes(data)
        docker_runtime.read_env_token(Path(tmp) / "docker-compose.yml")
    value = _text(data)
    assert docker_runtime._unquote_env_value(docker_runtime._quote_env_value(value)) == value


def ref_name(data: bytes) -> None:
    from av_core.refnames import ref_name_problem

    ref_name_problem(_text(data))


def rev_parse(data: bytes) -> None:
    from av_engine import revparse

    try:
        base, ops = revparse.parse_rev(_text(data))
    except ValueError:
        return
    revparse.walk(base, ops, lambda c: [c + "p"] if len(c) < 256 else [])  # finite history, like a real repo


def safetensors_header(data: bytes) -> None:
    from av_engine.sci import formats

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "m.safetensors"
        path.write_bytes(data)
        try:
            formats._open_safetensors(str(path))
        except formats.SciError:
            return


def rel_path(data: bytes) -> None:
    from av_engine.exceptions import UnsafePathError
    from av_engine.pathsafe import validate_rel_path

    for windows in (False, True):
        try:
            clean = validate_rel_path(_text(data), windows=windows)
        except UnsafePathError:
            continue
        parts = clean.split("/")
        assert not clean.startswith("/") and "\\" not in clean and all(p not in ("", ".", "..") for p in parts)
        assert parts[0].lower() != ".av" and validate_rel_path(clean, windows=windows) == clean


def objcodec_decode(data: bytes) -> None:
    import io

    from av_core import codec as objcodec

    try:
        total = sum(len(block) for block in objcodec.iter_decoded(io.BytesIO(data), 1 << 16))
    except objcodec.CodecError:
        return
    assert total == objcodec.parse_header(data)[2]


def tree_validate(data: bytes) -> None:
    os.environ.setdefault("AV_DATA_DIR", tempfile.mkdtemp(prefix="av-fuzz-data-"))  # the server creates it on import
    from av_server.server import tree_problem

    doc = _json(data)
    why = tree_problem(doc)
    assert why is None or isinstance(why, str)
    if why is None:
        from av_core.relpath import rel_path_problem

        assert all(rel_path_problem(path, windows=False) is None for path in doc)


def read_object(data: bytes) -> None:
    import hashlib
    import tempfile

    from av_engine import casobj

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        oid = hashlib.sha256(data).hexdigest()
        path = casobj.object_path(root, oid)
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
        doc = casobj.read_object(root, oid)
        assert doc is None or isinstance(doc, dict)


def peer_message(data: bytes) -> None:
    """A neighbour's bytes: the header, the body after it, and a pairing code."""
    driver = str(Path(__file__).resolve().parents[1] / "packaging" / "aether-vault-driver")
    if driver not in sys.path:
        sys.path.append(driver)
    from av_driver.errors import DriverError
    from av_driver.peer import store, wire

    stream = io.BytesIO(data)
    try:
        header = wire.receive(stream)
        assert isinstance(header, dict)
        assert sum(len(block) for block in wire.blocks(stream, 1 << 16)) <= 1 << 16
    except DriverError:
        pass
    try:
        assert set(store.read_code(_text(data))) == {"address", "fingerprint", "secret"}
    except DriverError:
        pass
    from av_engine import fabric

    assert fabric.grant_is_signed("00" * 32, _json(data)) is False  # nobody can forge a grant


def source_listing(data: bytes) -> None:
    """A data source's answer to "what is there": no name from it may leave the folder that shows it."""
    driver = str(Path(__file__).resolve().parents[1] / "packaging" / "aether-vault-driver")
    if driver not in sys.path:
        sys.path.append(driver)
    from av_integrations import remotes_io
    from av_driver.errors import DriverError
    from av_driver.lake.listing import ListingTree

    class Answer:
        content = data

    try:
        found = remotes_io.HttpSource._listed(Answer(), "http://host/dir/")
    except remotes_io.SourceError:
        found = []
    names = [name for name, _folder in found] + _text(data).split("\n")[:50]
    good = [remotes_io.Entry(name, 1, "v", 0.0) for name in dict.fromkeys(names) if remotes_io.good_path(name)]
    with tempfile.TemporaryDirectory() as tmp:
        tree = ListingTree(Path(tmp) / "l.sqlite", 0.0)
        try:
            tree.fill(good, fold_case=True)
            for path, _size, _version in tree.files():
                assert all(part not in ("", ".", "..") for part in path.split("/")) and "\\" not in path
        except DriverError:
            pass
        finally:
            tree.close()


def _driver() -> None:
    driver = str(Path(__file__).resolve().parents[1] / "packaging" / "aether-vault-driver")
    if driver not in sys.path:
        sys.path.append(driver)


def _entry(path: str, data: bytes):
    import hashlib

    from av_sdk import storage

    digest = hashlib.sha256(data).hexdigest()
    return storage.FileEntry(path, len(data), digest, "artifact", "whole", (storage.Piece(digest, 0, len(data)),))


def av_address(data: bytes) -> None:
    """An `av://` address: whatever is accepted prints back to an address with the same meaning."""
    _driver()
    from av_driver.rules import urls

    found = urls.parse(_text(data))
    if found is not None:
        assert urls.parse(urls.render(found)) == found


def overlay_journal(data: bytes) -> None:
    """A writable mount's journal, as left on disk."""
    _driver()
    from av_driver.errors import DriverError
    from av_driver.fs.overlay import Overlay
    from av_sdk import storage

    snapshot = storage.Snapshot("0" * 64, "main", 0.0, {"a": _entry("a", b"a"), "d/b": _entry("d/b", b"b")})
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "journal.log").write_bytes(data)
        try:
            Overlay(snapshot, None, Path(tmp)).changes()
        except DriverError:
            pass


def safetensors_view(data: bytes) -> None:
    _driver()
    from av_driver.data.safetensors import open_tensors
    from av_driver.errors import DriverError
    from av_sdk import storage

    snapshot = storage.Snapshot("0" * 64, "main", 0.0, {"m.safetensors": _entry("m.safetensors", data)})
    try:
        opened = open_tensors(snapshot, "m.safetensors", lambda _digest, _size, start, count: data[start:start + count])
    except DriverError:
        return
    for info in opened.tensors.values():
        assert 8 <= info.offset and info.offset + info.size <= len(data)


def gguf_view(data: bytes) -> None:
    """The split at commit time and the Driver's tensor view read the same hostile header."""
    _driver()
    import aether_core
    from av_driver.data.gguf import open_gguf
    from av_driver.errors import DriverError
    from av_sdk import storage

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "m.gguf"
        path.write_bytes(data)
        try:
            pieces = aether_core.split_and_hash_gguf(str(path))
        except (RuntimeError, ValueError):
            pieces = None
        if pieces:
            assert sum(piece["size"] for piece in pieces) == len(data)
    snapshot = storage.Snapshot("0" * 64, "main", 0.0, {"m.gguf": _entry("m.gguf", data)})
    try:
        opened = open_gguf(snapshot, "m.gguf", lambda _digest, _size, start, count: data[start:start + count])
    except DriverError:
        return
    for info in opened.tensors.values():
        assert 0 <= info.offset and info.offset + info.size <= len(data)


def archive_index(data: bytes) -> None:
    """A zip or tar shown as a folder: the first byte picks which, the rest is the file."""
    _driver()
    from av_driver.errors import DriverError
    from av_driver.fs.archives import Archives

    body = data[1:]
    entry = _entry("a.zip" if data[:1] < b"\x80" else "a.tar", body)
    try:
        archives = Archives(lambda _entry, offset, length: body[offset:offset + length])
        index = archives.index(entry)
    except DriverError:
        return
    for parts, member in index.members.items():
        assert all(part not in ("", ".", "..") for part in parts)
        try:
            assert len(archives.read(entry, member, 0, 1 << 16)) <= 1 << 16
        except DriverError:
            pass


def job_bundle(data: bytes) -> None:
    _driver()
    from av_driver import jobs
    from av_driver.errors import DriverError

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "job.json"
        path.write_bytes(data)
        try:
            bundle = jobs.load(path)
            assert jobs.digest_of(bundle) and jobs.pin_name(bundle["job"]).isascii()
        except DriverError:
            pass


def access_rules(data: bytes) -> None:
    """The agent rules on disk: damaged rules never allow anything."""
    _driver()
    from av_driver.errors import DriverError
    from av_driver.security import access

    before = os.environ.get("AV_DRIVER_HOME")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["AV_DRIVER_HOME"] = tmp
        try:
            access.path().parent.mkdir(parents=True, exist_ok=True)
            access.path().write_bytes(data)
            assert access.who("not-a-token") is None
            assert not access.allowed("nobody", ["\x00"], 1)
        except DriverError:
            pass
        finally:
            if before is None:
                del os.environ["AV_DRIVER_HOME"]
            else:
                os.environ["AV_DRIVER_HOME"] = before


def mount_path(data: bytes) -> None:
    """A folder someone names as a mount point: it is judged, never a crash, and nothing outside is touched."""
    _driver()
    from av_driver.fs import mountpoint

    # kept below a scratch folder: a leading separator or drive would leave it, and a UNC name would reach the network
    name = _text(data).lstrip("/\\").replace(":", "_")[:200]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "repo"
        root.mkdir()
        said = mountpoint.problem(os.path.join(tmp, name), root)
        assert said is None or isinstance(said, str)
        assert mountpoint.problem(root / "inside", root) is not None


def volume_attributes(data: bytes) -> None:
    """A Kubernetes volume's attributes and the pod token beside them."""
    _driver()
    from av_driver.container.csi import node
    from av_driver.errors import DriverError

    given = _json(data)
    if not isinstance(given, dict) or not all(isinstance(value, str) for value in given.values()):
        return  # CSI hands over a map of strings
    try:
        node.check_attributes(given)
        node.service_account_token(given, given)
    except DriverError:
        pass


def mount_index(data: bytes) -> None:
    """A mount index as found in the cache: nothing it says may reach outside it."""
    _driver()
    from av_driver.fs import mountindex

    try:
        opened = mountindex.MountIndex(data, "0" * 64, check_payload=False)
        files, tree = opened.snapshot("main").files, opened.tree()
        for name, ino, _kind in tree.readdir(1, count=64):
            tree.lookup(1, name)
            tree.node(ino)
        for path, _entry_found in itertools.islice(files.items(), 64):
            files.get(path)
        tree.case_collisions()
    except ValueError:  # `Damaged`, or bytes that are no text
        pass


def tensorboard_events(data: bytes) -> None:
    from av_integrations.adapters import tfevents
    from av_plugin_sdk.errors import Damaged

    logs = tfevents.Logs()
    try:
        for record in tfevents.records(io.BytesIO(data), "x"):
            logs.add(record)
    except (Damaged, tfevents.Truncated):
        pass
    try:
        logs.add(data)  # the same bytes as one event, past the checksums
    except Damaged:
        pass


def dvc_files(data: bytes) -> None:
    from av_integrations.core.limits import load_json
    from av_integrations.core.yamlfile import load_yaml
    from av_plugin_sdk.errors import Damaged, Unsupported

    for parse in (lambda: load_yaml(data, "x.dvc"), lambda: load_json(data)):
        try:
            parse()
        except (Damaged, Unsupported):
            pass


@contextlib.contextmanager
def _folder(files: dict[str, bytes]):
    """A throwaway folder that holds `files`."""
    with tempfile.TemporaryDirectory() as root:
        for name, content in files.items():
            path = Path(root) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        yield root


def _import(source_name: str, files: dict[str, bytes], inside: str = "") -> None:
    """Every step of a source over hostile files: it reads them or refuses with a typed error."""
    from av_integrations import adapters
    from av_plugin_sdk.context import Context
    from av_plugin_sdk.errors import PluginError
    from av_plugin_sdk.types import Scope

    class Offline:
        def __getattr__(self, name):
            def refuse(*args, **kwargs):
                raise PluginError("offline")
            return refuse

    with _folder(files) as root:
        source = adapters.create(source_name, Context(http=Offline()))
        location = os.path.join(root, inside) if inside else root
        try:
            source.detect(location)
            source.inspect(location, Scope())
            for revision in itertools.islice(source.revisions(Scope()), 8):
                for item in itertools.islice(source.files(revision.id), 8):
                    if not item.reference:
                        with source.open(item) as handle:
                            handle.read(4096)
        except PluginError:
            pass


def ollama_manifest(data: bytes) -> None:
    _import("ollama", {"manifests/registry.ollama.ai/library/m/latest": data, "blobs/sha256-" + "0" * 64: b"weights"})


def delta_log(data: bytes) -> None:
    _import("delta", {"_delta_log/00000000000000000000.json": data, "part-0.parquet": b"rows"})


def iceberg_table(data: bytes) -> None:
    """The first byte picks what is damaged: the table's metadata, or a manifest list it names."""
    if data[:1] == b"a":
        listing = {"location": "t", "snapshots": [{"snapshot-id": 1, "manifest-list": "t/metadata/snap.avro"}]}
        _import("iceberg", {"metadata/v1.metadata.json": json.dumps(listing).encode(), "metadata/snap.avro": data[1:]})
    else:
        _import("iceberg", {"metadata/v1.metadata.json": data[1:]})


def annex_keys(data: bytes) -> None:
    from av_integrations.adapters import gitannex

    for link in (False, True):
        key = gitannex.key_of(data, link)
        if key:
            gitannex.facts(key)


def label_files(data: bytes) -> None:
    """Annotation files beside a dataset's images, and a Label Studio export."""
    from av_integrations.adapters import datasets

    names = ["annotations/instances.json", "data.yaml", "labels/a.txt", "images/a.jpg", "samples.json", "metadata.json"]
    with _folder({name: b"x" if name.endswith(".jpg") else data for name in names}) as root:
        datasets.describe(Path(root), names)
    _import("labelstudio", {"export.json": data}, "export.json")


def notebook(data: bytes) -> None:
    from av_integrations.adapters import datasets

    with _folder({"n.ipynb": data}) as root:
        datasets.describe(Path(root), ["n.ipynb"])


def croissant(data: bytes) -> None:
    _import("croissant", {"c.json": data, "a.csv": b"x,y"}, "c.json")


TARGETS = {fn.__name__: fn for fn in (
    tensorboard_events, dvc_files, ollama_manifest, delta_log, iceberg_table, annex_keys, label_files, notebook,
    croissant,
    pointer, gitignore, avignore, avattributes, daemon_frame, handoff_avh, json_envelope, commit_json,
    casobj_verify, audit_export_verify, policy_pack, sweep_spec, scim_filter, env_file, ref_name, rev_parse,
    safetensors_header, rel_path, objcodec_decode, tree_validate, read_object, peer_message,
    source_listing, av_address, overlay_journal, safetensors_view, gguf_view, archive_index, job_bundle, access_rules,
    volume_attributes, mount_path, mount_index,
)}
