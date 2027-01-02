"""av prove: build the Lean proofs and their differential test cases."""
import tempfile
from pathlib import Path

import click

@click.command(name="prove")
@click.option("--regen-cases", is_flag=True, default=False,
              help="Also rewrite tests/formal_cases/ from the Lean models (needed after any spec edit).")
@click.option("--driver-only", is_flag=True, default=False,
              help="With --regen-cases: rewrite only the AV Driver cases (about 5 seconds instead of 4 minutes).")
@click.option("--check-sorry", is_flag=True, default=False,
              help="Only scan formal/ for sorry/admit; needs no Lean install.")
@click.option("--module", default=None, help="Build one spec (e.g. Merge) instead of the whole library.")
@click.option("--list", "list_specs", is_flag=True, default=False, help="List the spec files and exit.")
def prove_cmd(regen_cases: bool, driver_only: bool, check_sorry: bool, module: str | None, list_specs: bool) -> None:
    """Build the Lean 4 proofs in formal/ and (with --regen-cases) their differential test cases.

    Needs elan: set AV_ELAN_HOME to its install (kept out of PATH so its `lean` cannot shadow the
    QuantConnect `lean` CLI), then `lake exe cache get` once in formal/. Dev command, exempt from the
    JSON contract like `av test`.
    """
    import re
    import subprocess

    from ..service import formal

    root = formal.REPO_ROOT
    specs_dir = root / "formal" / "AetherVaultFormal"
    if list_specs:
        click.echo(chr(10).join(sorted(p.stem for p in specs_dir.glob("*.lean"))))
        return
    if check_sorry:
        hits = [f"{p.relative_to(root).as_posix()}:{n}" for p in sorted(specs_dir.glob("*.lean"))
                for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
                if re.search(r"\b(sorry|admit)\b", line)]
        for hit in hits:
            click.echo(f"unfinished proof: {hit}")
        click.echo(f"{len(hits)} sorry/admit in formal/AetherVaultFormal/")
        raise SystemExit(1 if hits else 0)
    lake = formal.lake_command()
    if lake is None:
        click.echo("lake not found: install elan, set AV_ELAN_HOME, then run `lake exe cache get` in formal/", err=True)
        raise SystemExit(2)
    env = formal.lake_env()
    target = f"AetherVaultFormal.{module}" if module else "AetherVaultFormal"
    code = subprocess.run([lake, "build", target], cwd=root / "formal", env=env, check=False).returncode
    if code or not regen_cases:
        raise SystemExit(code)
    out = formal.cases_dir()
    out.mkdir(parents=True, exist_ok=True)
    import json

    # The generators write into an empty folder: another program holding one file of the checkout would otherwise
    # stop them half way, and only files that really changed are rewritten.
    with tempfile.TemporaryDirectory(prefix="av-cases-") as made:
        for generator in (("AetherVaultFormal/GenDriverCases.lean",) if driver_only
                          else ("AetherVaultFormal/GenCases.lean", "AetherVaultFormal/GenDriverCases.lean")):
            code = subprocess.run([lake, "env", "lean", "--run", generator, made],
                                  cwd=root / "formal", env=env, check=False).returncode
            if code:
                raise SystemExit(code)
        written = sorted(Path(made).glob("*.json"))
        for path in written:
            data = json.loads(path.read_text(encoding="utf-8"))
            data["spec_sha256"] = formal.spec_sha256(root / "formal", data["spec_files"])
            content = (json.dumps(data, indent=1) + chr(10)).encode("utf-8")
            target = out / path.name
            if not target.is_file() or target.read_bytes().replace(b"\r\n", b"\n") != content:
                target.write_bytes(content)
    click.echo(f"regenerated {len(written)} case files in tests/formal_cases")
