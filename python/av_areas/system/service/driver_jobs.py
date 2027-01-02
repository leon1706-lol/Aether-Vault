"""Sealed job inputs: pin the exact files, run against them, check afterwards what was read."""
from __future__ import annotations

from av_core.errors import AVError

from .. import contracts
from .driver_common import api, opened


def seal(request: contracts.JobSeal, context) -> dict:
    driver = api(context)
    with opened(request.repo) as (repository, scope):
        return driver.job_seal(repository, scope, request.ref, request.repo, request.out, request.days)


def run_job(request: contracts.JobRun, context) -> dict:
    from ..sdk.driver import driver_repo

    driver = api(context)
    source = driver.job_source(request.bundle, request.repo)
    resolved = (lambda: driver_repo.remote_spec(source, None)) if "://" in source else None
    with opened(source) as (repository, _):
        return driver.job_run(request.bundle, list(request.command), repository, request.at, request.require_signed,
                              request.signer, request.repo, resolved)


def verify(request: contracts.JobCheck, context) -> dict:
    driver = api(context)
    if request.repo:
        with opened(request.repo) as (repository, _):
            data = driver.job_verify(request.bundle, repository, request.require_signed, request.signer)
    else:
        data = driver.job_verify(request.bundle, None, request.require_signed, request.signer)
    if not data["ok"]:
        raise AVError("integrity_failed", "; ".join(data["problems"]))
    return data


def release(request: contracts.JobBundle, context) -> dict:
    return api(context).job_release(request.bundle)
