"""av diff — semantic change summary between HEAD and a ref/commit (v1.2.0). V1.8.0 adds
`--content` (numbers inside changed array files) and a cell-level view of changed notebooks."""
import shutil
import tempfile

from .core import *  # noqa: F401,F403 -- shared prelude (stdlib + helpers)
from .core import current_output_mode, emit_json


def _content_diff(repo_root, path: str, old_entry: dict, new_entry: dict, temp: Path, *, rtol: float, atol: float,
                  device: str, max_arrays: int) -> dict | None:
    """Array-by-array numeric comparison of one changed file across two commits (None when the
    format has no reader). New is compared against old, so relative errors are relative to old."""
    from .sci import arrays, formats

    kind = formats.detect(path)
    if kind is None or kind == "notebook":
        return None
    old_path = read_committed_to_temp(repo_root, path, old_entry, temp / "old")
    new_path = read_committed_to_temp(repo_root, path, new_entry, temp / "new")
    try:
        with formats.open_container(old_path, kind) as old, formats.open_container(new_path, kind) as new:
            added = sorted(set(new.arrays) - set(old.arrays))
            removed = sorted(set(old.arrays) - set(new.arrays))
            rows, unchanged, skipped = [], 0, 0
            for name in sorted(set(old.arrays) & set(new.arrays)):
                a, b = new.arrays[name], old.arrays[name]
                if not (a.readable and b.readable):
                    skipped += 1
                    continue
                result = arrays.compare(a, b, rtol=rtol, atol=atol, device=device)
                if result["same_shape"] and result["frac_changed"] == 0 and not result["nan_mismatch"]:
                    unchanged += 1
                else:
                    rows.append({"name": name, **result})
    except formats.SciError as error:
        return {"path": path, "format": kind, "error": str(error)}
    rows.sort(key=lambda r: (r["rel_l2"] is None, -(r["rel_l2"] or 0.0)))
    return {"path": path, "format": kind, "arrays_added": added[:max_arrays], "arrays_removed": removed[:max_arrays],
            "arrays_unchanged": unchanged, "arrays_unreadable": skipped, "arrays_changed": len(rows),
            "arrays": rows[:max_arrays]}


def _notebook_diff(repo_root, path: str, old_entry: dict, new_entry: dict, temp: Path) -> dict:
    from .sci import formats, notebook

    old_path = read_committed_to_temp(repo_root, path, old_entry, temp / "old")
    new_path = read_committed_to_temp(repo_root, path, new_entry, temp / "new")
    try:
        return {"path": path, **notebook.diff_cells(notebook.read_cells(str(old_path)), notebook.read_cells(str(new_path)))}
    except formats.SciError as error:
        return {"path": path, "error": str(error)}


@click.command()
@click.argument("target", required=False, default=None)
@click.option("--from", "base_ref", default=None, help="Compare TARGET against BASE instead of HEAD.")
@click.option("--content", is_flag=True, help="Also compare the numbers inside changed array files "
              "(npy/npz, HDF5/NetCDF/CGNS, FITS, parquet, safetensors, torch checkpoints, ...).")
@click.option("--rtol", type=float, default=1e-6, show_default=True, help="With --content: relative tolerance for allclose.")
@click.option("--atol", type=float, default=0.0, show_default=True, help="With --content: absolute tolerance for allclose.")
@click.option("--device", type=click.Choice(["cpu", "cuda", "auto"]), default=None,
              help="With --content: where the element-wise work runs (default: the active profile's device).")
@click.option("--max-arrays", type=int, default=50, show_default=True, help="With --content: arrays listed per file.")
def diff(target: str | None, base_ref: str | None, content: bool, rtol: float, atol: float,
         device: str | None, max_arrays: int) -> None:
    """Semantic diff between two refs/commits (defaults: HEAD vs its parent).

    Reports layer-level movement for safetensors models, chunk reuse for CDC-chunked
    checkpoints, dataset changes, and byte totals — not just a file list. Changed notebooks
    get a cell-level summary; --content adds per-array numeric differences.
    """
    from .handoff import _commit_parent, load_commit, resolve_head
    from .semdiff import diff_trees, human_summary

    repo_root = ensure_repo()

    def _tree_of(ref_or_hash: str | None) -> tuple[str | None, dict]:
        if not ref_or_hash:
            return None, {}
        commit = load_commit(repo_root, ref_or_hash)
        if commit is None:
            # try short-hash resolution through history walking
            head_branch, head_hash = resolve_head(repo_root)
            candidates = []
            commits_dir = repo_root / ".av" / "commits"
            for p in commits_dir.glob("*.json"):
                h = p.stem
                if h.startswith(ref_or_hash):
                    candidates.append(h)
            if len(candidates) == 1:
                commit = load_commit(repo_root, candidates[0])
        if commit is None:
            fail(None, "validation", f"Unknown ref or commit: {ref_or_hash}")
        return commit.get("hash"), commit.get("tree", {})

    _, head_hash = resolve_head(repo_root)
    if base_ref:
        base_hash, old_tree = _tree_of(base_ref)
        new_hash, new_tree = _tree_of(target)
    else:
        head_commit = load_commit(repo_root, head_hash) if head_hash else None
        # Local commit JSON only ever has a `parents` LIST, never `parent_hash` (that's the
        # registry DB column name) -- reading `parent_hash` directly meant every locally-
        # authored commit's diff wrongly reported all files as "added". `_commit_parent()`
        # tolerates both shapes.
        parent = _commit_parent(head_commit)
        base_hash, old_tree = _tree_of(parent)
        new_hash = head_hash
        new_tree = (head_commit or {}).get("tree", {})

    sd = diff_trees(old_tree, new_tree)
    sd["base"] = base_hash
    sd["target"] = new_hash
    sd["summary"] = human_summary(sd)

    changed_paths = [e["path"] for e in sd["files"]["changed"]]
    notebooks = [p for p in changed_paths if p.lower().endswith(".ipynb")]
    wanted = [p for p in changed_paths if not p.lower().endswith(".ipynb")] if content else []
    if notebooks or wanted:
        from .sci import device as sci_device, formats

        try:
            run_device = sci_device.resolve(device) if wanted else "cpu"
        except formats.SciError as error:
            fail(None, "validation", str(error))
        temp = Path(tempfile.mkdtemp(prefix="av-diff-"))
        try:
            nb = [_notebook_diff(repo_root, p, old_tree[p], new_tree[p], temp) for p in notebooks]
            ct = [r for r in (_content_diff(repo_root, p, old_tree[p], new_tree[p], temp, rtol=rtol, atol=atol,
                                            device=run_device, max_arrays=max_arrays) for p in wanted) if r]
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        if nb:
            sd["notebooks"] = nb
        if content:
            sd["content"] = ct

    if current_output_mode() == "json":
        emit_json(None, "diff", data=sd)
        return

    click.secho(sd["summary"], bold=True)
    for m in sd["models"]:
        click.secho(f"  {m['path']}: {m['layers_changed']}/{m['layers_total']} layers moved "
                    f"({m['pct']:.1%})", fg="cyan")
        for lm in m["largest_moved"]:
            click.echo(f"     - {lm['name']} ({lm['size']} bytes)")
    c = sd["chunks"]
    if c["reused"] or c["new"]:
        click.secho(f"  chunks reused: {c['reused']}, new: {c['new']}", fg="cyan")
    if sd["datasets"]:
        click.secho(f"  datasets touched: {', '.join(sd['datasets'])}", fg="cyan")
    for nb in sd.get("notebooks", []):
        if "error" in nb:
            click.secho(f"  notebook {nb['path']}: {nb['error']}", fg="yellow")
            continue
        click.secho(f"  notebook {nb['path']}: {nb['changed']} changed, {nb['added']} added, "
                    f"{nb['removed']} removed cell(s)", fg="cyan")
        for d in nb["details"][:8]:
            click.echo(f"     {d['kind']:<8} #{d['index']} [{d['type']}] {d['preview']}")
    for ct in sd.get("content", []):
        if "error" in ct:
            click.secho(f"  content {ct['path']}: {ct['error']}", fg="yellow")
            continue
        click.secho(f"  content {ct['path']} ({ct['format']}): {ct['arrays_changed']} array(s) changed, "
                    f"{ct['arrays_unchanged']} identical, +{len(ct['arrays_added'])}/-{len(ct['arrays_removed'])}", fg="cyan")
        for row in ct["arrays"][:5]:
            if not row["same_shape"]:
                click.echo(f"     {row['name']}: shape {row['shape_b']} -> {row['shape_a']}")
            else:
                click.echo(f"     {row['name']}: max_abs {row['max_abs']}  rel_l2 {row['rel_l2']}  "
                           f"changed {row['frac_changed']:.2%}")
