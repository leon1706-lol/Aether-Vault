"""The built-in sources. Each is an `av_plugin_sdk.Source`; `detect` picks one for a location."""
from __future__ import annotations

import os
from contextvars import ContextVar

from av_plugin_sdk.base import Source
from av_plugin_sdk.context import Context
from av_plugin_sdk.errors import NotFound, PluginError, Unsupported
from av_plugin_sdk.types import Detection

from .croissant import CroissantSource
from .delta import DeltaSource
from .dvc import DvcSource
from .folder import FolderSource
from .git import GitSource
from .guard import guard
from .huggingface import HuggingFaceSource
from .iceberg import IcebergSource
from .labelstudio import LabelStudioSource
from .lakefs import LakeFsSource
from .localtrackers import GuildSource, SacredSource, TrackioSource
from .mlflow import MlflowSource
from .modelapps import ComfyUiSource, DownloadsSource, LmStudioSource, OllamaSource
from .neptune import NeptuneSource
from .aim import AimSource
from .clearml import ClearMlSource
from .cloudml import AzureMlSource, DatabricksSource, SageMakerSource, VertexSource
from .comet import CometSource
from .cvat import CvatSource
from .oxen import OxenSource
from .pachyderm import PachydermSource
from .quilt import QuiltSource
from .releases import GitHubSource, GitLabSource, KaggleSource, OpenMlSource, ZenodoSource
from .oci import OciSource
from .package import PackageSource
from .project import ProjectSource
from .storage import StorageSource
from .tensorboard import TensorBoardSource
from .weights import WandbSource

#: name -> class, the most specific first (`folder` takes any folder)
SOURCES: dict[str, type[Source]] = {"package": PackageSource, "project": ProjectSource, "huggingface": HuggingFaceSource, "oci": OciSource, "croissant": CroissantSource, "mlflow": MlflowSource, "wandb": WandbSource, "neptune": NeptuneSource, "sagemaker": SageMakerSource, "vertex": VertexSource, "azureml": AzureMlSource, "databricks": DatabricksSource, "aim": AimSource, "trackio": TrackioSource, "sacred": SacredSource,
                                     "guild": GuildSource, "dvc": DvcSource, "git": GitSource,
                                     "tensorboard": TensorBoardSource, "lakefs": LakeFsSource, "github": GitHubSource, "gitlab": GitLabSource, "zenodo": ZenodoSource, "openml": OpenMlSource, "kaggle": KaggleSource, "comet": CometSource, "clearml": ClearMlSource,
                                     "labelstudio": LabelStudioSource, "cvat": CvatSource, "delta": DeltaSource, "iceberg": IcebergSource,
                                     "storage": StorageSource,
                                     "ollama": OllamaSource, "comfyui": ComfyUiSource, "lmstudio": LmStudioSource,
                                     "oxen": OxenSource, "pachyderm": PachydermSource, "quilt": QuiltSource, "downloads": DownloadsSource, "folder": FolderSource}


for _source in SOURCES.values():
    guard(_source)


#: "docker" runs installed plugins in a container (`--isolate docker`, or `AV_PLUGIN_ISOLATE`)
ISOLATE: ContextVar[str] = ContextVar("av_plugin_isolate", default="")


def installed_sources() -> list[str]:
    """The installed, switched-on source plugins. A built-in source of the same name wins."""
    from ..plugins import manager

    out = []
    for plugin_id, record in sorted(manager.installed().items()):
        kind = record["versions"][record["current"]]["manifest"].get("kind")
        if record.get("enabled") and kind in ("source", "storage") and plugin_id not in SOURCES:
            out.append(plugin_id)
    return out


def _plugin(name: str, context: Context) -> Source:
    from ..plugins import manager, process

    folder, manifest, _ = manager.startable(name)
    source = process.PluginSource(folder, manifest, context,
                                  isolate=ISOLATE.get() or os.environ.get("AV_PLUGIN_ISOLATE", ""))
    source.VERSION = manifest.version
    source.FILES = dict(manager.installed()[name]["versions"][manifest.version]["files"])
    return source


def create(name: str, context: Context | None = None) -> Source:
    context = context or Context(adapter=name)
    if name in SOURCES:
        return SOURCES[name](context)
    if name in installed_sources():
        return _plugin(name, context)
    raise Unsupported(f"there is no source named '{name}'", next_step="`av migrate sources` lists them.")


def detect(location: str) -> tuple[str, Detection]:
    """Built-in sources first, then installed plugins; `folder` takes what nobody else claims."""
    from ..plugins import PluginRefused

    names = [name for name in SOURCES if name != "folder"]
    for name in [*names, *installed_sources(), "folder"]:
        try:
            source = create(name)
        except PluginRefused:
            continue  # blocked or changed: it may not look either
        try:
            found = source.detect(location)
        except PluginError:
            if name in SOURCES:
                raise
            continue  # a broken plugin must not stop the others from being asked
        finally:
            if name not in SOURCES:
                source.close()
        if found:
            return name, found
    raise NotFound(f"no source recognises '{location}'", next_step="Name one with `av migrate from NAME SOURCE`.")
