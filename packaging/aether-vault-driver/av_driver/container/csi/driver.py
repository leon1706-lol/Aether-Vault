"""The CSI services over gRPC: Identity, Controller (pins a ref to a commit; never sees data) and Node."""
from __future__ import annotations

import functools
from collections.abc import Callable
from concurrent import futures
from typing import Any

import grpc
from google.protobuf import wrappers_pb2

from av_driver.container.csi import csi_pb2 as pb
from av_driver.container.csi import csi_pb2_grpc as services
from av_driver.container.csi.node import Node, check_attributes
from av_driver.errors import DriverError
from av_sdk import storage

NAME, VERSION = "csi.aether-vault.io", "1.0.0"
_CODES = {"validation": grpc.StatusCode.INVALID_ARGUMENT, "auth_failed": grpc.StatusCode.UNAUTHENTICATED,
          "access_denied": grpc.StatusCode.PERMISSION_DENIED, "not_found": grpc.StatusCode.NOT_FOUND,
          "unavailable_offline": grpc.StatusCode.UNAVAILABLE, "name_conflict": grpc.StatusCode.ALREADY_EXISTS}
READ_MODES = (pb.VolumeCapability.AccessMode.SINGLE_NODE_READER_ONLY, pb.VolumeCapability.AccessMode.MULTI_NODE_READER_ONLY,
              pb.VolumeCapability.AccessMode.SINGLE_NODE_WRITER)  # kubelet asks WRITER for inline volumes; the mount stays read-only


def answering(method: Callable[..., Any]) -> Callable[..., Any]:
    """Driver errors become gRPC status codes with the same message."""

    @functools.wraps(method)
    def call(self: Any, request: Any, context: Any) -> Any:
        try:
            return method(self, request, context)
        except DriverError as error:
            context.abort(_CODES.get(error.reason, grpc.StatusCode.FAILED_PRECONDITION), str(error))
        except storage.StorageError as error:
            context.abort(_CODES.get(str(error.reason), grpc.StatusCode.FAILED_PRECONDITION), str(error))

    return call


def _require(value: object, what: str) -> None:
    if not value:
        raise DriverError("validation", f"{what} is missing")


def _refuse_capabilities(capabilities: Any) -> str:
    for capability in capabilities:
        if capability.HasField("block"):
            return "a version is a folder, not a block device"
        if capability.access_mode.mode not in READ_MODES:
            return "volumes are read-only: use a ReadOnlyMany or ReadWriteOnce claim with readOnly"
    return ""


class Identity(services.IdentityServicer):
    def __init__(self, controller: bool) -> None:
        self.controller = controller

    def GetPluginInfo(self, request: Any, context: Any) -> Any:
        return pb.GetPluginInfoResponse(name=NAME, vendor_version=VERSION)

    def GetPluginCapabilities(self, request: Any, context: Any) -> Any:
        capability = pb.PluginCapability(service=pb.PluginCapability.Service(type=pb.PluginCapability.Service.CONTROLLER_SERVICE))
        return pb.GetPluginCapabilitiesResponse(capabilities=[capability])

    def Probe(self, request: Any, context: Any) -> Any:
        return pb.ProbeResponse(ready=wrappers_pb2.BoolValue(value=True))


class Controller(services.ControllerServicer):
    def __init__(self, open_remote: Callable[..., Any] = storage.open_remote) -> None:
        self._open = open_remote
        # name -> capacity asked for. Only this process's volumes: there is nothing else to remember, a volume being no
        # more than a name for a commit.
        self._volumes: dict[str, int] = {}

    def ControllerGetCapabilities(self, request: Any, context: Any) -> Any:
        rpc = pb.ControllerServiceCapability.RPC(type=pb.ControllerServiceCapability.RPC.CREATE_DELETE_VOLUME)
        return pb.ControllerGetCapabilitiesResponse(capabilities=[pb.ControllerServiceCapability(rpc=rpc)])

    @answering
    def CreateVolume(self, request: Any, context: Any) -> Any:
        _require(request.name, "name")
        _require(request.volume_capabilities, "volume_capabilities")
        problem = _refuse_capabilities(request.volume_capabilities)
        if problem:
            raise DriverError("validation", problem)
        if self._volumes.get(request.name, request.capacity_range.required_bytes) != request.capacity_range.required_bytes:
            raise DriverError("name_conflict", f"the volume {request.name} exists with another capacity")
        own = check_attributes(dict(request.parameters))
        if not own.get("commit"):
            token = request.secrets.get("token")
            _require(token and own.get("project"), "to pin a ref, the parameter `project` and a provisioner secret with `token`")
            repository = self._open(own["server"], own["project"], token)
            own["commit"] = repository.resolve(own["ref"]).commit
        self._volumes[request.name] = request.capacity_range.required_bytes
        return pb.CreateVolumeResponse(volume=pb.Volume(volume_id=request.name, volume_context=own,
                                                        capacity_bytes=request.capacity_range.required_bytes))

    @answering
    def DeleteVolume(self, request: Any, context: Any) -> Any:
        _require(request.volume_id, "volume_id")
        self._volumes.pop(request.volume_id, None)
        return pb.DeleteVolumeResponse()  # a volume is a name for a commit: there is nothing to delete

    @answering
    def ValidateVolumeCapabilities(self, request: Any, context: Any) -> Any:
        _require(request.volume_id, "volume_id")
        _require(request.volume_capabilities, "volume_capabilities")
        if request.volume_id not in self._volumes and not request.volume_context:
            raise DriverError("not_found", f"this driver made no volume {request.volume_id}")
        problem = _refuse_capabilities(request.volume_capabilities)
        if problem:
            return pb.ValidateVolumeCapabilitiesResponse(message=problem)
        confirmed = pb.ValidateVolumeCapabilitiesResponse.Confirmed(volume_capabilities=request.volume_capabilities)
        return pb.ValidateVolumeCapabilitiesResponse(confirmed=confirmed)


class NodeService(services.NodeServicer):
    def __init__(self, node: Node, node_id: str) -> None:
        self.node, self.node_id = node, node_id

    def NodeGetCapabilities(self, request: Any, context: Any) -> Any:
        return pb.NodeGetCapabilitiesResponse()

    def NodeGetInfo(self, request: Any, context: Any) -> Any:
        return pb.NodeGetInfoResponse(node_id=self.node_id)

    @answering
    def NodePublishVolume(self, request: Any, context: Any) -> Any:
        _require(request.volume_id, "volume_id")
        _require(request.target_path, "target_path")
        _require(request.HasField("volume_capability"), "volume_capability")
        problem = _refuse_capabilities([request.volume_capability])
        if problem:
            raise DriverError("validation", problem)
        self.node.publish(request.volume_id, request.target_path, dict(request.volume_context), dict(request.secrets))
        return pb.NodePublishVolumeResponse()

    @answering
    def NodeUnpublishVolume(self, request: Any, context: Any) -> Any:
        _require(request.volume_id, "volume_id")
        _require(request.target_path, "target_path")
        self.node.unpublish(request.volume_id, request.target_path)
        return pb.NodeUnpublishVolumeResponse()


def build(endpoint: str, *, node: Node | None = None, node_id: str = "", controller: bool = False) -> Any:
    """A server on `endpoint` (a unix socket address) with the services of this role."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=16))
    services.add_IdentityServicer_to_server(Identity(controller), server)
    if controller:
        services.add_ControllerServicer_to_server(Controller(), server)
    if node is not None:
        services.add_NodeServicer_to_server(NodeService(node, node_id), server)
    if server.add_insecure_port(endpoint) == 0:  # a local socket: kubelet is the only client
        raise DriverError("validation", f"cannot listen on {endpoint}")
    return server
