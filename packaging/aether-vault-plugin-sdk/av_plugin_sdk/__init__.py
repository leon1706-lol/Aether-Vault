"""AV Plugin SDK: what a plugin for Aether-Vault is written against. Standard library only, Apache-2.0."""
from .base import CONTRACT_VERSION, Destination, Source
from .context import Connection, Context
from .errors import AuthError, Cancelled, Damaged, NotFound, PluginError, RateLimited, Unsupported
from .manifest import Manifest, ManifestError
from .mapping import Field
from .types import (STATES, Detection, FileItem, Identity, Inspection, MetricPoint, MetricSeries, Outcome, Report,
                    Revision, RunRecord, Scope, Warn)

__version__ = "1.0.0"

__all__ = [
    "CONTRACT_VERSION", "STATES", "AuthError", "Cancelled", "Connection", "Context", "Damaged", "Destination",
    "Detection", "Field", "FileItem", "Identity", "Inspection", "Manifest", "ManifestError", "MetricPoint",
    "MetricSeries", "NotFound", "Outcome", "PluginError", "RateLimited", "Report", "Revision", "RunRecord", "Scope",
    "Source", "Unsupported", "Warn", "__version__",
]
