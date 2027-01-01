"""V1.9.0: tests that kill the mutants the first baseline run left alive in the signing, audit-chain, authz, ref-name, gc and
merge-shape code (scripts/mutation_check.py). Each assertion pins one branch's exact outcome, not just "something failed"."""
from __future__ import annotations

import os
import stat
import sys

import pytest

from av_core import signing
from av_cli.audit_chain_verify import verify_export
from av_engine.merge import tree_is_flat
from av_areas.evaluation.rules import evaluate
from av_engine.revparse import is_hex_prefix
from av_core.audit_chain import compute_chain_hash
from av_server.authz import union_permissions
from av_server.gc_mark import TreeRow, mark_alive
from av_core.refnames import MAX_REF_NAME, ref_name_problem

crypto = pytest.importorskip("cryptography")


# --- merge, policy, authz, revparse, gc ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("tree,flat", [({"a": {"hash": "h"}}, True), ({"code": {}}, False), ({"artifacts": {}}, False),
                                       ({"code": {}, "artifacts": {}}, False), ({}, True)])
def test_tree_is_flat_rejects_either_nested_marker(tree, flat):
    assert tree_is_flat(tree) is flat


def test_policy_denies_a_baseline_without_the_metric():
    ok, why = evaluate({"metric": "m", "op": "<", "baseline_ref": "main~1"}, {"m": 1.0}, {"other": 2.0})
    assert ok is False and "has no metric" in why
    ok, why = evaluate({"metric": "m", "op": "<", "baseline_ref": "main~1"}, {"m": 1.0}, {"m": "x"})
    assert ok is False and "not a number" in why


def test_union_permissions_merges_and_sorts_and_tolerates_none():
    assert union_permissions([["b", "a"], None, ["c", "a"], []]) == ["a", "b", "c"]
    assert union_permissions([]) == [] and union_permissions([None]) == []


@pytest.mark.parametrize("text,expected", [("abcd", True), ("abc", False), ("zzzzzz", False), ("a" * 64, True), ("a" * 65, False),
                                           ("ABCD", True), ("abcg", False)])
def test_is_hex_prefix_needs_both_length_and_hex(text, expected):
    assert is_hex_prefix(text) is expected


def test_gc_ignores_chunks_and_layers_without_a_hash_and_non_dicts():
    rows = [TreeRow("t", "root", None, "o", [{"nohash": 1}, "has hash inside"], [{"nohash": 1}, "has hash inside", {"hash": "C"}])]
    alive, _, _ = mark_alive(rows, [("t", "root")])
    assert alive == {"t": {"o", "C"}}


# --- ref names -----------------------------------------------------------------------------------------------------------------------

def test_ref_name_reasons_at_each_boundary():
    assert ref_name_problem("a" * MAX_REF_NAME) is None and ref_name_problem("a" * (MAX_REF_NAME + 1)) == "too long"
    assert MAX_REF_NAME == 200
    assert ref_name_problem("a b") == "characters outside A-Z a-z 0-9 . _ - /"      # 32 is not a control character
    assert ref_name_problem("a!b") == "characters outside A-Z a-z 0-9 . _ - /"      # 33 neither
    assert ref_name_problem("a\x1fb") == "control character" and ref_name_problem("a\x7fb") == "control character"
    assert ref_name_problem("a\x80b") == "characters outside A-Z a-z 0-9 . _ - /"
    assert ref_name_problem("a\\b") == "backslash" and ref_name_problem("") == "empty"


# --- audit chain ---------------------------------------------------------------------------------------------------------------------

def _rows(n, key_hex=None):
    rows, prev = [], None
    for i in range(1, n + 1):
        ts = f"2026-01-0{i}T00:00:00"
        h = compute_chain_hash(prev, ts, "u", "a", "p", 200, {"i": i})
        row = {"id": i, "ts": ts, "username": "u", "action": "a", "project_id": "p", "status_code": 200, "details": {"i": i}, "chain_hash": h}
        rows.append(row)
        prev = h
    return rows


def test_chain_hash_ignores_dict_key_order_in_details():
    a = compute_chain_hash(None, "t", "u", "a", "p", 1, {"x": 1, "y": 2})
    b = compute_chain_hash(None, "t", "u", "a", "p", 1, {"y": 2, "x": 1})
    assert a == b and compute_chain_hash("p0", "t", "u", "a", "p", 1, {"x": 1, "y": 2}) != a


def test_verify_export_reports_ok_checked_and_the_break_point():
    good = verify_export(_rows(3), None)
    assert good["ok"] is True and good["checked"] == 3 and good["last_id"] == 3
    assert good["signature_checks"] == {"verified": 0, "failed": 0, "absent": 3}
    assert verify_export([], None) == {"ok": True, "checked": 0, "last_id": None, "last_hash": None,
                                       "signature_checks": {"verified": 0, "failed": 0, "absent": 0}}
    tampered = _rows(3)
    tampered[1]["details"] = {"i": 99}
    broken = verify_export(tampered, None)
    assert broken["ok"] is False and broken["broken_at_id"] == 2 and broken["checked"] == 1
    dropped = verify_export([r for r in _rows(3) if r["id"] != 2], None)
    assert dropped["ok"] is False and dropped["broken_at_id"] == 3


def test_expected_head_detects_a_truncated_or_extended_export():
    full = _rows(4)
    head = full[-1]["chain_hash"]
    assert verify_export(full, None, head)["ok"] is True
    cut = verify_export(full[:3], None, head)
    assert cut["ok"] is False and cut["head_mismatch"] is True and cut["last_hash"] == full[2]["chain_hash"]
    assert verify_export(full[:3], None)["ok"] is True  # without an anchor a truncated chain still looks valid
    assert verify_export([], None, head)["head_mismatch"] is True


def test_cli_expect_last_hash_exits_15_on_a_truncated_export(tmp_path, repo, unreachable_client):
    import json

    from click.testing import CliRunner

    from python.av_cli.main import cli

    rows = _rows(3)
    path = tmp_path / "audit.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows[:2]), encoding="utf-8")
    runner = CliRunner()
    bad = runner.invoke(cli, ["audit", "verify", "--export", str(path), "--public-key", "00", "--expect-last-hash", rows[2]["chain_hash"]])
    assert bad.exit_code == 15 and "cut off or added" in bad.output
    good = runner.invoke(cli, ["audit", "verify", "--export", str(path), "--public-key", "00", "--expect-last-hash", rows[1]["chain_hash"]])
    assert good.exit_code == 0 and "Chain intact" in good.output
    assert runner.invoke(cli, ["audit", "verify", "--expect-last-hash", "x"]).exit_code == 2


def test_verify_export_counts_signatures_verified_failed_and_absent(tmp_path, monkeypatch):
    from av_server import audit_signing

    monkeypatch.setenv("AV_AUDIT_SIGNING_KEY_PATH", str(tmp_path / "k.pem"))
    audit_signing.ensure_keypair()
    pub = audit_signing.public_key_hex()
    rows = _rows(3)
    rows[0]["signature"] = audit_signing.sign(rows[0]["chain_hash"])
    rows[1]["signature"] = "00" * 64
    out = verify_export(rows, pub)["signature_checks"]
    assert out == {"verified": 1, "failed": 1, "absent": 1}
    assert verify_export(rows, None)["signature_checks"] == {"verified": 0, "failed": 2, "absent": 1}   # a signature with no key is not verified


def test_a_missing_signing_module_fails_the_signature_instead_of_raising(monkeypatch):
    from av_cli import audit_chain_verify

    monkeypatch.setitem(sys.modules, "av_server.audit_signing", None)
    assert audit_chain_verify._verify_signature("h", "00", "00") is False


# --- signing -------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("which", ["private", "public"])
def test_keygen_refuses_when_either_key_exists(tmp_path, which):
    keep = signing.private_key_path(tmp_path) if which == "private" else signing.public_key_path(tmp_path)
    keep.parent.mkdir(parents=True)
    keep.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        signing.generate_keypair(tmp_path)
    assert keep.read_bytes() == b"existing"


def test_keygen_works_when_the_keys_directory_already_exists(tmp_path):
    signing.keys_dir(tmp_path).mkdir(parents=True)
    priv, pub = signing.generate_keypair(tmp_path)
    assert priv.is_file() and pub.is_file()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_key_file_modes(tmp_path):
    priv, pub = signing.generate_keypair(tmp_path)
    assert stat.S_IMODE(os.stat(priv).st_mode) == 0o600 and stat.S_IMODE(os.stat(pub).st_mode) == 0o644


def test_fingerprint_is_four_groups_of_four_from_the_first_sixteen_hex_chars():
    assert signing.format_fingerprint("0123456789abcdef0123") == "0123:4567:89ab:cdef"
    assert len(signing.fingerprint(b"k")) == 19


def test_list_keys_is_newest_first_and_rotation_archives(tmp_path):
    signing.generate_keypair(tmp_path)
    signing.rotate_keypair(tmp_path)
    signing.rotate_keypair(tmp_path)
    keys = signing.list_keys(tmp_path)
    assert keys[0]["active"] is True and [k["active"] for k in keys[1:]] == [False, False]
    stamps = [k["created_at"] for k in keys[1:]]
    assert stamps == sorted(stamps, reverse=True)
    assert len({k["fingerprint"] for k in keys}) == 3


def test_rotating_twice_into_an_existing_archive_directory_still_works(tmp_path):
    signing.generate_keypair(tmp_path)
    fp_dir = signing.archived_keys_dir(tmp_path)
    fp_dir.mkdir(parents=True)
    signing.rotate_keypair(tmp_path)
    assert signing.has_signing_key(tmp_path)


def test_canonical_timestamp_only_accepts_non_empty_strings():
    assert signing._canonical_timestamp("") is None and signing._canonical_timestamp(5) is None and signing._canonical_timestamp(None) is None
    assert signing._canonical_timestamp("2026-01-01T00:00:00Z") == signing._canonical_timestamp("2026-01-01T00:00:00+00:00")


def _signed(tmp_path):
    signing.generate_keypair(tmp_path)
    commit = {"hash": "h", "message": "m", "timestamp": "2026-01-01T00:00:00+00:00", "tree": {}}
    commit["signature"] = signing.sign_payload(commit, tmp_path)
    return commit


def test_verify_signature_verdicts_and_reasons(tmp_path):
    commit = _signed(tmp_path)
    assert signing.verify_signature(commit) == (True, "verified")
    assert signing.verify_signature({"x": 1}) == (False, "unsigned")
    assert signing.verify_signature({**commit, "signature": {**commit["signature"], "algo": "rsa"}})[1].startswith("unsupported algo")
    bad_key = signing.verify_signature({**commit, "signature": {**commit["signature"], "public_key": "zz"}})
    assert bad_key[0] is False and bad_key[1].startswith("malformed public key")
    assert signing.verify_signature({**commit, "signature": {k: v for k, v in commit["signature"].items() if k != "public_key"}})[0] is False
    bad_sig = signing.verify_signature({**commit, "signature": {**commit["signature"], "sig": "@@@@"}})
    assert bad_sig[0] is False and bad_sig[1].startswith("malformed signature bytes")
    assert signing.verify_signature({**commit, "message": "changed"})[1].startswith("signature mismatch")


def test_verify_signature_without_the_sign_extra_reports_why(tmp_path, monkeypatch):
    commit = _signed(tmp_path)

    def gone():
        raise signing.SigningUnavailable("install the [sign] extra")

    monkeypatch.setattr(signing, "_crypto", gone)
    assert signing.verify_signature(commit) == (False, "install the [sign] extra")


def test_unsupported_algo_is_a_failed_verdict():
    ok, why = signing.verify_signature({"signature": {"algo": "rsa"}})
    assert ok is False and why.startswith("unsupported algo")


def test_rotation_into_an_archive_directory_that_already_exists(tmp_path):
    signing.generate_keypair(tmp_path)
    fp = signing.fingerprint(signing.public_key_path(tmp_path).read_bytes())
    (signing.archived_keys_dir(tmp_path) / fp.replace(":", "")).mkdir(parents=True)
    signing.rotate_keypair(tmp_path)
    assert len(signing.list_keys(tmp_path)) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes are not observable on Windows")
def test_key_files_get_owner_only_and_world_readable_modes(tmp_path):
    priv, pub = signing.generate_keypair(tmp_path)
    assert priv.stat().st_mode & 0o777 == 0o600 and pub.stat().st_mode & 0o777 == 0o644
