"""benchmarks/fixtures.py: the checkpoint fixture holds weight-like bytes, seeded and distinct per layer."""
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks import fixtures  # noqa: E402


def test_weights_are_deterministic_distinct_per_seed_and_not_constant():
    a = fixtures.bf16_weights(4096, 1)
    assert a == fixtures.bf16_weights(4096, 1) and a != fixtures.bf16_weights(4096, 2)
    assert len(a) == 4096 and len(set(a)) > 100


def test_the_pure_python_fallback_makes_the_same_kind_of_bytes(monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", None)
    fixtures.bf16_weights.cache_clear()
    plain = fixtures.bf16_weights(4096, 3)
    fixtures.bf16_weights.cache_clear()
    assert len(plain) == 4096 and len(set(plain)) > 100
    high = plain[1::2]  # sign and exponent: few distinct values for N(0, 0.02)
    assert len(set(high)) < 40


def test_finetune_steps_share_the_backbone_and_change_only_the_head(tmp_path):
    fixtures.make_finetune_step_safetensors(tmp_path / "a", 0)
    fixtures.make_finetune_step_safetensors(tmp_path / "b", 1)
    a, b = (tmp_path / "a").read_bytes(), (tmp_path / "b").read_bytes()
    assert len(a) == len(b) and a != b
    layer = fixtures.SAFETENSORS_LAYER_SIZE_MB * 1024 * 1024
    assert a[-layer:] != b[-layer:] and a[-2 * layer:-layer] == b[-2 * layer:-layer]
