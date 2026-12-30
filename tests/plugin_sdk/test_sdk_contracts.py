import io
import json
import sys
from pathlib import Path

import av_plugin_sdk as sdk
import jsonschema
import pytest
from av_plugin_example import FolderSource
from av_plugin_sdk import mapping, protocol
from av_plugin_sdk.context import ResumeMarks
from av_plugin_sdk.errors import from_json
from av_plugin_sdk.manifest import load, satisfies, version_tuple

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "python" / "av_cli" / "schemas"
TEMPLATE = ROOT / "packaging" / "aether-vault-plugin-sdk" / "template" / "av_plugin_example" / "plugin.json"
MANIFEST_SCHEMA = json.loads((SCHEMAS / "plugin-1.0.schema.json").read_text(encoding="utf-8"))
LINE_SCHEMA = json.loads((SCHEMAS / "plugin-protocol-1.0.schema.json").read_text(encoding="utf-8"))


def manifest(**changes):
    data = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    data.update(changes)
    return {key: value for key, value in data.items() if value is not None}


def test_the_template_manifest_fits_the_schema_and_the_sdk():
    jsonschema.validate(manifest(), MANIFEST_SCHEMA)
    read = load(TEMPLATE)
    assert read.id == "example-folder" and read.level == 1
    jsonschema.validate(read.to_json(), MANIFEST_SCHEMA)
    assert sdk.Manifest.from_json(read.to_json()) == read


@pytest.mark.parametrize("changes", [
    {"manifest_version": 2}, {"id": "Bad_Id"}, {"kind": "other"}, {"license": None}, {"publisher": " "},
    {"level": 5}, {"permissions": {"everything": True}}, {"permissions": {"network": "example.org"}},
    {"permissions": {"subprocess": "yes"}}, {"tested_with": ["hoped"]}, {"version": "x"}, {"sdk": "about 1"},
])
def test_a_wrong_manifest_is_refused(changes):
    with pytest.raises(sdk.ManifestError):
        sdk.Manifest.from_json(manifest(**changes))


def test_unknown_fields_are_ignored_and_broken_files_named(tmp_path):
    assert sdk.Manifest.from_json(manifest(something_new=1, checked_against=[{"url": "u", "date": "2026-12-28"}])).to_json()
    with pytest.raises(sdk.ManifestError):
        sdk.Manifest.from_json([])
    (tmp_path / "p.json").write_text("{", encoding="utf-8")
    with pytest.raises(sdk.ManifestError):
        load(tmp_path / "p.json")


def test_version_ranges():
    assert version_tuple("1.16.0.dev3") == (1, 16, 0)
    assert satisfies("1.5", ">=1.0,<2") and not satisfies("2.0", ">=1.0,<2")
    assert satisfies("1.0", "") and satisfies("1.0", "==1.0, !=1.1, <=1.0") and not satisfies("1.0", ">1.0")


def test_records_round_trip_and_ignore_newer_fields():
    run = sdk.RunRecord(id="r", metrics=(sdk.MetricSeries("loss", (sdk.MetricPoint(1, 0.5),)),),
                        artifacts=(sdk.FileItem("a", 1),), params={"lr": 1})
    assert sdk.RunRecord.from_json(json.loads(json.dumps(run.to_json()))) == run
    revision = sdk.Revision("a", author=sdk.Identity("n"), refs=("heads/main",))
    assert sdk.Revision.from_json({**revision.to_json(), "newer": 1}) == revision
    assert sdk.Revision.from_json(sdk.Revision("b").to_json()).author is None
    report = sdk.Report("folder", (sdk.Outcome("a", "preserved", True, True, False),),
                        (sdk.Warn("w", "m"),))
    assert sdk.Report.from_json(report.to_json()) == report and report.counts()["preserved"] == 1
    with pytest.raises(ValueError):
        sdk.Outcome("a", "done")


def test_errors_carry_the_next_step_over_the_wire():
    error = sdk.RateLimited("slow down", retry_after=3, next_step="wait")
    again = from_json(error.to_json())
    assert type(again) is sdk.RateLimited and again.next_step == "wait"
    assert type(from_json({"code": "unheard-of"})) is sdk.PluginError
    assert sdk.AuthError("no").next_step


def test_the_context_never_logs_a_secret(tmp_path):
    seen = []
    context = sdk.Context(adapter="a", migration="m", sink=seen.append,
                          connection=sdk.Connection("c", "k", secret="hunter2"), settings={"depth": 2})
    context.hide("token-9")
    context.hide("")
    context.log("using hunter2 and token-9", item="hunter2", bytes=3)
    assert "hunter2" not in json.dumps(seen) and "token-9" not in json.dumps(seen)
    assert "hunter2" not in repr(context.connection) and "secret" not in context.connection.to_json()
    assert context.setting("depth", 1) == 2 and context.setting("other", "x") == "x"
    with pytest.raises(sdk.PluginError):
        context.setting("depth", "text")
    with pytest.raises(ValueError):
        context.log("m", colour="red")
    context.progress(1, 2)
    assert context.temporary_folder().is_dir() and sdk.Context(temporary=tmp_path / "t").temporary_folder().is_dir()
    sdk.Context().log("goes nowhere")


def test_retry_waits_longer_each_time_and_stops():
    waits, calls = [], []
    context = sdk.Context(sleep=waits.append)

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("reset")
        return "ok"

    assert context.retry(flaky) == "ok" and waits == [1.0, 2.0]

    def limited():
        raise sdk.RateLimited("later", retry_after=7)

    waits.clear()
    with pytest.raises(sdk.RateLimited):
        context.retry(limited, attempts=2)
    assert waits == [7]
    with pytest.raises(ValueError):
        context.retry(flaky, attempts=0)
    context.cancel()
    with pytest.raises(sdk.Cancelled):
        context.retry(flaky)


def test_resume_marks_survive_a_restart(tmp_path):
    ResumeMarks(tmp_path / "marks.json").set("revisions", "a")
    assert ResumeMarks(tmp_path / "marks.json").get("revisions") == "a"
    memory = ResumeMarks(None)
    memory.set("k", "v")
    assert memory.get("k") == "v" and memory.get("other") is None


def test_mapping_helpers():
    assert mapping.timestamp(0) == "1970-01-01T00:00:00Z" and mapping.timestamp(1000, unit="ms").startswith("1970-01-01T00:00:01")
    assert mapping.timestamp("2026-01-02T03:04:05.123456+02:00") == "2026-01-02T03:04:05.123456+02:00"
    with pytest.raises(ValueError):
        mapping.timestamp("yesterday")
    assert mapping.metric_name(" val loss% ") == "val_loss" and mapping.metric_name("%%") == "metric"
    assert mapping.licence_name("Apache 2.0") == "Apache-2.0" and mapping.licence_name("Own ") == "Own"
    assert mapping.model_format("a/B.SafeTensors") == "safetensors" and mapping.model_format("x.txt") == ""
    for bad in [lambda: mapping.Field("a"), lambda: mapping.Field("a", "b", "maybe"),
                lambda: mapping.check_table([mapping.Field("a", "b"), mapping.Field("a", "c")])]:
        with pytest.raises(ValueError):
            bad()


def test_the_base_classes_name_what_is_missing():
    source, target = sdk.Source(), sdk.Destination()
    for call in [lambda: source.detect("x"), lambda: source.inspect("x", sdk.Scope()), lambda: source.revisions(sdk.Scope()),
                 lambda: source.files("r"), lambda: source.open(sdk.FileItem("a", 0)), lambda: target.check("x", sdk.Scope()),
                 lambda: target.put(sdk.FileItem("a", 0), io.BytesIO()), lambda: target.finish([], sdk.Report("p"))]:
        with pytest.raises(NotImplementedError):
            call()
    assert list(source.runs(sdk.Scope())) == []
    target.connect(None)
    target.close()


def talk(source, *requests):
    stdin = io.StringIO("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in requests))
    stdout = io.StringIO()
    protocol.serve(source, stdin, stdout)
    lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
    for line in lines:
        jsonschema.validate(line, LINE_SCHEMA)
    return lines


def test_the_protocol_reads_a_source_end_to_end(tmp_path):
    (tmp_path / "f.txt").write_bytes(b"hello")
    requests = [
        {"id": 1, "method": "hello"},
        {"id": 2, "method": "connect", "params": {"connection": {"name": "n", "kind": "k", "secret": "s3cret"}}},
        {"id": 3, "method": "detect", "params": {"location": str(tmp_path)}},
        {"id": 4, "method": "inspect", "params": {"location": str(tmp_path)}},
        {"id": 5, "method": "revisions"},
        {"id": 6, "method": "files", "params": {"revision": "snapshot"}},
        {"id": 7, "method": "runs"},
        {"id": 8, "method": "open", "params": {"item": {"path": "f.txt", "size": 5}, "offset": 2}},
        {"id": 9, "method": "close"},
    ]
    for request in requests:
        jsonschema.validate(request, LINE_SCHEMA)
    lines = talk(FolderSource(), *requests)
    by_id = {}
    for line in lines:
        by_id.setdefault(line["id"], []).append(line)
    assert by_id[1][0]["result"]["protocol"] == 1
    assert [row["source"] for row in by_id[1][0]["result"]["mapping"]][:1] == ["file content"]
    assert by_id[3][0]["result"]["platform"] == "folder" and by_id[4][0]["result"]["files"] == 1
    assert by_id[5][-1]["done"] and by_id[6][0]["item"]["path"] == "f.txt" and by_id[7] == [{"id": 7, "done": True}]
    assert Path(by_id[8][0]["result"]["file"]).read_bytes() == b"llo"


def test_the_protocol_answers_every_failure():
    class Breaks(FolderSource):
        def detect(self, location):
            self.context.log("about to fail")
            raise RuntimeError("boom s3cret")

    lines = talk(Breaks(), {"id": 1, "method": "connect", "params": {"connection": {"name": "n", "kind": "k",
                 "secret": "s3cret"}}}, {"id": 2, "method": "detect", "params": {"location": "x"}},
                 {"id": 3, "method": "detect", "params": {}}, {"id": 4, "method": "nothing"},
                 {"id": 5, "method": "files", "params": {"revision": 1}}, {"id": 6, "method": "connect"},
                 {"id": 7, "method": "inspect", "params": {"location": "/no/such/folder"}})
    text = json.dumps(lines)
    assert "s3cret" not in text and lines[1]["event"] == "log"
    assert [line["error"]["code"] for line in lines if "error" in line][-1] == "not_found"


@pytest.mark.parametrize("bad", ["not json", "[1]", "x" * (protocol.MAX_LINE + 2)])
def test_a_broken_line_ends_the_conversation(bad):
    lines = talk(FolderSource(), bad, {"id": 1, "method": "hello"})
    assert len(lines) == 1 and lines[0]["id"] is None


def test_serve_uses_the_standard_streams_and_stops_at_the_end(monkeypatch):
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(sys, "stdout", out)
    protocol.serve(FolderSource())
    assert out.getvalue() == ""
