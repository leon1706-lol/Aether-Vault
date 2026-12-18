"""Docker Hub mirroring is secret-gated, additive, and never replaces the GHCR tags."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = [ROOT / ".github" / "workflows" / n for n in ("release.yml", "docker-edge.yml")]
HUB = "12leon/aether-vault-engine"


def test_every_hub_tag_is_gated_on_the_secret_check():
    for wf in WORKFLOWS:
        text = wf.read_text(encoding="utf-8")
        for line in text.splitlines():
            if HUB in line and "tags" not in line:
                assert "steps.dh.outputs.enabled == 'true'" in line, f"{wf.name}: ungated Docker Hub tag: {line.strip()}"


def test_gate_step_reads_both_secrets_and_login_is_conditional():
    for wf in WORKFLOWS:
        text = wf.read_text(encoding="utf-8")
        assert "DOCKERHUB_USERNAME" in text and "DOCKERHUB_TOKEN" in text
        login = re.search(r"- uses: docker/login-action@\S+ # v\d+(?:\.\d+)*\n\s+if: steps\.dh\.outputs\.enabled == 'true'", text)
        assert login, f"{wf.name}: the Docker Hub login must be conditional"


def test_ghcr_tags_are_untouched():
    release = WORKFLOWS[0].read_text(encoding="utf-8")
    for tag in ("latest", "${{ github.ref_name }}"):
        assert f"ghcr.io/leon1706-lol/aether-vault-engine:{tag}" in release
    edge = WORKFLOWS[1].read_text(encoding="utf-8")
    assert "ghcr.io/leon1706-lol/aether-vault-engine:edge" in edge


def test_only_the_one_engine_image_is_published():
    for wf in WORKFLOWS:
        text = wf.read_text(encoding="utf-8")
        assert not re.search(r"aether-vault-engine:(server|webui)-", text), f"{wf.name}: a slim image tag is still published"
        assert not re.search(r"target:\s*(server|webui)\b", text), f"{wf.name}: a slim Dockerfile target is still built"
    assert not re.search(r"^FROM .* AS (server|webui)$", (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.M)


def test_hub_description_exists_and_names_the_image():
    text = (ROOT / "docker" / "DOCKERHUB.md").read_text(encoding="utf-8")
    assert HUB in text and "PolyForm" in text
