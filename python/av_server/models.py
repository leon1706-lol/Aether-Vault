from datetime import datetime, timezone
import uuid

from sqlalchemy import BigInteger, Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, JSON, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import declarative_base

Base = declarative_base()


def utcnow_naive() -> datetime:
    """Timezone-aware UTC 'now', returned as a naive datetime.

    Replaces the deprecated datetime.utcnow(). We strip tzinfo so the value stays
    compatible with the naive DateTime columns used throughout the schema (mixing naive
    and aware datetimes in comparisons raises TypeError).
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


class DBObject(Base):
    """Represents a stored CAS blob (model weights, dataset shard, code file). `tenant_id`
    joins the primary key -- `(tenant_id, hash)`, not bare `hash` -- the schema
    prerequisite for a future genuinely-separate per-tenant object store. Physical
    per-tenant storage separation itself is NOT implemented yet."""
    __tablename__ = "objects"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    hash = Column(String, primary_key=True)
    # BigInteger, not Integer: ML weights/datasets routinely exceed the 2.1 GB INT4 ceiling.
    size = Column(BigInteger, nullable=False)
    created_at = Column(DateTime, default=utcnow_naive)


class DBTree(Base):
    """
    One row per entry inside a Merkle tree node.
    (tenant_id, tree_hash, path_name) form a composite primary key — see DBObject's own
    docstring for why `tenant_id` joined this PK in migration 0014.
    Either child_tree_hash (sub-directory) or object_hash (leaf blob) is set.
    """
    __tablename__ = "trees"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    tree_hash = Column(String, primary_key=True)
    path_name = Column(String, primary_key=True)
    child_tree_hash = Column(String, nullable=True)
    # No ForeignKey on objects.hash: a `.safetensors` artifact split into per-layer shards
    # never has its whole-file blob uploaded as a single object, only the layer shards
    # are -- object_hash still holds the real content hash but isn't guaranteed to exist
    # as its own row. Enforcing the FK made every layer-split commit fail to insert.
    object_hash = Column(String, nullable=True)
    size = Column(BigInteger, nullable=True)  # see DBObject.size — multi-GB artifacts
    type = Column(String)  # 'tree' | 'file' | 'artifact'
    layers = Column(JSON, default=list)
    # CDC chunk manifests for opaque checkpoints (.pt/.pth/.ckpt): [{"hash","size","offset"}].
    # Mirrors `layers` — same storage pattern, same create_all migration caveat for existing
    # DBs (`ALTER TABLE trees ADD COLUMN chunks JSON;` or drop/recreate).
    chunks = Column(JSON, default=list)
    # Digest of the checksum-list object of a large whole file (see av_engine/blocklist.py); layers carry theirs inside the layer.
    blocks = Column(String, nullable=True)


class DBCommit(Base):
    """
    A commit record persisted to PostgreSQL.
    tags   → JSONB array of free-form string labels.
    metrics → JSONB dict of float/int experiment metrics.
    """
    __tablename__ = "commits"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    hash = Column(String, primary_key=True)
    message = Column(String, nullable=False)
    author = Column(String, default="anonymous")
    timestamp = Column(DateTime, default=utcnow_naive)
    # No ForeignKey on parent_hash: commits can be pushed shallow / out-of-order (e.g. from
    # the offline pending-push queue, or a clone that never received older history), and a
    # missing parent must not raise an IntegrityError → HTTP 500. Integrity of the DAG is
    # still anchored by the content-addressed hashes themselves.
    parent_hash = Column(String, nullable=True, index=True)
    # Merge commits have more than one parent; parent_hash keeps parents[0] and everything
    # beyond it lands here as a JSON array string. Nullable -- normal commits are single-parent.
    extra_parents = Column(String, nullable=True)
    # ed25519 signature JSON blob over the canonical commit JSON. Nullable: unsigned
    # commits are and stay valid ("tamper evidence, not a trust network" — SECURITY.md).
    signature = Column(Text, nullable=True)
    # Content id of the environment snapshot object this commit was made under --
    # persisted so cloned repos keep both the replay pointer and signature validity.
    env_snapshot_id = Column(Text, nullable=True)
    # zlib of the exact bytes `hash` was computed over; rows from before 0025 have none.
    payload = Column(LargeBinary, nullable=True)
    root_tree_hash = Column(String, nullable=False)
    tags = Column(ARRAY(String), default=list)
    metrics = Column(JSON, default=dict)
    # Per-project separation: every `av init` repo gets a stable project_id, included in
    # the client's hashed commit payload so two projects never collide on the same hash;
    # project_name is a denormalized display label, intentionally not part of the hash.
    project_id = Column(String, nullable=False, index=True)
    project_name = Column(String, nullable=False)

    # V1.6.0 (WS5.7): list_commits' primary query is exactly this shape --
    # `WHERE project_id = ... ORDER BY timestamp DESC LIMIT ... OFFSET ...`. The lone
    # single-column `project_id` index (above) lets Postgres filter but not avoid a
    # separate sort step over every matching row before LIMIT/OFFSET can apply; this
    # composite index (with DESC baked into the index itself, matching the query's own
    # ORDER BY direction) lets that query satisfy both the filter and the ordering from one
    # index scan on a project with a large commit history.
    __table_args__ = (
        Index("ix_commits_project_timestamp", "project_id", timestamp.desc()),
    )


class DBRef(Base):
    """Branch / tag reference pointing to a commit hash."""
    __tablename__ = "refs"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    name = Column(String, primary_key=True)
    commit_hash = Column(String, ForeignKey("commits.hash"), nullable=False)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
    # v1.9.0: "branch" (default, every pre-existing row) or "tag"; `meta` carries an
    # annotated tag's tagger/message/time so `fetch` can rebuild the tag object.
    kind = Column(String, nullable=False, default="branch", server_default="branch")
    meta = Column(JSON, nullable=True)
    deleted_at = Column(DateTime, nullable=True)


# ---------------------------------------------------------------------------
# v1.2.0 — autonomous-loop layer (runs, events, webhooks, audit). All additive;
# migration 0002 creates them (see python/av_server/migrations/versions/).
# ---------------------------------------------------------------------------

def _new_uuid() -> str:
    return str(uuid.uuid4())


class DBRun(Base):
    """A first-class Experiment/Run: groups commits produced by one training effort.

    Agents and humans alike start runs (`av run start` / SDK / POST /api/runs); every
    commit pushed while a run is active is filed into run_commits, and metrics_summary
    keeps the LATEST value per metric so lineage queries never need to walk trees.
    parent_run_id enables 'this fine-tune descended from that run' chains.
    """
    __tablename__ = "runs"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    name = Column(String, nullable=True)
    # created | running | completed | failed — plain strings keep SQLite heal-tests portable.
    status = Column(String, nullable=False, default="created")
    # v1.3.1 (RSI R1, todo.md A.1): train | meta | scoring | eval — a "meta" run improves
    # the improver (agent code/prompts/tools/policy), not the target model directly.
    # server_default="train" so migration 0006 backfills every pre-v1.3.1 row without a
    # NULL, matching what every existing run always semantically was.
    kind = Column(String, nullable=False, default="train")
    # v1.3.1: which improver version (DBImproverVersion.id) authored this run, when known.
    # No FK — same shallow/out-of-order-write rationale as parent_run_id below.
    improver_id = Column(String, nullable=True, index=True)
    # v1.3.1 (RSI R2, migration 0007): metric-gaming detection signals — train/eval gap,
    # eval-only improvement, data-overlap (exact set intersection of CAS object hashes
    # between the training tree and an eval suite's objects). Computed and attached by
    # the CLI/SDK at run-finish time; null until then.
    integrity_signals = Column(JSON, nullable=True)
    # v1.3.1 (RSI R3, migration 0008): experiment planner + budget account pointers, and
    # why an auto-stopped run stopped (plateau|divergence|nan|canary_failure|budget|None).
    plan_id = Column(String, nullable=True, index=True)
    budget_id = Column(String, nullable=True, index=True)
    stop_reason = Column(String, nullable=True)
    # v1.3.1 (RSI R4, migration 0009): which lessons-object version this run's agent
    # last read before starting — `av run start` warns (never blocks) when unset.
    lessons_id = Column(String, nullable=True, index=True)
    parent_run_id = Column("parent_run_id", String, ForeignKey("runs.id"), nullable=True)
    created_by = Column(String, nullable=True)  # resolved auth identity ('owner'/username)
    config_hash = Column(String, nullable=True)
    code_pointer = Column(JSON, nullable=True)  # {git_remote, git_sha, dirty}
    # v1.2.5: opt-in pointer to a published `.avh` context-memory object (`av handoff
    # --publish`). Null unless the repo owner explicitly published — notes can hold
    # private reasoning, so this is never set implicitly by a normal commit/push.
    avh_object_id = Column(Text, nullable=True)
    env_snapshot_id = Column(String, nullable=True)
    # v1.3.0 (todo.md item 7): the most recent av promote/merge policy decision made for
    # THIS run's active commit, reported by the CLI via POST /api/runs/{id}/policy-outcome
    # right after enforce_policy()/promote() decides — {"decision": "allow"|"deny",
    # "rule": str|None, "at": ISO-8601}. Null until the first decision for this run.
    policy_outcome = Column(JSON, nullable=True)
    # Latest value per metric name: {"val_loss": 0.31, "steps": 12000} — refreshed on
    # every linked commit push. Query-friendly without walking commit trees.
    metrics_summary = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
    completed_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("ix_runs_project_status", "project_id", "status"),
        Index("ix_runs_parent", "parent_run_id"),
    )


class DBRunCommit(Base):
    """Join table: which commits belong to which run (a run usually spans many)."""
    __tablename__ = "run_commits"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    run_id = Column(String, ForeignKey("runs.id"), primary_key=True)
    commit_hash = Column(String, ForeignKey("commits.hash"), primary_key=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBEvent(Base):
    """Append-only event stream: the resumable cursor feed agents/orchestrators poll.

    id is an autoincrementing integer — its monotonicity IS the cursor contract
    (?since=<last seen id> returns strictly newer events in id order).
    """
    __tablename__ = "events"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts = Column(DateTime, default=utcnow_naive, nullable=False)
    project_id = Column(String, nullable=True, index=True)
    kind = Column(String, nullable=False)  # commit | ref | run | promote | gc | webhook_test
    payload = Column(JSON, nullable=True)

    __table_args__ = (Index("ix_events_project_kind_id", "project_id", "kind", "id"),)


class DBWebhook(Base):
    """A subscriber URL that receives signed POSTs for matching events."""
    __tablename__ = "webhooks"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    url = Column(String, nullable=False)
    # Stored verbatim because deliveries must be SIGNED with it (HMAC-SHA256 over the
    # body); never returned by any API response (masked listing only).
    secret = Column(String, nullable=False)
    project_id = Column(String, nullable=True, index=True)  # null = all projects
    kinds = Column(JSON, nullable=True)  # null = all kinds; else list of kind strings
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow_naive)
    # v1.2.5 delivery health — updated by _deliver_one() on every attempt outcome, so
    # "is this webhook currently healthy?" doesn't require joining webhook_deliveries.
    last_success_at = Column(DateTime, nullable=True)
    last_failure_at = Column(DateTime, nullable=True)
    consecutive_failures = Column(Integer, nullable=False, default=0)
    # Set (with `active` flipped false) when consecutive_failures crosses
    # AV_WEBHOOK_DISABLE_AFTER; cleared by `av webhooks enable`.
    disabled_reason = Column(Text, nullable=True)


class DBAuditLog(Base):
    """Immutable who-did-what trail for mutating API calls (trust/enterprise surface)."""
    __tablename__ = "audit_log"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts = Column(DateTime, default=utcnow_naive, nullable=False)
    username = Column(String, nullable=True)  # resolved identity; None in Anonymous mode
    action = Column(String, nullable=False)   # e.g. 'commit.push', 'ref.update', 'run.create'
    project_id = Column(String, nullable=True, index=True)
    details = Column(JSON, nullable=True)
    # v1.2.2 audit depth: the HTTP outcome of the mutation (201 created, 409 idempotent
    # duplicate, ...) so the trail answers "did it actually land?", not just "was it tried".
    status_code = Column(Integer, nullable=True)
    # Hash-chained by `id`'s own natural order -- no `prev_id` column (unlike
    # policy_packs). Populated by database.py's `_chain_audit_log` before_flush listener,
    # never by a call site. See audit_chain.py for the formula.
    chain_hash = Column(String, nullable=False)
    pruned_prev = Column(String, nullable=True)  # the hash of the pruned row this one followed
    # Optional ed25519 signature over chain_hash (audit_signing.py) -- NULL unless
    # AV_AUDIT_SIGNING_KEY_PATH is configured; absence never blocks chain verification,
    # only signature verification specifically.
    signature = Column(String, nullable=True)

    # username/action indexes support the richer audit filters. Declared here too (not
    # just in the migration) so this model stays the single source of truth
    # `_heal_legacy_indexes` diffs an adopted volume against.
    __table_args__ = (
        Index("ix_audit_ts", "ts"),
        Index("ix_audit_log_username", "username"),
        Index("ix_audit_log_action", "action"),
    )


class DBWebhookDelivery(Base):
    """Per-attempt webhook delivery ledger (v1.2.2, migration 0003).

    Every fan-out attempt is persisted BEFORE the POST goes out ('pending') and updated
    after ('delivered' / 'failed'). Failed rows carry next_retry_at and are re-driven by
    the server's retry worker until AV_WEBHOOK_MAX_ATTEMPTS is exhausted → 'dead'
    (dead-letter). The event's kind/payload/project_id are snapshotted onto the row so a
    retry reconstructs the byte-identical signed body even if the original event has since
    been retention-swept from `events`.
    """
    __tablename__ = "webhook_deliveries"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    webhook_id = Column(String, ForeignKey("webhooks.id"), nullable=False, index=True)
    event_id = Column(Integer, nullable=True, index=True)
    event_kind = Column(String, nullable=True)
    project_id = Column(String, nullable=True)
    payload = Column(JSON, nullable=True)
    attempt = Column(Integer, nullable=False, default=1)
    # pending | delivered | failed | dead
    status = Column(String, nullable=False, default="pending", index=True)
    response_code = Column(Integer, nullable=True)
    last_error = Column(String, nullable=True)
    next_retry_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


# ---------------------------------------------------------------------------
# RSI R1 (v1.3.1): improver versioning, self-edit proposals, signed policy packs,
# capability canaries, and project freeze state. Each of ImproverVersion/ChangeSet/
# PolicyPack is a lightweight server-side index row over a CAS object -- the actual
# manifest/diff/policy document lives content-addressed in `.av/objects/`.
# ---------------------------------------------------------------------------

class DBImproverVersion(Base):
    """One version of the improver (agent code/prompts/tool schemas/policy-pack ref),
    content-addressed via `manifest_object_id`. `parent_id` (no FK — see module-level
    rationale) forms the improver lineage graph `GET /api/improvers/{id}/lineage` walks."""
    __tablename__ = "improver_versions"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    manifest_object_id = Column(String, nullable=False)
    parent_id = Column(String, nullable=True, index=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBChangeSet(Base):
    """A structured self-edit proposal (diff + rationale + predicted risk) against an
    improver version. `object_id` is the CAS id of the actual proposal document."""
    __tablename__ = "change_sets"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    improver_id = Column(String, nullable=True, index=True)
    object_id = Column(String, nullable=False)
    # proposed | approved | rejected | applied | rolled_back
    status = Column(String, nullable=False, default="proposed")
    risk = Column(String, nullable=True)  # low | medium | high
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)

    __table_args__ = (Index("ix_change_sets_project_status", "project_id", "status"),)


class DBPolicyPack(Base):
    """A published, signed policy pack — append-only and hash-chained (`prev_id` +
    `chain_hash`) so the sequence of promotion-rule changes is itself tamper-evident,
    the same "tamper evidence, not a trust network" guarantee signed commits carry
    (`python/av_core/signing.py`). `object_id` is the CAS id of the actual pack document
    (see `.av/policies.json`'s `policy_version: 2` shape, `cmd_policy.py`)."""
    __tablename__ = "policy_packs"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False)
    prev_id = Column(String, nullable=True)
    chain_hash = Column(String, nullable=False)
    published_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)

    __table_args__ = (Index("ix_policy_packs_project_created", "project_id", "created_at"),)


class DBCanaryResult(Base):
    """One capability-canary run's outcome for a given improver version — the mandatory
    pass gate `av improver promote` checks before allowing an improver promotion."""
    __tablename__ = "canary_results"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, nullable=False, index=True)
    improver_id = Column(String, nullable=False, index=True)
    suite_object_id = Column(String, nullable=False)
    passed = Column(Boolean, nullable=False)
    details = Column(JSON, nullable=True)
    run_id = Column(String, nullable=True, index=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBEvalSuite(Base):
    """A task/eval suite definition — content-addressed like `DBImproverVersion`. `frozen`
    (todo.md B.7): once true, no route may mutate this row's `object_id`/metadata again —
    a training run may not modify the eval it's scored against. `blind` (todo.md F.26):
    results against this suite are score-redacted for any reader without the `scorer`
    scope until explicitly revealed (`DBEvalResult.revealed`)."""
    __tablename__ = "eval_suites"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False)
    name = Column(String, nullable=True)
    frozen = Column(Boolean, nullable=False, default=False)
    blind = Column(Boolean, nullable=False, default=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBEvalResult(Base):
    """One scoring outcome against an eval suite — `POST /api/eval/results` requires the
    `scorer` scope (todo.md F.25: the held-out eval vault's actual enforcement is this
    scope check, not a separate mechanism). `revealed` defaults True (ordinary, non-blind
    scoring); a blind suite's results are created with `revealed=False` and only flipped
    by `POST /api/eval/results/{id}/reveal` (also `scorer`-scoped)."""
    __tablename__ = "eval_results"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, nullable=False, index=True)
    suite_id = Column(String, nullable=False, index=True)
    run_id = Column(String, nullable=True, index=True)
    score = Column(JSON, nullable=True)
    details = Column(JSON, nullable=True)
    revealed = Column(Boolean, nullable=False, default=True)
    scored_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBEvalAdapter(Base):
    """An external eval adapter registration (todo.md F.27): `command` is a JSON argv
    list — the subprocess contract is JSON on stdin, JSON on stdout, non-zero exit =
    failed scoring (see `av eval adapter run`), so success can't be silently redefined
    in-tree by whatever's currently checked in."""
    __tablename__ = "eval_adapters"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    name = Column(String, nullable=False)
    command = Column(JSON, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBTask(Base):
    """A curriculum task/difficulty-ramp proposal (todo.md B.8)."""
    __tablename__ = "tasks"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    title = Column(String, nullable=False)
    description = Column(String, nullable=True)
    difficulty = Column(String, nullable=True)
    status = Column(String, nullable=False, default="proposed")  # proposed|accepted|rejected
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBPlan(Base):
    """An experiment plan (hypotheses, ablations, budget, stop rules) — content-addressed
    like every other RSI artifact (todo.md D.16)."""
    __tablename__ = "plans"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBBudget(Base):
    """A compute/storage/step quota, scoped to one run or a whole lineage (todo.md D.17).
    Counters are stored inline (not JSON) so SQL can increment/aggregate them directly —
    `av budget consume` does an atomic `UPDATE ... SET x_used = x_used + :delta`, never a
    read-modify-write race between two processes consuming the same budget concurrently."""
    __tablename__ = "budgets"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    scope = Column(String, nullable=False)  # "run" | "lineage"
    scope_ref = Column(String, nullable=False, index=True)  # a run_id, or a lineage root run_id
    compute_seconds_limit = Column(Float, nullable=True)
    storage_bytes_limit = Column(BigInteger, nullable=True)
    step_limit = Column(Integer, nullable=True)
    compute_seconds_used = Column(Float, nullable=False, default=0.0)
    storage_bytes_used = Column(BigInteger, nullable=False, default=0)
    steps_used = Column(Integer, nullable=False, default=0)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBCausalLink(Base):
    """An agent-authored (or verified) claim: this change CAUSED that metric delta
    (todo.md E.21) — explicit, beyond `parent_run_id`'s bare lineage pointer."""
    __tablename__ = "causal_links"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(String, nullable=False, index=True)
    cause_type = Column(String, nullable=False)  # "change_set" | "commit"
    cause_ref = Column(String, nullable=False, index=True)
    effect_metric = Column(String, nullable=False)
    effect_delta = Column(Float, nullable=True)
    verified = Column(Boolean, nullable=False, default=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBStrategyEntry(Base):
    """A searchable record of what worked/failed across lineages (todo.md E.22) — beyond
    `.avh` context-memory notes, which are per-repo and not cross-run-queryable."""
    __tablename__ = "strategy_entries"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    technique = Column(String, nullable=False)
    hyperparameters = Column(JSON, nullable=True)
    data_mix = Column(JSON, nullable=True)
    outcome = Column(String, nullable=False)  # worked | failed | inconclusive
    run_ids = Column(JSON, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBLessons(Base):
    """A versioned "what we believe now" document (todo.md E.23) — content-addressed and
    append-only-by-convention (each update is a NEW row; `/latest` by `created_at`
    resolves the current version), same pattern as `policy_packs` minus the hash-chain
    (lessons revise freely; they are not a tamper-evident policy log)."""
    __tablename__ = "lessons"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBReview(Base):
    """A reviewer's decision on a change set OR an improver version (todo.md H.34) —
    `av improver promote`'s dual gate consults reviews against the CANDIDATE improver id
    directly when `.av/improver_policy.json` sets `require_review`, since one improver
    version can be the eventual promotion target regardless of which change set (if any)
    produced it."""
    __tablename__ = "reviews"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    target_type = Column(String, nullable=False)  # "change_set" | "improver"
    target_id = Column(String, nullable=False, index=True)
    reviewer = Column(String, nullable=True)
    decision = Column(String, nullable=False)  # approve | reject
    comment = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBCritique(Base):
    """A structured objection attached to a change set OR an improver version (todo.md
    H.35) — must be resolved or explicitly waived before promotion clears; a waiver is
    itself audited. Same target_type/target_id generalization as `DBReview`."""
    __tablename__ = "critiques"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    target_type = Column(String, nullable=False)  # "change_set" | "improver"
    target_id = Column(String, nullable=False, index=True)
    author = Column(String, nullable=True)
    objection = Column(String, nullable=False)
    status = Column(String, nullable=False, default="open")  # open | resolved | waived
    resolution = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBBlackboardEntry(Base):
    """A durable shared claim with authors and evidence links (todo.md H.36) — beyond the
    ordered event stream, a place for hypotheses that outlive any one event."""
    __tablename__ = "blackboard_entries"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    claim = Column(String, nullable=False)
    author = Column(String, nullable=True)
    evidence = Column(JSON, nullable=True)  # [{"type": "run"|"commit"|"critique", "ref": str}]
    status = Column(String, nullable=False, default="open")  # open | resolved
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBProjectFreeze(Base):
    """Global per-project kill-switch state (todo.md C.15/I.40): while `frozen`, the
    server denies every write except reads and rollback — enforced both client-side
    (`_AuthRetryGroup.invoke()`) and here, so a compromised/rogue local client can't just
    skip the check."""
    __tablename__ = "project_freeze"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    project_id = Column(String, primary_key=True)
    frozen = Column(Boolean, nullable=False, default=False)
    reason = Column(String, nullable=True)
    frozen_by = Column(String, nullable=True)
    frozen_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=True, onupdate=utcnow_naive)


# ---------------------------------------------------------------------------
# RSI R5 (v1.3.1): sandbox jobs, tool manifests, action logs. These are server-side
# INDEX/AUDIT records, not the sandbox executor's own job state -- a driver's LIVE state
# lives wherever that driver can actually re-query it (a container, a Pod, a Slurm job).
# ---------------------------------------------------------------------------

class DBSandboxJob(Base):
    """A server-side record of one sandbox job submission (todo.md G.29) — lets `av
    sandbox queue` list jobs across drivers/machines without every driver needing its own
    listing capability (a `local` job on a laptop has none at all)."""
    __tablename__ = "sandbox_jobs"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True)  # the caller-assigned job_id (see sandbox.base.JobSpec)
    project_id = Column(String, nullable=False, index=True)
    improver_id = Column(String, nullable=True, index=True)
    driver = Column(String, nullable=False)  # local | docker | kubernetes | slurm
    state = Column(String, nullable=False, default="pending")
    exit_code = Column(Integer, nullable=True)
    command = Column(JSON, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBToolManifest(Base):
    """A published version of an improver version's tool permission manifest (todo.md
    G.30) — append-only version history, `/latest` resolved by `created_at`, same pattern
    as `DBLessons`/`DBPolicyPack` minus the hash-chain."""
    __tablename__ = "tool_manifests"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    improver_id = Column(String, nullable=False, index=True)
    object_id = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


# ---------------------------------------------------------------------------
# v1.3.2 — Enterprise identity & tenancy. Additive: every table here is NEW, and every
# pre-existing tenant-scoped table gains a `tenant_id` column across two follow-up
# migrations (nullable + backfill, then NOT NULL + RLS-enable) to avoid one long lock.
#
# DEFAULT_TENANT_ID is a fixed, well-known UUID so it can be a literal in the RLS
# policy's COALESCE fallback -- every pre-existing row backfills to it, so an
# unconfigured deployment behaves byte-identically to pre-v1.3.2.
# ---------------------------------------------------------------------------

DEFAULT_TENANT_ID = "00000000-0000-0000-0000-000000000001"


class DBTenant(Base):
    """A billing/isolation boundary. `slug` is the human-facing identifier (`av tenant
    show <slug>`); `id` is the UUID every tenant-scoped row's `tenant_id` FK's to."""
    __tablename__ = "tenants"

    id = Column(String, primary_key=True, default=_new_uuid)
    slug = Column(String, nullable=False, unique=True, index=True)
    name = Column(String, nullable=False)
    status = Column(String, nullable=False, default="active")  # active | suspended
    settings = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    suspended_at = Column(DateTime, nullable=True)  # v1.9.0


class DBProject(Base):
    """The tenant that owns a `project_id`. Was purely virtual before v1.3.2 — `av init`
    mints `project_id` client-side and no server-side row ever existed for it (`GET
    /api/projects` was a `GROUP BY DBCommit.project_id`, see routes/repository.py::list_projects).
    `id` reuses the existing free-text project_id string verbatim — no rename anywhere
    else in the schema. First writer for an unseen project_id claims it for their tenant
    (`_enforce_project_tenant()`, server.py) — this table is lazily populated, not
    pre-provisioned, matching `av init`'s zero-ceremony flow."""
    __tablename__ = "projects"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    archived_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True)  # in the trash until purged


class DBUser(Base):
    """A durable identity — local, SSO-provisioned, or SCIM-provisioned (`source`).
    Replaces nothing: `AV_API_TOKEN`/`AV_AUTH_USERS` (server.py's `.env`-based identities)
    keep working completely unchanged and resolve to DEFAULT_TENANT_ID at runtime — this
    table is the additive path for real multi-user/multi-tenant deployments."""
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    username = Column(String, nullable=False)
    email = Column(String, nullable=True)
    display_name = Column(String, nullable=True)
    status = Column(String, nullable=False, default="active")  # active | suspended
    source = Column(String, nullable=False, default="local")  # local | sso | scim
    external_id = Column(String, nullable=True, index=True)  # SCIM externalId
    created_at = Column(DateTime, default=utcnow_naive)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
    last_login_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True)  # v1.9.0: soft delete, attribution survives
    account_id = Column(String, nullable=True, index=True)  # the cloud or Cooperation account behind this user

    __table_args__ = (
        Index("ix_users_tenant_username", "tenant_id", "username", unique=True),
        Index("ix_users_tenant_email", "tenant_id", "email", unique=True),
    )


class DBUserIdentity(Base):
    """One external-IdP identity linked to a local `DBUser` — a user may hold identities
    at more than one provider (an OIDC `sub` from one IdP, a SAML NameID from another)."""
    __tablename__ = "user_identities"

    id = Column(String, primary_key=True, default=_new_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    provider_id = Column(String, nullable=False, index=True)
    issuer = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    email = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)

    __table_args__ = (
        Index("ix_user_identities_provider_subject", "provider_id", "subject", unique=True),
    )


class DBGroup(Base):
    """An IdP/SCIM group, mapped to roles via `role_bindings` (`subject_type="group"`)."""
    __tablename__ = "groups"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    external_id = Column(String, nullable=True, index=True)  # SCIM externalId
    source = Column(String, nullable=False, default="local")  # local | sso | scim
    created_at = Column(DateTime, default=utcnow_naive)


class DBGroupMember(Base):
    __tablename__ = "group_members"

    group_id = Column(String, ForeignKey("groups.id"), primary_key=True)
    user_id = Column(String, ForeignKey("users.id"), primary_key=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBRole(Base):
    """A named bundle of permissions expressed in the existing scope vocabulary
    (`require_scope()`'s scope strings), not a parallel permission system. `tenant_id`
    NULL marks a built-in role shared by every tenant; non-null is a tenant's own
    custom role."""
    __tablename__ = "roles"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=True, index=True)
    name = Column(String, nullable=False)
    description = Column(String, nullable=True)
    permissions = Column(JSON, nullable=False, default=list)  # ["improver:write", "review", ...]
    builtin = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utcnow_naive)

    __table_args__ = (Index("ix_roles_tenant_name", "tenant_id", "name", unique=True),)


class DBRoleBinding(Base):
    """Grants a role to a user/group/token, at tenant or project scope. The permission
    resolver (`identity.py::resolve_principal`) unions every binding's role's
    `permissions` that apply to the resolved subject."""
    __tablename__ = "role_bindings"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    subject_type = Column(String, nullable=False)  # user | group | token
    subject_id = Column(String, nullable=False)
    role_id = Column(String, ForeignKey("roles.id"), nullable=False)
    scope_type = Column(String, nullable=False, default="tenant")  # tenant | project
    scope_id = Column(String, nullable=True)  # a project_id when scope_type == "project"
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)

    __table_args__ = (
        Index("ix_role_bindings_subject", "tenant_id", "subject_type", "subject_id"),
    )


class DBApiToken(Base):
    """A DB-backed bearer token — the remote-administrable alternative to
    `AV_AUTH_USERS` (which requires `docker compose` shell access to the host running the
    stack to create/rotate/revoke, cmd_auth.py). Only `token_hash` (sha256) is ever
    stored; the plaintext token is shown exactly once, at creation (`av token create`),
    exactly like `av registry keygen`'s private key never round-trips back out."""
    __tablename__ = "api_tokens"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    user_id = Column(String, ForeignKey("users.id"), nullable=True)  # null = service token
    name = Column(String, nullable=False)
    token_hash = Column(String, nullable=False, unique=True, index=True)
    prefix = Column(String, nullable=False)  # first 8 chars, for display in `av token list`
    scopes = Column(JSON, nullable=True)  # explicit scopes; null = role-derived only
    expires_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBSsoProvider(Base):
    """An OIDC or SAML identity provider configured for a tenant. `config` holds the
    provider-specific JSON; any client secret inside it is Fernet-encrypted at rest under
    `AV_SECRET_KEY` (`sso_crypto.py`) -- creation is refused when that key is unset."""
    __tablename__ = "sso_providers"

    id = Column(String, primary_key=True, default=_new_uuid)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    kind = Column(String, nullable=False)  # oidc | saml
    name = Column(String, nullable=False)
    config = Column(JSON, nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow_naive)


class DBSession(Base):
    """A logged-in session (`av login`, or the webui's browser flow) — distinct from
    `api_tokens`: a session comes from an interactive SSO login and carries a shorter,
    refreshable lifetime; a token is a long-lived credential minted directly. Only hashes
    are stored, matching `api_tokens`."""
    __tablename__ = "sessions"

    id = Column(String, primary_key=True, default=_new_uuid)
    user_id = Column(String, ForeignKey("users.id"), nullable=False, index=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    token_hash = Column(String, nullable=False, unique=True, index=True)
    refresh_hash = Column(String, nullable=True, unique=True, index=True)
    account_id = Column(String, nullable=True, index=True)
    family = Column(String, nullable=True, index=True)  # one sign-in on one device, across refreshes
    issued_at = Column(DateTime, default=utcnow_naive)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    ip = Column(String, nullable=True)
    user_agent = Column(String, nullable=True)


class DBActionLog(Base):
    """A published, content-addressed snapshot of `.av/actions.jsonl` (todo.md G.31) —
    `av replay-actions` fetches this alongside a run's env snapshot to reconstruct not
    just the training code but the AGENT'S DECISIONS."""
    __tablename__ = "action_logs"
    # Tenant boundary, auto-populated on insert by database.py's before_flush listener;
    # no call site needs to set it explicitly. RLS-enforced once AV_TENANCY_ENFORCE=1.
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)

    id = Column(String, primary_key=True, default=_new_uuid)
    project_id = Column(String, nullable=False, index=True)
    run_id = Column(String, nullable=True, index=True)
    object_id = Column(String, nullable=False)
    created_by = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)


# ---------------------------------------------------------------------------
# Accounts, plans and billing (migrations 0020-0021). Platform tables: they belong to no
# workspace, so only the bypass session may read them. A column pointing at a workspace is
# named `workspace_id`, so the tenant auto-fill never touches it.
# Money is whole cents; times are naive UTC.
# ---------------------------------------------------------------------------

def _key() -> Column:
    return Column(String, primary_key=True, default=_new_uuid)


def _created() -> Column:
    return Column(DateTime, nullable=False, default=utcnow_naive)


class DBAccount(Base):
    __tablename__ = "accounts"

    id = _key()
    email = Column(String, nullable=True, unique=True)  # stored lower-case
    username = Column(String, nullable=True, unique=True)  # Cooperation accounts need no email
    email_verified_at = Column(DateTime, nullable=True)
    password_hash = Column(String, nullable=True)  # none for OAuth-only accounts
    display_name = Column(String, nullable=True)
    platform_role = Column(String, nullable=True)  # developer | admin
    totp_secret = Column(String, nullable=True)  # encrypted
    totp_enabled_at = Column(DateTime, nullable=True)
    locale = Column(String, nullable=False, default="en", server_default="en")
    created_at = _created()
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
    last_login_at = Column(DateTime, nullable=True)
    suspended_at = Column(DateTime, nullable=True)
    deletion_requested_at = Column(DateTime, nullable=True)


class DBAccountIdentity(Base):
    __tablename__ = "account_identities"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    provider = Column(String, nullable=False)  # github | google
    subject = Column(String, nullable=False)
    email = Column(String, nullable=True)
    created_at = _created()

    __table_args__ = (Index("ix_account_identities_subject", "provider", "subject", unique=True),)


class DBEmailToken(Base):
    """A mailed link or code. Only hashes are stored."""
    __tablename__ = "email_tokens"

    id = _key()
    token_hash = Column(String, nullable=False, unique=True)
    account_id = Column(String, ForeignKey("accounts.id"), nullable=True, index=True)
    email = Column(String, nullable=False)
    purpose = Column(String, nullable=False)
    payload = Column(JSON, nullable=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = _created()


class DBEmailOutbox(Base):
    __tablename__ = "email_outbox"

    id = _key()
    to_address = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    created_at = _created()
    send_after = Column(DateTime, nullable=False, default=utcnow_naive, index=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    sent_at = Column(DateTime, nullable=True)
    last_error = Column(String, nullable=True)


class DBSpentRefreshToken(Base):
    """A refresh token that was already exchanged; seeing it again ends its whole family."""
    __tablename__ = "spent_refresh_tokens"

    token_hash = Column(String, primary_key=True)
    family = Column(String, nullable=False, index=True)
    spent_at = _created()


class DBDevice(Base):
    __tablename__ = "devices"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    name = Column(String, nullable=True)
    machine_hash = Column(String, nullable=True, index=True)
    mac_hash = Column(String, nullable=True, index=True)
    first_seen_at = _created()
    last_seen_at = Column(DateTime, default=utcnow_naive)
    owner_trusted_at = Column(DateTime, nullable=True)


class DBTrial(Base):
    __tablename__ = "trials"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    workspace_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    machine_hash = Column(String, nullable=True, index=True)
    mac_hash = Column(String, nullable=True, index=True)
    started_at = _created()
    ends_at = Column(DateTime, nullable=False)
    reminded = Column(JSON, nullable=True)
    reset_at = Column(DateTime, nullable=True)  # an admin cleared a false match


class DBOwnerKey(Base):
    __tablename__ = "owner_keys"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    key_hash = Column(String, nullable=False)
    created_at = _created()
    revoked_at = Column(DateTime, nullable=True)
    failed_attempts = Column(Integer, nullable=False, default=0, server_default="0")
    locked_until = Column(DateTime, nullable=True)


class DBOwnerKeyReset(Base):
    __tablename__ = "owner_key_resets"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    code_hash = Column(String, nullable=False)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    expires_at = Column(DateTime, nullable=False)
    approved_at = Column(DateTime, nullable=True)
    used_at = Column(DateTime, nullable=True)
    created_at = _created()


class DBBillingEvent(Base):
    __tablename__ = "billing_events"

    id = _key()
    provider = Column(String, nullable=False)
    event_id = Column(String, nullable=False)
    kind = Column(String, nullable=False)
    occurred_at = Column(DateTime, nullable=True)
    received_at = _created()
    payload = Column(JSON, nullable=True)

    __table_args__ = (Index("ix_billing_events_unique", "provider", "event_id", unique=True),)


class DBPriceBook(Base):
    """Current overrides of the shipped catalog, one row per plan, discount or service."""
    __tablename__ = "price_book"

    key = Column(String, primary_key=True)
    data = Column(JSON, nullable=False)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBPriceChange(Base):
    __tablename__ = "price_changes"

    id = _key()
    key = Column(String, nullable=False, index=True)
    old = Column(JSON, nullable=True)
    new = Column(JSON, nullable=False)
    actor = Column(String, nullable=False)
    created_at = _created()
    effective_at = Column(DateTime, nullable=False)  # existing companies pay the new price from here
    undone_at = Column(DateTime, nullable=True)


class DBPriceConsent(Base):
    __tablename__ = "price_consents"

    id = _key()
    account_id = Column(String, ForeignKey("accounts.id"), nullable=False)
    change_id = Column(String, ForeignKey("price_changes.id"), nullable=False)
    accepted_at = _created()

    __table_args__ = (Index("ix_price_consents_unique", "account_id", "change_id", unique=True),)


class DBJobRun(Base):
    """One claim per job and period, so several servers run each job once."""
    __tablename__ = "job_runs"

    id = _key()
    name = Column(String, nullable=False)
    period = Column(String, nullable=False)
    started_at = _created()
    finished_at = Column(DateTime, nullable=True)
    error = Column(String, nullable=True)

    __table_args__ = (Index("ix_job_runs_unique", "name", "period", unique=True),)


class DBDiscountSlot(Base):
    __tablename__ = "discount_slots"

    id = _key()
    program = Column(String, nullable=False)
    slot = Column(Integer, nullable=False)
    workspace_id = Column(String, ForeignKey("tenants.id"), nullable=False)
    reserved_at = _created()
    confirmed_at = Column(DateTime, nullable=True)

    __table_args__ = (Index("ix_discount_slots_unique", "program", "slot", unique=True),)


class DBReferral(Base):
    __tablename__ = "referrals"

    id = _key()
    code = Column(String, nullable=False, index=True)
    referrer_account_id = Column(String, ForeignKey("accounts.id"), nullable=False, index=True)
    friend_account_id = Column(String, ForeignKey("accounts.id"), nullable=True, unique=True)
    created_at = _created()
    rewarded_at = Column(DateTime, nullable=True)
    referrer_applied_at = Column(DateTime, nullable=True)  # when the free month reached the provider
    friend_applied_at = Column(DateTime, nullable=True)


# ---------------------------------------------------------------------------
# Workspace tables (migrations 0022-0023): row-level security by `tenant_id`, like 0013.
# ---------------------------------------------------------------------------

def _tenant() -> Column:
    return Column(String, ForeignKey("tenants.id"), nullable=False, index=True)


class DBWorkspaceInvite(Base):
    __tablename__ = "workspace_invites"

    id = _key()
    tenant_id = _tenant()
    email = Column(String, nullable=True)  # none for a join code
    code_hash = Column(String, nullable=False, unique=True)
    role = Column(String, nullable=False, default="maintainer")
    max_uses = Column(Integer, nullable=False, default=1)
    uses = Column(Integer, nullable=False, default=0, server_default="0")
    expires_at = Column(DateTime, nullable=False)
    created_by = Column(String, nullable=False)
    created_at = _created()
    revoked_at = Column(DateTime, nullable=True)


class DBSubscription(Base):
    __tablename__ = "subscriptions"

    id = _key()
    tenant_id = _tenant()
    provider = Column(String, nullable=False)
    provider_customer_id = Column(String, nullable=True)
    provider_subscription_id = Column(String, nullable=True, unique=True)
    plan = Column(String, nullable=False)
    status = Column(String, nullable=False, default="pending")
    users = Column(Integer, nullable=False, default=1)
    max_users = Column(Integer, nullable=True)  # how far SCIM may grow without asking
    price = Column(JSON, nullable=False)  # the plan figures this customer pays
    discount_percent = Column(Integer, nullable=False, default=0, server_default="0")
    company = Column(JSON, nullable=True)
    country = Column(String, nullable=True)
    storage_cap_cents = Column(Integer, nullable=True)  # none = no extra storage agreed
    period_start = Column(DateTime, nullable=True)
    period_end = Column(DateTime, nullable=True)
    ends_at = Column(DateTime, nullable=True)
    failed_at = Column(DateTime, nullable=True)
    last_event_at = Column(DateTime, nullable=True)
    created_at = _created()
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBLicense(Base):
    __tablename__ = "licenses"

    id = _key()
    tenant_id = _tenant()
    license_id = Column(String, nullable=False)
    firm = Column(String, nullable=False)
    plan = Column(String, nullable=False)
    users = Column(Integer, nullable=True)
    key_text = Column(Text, nullable=False)
    starts_at = Column(DateTime, nullable=False)
    ends_at = Column(DateTime, nullable=False)
    created_at = _created()
    revoked_at = Column(DateTime, nullable=True)

    __table_args__ = (Index("ix_licenses_tenant_license", "tenant_id", "license_id", unique=True),)


class DBSupportTicket(Base):
    __tablename__ = "support_tickets"

    id = _key()
    tenant_id = _tenant()
    created_by = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    plan = Column(String, nullable=False)
    status = Column(String, nullable=False, default="open")
    created_at = _created()
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)
    due_at = Column(DateTime, nullable=True)
    closed_at = Column(DateTime, nullable=True)


class DBSupportMessage(Base):
    __tablename__ = "support_messages"

    id = _key()
    tenant_id = _tenant()
    ticket_id = Column(String, ForeignKey("support_tickets.id"), nullable=False, index=True)
    author = Column(String, nullable=False)
    from_staff = Column(Boolean, nullable=False, default=False, server_default="false")
    body = Column(Text, nullable=False)
    attachment = Column(JSON, nullable=True)
    created_at = _created()


class DBSupportGrant(Base):
    """A customer's time-limited permission for staff to read workspace content."""
    __tablename__ = "support_grants"

    id = _key()
    tenant_id = _tenant()
    granted_by = Column(String, nullable=False)
    created_at = _created()
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)


class DBTenantUsage(Base):
    __tablename__ = "tenant_usage"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    bytes = Column(BigInteger, nullable=False, default=0, server_default="0")
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBUsageDaily(Base):
    __tablename__ = "usage_daily"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    day = Column(Date, primary_key=True)
    bytes = Column(BigInteger, nullable=False)


class DBDiscount(Base):
    __tablename__ = "discounts"

    id = _key()
    tenant_id = _tenant()
    program = Column(String, nullable=False)
    percent = Column(Integer, nullable=False)
    starts_at = _created()
    ends_at = Column(DateTime, nullable=True)
    approved_by = Column(String, nullable=True)


class DBComment(Base):
    __tablename__ = "comments"

    id = _key()
    tenant_id = _tenant()
    project_id = Column(String, nullable=False, index=True)
    target_kind = Column(String, nullable=False)  # commit | run | promotion
    target_id = Column(String, nullable=False, index=True)
    author = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    created_at = _created()
    resolved_at = Column(DateTime, nullable=True)
    resolved_by = Column(String, nullable=True)


class DBMention(Base):
    __tablename__ = "mentions"

    id = _key()
    tenant_id = _tenant()
    comment_id = Column(String, ForeignKey("comments.id"), nullable=False, index=True)
    username = Column(String, nullable=False, index=True)
    created_at = _created()
    seen_at = Column(DateTime, nullable=True)


class DBAlertRule(Base):
    __tablename__ = "notification_rules"

    id = _key()
    tenant_id = _tenant()
    project_id = Column(String, nullable=True)
    kind = Column(String, nullable=False)
    config = Column(JSON, nullable=True)
    channel = Column(String, nullable=False)  # email | slack | teams
    target = Column(String, nullable=False)  # encrypted
    enabled = Column(Boolean, nullable=False, default=True, server_default="true")
    created_by = Column(String, nullable=False)
    created_at = _created()
    last_fired_at = Column(DateTime, nullable=True)


class DBStorageBackend(Base):
    __tablename__ = "storage_backends"

    id = _key()
    tenant_id = _tenant()
    kind = Column(String, nullable=False)  # s3 | azure
    config = Column(JSON, nullable=False)  # secrets inside are encrypted
    active = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = _created()
    verified_at = Column(DateTime, nullable=True)


class DBObjectLocation(Base):
    """Where an object lives when it is not in the default local storage."""
    __tablename__ = "object_locations"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    hash = Column(String, primary_key=True)
    backend_id = Column(String, ForeignKey("storage_backends.id"), nullable=True)
    tier = Column(String, nullable=False, default="hot", server_default="hot")
    restore_requested_at = Column(DateTime, nullable=True)
    restored_until = Column(DateTime, nullable=True)


class DBTrashItem(Base):
    __tablename__ = "trash"

    id = _key()
    tenant_id = _tenant()
    kind = Column(String, nullable=False)  # project | branch
    name = Column(String, nullable=False)
    payload = Column(JSON, nullable=True)
    deleted_by = Column(String, nullable=False)
    deleted_at = _created()
    purge_at = Column(DateTime, nullable=False, index=True)
    restored_at = Column(DateTime, nullable=True)
    purged_at = Column(DateTime, nullable=True)


class DBPublicPage(Base):
    __tablename__ = "public_pages"

    id = _key()
    tenant_id = _tenant()
    project_id = Column(String, nullable=False)
    slug = Column(String, nullable=False, unique=True)
    created_by = Column(String, nullable=False)
    created_at = _created()
    withdrawn_at = Column(DateTime, nullable=True)
    reports = Column(Integer, nullable=False, default=0, server_default="0")


class DBOrgRules(Base):
    __tablename__ = "org_rules"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    rules = Column(JSON, nullable=False)
    updated_by = Column(String, nullable=False)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive)


class DBWorkloadIssuer(Base):
    """A cluster (or other OIDC issuer) whose service-account tokens may be exchanged."""
    __tablename__ = "workload_issuers"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    issuer = Column(String, nullable=False)
    audience = Column(String, nullable=False)
    jwks_uri = Column(String, nullable=True)
    jwks = Column(JSON, nullable=True)  # static keys, for a cluster the registry cannot reach
    created_by = Column(String, nullable=False)
    created_at = _created()
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_workload_issuers_name"),)


class DBWorkloadBinding(Base):
    __tablename__ = "workload_bindings"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    issuer_id = Column(String, ForeignKey("workload_issuers.id", ondelete="CASCADE"), nullable=False)
    namespace = Column(String, nullable=False)
    service_account = Column(String, nullable=False)
    project_id = Column(String, nullable=False)
    limits = Column(JSON, nullable=True)
    created_by = Column(String, nullable=False)
    created_at = _created()
    __table_args__ = (UniqueConstraint("issuer_id", "namespace", "service_account", "project_id", name="uq_workload_binding"),)


class DBWorkloadProfile(Base):
    __tablename__ = "workload_profiles"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    name = Column(String, primary_key=True)
    project_id = Column(String, nullable=False)
    refs = Column(JSON, nullable=False)
    mode = Column(String, nullable=False)
    limits = Column(JSON, nullable=True)
    created_by = Column(String, nullable=False)
    created_at = _created()


class DBFabricAuthority(Base):
    """A tenant's cache fabric: its certificate authority and the key that signs grants (both encrypted)."""
    __tablename__ = "fabric_authorities"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    ca_cert = Column(Text, nullable=False)
    ca_key = Column(Text, nullable=False)
    signer = Column(Text, nullable=False)
    signer_public = Column(String, nullable=False)


class DBFabricMember(Base):
    __tablename__ = "fabric_members"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    name = Column(String, primary_key=True)
    address = Column(String, nullable=False)
    fingerprint = Column(String, nullable=False)
    seen_at = Column(DateTime, nullable=False)
    revoked = Column(Boolean, nullable=False, default=False)
    created_by = Column(String, nullable=False)


class DBMigrationConnection(Base):
    __tablename__ = "migration_connections"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    name = Column(String, primary_key=True)
    kind = Column(String, nullable=False)
    url = Column(String, nullable=False, default="")
    options = Column(JSON, nullable=False, default=dict)
    secret = Column(Text)  # encrypted; only the worker holding a job's lease ever reads it
    created_by = Column(String, nullable=False)


class DBMigrationBatch(Base):
    __tablename__ = "migration_batches"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    window_start = Column(Integer)
    window_end = Column(Integer)
    max_parallel = Column(Integer, nullable=False, default=2)
    created_by = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False)


class DBMigrationJob(Base):
    __tablename__ = "migration_jobs"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    batch_id = Column(String, ForeignKey("migration_batches.id"), nullable=False, index=True)
    source = Column(String, nullable=False)
    connection = Column(String)
    target_project = Column(String, nullable=False)
    owner = Column(String, nullable=False)
    state = Column(String, nullable=False)
    plan = Column(JSON, nullable=False, default=dict)
    plan_hash = Column(String, nullable=False)
    approved_hash = Column(String)
    requested_by = Column(String, nullable=False)
    approved_by = Column(String)
    changed_by = Column(String, nullable=True)  # who last replaced the plan
    attempts = Column(Integer, nullable=False, default=0)
    lease_worker = Column(String)
    lease_until = Column(DateTime)
    repeat_minutes = Column(Integer)
    next_run = Column(DateTime)
    progress = Column(JSON)
    report = Column(JSON)
    created_at = Column(DateTime, nullable=False)


class DBMigrationIdentity(Base):
    __tablename__ = "migration_identities"

    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True)
    source = Column(String, primary_key=True)
    foreign_user = Column(String, primary_key=True)
    username = Column(String, nullable=False)
    confirmed_by = Column(String, nullable=False)


class DBMigrationEvent(Base):
    __tablename__ = "migration_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    job_id = Column(String, ForeignKey("migration_jobs.id"), nullable=False, index=True)
    ts = Column(DateTime, nullable=False)
    kind = Column(String, nullable=False)
    who = Column(String, nullable=False)
    detail = Column(JSON)


class DBMigrationCertificate(Base):
    """A Migration Integrity Certificate a worker sent with its report; `id` is the hash of what was signed."""
    __tablename__ = "migration_certificates"

    id = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), primary_key=True, nullable=False)
    job_id = Column(String, ForeignKey("migration_jobs.id"), nullable=False, index=True)
    project = Column(String, nullable=False)
    result = Column(String, nullable=False)
    signer = Column(String, nullable=False)
    document = Column(JSON, nullable=False)
    organisation_signature = Column(Text)
    created_at = Column(DateTime, nullable=False)


class DBLegalHold(Base):
    """One project's data may not be removed while its row has no `released_at`."""
    __tablename__ = "legal_holds"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    project_id = Column(String, nullable=False)
    reason = Column(Text, nullable=False)
    set_by = Column(String, nullable=False)
    created_at = Column(DateTime, nullable=False)
    released_at = Column(DateTime)
    released_by = Column(String)
    release_reason = Column(Text)


class DBWorkloadToken(Base):
    """A read-only credential made from a cluster token; only its hash is kept."""
    __tablename__ = "workload_tokens"

    token_hash = Column(String, primary_key=True)
    tenant_id = Column(String, ForeignKey("tenants.id"), nullable=False, index=True)
    binding_id = Column(String, ForeignKey("workload_bindings.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)
    created_at = _created()


#: Readable only with `app.bypass_rls` set (see migrations 0020-0021).
PLATFORM_TABLES = (
    "accounts", "account_identities", "email_tokens", "email_outbox", "spent_refresh_tokens", "devices",
    "trials", "owner_keys", "owner_key_resets", "billing_events", "price_book", "price_changes",
    "price_consents", "job_runs", "discount_slots", "referrals",
)
#: Row-level security by tenant (see migrations 0022-0023).
WORKSPACE_TABLES = (
    "workspace_invites", "subscriptions", "licenses", "support_tickets", "support_messages", "support_grants",
    "tenant_usage", "usage_daily", "discounts", "comments", "mentions", "notification_rules", "storage_backends",
    "object_locations", "trash", "public_pages", "org_rules",
    "workload_issuers", "workload_bindings", "workload_profiles", "workload_tokens",
    "fabric_authorities", "fabric_members",
)
