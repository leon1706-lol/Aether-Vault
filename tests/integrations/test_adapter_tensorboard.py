"""Event files written by PyTorch's real `SummaryWriter`."""
import io
import math
import struct

import pytest

from av_integrations import adapters
from av_integrations.adapters import tfevents
from av_integrations.adapters.tensorboard import TensorBoardSource
from av_plugin_sdk.errors import Damaged, NotFound
from av_plugin_sdk.testing import SourceConformance
from av_plugin_sdk.types import FileItem, Scope
from golden_case import Golden

pytest.importorskip("tensorboard")
torch = pytest.importorskip("torch")


@pytest.fixture(scope="module")
def logs(tmp_path_factory):
    from torch.utils.tensorboard import SummaryWriter

    root = tmp_path_factory.mktemp("tb") / "logs"
    with SummaryWriter(str(root / "a")) as writer:
        for step, value in enumerate((1.0, 0.5, 0.25)):
            writer.add_scalar("train/loss", value, step)
        writer.add_scalar("bad", float("nan"), 0)
        writer.add_text("note", "hello", 0)
        writer.add_image("sample", torch.zeros(3, 4, 4), 0)
        writer.add_histogram("weights", torch.arange(10.0), 0)
        writer.add_scalar("double", 2.0, 1, new_style=True, double_precision=True)
        writer.add_scalar("single", 3.0, 1, new_style=True)
    with SummaryWriter(str(root / "a" / "eval")) as writer:
        writer.add_hparams({"lr": 0.125, "opt": "adam", "amp": True}, {"acc": 0.75}, run_name=".")
    (root / "a" / "model.txt").write_text("weights", encoding="utf-8")
    return root


class TestConformance(Golden, SourceConformance):
    @pytest.fixture(autouse=True)
    def _sample(self, logs):
        self.where = str(logs)

    def make_source(self, context):
        return TensorBoardSource(context)

    def location(self):
        return self.where


def source(where):
    found = TensorBoardSource()
    found.inspect(str(where), Scope())
    return found


def test_runs_with_their_scalars_text_and_hyperparameters(logs):
    found = source(logs)
    runs = {run.id: run for run in found.runs(Scope())}
    assert set(runs) == {"a", "a/eval"}
    a, evaluation = runs["a"], runs["a/eval"]
    series = {m.name: [(p.step, p.value) for p in m.points] for m in a.metrics}
    assert series["train/loss"] == [(0, 1.0), (1, 0.5), (2, 0.25)] and series["double"] == [(1, 2.0)]
    assert series["single"] == [(1, 3.0)] and series["bad"] == [] and a.extra["not_finite"] == {"bad": 1}
    assert a.extra["texts"] == {"note/text_summary": "hello"} and a.extra["images"] == {"sample": 1}
    assert a.started and a.ended >= a.started and a.experiment == "logs"
    assert evaluation.params == {"lr": 0.125, "opt": "adam", "amp": True}
    assert [p.value for m in evaluation.metrics for p in m.points] == [0.75]
    assert "model.txt" in {item.path for item in a.artifacts}
    with found.open(next(i for i in a.artifacts if i.path == "model.txt"), 2) as data:
        assert data.read() == b"ights"
    assert [r.id for r in found.runs(Scope(), after="a")] == ["a/eval"]
    assert [r.id for r in found.runs(Scope(select=("eval",)))] == ["a/eval"]
    assert list(found.revisions(Scope())) == [] and list(found.files("x")) == []
    with pytest.raises(NotFound):
        found.open(FileItem("x", 1, key="../../x"))


def test_one_run_at_the_top_and_what_is_not_a_log_folder(logs, tmp_path):
    found = source(logs / "a" / "eval")
    assert [run.id for run in found.runs(Scope())] == ["eval"]
    assert TensorBoardSource().detect(str(tmp_path)) is None and adapters.create("tensorboard").detect("nope") is None
    with pytest.raises(NotFound, match="no TensorBoard"):
        TensorBoardSource().inspect(str(tmp_path), Scope())
    with pytest.raises(NotFound, match="is not there"):
        list(TensorBoardSource().runs(Scope()))


def test_a_cut_file_is_reported_and_a_damaged_one_refused(logs, tmp_path):
    original = next((logs / "a").glob("*.tfevents.*")).read_bytes()
    for name, cut in (("header", original + b"\x01\x02"), ("body", original[:-3])):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "events.out.tfevents.1").write_bytes(cut)
        [run] = source(folder).runs(Scope())
        assert run.extra["unfinished_files"] == ["events.out.tfevents.1"] and run.metrics
    for name, spoiled in (("length", bytes([original[0] ^ 0xFF]) + original[1:]),
                          ("data", original[:14] + bytes([original[14] ^ 0xFF]) + original[15:])):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "events.out.tfevents.1").write_bytes(spoiled)
        with pytest.raises(Damaged):
            list(source(folder).runs(Scope()))


def test_the_record_format():
    assert tfevents.crc32c(b"123456789") == 0xE3069283  # the published check value of CRC-32C
    for data, needle in ((b"\x80" * 12, "no end"), (b"\x80", "no end"), (b"\x0b", "does not know"),
                         (b"\x0a\x05ab", "cut short"), (b"\x09ab", "cut short")):
        with pytest.raises(Damaged, match=needle):
            list(tfevents.fields(data))
    assert list(tfevents.records(io.BytesIO(b""), "x")) == []


def message(number, wire, payload):
    key = bytes([number << 3 | wire])
    return key + (bytes([len(payload)]) + payload if wire == 2 else payload)


def test_tensor_forms_and_times():
    packed = message(5, 2, struct.pack("<f", 1.5)) + message(6, 1, struct.pack("<d", 2.5))
    assert tfevents._tensor(packed) == ([1.5, 2.5], [])
    assert tfevents._tensor(message(7, 0, b"\x03") + message(10, 2, b"\x04\x05")) == ([3.0, 4.0, 5.0], [])
    assert tfevents._tensor(message(1, 0, b"\x09") + message(4, 2, struct.pack("<q", -2))) == ([-2.0], [])
    assert tfevents._tensor(message(8, 2, b"hi")) == ([], ["hi"])
    assert tfevents._hparams(message(3, 2, message(2, 2, b"x") + message(1, 2, message(1, 2, b"k")))) == {}
    collected = tfevents.Logs()
    collected.add(b"\x10" + b"\xff" * 9 + b"\x01" + message(5, 2, message(1, 2, message(1, 2, b"s") + message(2, 5, struct.pack("<f", 1.0)))))
    assert collected.scalars == {"s": {-1: (1.0, 0.0)}} and collected.first == 0.0
    assert math.isfinite(collected.last)


def test_a_boolean_hyperparameter_written_as_one():
    pair = message(1, 2, message(1, 2, b"k") + message(2, 2, b"\x20\x01"))
    assert tfevents._hparams(message(3, 2, pair)) == {"k": True}


@pytest.mark.parametrize("event", [b"\x00\x00\x08\x00\x00\x00", b"\x08\x01", b"\x2a\x02\x08\x01"])
def test_a_field_of_another_type_is_refused(event):
    with pytest.raises(Damaged, match="another form"):
        tfevents.Logs().add(event)
