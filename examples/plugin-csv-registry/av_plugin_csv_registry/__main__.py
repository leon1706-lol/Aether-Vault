from av_plugin_sdk import protocol

from . import CsvRegistrySource

protocol.serve(CsvRegistrySource())
