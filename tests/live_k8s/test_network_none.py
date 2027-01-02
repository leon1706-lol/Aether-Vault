"""AV-02 on a real cluster: a `network: none` sandbox pod cannot reach an in-cluster service; a `bridge` one can.

Needs a cluster whose CNI enforces NetworkPolicy (kind + Calico, see the `sandbox-k8s-live` job) and kubectl:
    AV_LIVE_K8S=1 pytest tests/live_k8s -m live_k8s
"""
import json
import os
import subprocess
import time

import pytest

from python.av_areas.sandbox.adapters.base import JobSpec
from python.av_areas.sandbox.adapters.kubernetes import KubernetesDriver

pytestmark = [pytest.mark.live_k8s, pytest.mark.skipif(os.environ.get("AV_LIVE_K8S") != "1", reason="needs a cluster: set AV_LIVE_K8S=1")]

IMAGE = "busybox:1.36@sha256:73aaf090f3d85aa34ee199857f03fa3a95c8ede2ffd4cc2cdb5b94e566b11662"
SERVICE = "av-echo"
WANT = "av-echo-says-hi"
# The suite runs with a fake HOME, where kubectl would find no cluster.
KUBECONFIG = os.environ.get("KUBECONFIG") or os.path.join(os.environ["AV_TEST_REAL_HOME"], ".kube", "config")


@pytest.fixture(scope="module", autouse=True)
def cluster_config():
    """For the whole file: the echo pod is set up once, before any per-test environment."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("KUBECONFIG", KUBECONFIG)
        yield


def kubectl(*args, input=None, check=True):
    done = subprocess.run(["kubectl", *args], input=input, capture_output=True, text=True)
    assert not check or done.returncode == 0, f"kubectl {' '.join(args)}: {done.stderr}"
    return done


@pytest.fixture(scope="module")
def echo(cluster_config):
    manifests = [
        {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": SERVICE, "labels": {"app": SERVICE}},
         "spec": {"containers": [{"name": "echo", "image": IMAGE, "command": [
             "sh", "-c", f"mkdir -p /www && echo {WANT} > /www/index.html && httpd -f -p 8080 -h /www"],
             "ports": [{"containerPort": 8080}]}]}},
        {"apiVersion": "v1", "kind": "Service", "metadata": {"name": SERVICE},
         "spec": {"selector": {"app": SERVICE}, "ports": [{"port": 8080, "targetPort": 8080}]}},
    ]
    kubectl("apply", "-f", "-", input=json.dumps({"apiVersion": "v1", "kind": "List", "items": manifests}))
    kubectl("wait", "--for=condition=Ready", f"pod/{SERVICE}", "--timeout=180s")
    yield f"http://{SERVICE}.default.svc.cluster.local:8080/"
    kubectl("delete", "pod,service", SERVICE, "--ignore-not-found", check=False)


def run_job(tmp_path, job_id, url, network):
    driver = KubernetesDriver(tmp_path)
    script = f"wget -T 5 -q -O- {url}"
    status = driver.submit(JobSpec(job_id=job_id, command=[IMAGE, "sh", "-c", script], network=network))
    assert status.state == "running", status.message
    try:
        for _ in range(120):
            state = driver.status(job_id)
            if state.state != "running":
                return state, driver.logs(job_id)
            time.sleep(1)
        raise AssertionError("the sandbox pod did not finish")
    finally:
        driver.cancel(job_id)
        driver._drop_policy(job_id)


def test_a_bridge_pod_reaches_the_service(tmp_path, echo):
    state, out = run_job(tmp_path, "k8s-live-bridge", echo, "bridge")
    assert state.state == "succeeded" and WANT in out, out


def test_a_network_none_pod_cannot_reach_the_service(tmp_path, echo):
    state, out = run_job(tmp_path, "k8s-live-none", echo, "none")
    assert state.state == "failed" and WANT not in out
