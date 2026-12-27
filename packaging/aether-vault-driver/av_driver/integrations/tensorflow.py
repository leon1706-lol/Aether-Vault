"""TensorFlow `tf.data` over an `av://` address: (name, content) string pairs, or one dict per shard sample.

    dataset = tf_dataset("av://project@v1/images").map(decode).batch(64)
"""
from __future__ import annotations

from typing import Any

import tensorflow as tf

from av_driver.data.dataset import Files, open_dataset, process_place


def tf_dataset(url: str, *, repo: str | None = None, suffixes: tuple[str, ...] = (), extensions: tuple[str, ...] = ()) -> Any:
    """For shards, `extensions` names the parts of a sample to deliver (a `tf.data` element needs fixed fields)."""
    source = open_dataset(url, repo=repo, suffixes=suffixes)
    text = tf.TensorSpec(shape=(), dtype=tf.string)
    if isinstance(source, Files):
        return tf.data.Dataset.from_generator(lambda: source.iterate(*process_place()), output_signature=(text, text))
    if not extensions:
        raise ValueError("shard samples need `extensions`, the parts to deliver: for example ('jpg', 'cls')")

    def samples() -> Any:
        for sample in source.iterate(*process_place()):
            yield {name: sample[name] for name in ("__key__", *extensions)}

    return tf.data.Dataset.from_generator(samples, output_signature={name: text for name in ("__key__", *extensions)})
