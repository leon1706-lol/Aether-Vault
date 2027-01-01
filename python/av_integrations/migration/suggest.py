"""The setup changes a moved project needs, as one patch: tracker calls get `link_run()`, trainers get the matching
plugin, CI files get `av pull`, and workflow files get a matching Aether-Vault recipe. Only the patterns named here are
touched; everything else that was seen is listed. Nothing is written without `apply`."""
from __future__ import annotations

import ast
import difflib
import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PATCH = "av-setup.patch"
FOLDER = "av-proposals"
MAX_BYTES = 1024 * 1024
MAX_FILES = 5000
_SKIPPED = {"node_modules", "venv", ".venv", "site-packages", "__pycache__", "dist", "build", FOLDER}
_PULL = re.compile(r"^(?P<head>\s*(?:-\s+)?(?:run:\s+)?)(?P<command>git lfs pull|dvc pull)(?P<tail>\s*(?:#.*)?)$")
_TRAINERS = {"transformers": ("av_plugins.transformers", "AetherVaultTrainerCallback"),
             "lightning": ("av_plugins.lightning", "AetherVaultCallback"),
             "pytorch_lightning": ("av_plugins.lightning", "AetherVaultCallback")}


@dataclass
class Suggestion:
    changes: dict[str, tuple[str, str]] = field(default_factory=dict)  # path -> (before, after); "" before is new
    notes: list[str] = field(default_factory=list)  # seen and not changed

    def patch(self) -> str:
        out: list[str] = []
        for path, (before, after) in sorted(self.changes.items()):
            for line in difflib.unified_diff(before.splitlines(True), after.splitlines(True),
                                             f"a/{path}" if before else "/dev/null", f"b/{path}"):
                out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
        return "".join(out)


def _files(root: Path) -> Iterator[Path]:
    seen = 0
    for folder, folders, files in os.walk(root):
        folders[:] = sorted(f for f in folders if f not in _SKIPPED and (not f.startswith(".") or f == ".github"))
        for name in sorted(files):
            seen += 1
            if seen > MAX_FILES:
                return
            yield Path(folder) / name


def _read(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _offset(lines: list[bytes], line: int, column: int) -> int:
    return sum(len(part) for part in lines[: line - 1]) + column


def _calls(tree: ast.AST) -> Iterator[tuple[str, ast.Call]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            target, parts = node.func, []
            while isinstance(target, ast.Attribute):
                parts.append(target.attr)
                target = target.value
            if isinstance(target, ast.Name):
                yield ".".join([target.id, *reversed(parts)]), node


def _imported_from(tree: ast.Module) -> dict[str, str]:
    """name -> top package, for `from x.y import Name`."""
    return {alias.asname or alias.name: node.module.split(".")[0]
            for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module for alias in node.names}


def python_file(path: str, text: str, *, lite: bool) -> tuple[str, list[str]]:
    """The changed text of a training script, and what was seen but left alone."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return text, []
    if "av_plugins" in text:
        return text, []
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = [line.encode() for line in text.splitlines(True)]
    origin = _imported_from(tree)
    inserts: list[tuple[int, str]] = []  # byte offset, what goes there
    imports: set[str] = set()
    notes: list[str] = []
    calls = dict((id(node), name) for name, node in _calls(tree))
    for node in ast.walk(tree):
        if not isinstance(node, (ast.With, ast.Assign, ast.Expr)):
            continue
        held = [i.context_expr for i in node.items] if isinstance(node, ast.With) else [node.value]
        if not any(calls.get(id(value)) in ("mlflow.start_run", "wandb.init") for value in held):
            continue
        indent = " " * (node.body[0].col_offset if isinstance(node, ast.With) else node.col_offset)
        if isinstance(node, ast.With):
            if node.body[0].lineno == node.lineno:
                notes.append(f"{path}:{node.lineno}: a one-line `with`; add link_run() inside it")
                continue
            at = _offset(lines, node.body[0].lineno, 0)
        else:
            at = _offset(lines, (node.end_lineno or node.lineno) + 1, 0)
        inserts.append((at, f"{indent}link_run(){newline}"))
        imports.add("from av_plugins.trackers import link_run")
    for name, node in _calls(tree):
        if name.split(".")[-1] == "Trainer" and origin.get(name) in _TRAINERS:
            module, callback = _TRAINERS[origin[name]]
            where = f"{path}:{node.lineno}"
            if node.args or any(k.arg in ("callbacks", None) for k in node.keywords):
                notes.append(f"{where}: add {callback}() from {module} to this trainer's callbacks")
                continue
            start = _offset(lines, node.func.end_lineno or 0, node.func.end_col_offset or 0)
            opening = b"".join(lines).index(b"(", start) + 1
            inserts.append((opening, f"callbacks=[{callback}()]" + (", " if node.keywords else "")))
            imports.add(f"from {module} import {callback}")
        elif name.endswith((".save_pretrained", ".save_checkpoint")) or name == "torch.save":
            notes.append(f"{path}:{node.lineno}: saves a checkpoint; a plugin or `av commit` can follow it")
    if lite and inserts:
        return text, [*notes, f"{path}: tracker links and training plugins need AV Main"]
    if not inserts:
        return text, notes
    top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    after = (top[-1].end_lineno or 0) if top else 0
    inserts.append((_offset(lines, after + 1, 0), "".join(f"{line}{newline}" for line in sorted(imports))))
    raw = b"".join(lines)
    for at, addition in sorted(inserts, reverse=True):
        before = raw[:at]
        if addition.endswith(newline) and before and not before.endswith(b"\n"):
            addition = newline + addition
        raw = before + addition.encode() + raw[at:]
    changed = raw.decode()
    try:
        ast.parse(changed)
    except SyntaxError:
        return text, [*notes, f"{path}: the change could not be made safely; add the lines by hand"]
    return changed, notes


def ci_file(path: str, text: str) -> tuple[str, list[str]]:
    out, notes = [], []
    for number, line in enumerate(text.splitlines(True), 1):
        body = line.rstrip("\r\n")
        match = _PULL.match(body)
        if match:
            line = f"{match['head']}av pull{match['tail']}{line[len(body):]}"
        elif "git lfs pull" in body or "dvc pull" in body:
            notes.append(f"{path}:{number}: fetches data inside a longer command; use `av pull` there")
        out.append(line)
    return "".join(out), notes


def _command(text: Any) -> str:
    return " ".join(text.split()) if isinstance(text, str) else ""


def _quoted(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def dvc_pipeline(document: Any) -> tuple[list[str], list[str]]:
    """`av repro capture` lines for the stages that can be said that way, and the stages that cannot."""
    lines, notes = [], []
    for name, stage in (document.get("stages") or {}).items():
        stage = stage if isinstance(stage, dict) else {}
        command = _command(stage.get("cmd"))
        if not command or "${" in command or any(key in stage for key in ("foreach", "matrix", "wdir", "do")):
            notes.append(f"dvc.yaml stage '{name}': templates, lists of commands and other folders have no recipe")
            continue
        outputs = [o if isinstance(o, str) else next(iter(o), "") for o in stage.get("outs") or []]
        lines.append(" ".join(["av repro capture", "--run", _quoted(str(name)), "--cmd", _quoted(command),
                               *(f"--outputs {_quoted(o)}" for o in outputs if o)]))
    return lines, notes


def mlproject(document: Any) -> tuple[list[str], list[str]]:
    lines, notes = [], []
    for name, entry in (document.get("entry_points") or {}).items():
        entry = entry if isinstance(entry, dict) else {}
        command = _command(entry.get("command"))
        defaults = {key: value.get("default") if isinstance(value, dict) else None
                    for key, value in (entry.get("parameters") or {}).items()}
        for key, value in defaults.items():
            if value is not None:
                command = command.replace("{" + key + "}", str(value))
        if not command or re.search(r"\{\w+\}", command):
            notes.append(f"MLproject entry '{name}': a parameter has no default, so there is no fixed command")
            continue
        lines.append(f"av repro capture --run {_quoted(str(name))} --cmd {_quoted(command)}")
    return lines, notes


def wandb_sweep(path: str, document: Any) -> tuple[dict[str, Any] | None, str]:
    """A W&B sweep file as an `av sweep` spec, or why it cannot be one."""
    from av_areas.runs.service.sweeps import SweepError, validate_spec

    params: dict[str, Any] = {}
    for name, domain in (document.get("parameters") or {}).items():
        domain = domain if isinstance(domain, dict) else {}
        if "values" in domain:
            params[name] = domain["values"]
        elif "value" in domain:
            params[name] = [domain["value"]]
        elif "min" in domain and "max" in domain and domain.get("distribution") in (
                None, "uniform", "int_uniform", "log_uniform_values"):
            params[name] = {"low": domain["min"], "high": domain["max"],
                            **({"log": True} if domain.get("distribution") == "log_uniform_values" else {})}
        else:
            return None, f"{path}: the range of '{name}' has no equal"
    metric = document.get("metric") or {}
    program = document.get("program")
    if not isinstance(program, str) or "command" in document:
        return None, f"{path}: only sweeps that run a `program` with its own arguments can be written"
    command = " ".join(["python", program, *(f"--{name}={{{name}}}" for name in params)])
    spec = {"params": params, "command": command, "metric": metric.get("name"),
            "direction": "max" if metric.get("goal") == "maximize" else "min"}
    try:
        return validate_spec(spec), ""
    except SweepError as error:
        return None, f"{path}: {error}"


def _yaml(text: str) -> Any:
    try:
        import yaml
    except ImportError:
        return None
    try:
        found = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError):
        return None
    return found if isinstance(found, dict) else None


def build(root: Path, *, lite: bool) -> Suggestion:
    result = Suggestion()
    recipes: list[str] = []
    for file in _files(root):
        path = file.relative_to(root).as_posix()
        name = file.name
        ci = path.startswith(".github/workflows/") and name.endswith((".yml", ".yaml")) or path == ".gitlab-ci.yml"
        sweep = name.endswith((".yml", ".yaml")) and "sweep" in name.lower() and not ci
        if not (ci or sweep or name.endswith(".py") or path in ("dvc.yaml", "MLproject", ".gitattributes")):
            continue
        text = _read(file)
        if text is None:
            result.notes.append(f"{path}: not read (too large or not text)")
            continue
        if name.endswith(".py") or ci:
            changed, notes = ci_file(path, text) if ci else python_file(path, text, lite=lite)
            if changed != text:
                result.changes[path] = (text, changed)
            result.notes += notes
        elif path == ".gitattributes":
            patterns = [line.split()[0] for line in text.splitlines() if "filter=lfs" in line]
            if patterns and not (root / ".avattributes").exists():
                result.changes[".avattributes"] = ("", "".join(
                    f"# {p}: was in Git LFS; Aether-Vault stores large files by itself\n" for p in patterns))
        else:
            document = _yaml(text)
            if document is None:
                result.notes.append(f"{path}: not understood (PyYAML: pip install aether-vault[sci])")
            elif sweep:
                spec, why = wandb_sweep(path, document)
                if spec is None:
                    result.notes.append(why)
                else:
                    target = f"{FOLDER}/{file.stem}.sweep.json"
                    result.changes[target] = ("", json.dumps(spec, indent=1) + "\n")
            else:
                lines, notes = (dvc_pipeline if path == "dvc.yaml" else mlproject)(document)
                recipes += lines
                result.notes += notes
    if recipes:
        result.changes[f"{FOLDER}/repro.sh"] = ("", "".join(line + "\n" for line in ["#!/bin/sh", *recipes]))
    result.changes = {p: c for p, c in result.changes.items() if c[0] or not (root / p).exists()}
    return result


def apply(root: Path, suggestion: Suggestion) -> str:
    """One commit, so `av revert` undoes it. Only on a clean tree, and only files still as they were read."""
    from av_engine import materialize, treecommit
    from av_engine.index import Index

    from .state import MigrationError

    index = Index(root)
    if index.removed or materialize._collect_dirty_paths(root, index):
        raise MigrationError("commit or stash your changes first; the setup patch becomes one commit of its own")
    for path, (before, _after) in suggestion.changes.items():
        target = root / path
        if before:
            if path not in index.entries:
                raise MigrationError(f"{path} is not in Aether-Vault, so `av revert` could not undo the change")
            if _read(target) != before:
                raise MigrationError(f"{path} changed since it was read; run the command again")
        elif target.exists():
            raise MigrationError(f"{path} exists now; run the command again")
    for path, (_before, after) in suggestion.changes.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(after.encode())
    commit = treecommit.commit_scoped_paths(root, sorted(suggestion.changes), "setup: use Aether-Vault after the migration")
    return commit or ""
