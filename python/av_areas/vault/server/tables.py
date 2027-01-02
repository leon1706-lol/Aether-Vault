"""The tables of the vault area: objects, trees, commits and refs."""
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Index, JSON, LargeBinary, String, Text
from sqlalchemy.dialects.postgresql import ARRAY

from av_server.tablebase import Base, utcnow_naive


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
