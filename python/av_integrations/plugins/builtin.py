"""What ships with AV, listed beside the store's plugins. Made from the code, so it cannot differ from it."""
from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path
from typing import Any

#: module of `av_plugins` -> what kind of plugin it is
AUTOMATIC = {"lightning": "framework", "transformers": "framework", "pytorch": "framework", "keras": "framework",
             "jax": "framework", "accelerate": "framework", "peft": "framework", "trl": "framework",
             "sklearn": "framework", "xgboost": "framework", "lightgbm": "framework", "trackers": "framework",
             "jupyter": "workflow", "airflow": "workflow", "prefect": "workflow", "dagster": "workflow", "ray": "workflow"}
TITLES = {"lightning": "PyTorch Lightning", "transformers": "Hugging Face Transformers", "pytorch": "PyTorch",
          "keras": "Keras and TensorFlow", "jax": "JAX", "accelerate": "Accelerate", "peft": "PEFT", "trl": "TRL",
          "sklearn": "scikit-learn", "xgboost": "XGBoost", "lightgbm": "LightGBM", "trackers": "Tracker links",
          "jupyter": "Jupyter", "airflow": "Airflow", "prefect": "Prefect", "dagster": "Dagster", "ray": "Ray Train"}

# Where a source's one-line summary is too long, or capitalises a name its owner writes otherwise.
SOURCE_TITLES = {"lakefs": "lakeFS", "project": "Whole project", "quilt": "Quilt", "lmstudio": "LM Studio",
                 "ollama": "Ollama", "downloads": "torch hub and Keras downloads", "tensorboard": "TensorBoard",
                 "package": "Offline package", "pachyderm": "Pachyderm"}


#: versions of the other tool an adapter tells apart; the others follow the page named under "checked against"
SOURCE_VERSIONS = {"croissant": "Croissant 1.x", "delta": "Delta tables up to the reader version the adapter names",
                   "dvc": "DVC lock schema up to 2.0; newer is read with a warning",
                   "iceberg": "Iceberg format versions the adapter names; newer is refused"}
#: what has to be there besides AV itself
NEEDS = {"aim": "the `aim` package", "oxen": "the `oxen` program or package", "git": "the `git` program",
         "dvc": "the `git` program", "project": "the `git` program", "wandb": "aether-vault[migrate-wandb]",
         "neptune": "aether-vault[migrate-neptune]", "delta": "aether-vault[migrate-tables]",
         "iceberg": "aether-vault[migrate-tables]", "sagemaker": "aether-vault[migrate-s3]",
         "vertex": "aether-vault[migrate-gcs]", "azureml": "aether-vault[migrate-azure]"}
PLATFORMS = "Windows, Linux and macOS"
SIGNATURE = "part of the signed AV release; no separate plugin signature"
DOCS = "https://leon1706-lol.github.io/Aether-Vault/docs/"
MAINTAINED = "maintained and released with AV"
#: what a source of each level brings over, one more per level
LEVELS = ("files", "artifacts", "history", "workflows")


def _summary(text: str) -> str:
    return " ".join(text.split("\n\n")[0].split())


def automatic() -> list[dict[str, Any]]:
    """The plugins that commit by themselves (AV Main), described by their own docstrings; nothing is imported."""
    from av_core._version import version

    found = importlib.util.find_spec("av_plugins")
    assert found is not None and found.origin is not None  # the same package ships both
    folder = Path(found.origin).parent
    return [{"id": name, "name": name, "kind": kind, "label": "admin", "included": True, "status": "active",
             "publisher": "Aether-Vault", "license": "PolyForm-Noncommercial-1.0.0", "edition": "main",
             "editions": "AV Main", "capabilities": ["commits by itself"], "maintenance": MAINTAINED,
             "documentation": DOCS + "guide/plugins/", "limitations": [], "platforms": PLATFORMS,
             "source_versions": "the releases CI installs (see requirements/ci)", "signature": SIGNATURE,
             "needs": f"the {TITLES[name]} library you use it with",
             "description": _summary(ast.get_docstring(ast.parse((folder / f"{name}.py").read_text("utf-8"))) or ""),
             "title": TITLES[name], "tested_with": ["real"], "versions": [{"version": version}]}
            for name, kind in AUTOMATIC.items()]


def _checked(cls: type) -> list[str]:
    """The official page and the date: the class's own, else its module's."""
    found: tuple[str, ...] = getattr(cls, "CHECKED_AGAINST", ()) or getattr(sys.modules[cls.__module__], "CHECKED_AGAINST", ())
    return list(found)


def entries() -> list[dict[str, Any]]:
    from av_core._version import version

    from ..adapters import SOURCES

    out = []
    for name, cls in sorted(SOURCES.items()):
        description = _summary(cls.__doc__ or "")
        title = getattr(cls, "SUMMARY", "").split(":")[0].split(",")[0].removeprefix("A ") or name
        title = SOURCE_TITLES.get(name) or title[0].upper() + title[1:]
        out.append({"id": name, "name": name, "title": title, "kind": "source", "label": "admin", "included": True, "status": "active",
                    "publisher": "Aether-Vault", "license": "PolyForm-Noncommercial-1.0.0", "description": description,
                    "level": getattr(cls, "LEVEL", 1), "tested_with": [getattr(cls, "TESTED", "")],
                    "editions": "AV Lite and AV Main", "capabilities": list(LEVELS[:getattr(cls, "LEVEL", 1)]),
                    "maintenance": MAINTAINED, "documentation": DOCS + f"integrations/sources/{name}/",
                    "limitations": [f"does not bring over {f.source}" for f in cls.MAPPING if f.kind == "not-mapped"],
                    "checked_against": _checked(cls),
                    "platforms": PLATFORMS, "signature": SIGNATURE, "needs": NEEDS.get(name, "nothing besides AV"),
                    "source_versions": SOURCE_VERSIONS.get(name, "as on the page it was checked against"),
                    "versions": [{"version": version}]})
    return out + automatic()
