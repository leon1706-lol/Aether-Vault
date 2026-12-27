"""The protocol file is the published CSI 1.11.0 one; the stubs beside it were generated from exactly these bytes."""
from __future__ import annotations

import hashlib
from pathlib import Path

PROTO = Path(__file__).resolve().parents[3] / "packaging" / "aether-vault-driver" / "av_driver" / "container" / "csi" / "csi.proto"


def test_the_protocol_file_is_the_pinned_one():
    text = PROTO.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(text).hexdigest() == "084208e2655661a752db4e3dd0ea7cbda2a538c886586a1b4115a56028a654dc"


def test_the_sanity_suite_gets_a_secrets_file_for_each_call_it_makes():
    import json
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
    import csi_sanity

    text = "".join(line for line in csi_sanity.SECRETS.read_text(encoding="utf-8").splitlines(True) if not line.startswith("#"))
    assert {k: set(v) for k, v in json.loads(text).items()} == {
        "CreateVolumeSecret": {"token"}, "NodePublishVolumeSecret": {"token"},
        "ControllerValidateVolumeCapabilitiesSecret": {"token"}}
