"""What plugs into the operating system: the file manager's menu, the kernel module, repair and safe mode."""
from __future__ import annotations

from .. import contracts
from .driver_common import api


def install_menu(request: contracts.Nothing, context) -> dict:
    return api(context).explorer("install")


def remove_menu(request: contracts.Nothing, context) -> dict:
    return api(context).explorer("remove")


def kernel_status(request: contracts.Nothing, context) -> dict:
    return api(context).kernel_status()


def kernel_plan(request: contracts.KernelAction, context) -> dict:
    return api(context).kernel_plan(request.action, request.source)


def kernel_change(request: contracts.KernelSteps, context) -> dict:
    return api(context).kernel_run(request.plan)


def repair_status(request: contracts.Nothing, context) -> dict:
    return api(context).repair("status", None)


def repair_run(request: contracts.DriverRepair, context) -> dict:
    return api(context).repair("run", request.repo)


def repair_on(request: contracts.Nothing, context) -> dict:
    return api(context).repair("on", None)


def repair_off(request: contracts.Nothing, context) -> dict:
    return api(context).repair("off", None)


def safe_mode_status(request: contracts.Nothing, context) -> dict:
    return api(context).safe_mode("status")


def leave_safe_mode(request: contracts.Nothing, context) -> dict:
    return api(context).safe_mode("leave")
