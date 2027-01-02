"""Docker/Kubernetes/Slurm drivers: resource flags, tool failures (missing binary, timeout, non-zero) and odd backend states."""
import subprocess


from python.av_areas.sandbox.adapters.base import FAILED, RUNNING, JobSpec, Mount
from python.av_areas.sandbox.adapters.docker import DockerDriver
from python.av_areas.sandbox.adapters.kubernetes import KubernetesDriver, _build_pod_manifest
from python.av_areas.sandbox.adapters.slurm import SlurmDriver

MODULES = {
    "docker": "python.av_areas.sandbox.adapters.docker",
    "kubernetes": "python.av_areas.sandbox.adapters.kubernetes",
    "slurm": "python.av_areas.sandbox.adapters.slurm",
}


class Done:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def fake_run(monkeypatch, driver, *replies):
    """Each call pops the next reply; an exception instance is raised instead of returned."""
    import importlib

    module = importlib.import_module(MODULES[driver])
    calls, queue = [], list(replies)

    def run(args, **kw):
        calls.append(args)
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, BaseException):
            raise reply
        return reply

    monkeypatch.setattr(module.subprocess, "run", run)
    return calls


FULL = dict(cpu_limit=2.0, memory_limit_mb=512, gpu=True, env={"K": "v"}, mounts=[Mount("/h", "/c", "rw")])


def test_kubernetes_manifest_resources_and_env():
    pod = _build_pod_manifest(JobSpec(job_id="j", command=["img", "a"], **FULL))
    container = pod["spec"]["containers"][0]
    assert container["resources"]["limits"] == {"cpu": "2.0", "memory": "512Mi", "nvidia.com/gpu": "1"}
    assert container["env"] == [{"name": "K", "value": "v"}]
    assert pod["spec"]["volumes"][1]["hostPath"]["path"] == "/h"


def test_kubernetes_failures_and_phases(tmp_path, monkeypatch):
    driver = KubernetesDriver(tmp_path)
    spec = JobSpec(job_id="j", command=["img"])
    fake_run(monkeypatch, "kubernetes", OSError("no kubectl"))
    assert "isolation could not be set up" in driver.submit(spec).message
    bridge = JobSpec(job_id="j", command=["img"], network="bridge")
    assert "apply failed" in driver.submit(bridge).message
    assert driver.status("j").state == FAILED
    assert driver.logs("j") == ""
    fake_run(monkeypatch, "kubernetes", Done(1, stderr="denied"))
    assert "denied" in driver.submit(spec).message and "denied" in driver.submit(bridge).message
    fake_run(monkeypatch, "kubernetes", Done(0, stdout="Weird "))
    assert "unexpected pod phase" in driver.status("j").message
    fake_run(monkeypatch, "kubernetes", Done(0, stdout="Running "), OSError("gone"))
    assert driver.cancel("j") is False
    fake_run(monkeypatch, "kubernetes", Done(0, stdout="Running "))
    assert driver.cancel("j") is True
    fake_run(monkeypatch, "kubernetes", Done(0, stdout="out", stderr="err"))
    assert driver.logs("j") == "outerr"
    assert driver.cancel("j") is False


def test_docker_flags_and_failures(tmp_path, monkeypatch):
    driver = DockerDriver(tmp_path)
    spec = JobSpec(job_id="j", command=["img"], cwd=tmp_path, **FULL)
    calls = fake_run(monkeypatch, "docker", Done(0))
    assert driver.submit(spec).state == RUNNING
    assert "--gpus" in calls[0] and "-e" in calls[0] and "-w" in calls[0]
    fake_run(monkeypatch, "docker", subprocess.TimeoutExpired("docker", 1))
    assert "docker run failed" in driver.submit(spec).message
    assert driver.status("j").state == FAILED
    assert driver.logs("j") == ""
    fake_run(monkeypatch, "docker", Done(1))
    assert driver.status("j").message == "container not found"
    fake_run(monkeypatch, "docker", Done(0, stdout="paused 0"))
    assert "unexpected container state" in driver.status("j").message
    fake_run(monkeypatch, "docker", Done(0, stdout="running 0"), OSError("x"))
    assert driver.cancel("j") is False
    fake_run(monkeypatch, "docker", Done(0, stdout="running 0"), Done(0))
    assert driver.cancel("j") is True


def test_slurm_script_and_failures(tmp_path, monkeypatch):
    driver = SlurmDriver(tmp_path)
    spec = JobSpec(job_id="j", command=["run.sh"], cwd=tmp_path, **FULL)
    fake_run(monkeypatch, "slurm", Done(0))
    assert driver.submit(spec).state == RUNNING
    script = driver._script_path("j").read_text()
    assert "--gres=gpu:1" in script and "export K='v'" in script and f"cd {tmp_path}" in script
    fake_run(monkeypatch, "slurm", OSError("no sbatch"))
    assert "sbatch failed" in driver.submit(spec).message
    fake_run(monkeypatch, "slurm", Done(1, stderr="bad"))
    assert "bad" in driver.submit(spec).message
    fake_run(monkeypatch, "slurm", OSError("no squeue"))
    assert driver.status("j").state == FAILED
    fake_run(monkeypatch, "slurm", Done(0, stdout=""), OSError("no sacct"))
    assert driver.status("j").state == FAILED
    fake_run(monkeypatch, "slurm", Done(0, stdout=""), Done(0, stdout=""))
    assert "not found" in driver.status("j").message
    fake_run(monkeypatch, "slurm", Done(0, stdout="RUNNING"), OSError("x"))
    assert driver.cancel("j") is False
    fake_run(monkeypatch, "slurm", Done(0, stdout="RUNNING"), Done(0))
    assert driver.cancel("j") is True
    driver._output_path("j").write_text("hello")
    assert driver.logs("j") == "hello"
    driver._output_path("j").unlink()
    driver._output_path("j").mkdir()
    assert driver.logs("j") == ""


def test_a_report_the_registry_rejects_never_reaches_the_job(tmp_path, monkeypatch):
    from av_areas.sandbox.service import jobs
    from av_engine import remote

    def broken(root):
        raise RuntimeError("registry trouble")

    monkeypatch.setattr(remote, "registry", broken)
    assert jobs.report_job(tmp_path, "j1", "local", None, ["true"], "running") is None
    assert jobs.report_status(tmp_path, "j1", "finished", 0) is None
