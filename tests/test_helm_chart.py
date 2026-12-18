"""v1.3.4 (W0.3): the Helm chart's default `image.repository` pointed at
`ghcr.io/leon1706/aether-vault-engine` -- an org with no such image. Every real publisher
(Dockerfile, release.yml, docker-edge.yml, the release compose file) uses `leon1706-lol`.
`helm-lint` (tests.yml) only schema-verifies the rendered chart (`helm template | kubeconform
-strict`) -- it has no opinion on whether the *values* point at something real, so this drift
was invisible to CI. This module is the stack-free guard against it recurring; PyYAML is
already a `[dev]`/`[docker]` extra (pyproject.toml), never a hard dependency.
"""
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
VALUES_PATH = REPO_ROOT / "deploy" / "helm" / "aether-vault" / "values.yaml"
CHART_PATH = REPO_ROOT / "deploy" / "helm" / "aether-vault" / "Chart.yaml"
RELEASE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "release.yml"

# The one real publisher of this image, read straight from the workflow that pushes it --
# so this test fails the moment release.yml's own tags ever change instead of drifting
# silently the way values.yaml just did.
_IMAGE_TAG_RE = re.compile(r"ghcr\.io/([\w.-]+)/aether-vault-engine:latest")


def _published_org() -> str:
    text = RELEASE_WORKFLOW.read_text(encoding="utf-8")
    match = _IMAGE_TAG_RE.search(text)
    assert match, f"{RELEASE_WORKFLOW} has no 'ghcr.io/<org>/aether-vault-engine:latest' tag to compare against"
    return match.group(1)


def _load_values() -> dict:
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load(VALUES_PATH.read_text(encoding="utf-8"))


class TestHelmChartImageMatchesPublisher:
    def test_default_image_repository_is_the_real_published_org(self):
        values = _load_values()
        repository = values["image"]["repository"]
        expected_org = _published_org()
        assert repository == f"ghcr.io/{expected_org}/aether-vault-engine", (
            f"values.yaml's default image.repository ({repository!r}) does not match the "
            f"org release.yml actually publishes to (ghcr.io/{expected_org}/...) — this chart's "
            f"default image would not exist"
        )

    def test_repository_field_is_not_the_stale_org(self):
        # A direct regression guard for the specific incident, independent of whichever org
        # release.yml resolves to today.
        values = _load_values()
        assert values["image"]["repository"] != "ghcr.io/leon1706/aether-vault-engine"


def test_chart_yaml_is_valid_yaml_with_version_fields():
    yaml = pytest.importorskip("yaml")
    chart = yaml.safe_load(CHART_PATH.read_text(encoding="utf-8"))
    assert chart.get("version"), "Chart.yaml is missing a chart 'version'"
    assert chart.get("appVersion"), "Chart.yaml is missing an 'appVersion'"


# --- V1.6.3: per-role resource presets + footprint env knobs ----------------------------

CHART_DIR = VALUES_PATH.parent


def _values():
    yaml = pytest.importorskip("yaml")
    return yaml.safe_load(VALUES_PATH.read_text(encoding="utf-8"))


def test_values_have_per_role_resources_and_footprint_knobs():
    values = _values()
    assert values["resources"] == {}  # empty = use the preset for engine.role
    presets = values["resourcesByRole"]
    assert set(presets) == {"all", "server", "webui"}
    for role, spec in presets.items():
        assert spec["limits"]["memory"] and spec["requests"]["memory"], role
    assert presets["server"]["limits"]["memory"] != presets["all"]["limits"]["memory"]
    engine = values["engine"]
    assert engine["uvicornWorkers"] == 1
    assert engine["limitConcurrency"] == ""
    assert engine["nodeHeapMb"] == 256
    assert engine["maxUploadBytes"] == 0
    assert engine["role"] in presets


def test_deployment_template_wires_the_knobs_and_the_role_preset():
    text = (CHART_DIR / "templates" / "deployment.yaml").read_text(encoding="utf-8")
    for name in ("AV_UVICORN_WORKERS", "AV_UVICORN_LIMIT_CONCURRENCY", "AV_WEBUI_NODE_HEAP_MB", "AV_MAX_UPLOAD_BYTES"):
        assert f"- name: {name}" in text, name
    assert "index .Values.resourcesByRole .Values.engine.role" in text
    assert "{{- if .Values.engine.limitConcurrency }}" in text  # unset stays unset, not ""


def _hook_weight(template: str) -> int:
    text = (REPO_ROOT / "deploy" / "helm" / "aether-vault" / "templates" / template).read_text(encoding="utf-8")
    assert '"helm.sh/hook": pre-install' in text, f"{template} must be a pre-install hook"
    return int(re.search(r'"helm.sh/hook-weight": "(-?\d+)"', text).group(1))


def test_the_chart_secret_exists_before_the_migration_hook_reads_it():
    """A plain Secret is created after pre-install hooks, so the migration Job's `secretKeyRef` could not resolve on a
    fresh install (found by scripts/k8s_ha_drill.sh on a real cluster)."""
    assert _hook_weight("secret.yaml") < _hook_weight("migration-job.yaml")


# ---- AV-15 / AV-16 / AV-04 / AV-14: the chart refuses unsafe combinations and ships unprivileged defaults -------------

import shutil
import subprocess

CHART_DIR = REPO_ROOT / "deploy" / "helm" / "aether-vault"
needs_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="needs the helm binary")
BASE = ["--set", "database.url=postgresql+asyncpg://u:p@h:5432/d", "--set", "redis.url=redis://h:6379/0"]


def _template(*sets: str):
    args = ["helm", "template", "av", str(CHART_DIR), *BASE]
    for item in sets:
        args += ["--set", item]
    return subprocess.run(args, capture_output=True, text=True)


def _docs(output: str) -> list[dict]:
    yaml = pytest.importorskip("yaml")
    return [d for d in yaml.safe_load_all(output) if d]


@needs_helm
def test_default_render_requires_auth_and_uses_one_replica():
    proc = _template()
    assert proc.returncode == 0, proc.stderr
    deployment = next(d for d in _docs(proc.stdout) if d["kind"] == "Deployment")
    env = {e["name"]: e.get("value") for e in deployment["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["AV_REQUIRE_AUTH"] == "1" and deployment["spec"]["replicas"] == 1
    assert env["AV_CAS_ISOLATION"] == "shared" and "AV_CAS_SHARED_ACK" not in env


@needs_helm
def test_anonymous_install_needs_an_explicit_second_flag():
    assert "allowAnonymous" in _template("auth.requireAuth=false").stderr
    assert _template("auth.requireAuth=false", "auth.allowAnonymous=true").returncode == 0


@needs_helm
@pytest.mark.parametrize("sets", [["replicaCount=2"], ["autoscaling.enabled=true"],
                                  ["replicaCount=3", "rateLimit.backend=redis"], ["replicaCount=3", "authSpike.backend=redis"]])
def test_memory_backends_refuse_more_than_one_replica(sets):
    proc = _template(*sets)
    assert proc.returncode != 0 and "redis" in proc.stderr


@needs_helm
def test_redis_backends_allow_several_replicas():
    assert _template("replicaCount=3", "rateLimit.backend=redis", "authSpike.backend=redis").returncode == 0


@needs_helm
def test_tenancy_refuses_shared_storage_and_a_missing_app_role():
    assert "shared" in _template("tenancy.enforce=true", "database.appUrl=postgresql+asyncpg://a:p@h/d").stderr
    assert "appUrl" in _template("tenancy.enforce=true", "tenancy.casIsolation=isolated").stderr
    assert _template("tenancy.enforce=true", "tenancy.casIsolation=isolated", "database.appUrl=postgresql+asyncpg://a:p@h/d").returncode == 0
    acked = _template("tenancy.enforce=true", "tenancy.allowSharedCas=true", "database.appUrl=postgresql+asyncpg://a:p@h/d")
    assert acked.returncode == 0 and "AV_CAS_SHARED_ACK" in acked.stdout


@needs_helm
def test_pods_run_unprivileged_with_a_read_only_root():
    docs = _docs(_template().stdout)
    for kind in ("Deployment", "Job"):
        pod = next(d for d in docs if d["kind"] == kind)["spec"]["template"]["spec"]
        assert pod["securityContext"]["runAsNonRoot"] is True and pod["securityContext"]["runAsUser"] == 10001
        ctr = pod["containers"][0]["securityContext"]
        assert ctr["readOnlyRootFilesystem"] is True and ctr["allowPrivilegeEscalation"] is False
        assert ctr["capabilities"]["drop"] == ["ALL"]
    mounts = {m["mountPath"] for m in next(d for d in docs if d["kind"] == "Deployment")["spec"]["template"]["spec"]["containers"][0]["volumeMounts"]}
    assert mounts == {"/data", "/tmp"}


def test_values_defaults_are_the_safe_ones():
    values = _load_values()
    assert values["replicaCount"] == 1 and values["auth"]["requireAuth"] is True and values["auth"]["allowAnonymous"] is False
    assert values["tenancy"]["allowSharedCas"] is False
