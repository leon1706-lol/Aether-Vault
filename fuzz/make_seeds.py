"""Writes `fuzz/corpus/<target>/seed*` (>= 4 each). Idempotent; run after adding a target."""
import json
import struct
from pathlib import Path

CORPUS = Path(__file__).resolve().parent / "corpus"
H = "a" * 64

SEEDS = {
    "pointer": [f"version aether-vault-pointer v1\nhash-sha256 {H}\nsize 12\noriginal-path m.bin\n", "",
                "version aether-vault-pointer v1\nsize x\n", f"version aether-vault-pointer v1\nhash-sha256 {H}\nsize -1\n"],
    "gitignore": ["*.log\n!keep.log\nbuild/\n/root-only\n**/cache/**\n", "# comment\n\n  \n", "a\\ \nb/c\n", "!\n/\n**\n"],
    "avignore": ["*.tmp\n.cache\n", "# nothing\n", "[bad\n*?\n", "dir/\n"],
    "avattributes": ["*.safetensors no-layer-split\ndatasets/** chunk\n", "# c\n\n", "x unknown-flag\n", "scratch/** no-chunk no-layer-split\n"],
    "daemon_frame": [struct.pack(">I", 2) + b"{}", b"", struct.pack(">I", 99999999) + b"x", struct.pack(">I", 3) + b"\xff\xfe\xfd"],
    "handoff_avh": [json.dumps({"avh_version": "2.0", "lineage": {}, "context_memory": {"notes": []}}), "{}", "[]",
                    json.dumps({"avh_version": "1.0", "notes": ["a"]})],
    "json_envelope": [json.dumps({"ok": True, "data": {}, "error": None, "meta": {"command": "x", "version": "1"}}),
                      json.dumps({"ok": False, "data": None, "error": {"code": "validation", "message": "m"}, "meta": {}}), "[]", "null"],
    "commit_json": [json.dumps({"hash": "h", "message": "m", "tree": {}, "parents": []}), "{}",
                    json.dumps({"signature": {"algo": "x"}, "tree": {"a": 1}}), "[1]"],
    "casobj_verify": [json.dumps({"k": "v"}), json.dumps({"signature": {"algo": "ed25519", "sig": "!", "public_key": "zz"}}), "{}", json.dumps({"signature": 3})],
    "audit_export_verify": ['{"id":1,"chain_hash":"x"}\n', "", '{"id":1}\n{"id":2}\n', "not json\n[]\n"],
    "policy_pack": [json.dumps({"rules": [{"metric": "val_loss", "op": "<"}]}), "{}", json.dumps({"a": [1, 2, {"b": None}]}), "[]"],
    "sweep_spec": [json.dumps({"params": {"lr": [0.1, 0.2]}, "command": "python t.py --lr {lr}", "metric": "loss"}),
                   json.dumps({"params": {"lr": {"low": 1, "high": 0}}, "command": "x"}), "{}", json.dumps({"params": {"a": {"low": "x", "high": 1}}, "command": "c"})],
    "scim_filter": ['userName eq "bob"', "", 'x eq "a\\"b"', "userName co 'x'"],
    "env_file": ['AV_API_TOKEN="abc"\nOTHER=1\n', "", 'AV_API_TOKEN=\n', 'AV_API_TOKEN="a\\"b\\\\"\n'],
    "ref_name": ["main", "a/b/../c", "x.lock", "\x00bad"],
    "rev_parse": ["main~3", "HEAD^2", "~1", "a~b^"],
    "safetensors_header": [struct.pack("<Q", 2) + b"{}", b"short", struct.pack("<Q", 5) + b"{bad}", struct.pack("<Q", 40) + b'{"a":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'[:40]],
    "objcodec_decode": [bytes.fromhex("41565a01010100000000000000") , b"AVZ\x01\x00\x01" + (5).to_bytes(8, "little") + b"hello",
                        b"AVZ\x01\x01\x02" + (4).to_bytes(8, "little") + b"\x28\xb5\x2f\xfd\x00", b"AVZ"],
    "tree_validate": [json.dumps({"a/b.txt": {"hash": H, "size": 3, "type": "code"}}), json.dumps({"../x": {"hash": H}}), "{}",
                      json.dumps({"a": H, "a/b": H})],
    "read_object": [json.dumps({"k": "v"}), json.dumps({"signature": {"sig": "x"}, "k": 1}), "[]", b"\xff\xfe"],
}

for name, seeds in SEEDS.items():
    folder = CORPUS / name
    folder.mkdir(parents=True, exist_ok=True)
    for index, seed in enumerate(seeds):
        (folder / f"seed{index}").write_bytes(seed if isinstance(seed, bytes) else seed.encode("utf-8"))
print(f"{len(SEEDS)} targets seeded")
