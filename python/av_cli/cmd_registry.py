"""av registry — backup/export & restore of a remote registry (v1.2.0 trust surface).
Export walks the registry's public API into a portable archive; every object shard is
downloaded and hash-re-verified, so an archive is self-validating. Attestation
(integrity-v0) is HMAC-SHA256 over the canonical commit JSON — detects tampering by
anyone without the key, not asymmetric crypto or a trust network.
"""

import datetime  # V1.6.0 (WS2.1): core.py no longer re-exports this via `import *`.
import hashlib
import hmac as hmac_mod
import json
import pathlib  # NOT re-exported by `from .core import *` (core.py imports only the
                # `Path` class, never the module) -- needed explicitly for pathlib.Path(...) below.

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json, resolve_remote


def _client(repo_root):
    from av_engine.client import VaultClient

    return VaultClient(*resolve_remote(repo_root))


class _NullProgressBar:
    """Drop-in stand-in for click.progressbar() that just iterates — used in JSON mode
    so export/restore's item loop doesn't need two separate code paths."""

    def __init__(self, iterable):
        self._iterable = iterable

    def __enter__(self):
        return iter(self._iterable)

    def __exit__(self, *exc):
        return False


def ctx_exit(code):
    """Module-local exit helper."""
    raise SystemExit(code)


@click.group()
def registry() -> None:
    """Registry-level operations: backup export/restore and commit attestation keys."""


def _state_path(out_path, kind: str) -> "pathlib.Path":
    # export and restore each need their OWN "what's already done" bookkeeping, even
    # though both operate on the same ARCHIVE_DIR -- a shared file would let restore's
    # default --resume=True misread export's bookkeeping as its own.
    return out_path / f".{kind}-state.json"


def _load_state(out_path, kind: str) -> dict:
    p = _state_path(out_path, kind)
    if not p.exists():
        return {"completed_objects": [], "completed_commits": [], "completed_refs": []}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"completed_objects": [], "completed_commits": [], "completed_refs": []}


def _sha256_streamed(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _save_state(out_path, kind: str, state: dict) -> None:
    atomic_write_json(_state_path(out_path, kind), state)


def _collect_checksum_lists(commits: list[dict]) -> set[str]:
    """The checksum-list objects the commits name (`blocklist`), so that a restored registry still serves ranges."""
    from av_engine import blocklist

    return {digest for commit in commits for info in (commit.get("tree") or {}).values() if isinstance(info, dict)
            for digest in blocklist.entry_digests(info)}


def _collect_exportable_object_hashes(commits: list[dict]) -> set[str]:
    """Every object hash export should actually request from the server, across every
    commit's tree.

    V1.6.0 (Probleme.md real bug): a layer-split/CDC-chunked entry's *whole-file* hash is
    never uploaded to the server at all (`push_objects` deliberately skips it, matching
    `add()`'s storage-saving intent -- see core.py) -- requesting it here always 404'd,
    silently inflating every export's "failed" object count for any project with split
    artifacts even though nothing was actually wrong. A standalone, module-level function
    (not a closure inside `export()`) specifically so this can be unit-tested against a
    plain list of tree dicts, without a live registry.
    """
    hashes: set[str] = set()
    for commit in commits:
        for info in (commit.get("tree") or {}).values():
            layers = info.get("layers") or []
            chunks = info.get("chunks") or []
            if layers or chunks:
                for layer in layers:
                    hashes.add(layer["hash"])
                for chunk in chunks:
                    hashes.add(chunk["hash"])
            else:
                h = info.get("hash")
                if h:
                    hashes.add(h)
    return hashes


@registry.command()
@click.argument("out_dir")
@click.option("--project", "project_id", default=None, help="Scope to one project.")
@click.option("--resume/--no-resume", default=True, show_default=True,
              help="Skip network I/O for objects/commits/refs a previous run into the "
                   "same OUT_DIR already completed (tracked in OUT_DIR/.export-state.json). "
                   "--no-resume forces a full pass regardless of prior state.")
@click.option("--sign-key", default=None, type=click.Path(dir_okay=False),
              help="ed25519 PEM key that signs manifest.json. Defaults to $AV_AUDIT_SIGNING_KEY_PATH; unsigned when absent.")
def export(out_dir: str, project_id: str | None, resume: bool, sign_key: str | None) -> None:
    """Export commits+refs+runs+objects from the configured registry into OUT_DIR."""
    repo_root = ensure_repo()
    client = _client(repo_root)
    json_mode = current_output_mode() == "json"

    if not client.server_available():
        fail(None, "unreachable_queued", f"Registry unreachable at {client.server_url}.",
             command="registry export")

    out_path = pathlib.Path(out_dir)
    (out_path / "objects").mkdir(parents=True, exist_ok=True)
    manifest: dict = {"format": 1, "commits": [], "refs": [], "runs": [], "objects": []}
    state = _load_state(out_path, "export") if resume else {"completed_objects": [], "completed_commits": [], "completed_refs": []}
    done_objects = set(state["completed_objects"])

    def _get_json(path: str):

        resp = client.session.get(f"{client.server_url}{path}", timeout=60)
        resp.raise_for_status()
        return resp.json()

    # commits (paged) -- include_layers=true is REQUIRED here, or GET /api/commits omits
    # the "tree" key entirely and the object-discovery walk below finds zero hashes.
    offset, limit = 0, 200
    while True:
        q = f"/api/commits?limit={limit}&offset={offset}&include_layers=true"
        if project_id:
            q += f"&project_id={project_id}"
        page = _get_json(q)
        rows = page.get("commits", [])
        manifest["commits"].extend(rows)
        if len(rows) < limit:
            break
        offset += limit

    # /api/refs pages since V1.6.3 (max 5000 per call): an export must be complete, so
    # walk offsets until a short page. Older servers return everything on the first call.
    refs: dict = {}
    ref_offset = 0
    while True:
        q = f"/api/refs?limit=5000&offset={ref_offset}" + (f"&project_id={project_id}" if project_id else "")
        page = _get_json(q) or {}
        refs.update(page)
        if len(page) < 5000:
            break
        ref_offset += 5000
    manifest["refs"] = refs

    # Tags (V1.9.0): name -> {commit_hash, meta} so an annotated tag survives the round trip.
    tags: dict = {}
    tag_offset = 0
    while True:
        q = f"/api/refs?kind=tag&limit=5000&offset={tag_offset}" + (f"&project_id={project_id}" if project_id else "")
        page = _get_json(q) or {}
        for tag_name, tag_hash in page.items():
            try:
                detail = _get_json(f"/api/refs/{tag_name}")
            except Exception:
                detail = {}
            tags[tag_name] = {"commit_hash": tag_hash, "meta": detail.get("meta")}
        if len(page) < 5000:
            break
        tag_offset += 5000
    manifest["tags"] = tags

    try:
        runs = _get_json("/api/runs?limit=1000" + (f"&project_id={project_id}" if project_id else ""))
        manifest["runs"] = runs.get("runs", [])
    except Exception:
        manifest["runs"] = []

    hashes = _collect_exportable_object_hashes(manifest["commits"])
    lists = _collect_checksum_lists(manifest["commits"]) - hashes  # exported when the registry has them

    ok = failed = skipped = 0
    sorted_hashes = sorted(hashes | lists)
    # Progress bar over objects (the expensive part of an export), suppressed in JSON
    # mode -- an agent wants one clean envelope, not a progress bar mixed into it.
    with (click.progressbar(sorted_hashes, label="Downloading objects") if not json_mode
          else _NullProgressBar(sorted_hashes)) as bar:
        for h in bar:
            dest = out_path / "objects" / h[:2] / h[2:]
            this_ok = False
            if h in done_objects and dest.exists():
                ok += 1
                skipped += 1
                this_ok = True
            elif dest.exists():
                ok += 1
                this_ok = True
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                # Streamed (8 MiB chunks, hash verified as it lands, temp-file + rename)
                # through the same code path `av fetch`/`clone` use -- an unsplit multi-GB
                # blob never sits in RAM whole (V1.6.3; this used to be `resp.content`).
                if client.download_object(h, dest):
                    ok += 1
                    this_ok = True
                elif h in lists:
                    continue  # a missing list is never an error: readers then use whole pieces
                else:
                    failed += 1
                    if not json_mode:
                        click.secho(f"  object {h[:12]}… failed", fg="yellow")
            manifest["objects"].append({"hash": h, "ok": this_ok})
            if this_ok:
                done_objects.add(h)
                state["completed_objects"] = sorted(done_objects)
                _save_state(out_path, "export", state)  # incremental — a killed export can resume

    (out_path / "manifest.json").write_text(
        json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    from . import backup_security as bsec

    (out_path / bsec.SIG_FILE).unlink(missing_ok=True)
    signature = bsec.sign_manifest(manifest, sign_key)
    if signature:
        (out_path / bsec.SIG_FILE).write_text(json.dumps(signature, indent=1, sort_keys=True), encoding="utf-8")

    summary = {"signed": bool(signature), "dir": str(out_path), "commits": len(manifest["commits"]),
               "refs": len(manifest["refs"]), "tags": len(manifest["tags"]), "runs": len(manifest["runs"]),
               "objects_ok": ok, "objects_failed": failed, "objects_resumed": skipped}
    if current_output_mode() == "json":
        emit_json(None, "registry export", data=summary)
        return
    click.secho(f"Exported to {out_path}: "
                f"{summary['commits']} commits, {summary['refs']} refs, "
                f"{summary['runs']} runs, {ok} objects"
                + (f", {failed} FAILED" if failed else ""), fg="green")


@registry.command()
@click.argument("archive_dir")
@click.option("--resume/--no-resume", default=True, show_default=True,
              help="Skip network I/O for objects/commits/refs a previous run against "
                   "this ARCHIVE_DIR already completed successfully (tracked in "
                   "ARCHIVE_DIR/.restore-state.json). --no-resume re-attempts everything — safe "
                   "either way since every write here is already idempotent (409/200 on "
                   "duplicate), just not free.")
@click.option("--allow-unsigned", is_flag=True,
              help="Restore an archive whose manifest.sig is missing or invalid (default: refuse).")
@click.option("--trusted-key", default=None,
              help="Hex ed25519 public key the manifest must be signed by (default: any valid signature).")
def restore(archive_dir: str, resume: bool, allow_unsigned: bool, trusted_key: str | None) -> None:
    """Re-ingest an `av registry export` archive into the configured registry. Ordering
    mirrors the push path (objects → commits → refs), and every object shard is hash-
    re-verified BEFORE upload, so a corrupted archive fails loudly instead of poisoning
    the registry."""
    repo_root = ensure_repo()
    client = _client(repo_root)
    json_mode = current_output_mode() == "json"
    if not client.server_available():
        fail(None, "unreachable_queued", f"Registry unreachable at {client.server_url}.",
             command="registry restore")
    src = pathlib.Path(archive_dir)
    manifest_path = src / "manifest.json"
    if not manifest_path.exists():
        fail(None, "validation", f"manifest.json not found in {src}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    from . import backup_security as bsec

    sig_path = src / bsec.SIG_FILE
    record = json.loads(sig_path.read_text(encoding="utf-8")) if sig_path.is_file() else None
    problem = bsec.verify_manifest(manifest, record, trusted_key)
    if problem and not allow_unsigned:
        fail(None, "validation", f"Refusing to restore: {problem}. Pass --allow-unsigned only for an archive you trust.",
             command="registry restore")
    failed = 0
    state = _load_state(src, "restore") if resume else {"completed_objects": [], "completed_commits": [], "completed_refs": []}
    done_objects = set(state["completed_objects"])
    done_commits = set(state["completed_commits"])
    done_refs = set(state["completed_refs"])

    objects = manifest.get("objects", [])
    ok = dup = obj_resumed = 0
    with (click.progressbar(objects, label="Uploading objects") if not json_mode
          else _NullProgressBar(objects)) as bar:
        for entry in bar:
            h = entry["hash"]
            if h in done_objects:
                ok += 1
                obj_resumed += 1
                continue
            fpath = src / "objects" / h[:2] / h[2:]
            if not fpath.exists():
                failed += 1
                if not json_mode:
                    click.secho(f"  missing shard {h[:12]}… skipped", fg="yellow")
                continue
            # Verified and uploaded as a stream (V1.6.3): the shard is hashed in 8 MiB
            # reads and handed to `requests` as an open file, never loaded whole.
            if _sha256_streamed(fpath) != h:
                failed += 1
                if not json_mode:
                    click.secho(f"  CORRUPT archive shard {h[:12]}… skipped", fg="red")
                continue
            with open(fpath, "rb") as shard:
                resp = client.session.post(f"{client.server_url}/api/objects/{h}", data=shard,
                                           timeout=120)
            if resp.status_code in (201, 409):
                ok += 1
                if resp.status_code == 409:
                    dup += 1
                done_objects.add(h)
                state["completed_objects"] = sorted(done_objects)
                _save_state(src, "restore", state)
            else:
                failed += 1

    commits = manifest.get("commits", [])
    c_ok = c_dup = commit_resumed = 0
    with (click.progressbar(commits, label="Uploading commits  ") if not json_mode
          else _NullProgressBar(commits)) as bar:
        for commit in bar:
            h = commit.get("hash")
            if h and h in done_commits:
                c_ok += 1
                commit_resumed += 1
                continue
            payload = dict(commit)
            payload.pop("timestamp", None)  # server re-stamps from message payload if absent
            resp = client.session.post(f"{client.server_url}/api/commits", json=payload,
                                       headers={"X-AV-Restore": "1"}, timeout=60)
            if resp.status_code in (201, 409):
                c_ok += 1
                if resp.status_code == 409:
                    c_dup += 1
                if h:
                    done_commits.add(h)
                    state["completed_commits"] = sorted(done_commits)
                    _save_state(src, "restore", state)
            else:
                failed += 1

    r_ok = 0
    refs = manifest.get("refs") or {}
    for name, ref_hash in refs.items():
        if name in done_refs:
            r_ok += 1
            continue
        resp = client.session.put(f"{client.server_url}/api/refs/{name}",
                                  json={"commit_hash": ref_hash}, timeout=60)
        if resp.status_code == 200:
            r_ok += 1
            done_refs.add(name)
            state["completed_refs"] = sorted(done_refs)
            _save_state(src, "restore", state)
        else:
            failed += 1

    t_ok = 0
    for name, info in (manifest.get("tags") or {}).items():
        resp = client.session.put(f"{client.server_url}/api/refs/{name}", timeout=60,
                                  json={"commit_hash": info["commit_hash"], "kind": "tag",
                                        "meta": info.get("meta"), "force": True})
        if resp.status_code == 200:
            t_ok += 1
        else:
            failed += 1

    summary = {"objects_uploaded": ok, "objects_duplicate": dup, "objects_resumed": obj_resumed,
               "commits": c_ok, "commits_duplicate": c_dup, "commits_resumed": commit_resumed,
               "refs": r_ok, "tags": t_ok, "failed": failed}
    if current_output_mode() == "json":
        emit_json(None, "registry restore", data=summary)
        return
    if failed:
        click.secho(f"Restore INCOMPLETE: {summary}", fg="red")
        ctx_exit(EXIT_VALIDATION)
    click.secho(f"Restored: {summary}", fg="green")


@registry.command("keygen")
def keygen() -> None:
    """Generate an ed25519 signing keypair under .av/keys/. Commits are then auto-signed
    at commit time and validated by `av verify <hash>` — tamper evidence, not a trust
    network (SECURITY.md). Requires the [sign] extra."""
    from av_core.signing import SigningUnavailable, generate_keypair

    repo_root = ensure_repo()
    try:
        priv, pub = generate_keypair(repo_root)
    except SigningUnavailable as exc:
        fail(None, "validation", str(exc))
    except FileExistsError:
        fail(None, "validation",
             "Signing keys already exist in .av/keys/ — delete them first to rotate.")
    if current_output_mode() == "json":
        emit_json(None, "registry keygen", data={"configured": True,
                                                 "algo": "ed25519",
                                                 "private_key": str(priv),
                                                 "public_key": str(pub)})
        return
    click.secho("ed25519 signing keypair generated.", fg="green")
    click.secho(f"  private: {priv} (0600)", fg="cyan")
    click.secho(f"  public:  {pub}", fg="cyan")
    click.secho("Commits are now signed automatically; verify with `av verify <hash>`.",
                fg="cyan")


@registry.group("keys")
def keys_group() -> None:
    """Signing-key management — list, fingerprint, rotate. Tamper evidence, not a PKI:
    none of these bind a key to an identity, they only manage what this repo signs with."""


@keys_group.command("list")
def keys_list() -> None:
    """List every signing key this repo knows about (active + archived from past
    rotations). Tamper evidence, not PKI/identity binding — see `av registry keys --help`."""
    from av_core.signing import list_keys

    repo_root = ensure_repo()
    entries = list_keys(repo_root)
    if current_output_mode() == "json":
        emit_json(None, "registry keys list", data={"keys": entries})
        return
    if not entries:
        click.secho("No signing keys — run `av registry keygen` first.", fg="yellow")
        return
    for e in entries:
        state = "active" if e["active"] else "archived"
        click.echo(f"  [{state}] {e['fingerprint']}  (created {e['created_at']})")


@keys_group.command("fingerprint")
def keys_fingerprint() -> None:
    """Print just this repo's active-key fingerprint (scriptable). Tamper evidence, not
    PKI/identity binding — see `av registry keys --help`."""
    from av_core.signing import fingerprint, public_key_path

    repo_root = ensure_repo()
    pub_path = public_key_path(repo_root)
    if not pub_path.exists():
        fail(None, "validation", "No signing key — run `av registry keygen` first.")
    fp = fingerprint(pub_path.read_bytes())
    if current_output_mode() == "json":
        emit_json(None, "registry keys fingerprint", data={"fingerprint": fp})
        return
    click.echo(fp)


@keys_group.command("rotate")
@click.option("--yes", "-y", is_flag=True, default=False, help="Skip the confirmation prompt.")
def keys_rotate(yes: bool) -> None:
    """Archive the current signing key and generate a fresh one. Tamper evidence, not
    PKI/identity binding: old commits keep verifying (their signature embeds the old
    public key); the archived private key is never deleted."""
    from av_core.signing import fingerprint, public_key_path, rotate_keypair

    repo_root = ensure_repo()
    pub_path = public_key_path(repo_root)
    old_fp = fingerprint(pub_path.read_bytes()) if pub_path.exists() else None

    if not yes and current_output_mode() != "json":
        label = f"key {old_fp}" if old_fp else "the current key"
        if not click.confirm(f"Archive {label} and generate a new signing key?", default=False):
            click.secho("Aborted — nothing rotated.", fg="yellow")
            return

    try:
        priv, pub = rotate_keypair(repo_root)
    except FileNotFoundError as exc:
        fail(None, "validation", str(exc))
    new_fp = fingerprint(pub.read_bytes())
    if current_output_mode() == "json":
        emit_json(None, "registry keys rotate", data={
            "archived_fingerprint": old_fp, "new_fingerprint": new_fp,
            "private_key": str(priv), "public_key": str(pub),
        })
        return
    click.secho(f"Rotated: {old_fp or '(none)'} → {new_fp}", fg="green")
    click.secho("Old commits still verify (their signature embeds the old public key); "
               "new commits sign with the new key.", fg="cyan")


@registry.command("export-signature")
@click.argument("commit_hash")
@click.option("--out", "out_path", default=None, type=click.Path(dir_okay=False),
              help="Write to this file instead of stdout.")
def export_signature(commit_hash: str, out_path: str | None) -> None:
    """Export COMMIT_HASH's signature as a standalone record for external audit, verified
    elsewhere with `av registry verify <hash> --signature FILE` with no repo access needed.
    Tamper evidence, not PKI/identity binding: proves the record matches what was signed,
    not who signed it."""
    from av_engine.handoff import load_commit
    from av_core.signing import export_signature_blob

    repo_root = ensure_repo()
    commit = load_commit(repo_root, commit_hash)
    if not commit:
        fail(None, "validation", f"Unknown commit: {commit_hash}")
    try:
        blob = export_signature_blob(commit_hash, commit)
    except ValueError as exc:
        fail(None, "validation", str(exc))

    rendered = json.dumps(blob, indent=2, sort_keys=True)
    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(rendered + "\n")
        if current_output_mode() == "json":
            emit_json(None, "registry export-signature", data={**blob, "path": out_path})
        else:
            click.secho(f"Wrote signature record to {out_path}", fg="green")
        return
    if current_output_mode() == "json":
        emit_json(None, "registry export-signature", data=blob)
        return
    click.echo(rendered)


@registry.command()
@click.argument("commit_hash")
def attest(commit_hash: str) -> None:
    """Attach an HMAC attestation tag to COMMIT_HASH (key required)."""
    repo_root = ensure_repo()
    cfg = load_config(repo_root)
    key = cfg.get("attest_key")
    if not key:
        fail(None, "validation", "No attestation key — run `av registry keygen` first.")
    from av_engine.handoff import load_commit

    commit = load_commit(repo_root, commit_hash)
    if not commit:
        fail(None, "validation", f"Unknown commit: {commit_hash}")
    sig = hmac_mod.new(key.encode(), commit_hash.encode(), hashlib.sha256).hexdigest()
    tag = f"attest:{sig[:16]}"
    result = invoke_mergeless_attest_tag(repo_root, [tag])
    if current_output_mode() == "json":
        emit_json(None, "registry attest", data={"commit": commit_hash,
                                                 "signature": sig,
                                                 "applied_via_new_commit": result})
        return
    click.secho(f"Attestation signature {sig[:16]}… recorded via metadata commit.", fg="green")


def invoke_mergeless_attest_tag(repo_root, tags):
    """Records the attestation as a zero-content metadata commit (audit-friendly)."""
    from av_engine.index import Index
    from .core import commit_staged

    idx = Index(repo_root)
    if not idx.get_staged_entries():
        # nothing staged: create a marker file so the metadata commit has content
        marker = repo_root / ".av" / "attestations.log"
        with open(marker, "a", encoding="utf-8") as f:
            f.write(json.dumps({"tagged_at": datetime.datetime.now(
                datetime.timezone.utc).isoformat(), "tags": tags}) + "\n")
    return commit_staged(repo_root, "attestation record", tags=tuple(tags), defer_upload=True)


@registry.command()
@click.argument("commit_hash")
@click.option("--signature", "signature_file", default=None, type=click.Path(exists=True, dir_okay=False),
              help="v1.2.5: verify against a detached signature record (from "
                   "`av registry export-signature`) instead of the commit's own embedded "
                   "signature — for auditing a commit without this repo's config.")
def verify(commit_hash: str, signature_file: str | None) -> None:
    """Verify COMMIT_HASH: an ed25519 commit signature when present, else a legacy HMAC
    attestation tag, else UNSIGNED (exit 0 -- unsigned commits are valid). Tamper evidence,
    not PKI/identity binding — proves the payload wasn't modified, not who signed it. See
    SECURITY.md."""
    from av_engine.handoff import load_commit
    from av_core.signing import SigningUnavailable, load_public_key_hex, verify_detached, verify_signature

    repo_root = ensure_repo()

    commit = load_commit(repo_root, commit_hash)
    if not commit:
        fail(None, "validation", f"Unknown commit: {commit_hash}")

    if signature_file:
        with open(signature_file, "r", encoding="utf-8") as f:
            detached = json.load(f)
        try:
            ok, reason = verify_detached(commit, detached)
        except SigningUnavailable as exc:
            fail(None, "validation", str(exc))
        data = {"verified": ok, "reason": reason, "scheme": "ed25519-detached",
               "detached_fingerprint": detached.get("fingerprint")}
        if current_output_mode() == "json":
            emit_json(None, "registry verify", data=data)
            return
        if ok:
            click.secho(f"VERIFIED (detached record, {detached.get('fingerprint')})", fg="green")
        else:
            click.secho(f"TAMPERED OR INVALID: {reason}", fg="red")
            ctx_exit(EXIT_VALIDATION)
        return

    if isinstance(commit.get("signature"), dict):
        try:
            ok, reason = verify_signature(commit)
        except SigningUnavailable as exc:
            fail(None, "validation", str(exc))
        local_key = load_public_key_hex(repo_root)
        matches_local_key = bool(local_key) and \
            commit["signature"].get("public_key") == local_key
        data = {"verified": ok, "reason": reason, "scheme": "ed25519",
                "signed_with_this_repos_key": matches_local_key,
                "signature_prefix": str(commit["signature"].get("sig", ""))[:16]}
        imported = commit.get("imported_from")
        note = ""
        if isinstance(imported, dict):
            data["imported_from"] = str(imported.get("platform", ""))
            data["signed_by"] = "importer"
            note = (f"Imported from {data['imported_from']}; signed by whoever imported it, "
                    f"not by the original author {commit.get('author', '')}.")
        if current_output_mode() == "json":
            emit_json(None, "registry verify", data=data)
            return
        if ok:
            click.secho(f"VERIFIED ({'this repo key' if matches_local_key else 'embedded key'})", fg="green")
            if note:
                click.echo(note)
        else:
            click.secho(f"TAMPERED OR INVALID: {reason}", fg="red")
            ctx_exit(EXIT_VALIDATION)
        return

    # Legacy attestation path (integrity-v0, kept for existing repos).
    cfg = load_config(repo_root)
    key = cfg.get("attest_key")
    if not key:
        if current_output_mode() == "json":
            emit_json(None, "registry verify", data={"verified": False,
                                                     "reason": "unsigned",
                                                     "scheme": None})
            return
        click.secho("UNSIGNED — no commit signature and no attestation key here.", fg="yellow")
        return
    expected = hmac_mod.new(key.encode(), commit["hash"].encode(),
                            hashlib.sha256).hexdigest()
    tags = commit.get("tags") or []
    match = any(t == f"attest:{expected[:16]}" for t in tags)
    if current_output_mode() == "json":
        emit_json(None, "registry verify", data={"verified": match,
                                                 "scheme": "hmac-attest",
                                                 "signature_prefix": expected[:16]})
        return
    click.secho("VERIFIED" if match else "NO MATCHING ATTESTATION",
                fg="green" if match else "red")
