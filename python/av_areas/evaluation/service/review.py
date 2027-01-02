"""The reviewer gate: approve or reject a change set or an improver version. The registry refuses a review by the
target's own proposer and needs the `review` right."""
from __future__ import annotations

from av_core.errors import AVError
from av_engine import remote
from av_engine.callsite import online

from .. import contracts

_WHY = "reviews are server-authoritative."


def submit(request: contracts.SubmitReview, context) -> dict:
    _, _, client = online(context, _WHY)
    resp = remote.send(client, "post", "/api/reviews", json={
        "target_type": request.target_type, "target_id": request.target_id, "decision": request.decision,
        "comment": request.comment,
    })
    if resp.status_code == 403:
        raise AVError("scope_denied", "Token lacks the 'review' scope.")
    if resp.status_code == 422 and "own proposer" in resp.text:
        raise AVError("validation", "You proposed this — another identity must review it.")
    if resp.status_code not in (200, 201):
        raise AVError("validation", f"Registry rejected the review: {resp.text[:200]}")
    return resp.json()


def listing(request: contracts.ListReviews, context) -> dict:
    _, _, client = online(context, _WHY)
    params = {name: value for name, value in (("target_type", request.target_type), ("target_id", request.target_id))
              if value}
    return {"reviews": (remote.look(client, "/api/reviews", params=params) or {}).get("reviews", [])}
