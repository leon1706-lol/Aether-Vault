"""Properties proved in Sweeps/SandboxNames/MaskConfig.lean, checked on the real Python functions."""
from __future__ import annotations

import re
from types import SimpleNamespace

from hypothesis import given, settings, strategies as st

from av_areas.sandbox.adapters.kubernetes import _pod_name
from av_areas.sandbox.adapters.slurm import _job_name
from av_areas.agents.service.manifest import verify_spec_against_manifest
from av_areas.runs.service.sweeps import _slug, best_trial
from av_server.sso_common import _derive_username
from av_server.sso_crypto import SECRET_CONFIG_KEYS, mask_config

_P = settings(max_examples=150, deadline=None)


@_P
@given(st.text(max_size=30))
def test_slug_charset_nonempty_idempotent(name):
    s = _slug(name)
    assert s and re.fullmatch(r"[a-z0-9-]+", s)
    assert _slug(s) == s


@_P
@given(st.lists(st.one_of(st.integers(-50, 50), st.none()), max_size=8), st.sampled_from(["min", "max"]))
def test_best_trial_is_a_member_and_optimal(values, direction):
    sweep = {"spec": {"metric": "m", "direction": direction},
             "trials": [{"status": "completed", "metrics": {} if v is None else {"m": v}} for v in values]}
    best = best_trial(sweep)
    scores = [v for v in values if v is not None]
    if not scores:
        assert best is None
        return
    pick = min if direction == "min" else max
    assert best["metrics"]["m"] == pick(scores)


@_P
@given(st.from_regex(r"[a-c0-2][a-c0-2-]{0,11}", fullmatch=True))
def test_job_and_pod_names_stay_dns_labels(job_id):
    for name in (_pod_name(job_id), _job_name(job_id)):
        assert re.fullmatch(r"[a-z0-9-]+", name) and name.endswith(job_id)
    assert _pod_name(job_id) != _pod_name(job_id + "x")


@_P
@given(st.lists(st.tuples(st.sampled_from(["rw", "ro"]), st.booleans()), max_size=3), st.sampled_from(["none", "bridge"]),
       st.booleans(), st.sampled_from(["none", "bridge"]), st.booleans())
def test_verify_spec_matches_the_model(mounts, network, gpu, m_net, m_gpu):
    spec = SimpleNamespace(mounts=[SimpleNamespace(mode=mode, host="/ok/x" if ok else "/bad/x") for mode, ok in mounts],
                           network=network, gpu=gpu)
    manifest = {"writable_paths": ["/ok/*"], "network": m_net, "gpu": m_gpu}
    ok, _ = verify_spec_against_manifest(spec, manifest)
    expected = (all(c for mode, c in mounts if mode == "rw") and not (network == "bridge" and m_net == "none")
                and not (gpu and not m_gpu))
    assert ok == expected


@_P
@given(st.dictionaries(st.sampled_from(["client_secret", "private_key_pem", "issuer", "client_id"]), st.text(max_size=6)))
def test_mask_config_hides_secrets_and_is_idempotent(cfg):
    masked = mask_config(cfg)
    for k in SECRET_CONFIG_KEYS:
        if cfg.get(k):
            assert masked[k] == "***REDACTED***"
    assert mask_config(masked) == masked and set(masked) == set(cfg)


@_P
@given(st.one_of(st.none(), st.emails() | st.text(max_size=12)), st.text("abcdef0123456789", min_size=1, max_size=20))
def test_derived_username_is_never_empty_and_clean(email, subject):
    name = _derive_username(email, subject)
    assert name and re.fullmatch(r"[A-Za-z0-9_.-]+", name)
