"""Data sets and notebooks recognised inside a folder."""
import io
import json
import tarfile

import pytest

from av_integrations import adapters
from av_integrations.adapters import datasets
from av_plugin_sdk.types import Scope


def write(root, path, data):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data if isinstance(data, bytes) else data.encode())


def shard(root, name, members, mode="w"):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode=mode) as archive:
        for member in members:
            info = tarfile.TarInfo(member)
            info.size = 1
            archive.addfile(info, io.BytesIO(b"x"))
    write(root, name, buffer.getvalue())


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "p"
    coco = {"images": [{"file_name": "a.jpg"}, {"file_name": "x/gone.jpg"}], "annotations": [{}, {}, {}],
            "categories": [{"name": "cat"}, {"name": "dog"}]}
    write(root, "annotations/instances_train.json", json.dumps(coco))
    write(root, "images/train/a.jpg", b"j")
    write(root, "images/train/b.png", b"p")
    write(root, "labels/train/a.txt", "0 0 0 1 1")
    write(root, "data.yaml", "train: images/train\nval: images/val\nnames:\n  0: cat\n  1: dog\n")
    shard(root, "shards/train-000000.tar", ["s1.jpg", "s1.cls", "s2.jpg", "s2.cls", "noext"])
    shard(root, "shards/train-000001.tar.gz", ["s3.jpg", "s3.cls"], "w:gz")
    shard(root, "other/sources.tar", ["a.py", "b.py"])
    write(root, "other/broken.tar", b"nope")
    notebook = {"metadata": {"kernelspec": {"name": "python3"}, "language_info": {"name": "python", "version": "3.14"}},
                "cells": [{"cell_type": "code", "source": ["import torch\n", "from numpy import array\n"],
                           "outputs": [{"output_type": "stream", "text": "hi"}, {"data": {"image/png": "x"}}]},
                          {"cell_type": "markdown", "source": "import not_code"}]}
    write(root, "nb/train.ipynb", json.dumps(notebook))
    write(root, "nb/bad.ipynb", "{")
    write(root, "annotations/other.json", "[1]")
    write(root, "coco_broken.json", "{")
    write(root, "sub/dataset.yaml", "names: [a]\n")
    return root


def test_the_record_says_what_the_folder_holds(project):
    source = adapters.create("folder")
    seen = source.inspect(str(project), Scope())
    [revision] = source.revisions(Scope())
    sets = revision.extra["datasets"]
    assert sets["annotations/instances_train.json"] == {"format": "coco", "classes": ["cat", "dog"], "images": 2,
                                                        "annotations": 3, "missing_images": 1}
    assert sets["data.yaml"] == {"format": "yolo", "classes": ["cat", "dog"],
                                 "splits": {"train": "images/train", "val": "images/val"}, "images": 2, "unlabelled": 1}
    assert sets["webdataset"] == {"format": "webdataset", "shards": 4, "samples": {"train": 3},
                                  "members": ["cls", "jpg", "py"]}
    assert revision.extra["notebooks"] == {"nb/train.ipynb": {
        "kernel": "python3", "language": "python", "version": "3.14", "cells": 2, "packages": ["numpy", "torch"],
        "outputs": ["image/png", "stream"]}}
    assert sorted(w.code for w in seen.warnings) == ["missing-images", "unlabelled", "unreadable"]


def test_list_form_and_limits(tmp_path, monkeypatch):
    write(tmp_path, "data.yaml", "train: t\nnames: [a, b]\n")
    write(tmp_path, "x.ipynb", json.dumps({"cells": []}))
    write(tmp_path, "coco.json", "{}")
    record, warnings = datasets.describe(tmp_path, ["data.yaml", "x.ipynb", "coco.json"])
    assert record["datasets"]["data.yaml"]["classes"] == ["a", "b"] and record["notebooks"]["x.ipynb"]["cells"] == 0
    assert warnings == []
    monkeypatch.setattr(datasets, "_SMALL", 1)
    assert datasets.describe(tmp_path, ["data.yaml", "x.ipynb", "coco.json"]) == ({}, [])
    assert datasets.describe(tmp_path, []) == ({}, [])


def test_a_complete_coco_set(tmp_path):
    write(tmp_path, "coco.json", json.dumps({"images": [{"file_name": "a.jpg"}], "annotations": [], "categories": []}))
    record, warnings = datasets.describe(tmp_path, ["a.jpg", "coco.json"])
    assert record["datasets"]["coco.json"]["missing_images"] == 0 and warnings == []


def fiftyone(root, prefix="", **meta):
    samples = [{"filepath": "data/0.png", "tags": ["train"], "_rand": 0.5,
                "ground_truth": {"_cls": "Detections", "detections": []}},
               {"filepath": "data/gone.png", "tags": ["train", "test"], "weather": {"_cls": "Classification"}}]
    write(root, prefix + "samples.json", json.dumps({"samples": samples}))
    write(root, prefix + "metadata.json", json.dumps({"name": "demo", "classes": {"ground_truth": ["cat"]}, **meta}))
    write(root, prefix + "data/0.png", b"p")


def described(root):
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    return datasets.describe(root, files)


@pytest.mark.parametrize("prefix", ["", "export/"])
def test_a_fiftyone_export(tmp_path, prefix):
    fiftyone(tmp_path, prefix, info={"source": "test"})
    record, warnings = described(tmp_path)
    found = record["datasets"][prefix + "samples.json"]
    assert found == {"format": "fiftyone", "name": "demo", "samples": 2, "tags": {"train": 2, "test": 1},
                     "label_fields": {"ground_truth": "Detections", "weather": "Classification"},
                     "classes": {"ground_truth": ["cat"]}, "info": {"source": "test"}, "missing_images": 1}
    assert [w.code for w in warnings] == ["missing-images"]


def test_what_is_not_a_fiftyone_export(tmp_path, monkeypatch):
    write(tmp_path, "samples.json", "{}")
    assert described(tmp_path) == ({}, [])
    write(tmp_path, "metadata.json", "{}")
    assert described(tmp_path) == ({}, [])
    fiftyone(tmp_path)
    write(tmp_path, "data/gone.png", b"g")
    assert described(tmp_path)[1] == []
    monkeypatch.setattr(datasets, "_SMALL", 1)
    assert described(tmp_path) == ({}, [])
