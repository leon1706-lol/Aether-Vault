"""`av inspect` (V1.8.0): what is inside a scientific/ML data file or a committed version of it
-- arrays with shape, dtype, units and statistics -- without loading it whole. Reads safetensors,
npy/npz, HDF5/NetCDF/CGNS, FITS, meshes, parquet/arrow/csv, torch checkpoints and notebooks."""
import fnmatch
import shutil
import tempfile
from pathlib import Path

import click

from av_engine.objects import read_committed_to_temp

from .core import current_output_mode, emit_json, ensure_repo, fail


def resolve_target(target: str) -> tuple[str, str | None, str | None]:
    """(path to read, commit hash or None, temp dir to delete or None) for `target`: a file, or
    `REF:path` naming a committed file (reassembled into a temp dir by the one restore path)."""
    import os

    from av_engine.refs import resolve_commit

    if os.path.isfile(target):
        return target, None, None
    ref, sep, rel = target.partition(":")
    if not sep or len(ref) < 2 or not rel:
        fail(None, "validation", f"{target}: no such file (use REF:path for a committed file, e.g. HEAD~1:data/run.npz)")
    repo_root = ensure_repo()
    commit = resolve_commit(repo_root, ref)
    if commit is None:
        fail(None, "validation", f"unknown ref or commit: {ref}")
    rel = rel.replace("\\", "/")
    entry = (commit.get("tree") or {}).get(rel)
    if entry is None:
        fail(None, "validation", f"{rel} is not in commit {commit.get('hash', ref)[:12]}")
    temp = tempfile.mkdtemp(prefix="av-inspect-")
    try:
        path = read_committed_to_temp(repo_root, rel, entry, Path(temp))
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return str(path), commit.get("hash"), temp


@click.command("inspect")
@click.argument("target")
@click.option("--stats/--no-stats", default=True, show_default=True, help="Compute min/max/mean/std and NaN/Inf counts (streamed, bounded memory).")
@click.option("--units", "show_units", is_flag=True, help="Also resolve each array's units attribute to its physical dimension (needs the sci extra).")
@click.option("--match", "pattern", default=None, help="Only arrays whose name matches this glob (e.g. 'layers.*.weight').")
@click.option("--max-arrays", type=int, default=200, show_default=True, help="Show at most this many arrays.")
def inspect_cmd(target: str, stats: bool, show_units: bool, pattern: str | None, max_arrays: int) -> None:
    """List the arrays in TARGET (a file, or REF:path for a committed one) with shapes, dtypes, units and statistics."""
    import os

    from .sci import arrays, formats

    path, commit_hash, temp = resolve_target(target)
    try:
        try:
            box = formats.open_container(path)
        except formats.SciError as error:
            fail(None, "validation", str(error))
        with box:
            names = [n for n in box.arrays if not pattern or fnmatch.fnmatch(n, pattern)]
            rows = []
            for name in names[:max_arrays]:
                row = arrays.describe(box.arrays[name], stats=stats)
                if show_units and row["units"]:
                    from .sci import units as sci_units

                    try:
                        row["dimensionality"] = sci_units.dimensionality(row["units"])
                    except formats.SciError as error:
                        row["dimensionality"] = f"? ({error})"
                rows.append(row)
            data = {"path": target, "ref": commit_hash, "format": box.format, "size_bytes": os.path.getsize(path),
                    "attrs": box.attrs, "info": box.info, "arrays_total": len(box.arrays), "arrays_matched": len(names),
                    "arrays_shown": len(rows), "elements": sum(a.size for a in box.arrays.values()), "arrays": rows}
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)
    if current_output_mode() == "json":
        emit_json(None, "inspect", data=data)
        return
    click.secho(f"{target}  [{data['format']}, {data['size_bytes']:,} bytes, {data['arrays_total']} arrays, "
                f"{data['elements']:,} elements]", bold=True)
    for key, value in list(data["info"].items()) + list(data["attrs"].items())[:10]:
        click.echo(f"  {key}: {value}")
    for row in rows:
        shape = "x".join(str(s) for s in row["shape"]) or "scalar"
        line = f"  {row['name']:<40} {shape:<18} {row['dtype']:<10}"
        if row["units"]:
            line += f" [{row['units']}]"
        if "mean" in row:
            line += f"  min {row['min']:.4g}  max {row['max']:.4g}  mean {row['mean']:.4g}  std {row['std']:.4g}"
        if row.get("nan") or row.get("inf"):
            line += click.style(f"  nan={row['nan']} inf={row['inf']}", fg="red")
        click.echo(line)
    if data["arrays_matched"] > len(rows):
        click.echo(f"  ... {data['arrays_matched'] - len(rows)} more (raise --max-arrays or narrow with --match)")
