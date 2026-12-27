"""The `tf.data` adapter with TensorFlow itself (the `driver-tensorflow` CI job; skipped where it is not installed)."""
from __future__ import annotations

import pytest

from tests.driver.core.test_datasets import project  # noqa: F401 - fixture

tf = pytest.importorskip("tensorflow")


def test_tensorflow_reads_a_dataset_and_shards(project):  # noqa: F811
    from av_driver.integrations.tensorflow import tf_dataset

    _repo, base, _home = project
    files = list(tf_dataset(f"{base}/set").as_numpy_iterator())
    assert len(files) == 30 and all(name and content is not None for name, content in files)
    samples = list(tf_dataset(f"{base}/shards", extensions=("cls",)).as_numpy_iterator())
    assert len(samples) == 30 and set(samples[0]) == {"__key__", "cls"}
