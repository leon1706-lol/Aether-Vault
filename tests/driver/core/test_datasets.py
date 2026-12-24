"""Training data read from `av://` addresses: order, sharing between workers, disk use, and the framework adapters."""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import sys
import tarfile
import tempfile
import types

import pytest
from click.testing import CliRunner

from av_cli.main import cli
from av_driver import api
from av_driver.core import config as config_mod
from av_driver.data import dataset
from av_driver.errors import DriverError
from av_sdk import storage

FILES = {f"set/{i:02}.bin": os.urandom(120_000) for i in range(30)}


def make_shard(path, first, count):
    with tarfile.open(path, "w") as archive:
        for number in range(first, first + count):
            for extension, content in (("jpg", os.urandom(3000)), ("cls", str(number % 3).encode())):
                member = tarfile.TarInfo(f"part/{number:03}.{extension}")
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
        folder = tarfile.TarInfo("part/empty")
        folder.type = tarfile.DIRTYPE
        archive.addfile(folder)


@pytest.fixture
def project(repo, tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("avhome")
    monkeypatch.setenv("AV_DRIVER_HOME", str(home))
    (repo / "set").mkdir()
    for name, content in FILES.items():
        (repo / name).write_bytes(content)
    (repo / "shards").mkdir()
    for index in range(3):
        make_shard(repo / "shards" / f"{index}.tar", index * 10, 10)
    (repo / "table.csv").write_bytes(b"a,b\n1,2\n3,4\n")
    for args in (["add", "."], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    api.enable([])
    name = storage.open_repository(repo).project_id or repo.name
    return repo, f"av://{name}@main", home


def test_every_item_goes_to_exactly_one_worker_of_one_rank():
    for count in range(13):
        for world in (1, 2, 3):
            for workers in (1, 2, 5):
                got = [i for r in range(world) for w in range(workers) for i in dataset.share(count, r, world, w, workers)]
                assert sorted(got) == list(range(count))


def test_files_are_read_exactly_and_shared(project, monkeypatch):
    _repo, base, _home = project
    with dataset.open_dataset(f"{base}/set") as files:
        assert len(files) == 30 and files.url != f"{base}/set" and files[3] == ("03.bin", FILES["set/03.bin"])
        assert dict(files) == {name[4:]: content for name, content in FILES.items()}
        monkeypatch.setenv("RANK", "1")
        monkeypatch.setenv("WORLD_SIZE", "3")
        assert [name for name, _ in files] == [f"{i:02}.bin" for i in range(1, 30, 3)]
    with dataset.open_dataset(base, suffixes=(".csv",)) as tables:
        assert [name for name, _ in tables] == []  # this process is rank 1 and there is one table
        assert tables[0][0] == "table.csv"


def test_iterating_more_than_the_cache_holds_stays_within_it(project, monkeypatch):
    _repo, base, home = project
    limit = 1_200_000
    real = config_mod.effective_limits
    monkeypatch.setattr(config_mod, "effective_limits", lambda config: {**real(config), "disk_cache_gb": limit / 2**30, "min_free_gb": 0})
    most = 0
    with dataset.open_dataset(f"{base}/set") as files:
        for name, content in files:
            assert content == FILES[f"set/{name}"]
            most = max(most, sum(p.stat().st_size for p in (home / "cache" / "objects").rglob("*") if p.is_file()))
    assert sum(map(len, FILES.values())) > 2.5 * limit and most <= limit


def test_prefetch_asks_only_for_what_is_missing(project):
    _repo, base, _home = project
    with dataset.open_dataset(f"{base}/set") as files:
        assert files.prefetch([0, 1, 1]) == 2
        files.opened.version.engine.drain(30)
        assert files.prefetch([0, 1]) == 0 and files[1][1] == FILES["set/01.bin"]


def test_shards_give_samples_in_order(project):
    repo, base, _home = project
    with dataset.open_dataset(f"{base}/shards") as shards:
        assert isinstance(shards, dataset.Shards)
        samples = list(shards)
        assert [s["__key__"] for s in samples] == [f"part/{i:03}" for i in range(30)]
        assert set(samples[4]) == {"__key__", "jpg", "cls"} and samples[4]["cls"] == b"1" and len(samples[4]["jpg"]) == 3000
        assert [s["__key__"] for s in shards.iterate(worker=1, workers=2)] == [f"part/{i:03}" for i in range(10, 20)]
    webdataset = pytest.importorskip("webdataset")
    theirs = list(webdataset.WebDataset("file:" + (repo / "shards" / "0.tar").as_posix(), shardshuffle=False))
    assert [(s["__key__"], s["jpg"]) for s in theirs] == [(s["__key__"], s["jpg"]) for s in samples[:10]]


def test_a_broken_shard_is_named(repo, tmp_path_factory, monkeypatch):
    monkeypatch.setenv("AV_DRIVER_HOME", str(tmp_path_factory.mktemp("avhome")))
    (repo / "bad.tar").write_bytes(b"not a tar file" * 100)
    for args in (["add", "."], ["commit", "-m", "one", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    api.enable([])
    name = storage.open_repository(repo).project_id or repo.name
    with dataset.open_dataset(f"av://{name}@main/bad.tar") as shards, pytest.raises(DriverError, match="bad.tar"):
        list(shards)


def test_pytorch_workers_started_with_spawn_read_the_pinned_commit(project):
    torch_data = pytest.importorskip("torch.utils.data")
    from av_driver.integrations.torch import AvDataset, AvIterableDataset

    repo, base, _home = project
    mapped = AvDataset(f"{base}/set")
    (repo / "set" / "00.bin").write_bytes(b"newer")
    for args in (["add", "."], ["commit", "-m", "two", "--no-upload"]):
        assert CliRunner().invoke(cli, args).exit_code == 0
    loader = torch_data.DataLoader(mapped, batch_size=None, num_workers=2, multiprocessing_context="spawn")
    got = {name: hashlib.sha256(content).hexdigest() for name, content in loader}
    assert got == {name[4:]: hashlib.sha256(content).hexdigest() for name, content in FILES.items()}
    streaming = AvIterableDataset(f"{base}/shards", decode=lambda s: s["__key__"])
    assert sorted(torch_data.DataLoader(streaming, batch_size=None)) == [f"part/{i:03}" for i in range(30)]
    assert len(mapped) == 30
    decoded = AvDataset(f"{base}/set", decode=lambda name, content: len(content))
    assert decoded[1] == 120_000


def test_tensorflow_adapter(project, monkeypatch):
    """TensorFlow is not installed here: the stand-in records what `tf.data` is given and runs the generator."""
    class Data:
        @staticmethod
        def from_generator(generator, output_signature):
            return (list(generator()), output_signature)

    fake = types.ModuleType("tensorflow")
    fake.TensorSpec = lambda shape, dtype: dtype
    fake.string = "string"
    fake.data = types.SimpleNamespace(Dataset=Data)
    monkeypatch.setitem(sys.modules, "tensorflow", fake)
    monkeypatch.delitem(sys.modules, "av_driver.integrations.tensorflow", raising=False)
    from av_driver.integrations.tensorflow import tf_dataset

    _repo, base, _home = project
    rows, signature = tf_dataset(f"{base}/set")
    assert len(rows) == 30 and signature == ("string", "string")
    rows, signature = tf_dataset(f"{base}/shards", extensions=("cls",))
    assert len(rows) == 30 and set(rows[0]) == {"__key__", "cls"} == set(signature)
    with pytest.raises(ValueError, match="extensions"):
        tf_dataset(f"{base}/shards")
    monkeypatch.delitem(sys.modules, "av_driver.integrations.tensorflow", raising=False)


def test_hugging_face_streaming(project):
    datasets = pytest.importorskip("datasets")
    _repo, base, _home = project
    cache = tempfile.mkdtemp(prefix="hf")  # short: `datasets` puts the whole path into a lock file's name, too
    try:
        rows = list(datasets.load_dataset("csv", data_files=f"{base}/table.csv", split="train", streaming=True, cache_dir=cache))
        assert rows == [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    finally:
        shutil.rmtree(cache, ignore_errors=True)


def test_the_prefetch_sampler_fetches_what_comes_next_and_shuffles_the_same_way_each_time(monkeypatch):
    torch = pytest.importorskip("torch")
    from av_driver.core import workloads
    from av_driver.integrations.torch import PrefetchSampler

    class Dataset:
        def __init__(self):
            self.asked: list[list[int]] = []
            self.files = self

        def __len__(self):
            return 10

        def prefetch(self, indexes):
            self.asked.append(list(indexes))

    data = Dataset()
    sampler = PrefetchSampler(data, seed=3, ahead=4)
    order = list(sampler)
    assert sorted(order) == list(range(10)) and len(sampler) == 10 and order == list(PrefetchSampler(data, seed=3, ahead=4))
    assert data.asked[0] == order[:8] and data.asked[1] == order[8:] and data.asked[2] == []
    sampler.set_epoch(1)
    assert list(sampler) != order
    given = PrefetchSampler(data, [3, 1, 2], ahead=2)
    assert list(given) == [3, 1, 2] and len(given) == 3
    workloads.register("train", pattern="random", seed=3)
    assert list(PrefetchSampler(data, workload="train", ahead=4)) == order
    assert torch.__name__ == "torch"


def test_hugging_face_streams_folders_and_shards_and_splits_them_between_ranks(project):
    datasets = pytest.importorskip("datasets")
    from datasets.distributed import split_dataset_by_node

    from av_driver.integrations.huggingface import load_dataset

    _repo, base, _home = project
    files = load_dataset(f"{base}/set")
    assert {row["path"]: row["bytes"] for row in files} == {name[4:]: content for name, content in FILES.items()}
    shards = load_dataset(f"{base}/shards")
    keys = sorted(row["__key__"] for row in shards)
    assert keys == [f"part/{i:03}" for i in range(30)]
    halves = [[row["__key__"] for row in split_dataset_by_node(shards, rank=rank, world_size=2)] for rank in (0, 1)]
    assert halves[0] and halves[1] and sorted(halves[0] + halves[1]) == keys
    assert isinstance(shards, datasets.IterableDataset)
    with pytest.raises(DriverError, match="no files"):
        load_dataset(f"{base}/set", suffixes=(".none",))
