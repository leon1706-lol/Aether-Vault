"""Generated project worlds that stand in for real customers: each is built with the original tools' own layouts and
several years of history, with the habits real projects have (renamed files, lost LFS objects, half-finished runs, a
password committed once). No customer's and none of the owner's projects is involved."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

YEAR = 31_536_000
START = 1_600_000_000


def git(root: Path, *args: str, when: int | None = None) -> str:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    if when is not None:
        env.update(GIT_AUTHOR_DATE=f"{when} +0000", GIT_COMMITTER_DATE=f"{when} +0000")
    done = subprocess.run(["git", "-C", str(root), *args], env=env, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def repository(root: Path) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Bo"), ("user.email", "bo@example.invalid"), ("core.autocrlf", "false")):
        git(root, "config", key, value)
    return root


def commit(root: Path, files: dict[str, bytes], message: str, year: float) -> str:
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)
    git(root, "add", "-A")
    git(root, "commit", "-qm", message, when=START + int(year * YEAR))
    return git(root, "rev-parse", "HEAD")


def run(store: Path, number: int, *, commit_id: str = "", status: int = 3, artifact: bytes = b"") -> None:
    """One MLflow run in the file store layout; status 1 is a run that never finished."""
    experiment = store / "mlruns" / "1"
    if not (experiment / "meta.yaml").is_file():
        experiment.mkdir(parents=True)
        (experiment / "meta.yaml").write_text(
            f"artifact_location: {experiment.as_uri()}\nexperiment_id: '1'\nlifecycle_stage: active\nname: vision\n",
            encoding="utf-8")
    name = f"{number:032x}"
    folder = experiment / name
    for part in ("metrics", "params", "tags", "artifacts"):
        (folder / part).mkdir(parents=True)
    end = "null" if status == 1 else str((START + number) * 1000 + 5000)
    (folder / "meta.yaml").write_text(
        f"artifact_uri: {(folder / 'artifacts').as_uri()}\nend_time: {end}\nexperiment_id: '1'\n"
        f"lifecycle_stage: active\nrun_id: {name}\nrun_name: run-{number}\nstart_time: {(START + number) * 1000}\n"
        f"status: {status}\nuser_id: bo\n", encoding="utf-8")
    (folder / "metrics" / "loss").write_text(f"{START * 1000} 0.5 0\n{START * 1000 + 1} 0.25 1\n", encoding="utf-8")
    (folder / "params" / "lr").write_text("0.001", encoding="utf-8")
    if commit_id:
        (folder / "tags" / "mlflow.source.git.commit").write_text(commit_id, encoding="utf-8")
    if artifact:
        (folder / "artifacts" / "model.bin").write_bytes(artifact)


def lab(root: Path) -> Path:
    """A small lab: one repository, a renamed script, a finished run, one that never ended and one that names nothing."""
    repository(root)
    commit(root, {"train.py": b"print(1)\n", ".gitignore": b"mlruns/\n"}, "start", 0)
    git(root, "mv", "train.py", "fit.py")
    head = commit(root, {"fit.py": b"print(2)\n"}, "rename and change", 1.5)
    run(root, 1, commit_id=head, artifact=b"weights-1")
    run(root, 2, status=1)
    run(root, 3, artifact=b"weights-1")
    return root


def vision(root: Path) -> Path:
    """A vision team on Git LFS whose oldest image was lost from the LFS store."""
    repository(root)
    git(root, "lfs", "install", "--local")
    git(root, "lfs", "track", "*.img")
    commit(root, {"data/a.img": b"old image " * 100}, "first images", 0)
    commit(root, {"data/a.img": b"new image " * 100, "data/b.img": b"another " * 100}, "new images", 2)
    oid = git(root, "lfs", "ls-files", "--all", "--long").splitlines()
    lost = next(line.split()[0] for line in git(root, "lfs", "ls-files", "--long", "HEAD~1").splitlines())
    assert any(line.startswith(lost) for line in oid)
    (root / ".git" / "lfs" / "objects" / lost[:2] / lost[2:4] / lost).unlink()
    return root


def language(root: Path) -> Path:
    """A language model team's folder: copies called final, final2 and a key pasted into a config."""
    root.mkdir(parents=True)
    weights = os.urandom(20_000)
    for name in ("model_v1.bin", "model_final.bin", "model_final2.bin"):
        (root / name).write_bytes(weights)
    (root / "eval").mkdir()
    (root / "eval" / "scores.csv").write_text("step,score\n1,0.4\n2,0.6\n", encoding="utf-8")
    (root / "config.ini").write_text("[hub]\ntoken = hf_" + "Ab3" * 12 + "\n", encoding="utf-8")
    return root


def company(root: Path, projects: int = 50) -> list[Path]:
    """Fifty projects, git and plain folders mixed."""
    found = []
    seed = repository(root / "seed")
    commit(seed, {"README.md": b"shared start\n"}, "start", 0)
    for number in range(projects):
        folder = root / f"project-{number:02}"
        if number % 2:
            folder.mkdir()
            (folder / "notes.md").write_text(f"project {number}\n", encoding="utf-8")
        else:
            shutil.copytree(seed, folder)
            commit(folder, {"notes.md": f"project {number}\n".encode()}, f"notes {number}", 1 + number / projects)
        found.append(folder)
    shutil.rmtree(seed, onerror=_writable)
    return found


def _writable(function, path, _error) -> None:
    os.chmod(path, 0o600)
    function(path)
