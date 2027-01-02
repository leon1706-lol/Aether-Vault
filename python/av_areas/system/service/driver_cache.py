"""The shared verified cache and looking into a file without downloading it."""
from __future__ import annotations

from av_core.errors import AVError

from .. import contracts
from .driver_common import api, opened, version_of


def stats(request: contracts.Nothing, context) -> dict:
    return api(context).cache_stats()


def clear(request: contracts.Nothing, context) -> dict:
    return api(context).cache_clear()


def verify(request: contracts.Nothing, context) -> dict:
    data = api(context).cache_verify()
    if data["damaged"]:
        raise AVError("integrity_failed", f"{len(data['damaged'])} of {data['checked']} cached objects were damaged and set "
                      f"aside (first: {data['damaged'][0][:12]}); they are fetched again when read")
    return data


def pin(request: contracts.CachePin, context) -> dict:
    return api(context).cache_pin(request.name, list(request.digests), ttl=request.ttl)


def unpin(request: contracts.CacheUnpin, context) -> dict:
    return api(context).cache_pin(request.name, list(request.digests), unpin=True)


def quota(request: contracts.DriverNamed, context) -> dict:
    return api(context).cache_quota(request.name, None, False)


def set_quota(request: contracts.CacheQuota, context) -> dict:
    return api(context).cache_quota(request.scope, request.amount, request.remove)


def priority(request: contracts.CachePriority, context) -> dict:
    driver = api(context)
    if request.repo is None:
        if request.ref or request.paths:
            raise AVError("validation", "--ref and --path need --repo")
        return driver.cache_priority(list(request.digests), request.priority)
    with opened(request.repo) as (repository, _):
        return driver.cache_priority(list(request.digests), request.priority, repository,
                                     version_of(request.repo, request.ref), list(request.paths))


def inspect_file(request: contracts.InspectFile, context) -> dict:
    driver = api(context)
    with opened(request.repo) as (repository, _):
        return driver.inspect_file(repository, request.path, version_of(request.repo, request.ref))


def warm(request: contracts.CacheWarm, context) -> dict:
    driver = api(context)
    with opened(request.repo) as (repository, scope):
        data = driver.cache_warm(repository, scope, version_of(request.repo, request.ref), list(request.paths),
                                 list(request.layers), request.archives)
    if not data["ok"]:
        raise AVError("validation", f"{len(data['failed'])} of {data['pieces']} pieces could not be fetched: "
                      f"{data['failed'][0]}")
    return data
