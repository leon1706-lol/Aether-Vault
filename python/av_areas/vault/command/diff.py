"""av diff: what changed between two commits, the index or the files. `--content` adds the numbers inside changed
array files, and changed notebooks get a cell-level view."""
import click

from av_cli import frame, output
from av_cli.core import ensure_repo, fail

from .. import area, contracts


def _echo_artifacts(sd: dict) -> None:
    for move in sd["files"]["renamed"]:
        click.echo(f"  renamed {move['from']} -> {move['to']}")
    for row in sd["artifacts"]:
        if row["status"] == "renamed":
            continue
        click.echo(f"  {row['status']:<8} {row['path']}  {row['size_before']} -> {row['size_after']} bytes, "
                   f"{row['stored_new_bytes']} stored, {row['reused_pct']:.0%} reused")
        tensors = row.get("tensors")
        if tensors:
            for label in ("changed", "added", "removed"):
                for t in tensors[label][:10]:
                    before = f"{t['dtype_before']} {t['shape_before']}"
                    after = f"{t['dtype_after']} {t['shape_after']}"
                    note = before + " -> " + after if label == "changed" and before != after else (
                        after if label != "removed" else before)
                    click.echo(f"     {label:<7} {t['name']}  {note}")
        elif row.get("text_diff"):
            click.echo(row["text_diff"].rstrip("\n"))
        elif row.get("first_difference") is not None:
            click.echo(f"     first differing byte: {row['first_difference']}")
    if any(row["status"] == "modified" and not row.get("tensors") and not row["reused_pct"]
           and row["size_after"] < 50 * 1024 * 1024 for row in sd["artifacts"]):
        click.echo("  Files under 50 MB are stored whole, so a change stores the whole file again.")
    click.echo(f"  stored: {sd['storage']['stored_new_bytes']} new bytes, size change "
               f"{sd['storage']['logical_delta']:+d} bytes")


class _DiffCommand(click.Command):
    """Everything after `--` is a list of artifact paths."""

    def parse_args(self, ctx, args):
        if "--" in args:
            split = args.index("--")
            ctx.meta["diff_paths"], args = tuple(args[split + 1:]), args[:split]
        return super().parse_args(ctx, args)


@click.command(cls=_DiffCommand)
@click.argument("refs", nargs=-1, metavar="[[A] B] [-- PATHS...]")
@click.option("--from", "base_ref", default=None, help="Compare REF (default HEAD) against this commit.")
@click.option("--staged", is_flag=True, help="Compare the staged files with HEAD: what the next commit will record.")
@click.option("--working", is_flag=True, help="Compare the tracked files as they are now with HEAD, added or not.")
@click.option("--content", is_flag=True, help="Also compare the numbers inside changed array files "
              "(npy/npz, HDF5/NetCDF/CGNS, FITS, parquet, safetensors, torch checkpoints, ...).")
@click.option("--rtol", type=float, default=1e-6, show_default=True, help="With --content: relative tolerance for allclose.")
@click.option("--atol", type=float, default=0.0, show_default=True, help="With --content: absolute tolerance for allclose.")
@click.option("--device", type=click.Choice(["cpu", "cuda", "auto"]), default=None,
              help="With --content: where the element-wise work runs (default: the active profile's device).")
@click.option("--max-arrays", type=int, default=50, show_default=True, help="With --content: arrays listed per file.")
def diff(refs: tuple, base_ref: str | None, staged: bool, working: bool, content: bool, rtol: float, atol: float,
         device: str | None, max_arrays: int) -> None:
    """Compare two commits: `av diff` (HEAD with its parent), `av diff B` (B with its parent), `av diff A B`,
    optionally limited to `-- PATHS`.

    Reports renames, stored bytes, chunk and layer reuse, changed safetensors tensors, text diffs and where binary
    files differ. Changed notebooks get a cell-level summary; --content adds per-array numeric differences.
    """
    from av_cli.core import require_main

    if content:
        require_main("`av diff --content`", "diff")
    if len(refs) > (1 if base_ref else 2):
        fail(None, "validation", "Name at most two commits (one with --from).", command="diff")

    if (staged or working) and (refs or base_ref or content or (staged and working)):
        fail(None, "validation", "--staged and --working take no commits, no --content and not each other.",
             command="diff")
    local = staged or working

    old_ref, new_ref = (base_ref, refs[0] if refs else None) if base_ref else (
        (refs[0], refs[1]) if len(refs) == 2 else (None, refs[0] if refs else None))
    paths = click.get_current_context().meta.get("diff_paths", ())
    request = contracts.Diff(old_ref, new_ref, tuple(paths), staged, working, content, rtol, atol, device, max_arrays)
    sd = frame.run(area.DIFF, request, repo=ensure_repo, command="diff")
    base_hash, new_hash = sd["base"], sd["target"]

    if output.finish("diff", sd):
        return

    if local:
        click.echo(f"Comparing {'the staged changes' if staged else 'your files as they are now'} with the last commit.")
    else:
        click.echo(f"Comparing commit {(base_hash or '')[:7] or '(nothing)'} with {new_hash[:7]}."
                   + ("" if refs or base_ref else " Uncommitted changes are not included: `av diff --working` shows them."))
    click.secho(sd["summary"], bold=True)
    _echo_artifacts(sd)
    shown = {row["path"] for row in sd["artifacts"] if row.get("tensors")}
    for m in (m for m in sd["models"] if m["path"] not in shown):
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
