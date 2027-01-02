"""`av init`: the new `.av/`, and for AV Main the questions and the local backend that follow."""
from pathlib import Path

import click

from av_cli import frame
from av_cli import main as _root
from av_cli.core import emit_json, fail, require_main
from av_cli.local_server import generate_and_apply_token
from av_core.outputmode import current_output_mode
from av_engine import editions
from av_engine.repo import load_config, resolve_remote, save_config

from .. import area, contracts


def _reconnect_existing_repo(repo_root: Path, cfg: dict) -> None:
    """Reconnect to an already-initialized repo's stored backend (no questions asked)."""
    login_mode = cfg.get("login_mode", "local")
    if editions.is_lite():
        return  # AV Lite starts no services

    if login_mode == "enterprise":
        from av_cli import enterprise

        enterprise.run_enterprise_login_flow(repo_root)
        return

    from av_cli import docker_runtime

    try:
        docker_runtime.ensure_local_backend_running(_root._find_source_root(), open_browser=False)
    except Exception as exc:
        click.secho(f"[WARN] Could not reach the local backend: {exc}", fg="yellow")


def _handle_init_protection_choice(
    repo_root: Path, yes: bool, protected_flag: bool, join_token: str | None
) -> dict | None:
    """The Anonymous/Protected prompt `av init` shows after choosing Local mode, plus its
    token-source follow-up. Saves whatever was decided to this repo's config; returns a
    dict describing the outcome in JSON mode (folded into `init`'s envelope), None in
    text mode."""
    from av_cli import ui

    if join_token:
        choice, token_source = "protected", "existing"
        existing_token = join_token
    elif protected_flag:
        choice, token_source = "protected", "generate"
        existing_token = None
    elif yes or not ui.is_interactive():
        choice, token_source = "anonymous", None
        existing_token = None
    else:
        choice = ui.select_protection_mode()
        token_source = ui.select_token_source() if choice == "protected" else None
        existing_token = ui.prompt_for_existing_token() if token_source == "existing" else None

    json_mode = current_output_mode() == "json"

    if choice != "protected":
        return {"protection": "anonymous"} if json_mode else None

    if token_source == "generate":
        token = generate_and_apply_token(repo_root)
        if json_mode:
            return {"protection": "protected", "token_source": "generated", "token": token}
        click.secho(f"Token set: {token}", fg="green")
        click.secho("Save this — it won't be shown again. Share it with teammates who need access.", fg="yellow")
        return None

    # "existing" — joining a registry someone else already protected. Validate before saving:
    # an unreachable server and a rejected token must not look the same to the user.
    if not existing_token:
        if json_mode:
            return {"protection": "anonymous", "reason": "no_token_entered"}
        click.secho("No token entered — leaving this registry Anonymous.", fg="yellow")
        return None

    from av_engine.client import AuthenticationError, VaultClient  # pulls in `requests`: only this path needs it

    cfg = load_config(repo_root)
    client = VaultClient(cfg.get("remote_url", ""), existing_token)
    unreachable = False
    if not client.server_available():
        unreachable = True
        if not json_mode:
            click.secho(
                "Could not reach the server to verify this token right now — saved anyway; "
                "you'll find out if it's wrong on your next command (`av auth status` to check).",
                fg="yellow",
            )
    else:
        try:
            client.fetch_all_refs()
        except AuthenticationError:
            if json_mode:
                return {"protection": "anonymous", "reason": "token_rejected"}
            click.secho(
                "That token was rejected by the server — leaving this registry Anonymous. "
                "Run `av auth set-token <token>` once you have the correct one.",
                fg="red",
            )
            return None

    cfg["remote_api_token"] = existing_token
    save_config(repo_root, cfg)
    if json_mode:
        return {"protection": "protected", "token_source": "existing",
                "server_verified": not unreachable}
    click.secho("Token saved.", fg="green")
    return None


def _lite_init_done(av_dir: Path, json_mode: bool) -> None:
    """AV Lite init stops at `.av/`: no services, no prompts, no network. Says what to do next."""
    steps = ["av add PATH", "av commit -m \"first snapshot\"", "av remote add origin URL   (optional, later)"]
    if json_mode:
        emit_json(None, "init", data={"initialized": True, "path": str(av_dir), "login_mode": "local",
                                      "protection": None, "next_steps": steps})
        return
    click.echo("Next steps:")
    for step in steps:
        click.echo(f"  {step}")


@click.command()
@click.option(
    "--mode", "mode", type=click.Choice(["local", "enterprise"]), default=None,
    help="Skip the interactive prompt and use this login mode.",
)
@click.option("--yes", "-y", is_flag=True, default=False, help="Skip interactive prompts.")
@click.option(
    "--no-repl", is_flag=True, default=False,
    help="Don't enter the interactive session after init (used by scripts/CI).",
)
@click.option(
    "--protected", "protected_flag", is_flag=True, default=False,
    help="Non-interactive equivalent of choosing Protected + Generate a new token.",
)
@click.option(
    "--token", "join_token", default=None,
    help="Non-interactive equivalent of choosing Protected + Enter an existing token — for "
         "joining a registry someone else already protected.",
)
@click.option("--compress/--no-compress", "compress", default=None,
              help="Turn object compression on or off for this repository (default: off).")
def init(mode: str | None, yes: bool, no_repl: bool, protected_flag: bool, join_token: str | None,
         compress: bool | None) -> None:
    """Initialize a new Aether-Vault repository in the current directory."""
    from av_cli import ui

    json_mode = current_output_mode() == "json"
    lite = editions.is_lite()
    if lite:
        if mode == "enterprise":
            require_main("Enterprise sign-in (`--mode enterprise`)", "init")
        if protected_flag:
            require_main("Setting up a protected registry (`--protected`)", "init")
        if join_token:
            fail(None, "validation", "AV Lite has no registry yet at init: run `av remote add origin URL`, then "
                                     "`av auth set-token TOKEN`.", command="init")
    # init's whole shape is an interactive wizard by design -- JSON mode requires the
    # fully-scripted invocation shape (--mode, --yes, --no-repl) instead of degrading silently.
    if json_mode and not lite and (mode is None or not yes or not no_repl):
        fail(None, "validation",
             "av init --output json requires --mode, --yes, and --no-repl — it never "
             "prompts or opens the REPL in JSON mode.", command="init")

    repo_root = Path.cwd()
    av_dir = repo_root / ".av"

    if av_dir.exists():
        if json_mode:
            emit_json(None, "init", data={"initialized": False, "reason": "already_initialized",
                                          "path": str(av_dir)})
            return
        click.secho(f"Repository already initialized at {av_dir}", fg="yellow")
        cfg = load_config(repo_root)
        if not no_repl:
            _reconnect_existing_repo(repo_root, cfg)
            from av_cli import repl

            repl.run_repl(repo_root, login_mode=cfg.get("login_mode", "local"))
        return

    if not json_mode and ui.is_interactive():  # decoration for a person; scripts skip its ~30 ms
        ui.print_banner("Aether-Vault", "version control for ML models & datasets")

    # --mode enterprise logs in against the registry's configured OIDC provider
    # (enterprise.py). Not offered by an interactive picker -- only reachable via this flag.
    if mode is not None:
        login_mode = mode
    else:
        login_mode = "local"

    frame.run(area.INIT, contracts.InitRepository(repo_root, login_mode, compress), command="init")
    if not json_mode:
        click.secho(f"Initialized empty Aether-Vault repository in {av_dir}", fg="green")

    if lite:
        _lite_init_done(av_dir, json_mode)
        return

    if login_mode == "enterprise":
        from av_cli import enterprise

        established = enterprise.run_enterprise_login_flow(repo_root)
        if not established:
            login_mode = "local"

    cfg = load_config(repo_root)
    if cfg.get("login_mode") != login_mode:  # enterprise login fell back to local
        cfg["login_mode"] = login_mode
        save_config(repo_root, cfg)

    # Anonymous-vs-Protected only applies to Local mode -- this shared-secret token is the
    # free/OSS-tier mechanism, not layered underneath Enterprise login.
    protection_result = None
    if login_mode == "local":
        protection_result = _handle_init_protection_choice(repo_root, yes, protected_flag, join_token)
        cfg = load_config(repo_root)  # re-load: the protection-choice handler may have saved a token

    if login_mode == "local" and not no_repl:
        from av_cli import docker_runtime

        try:
            docker_runtime.ensure_local_backend_running(
                _root._find_source_root(), open_browser=False, api_token=resolve_remote(repo_root, cfg)[1],
            )
        except Exception as exc:
            click.secho(
                f"[WARN] Could not start the local backend ({exc}). Run `av webui` later once Docker is ready.",
                fg="yellow",
            )

    if json_mode:
        # --no-repl is required above, so the REPL/update-notice human-only branches below
        # never execute in JSON mode — this is the one clean envelope for the whole command.
        emit_json(None, "init", data={
            "initialized": True, "path": str(av_dir), "login_mode": login_mode,
            "protection": protection_result,
        })
        return

    from av_cli import update_check

    result = update_check.check_for_update()
    if result is not None and result.is_outdated:
        click.secho(
            f"\n{update_check.package_name()} {result.current} → {result.latest} available — run `av update`",
            fg="yellow",
        )

    if not no_repl:
        from av_cli import repl

        repl.run_repl(repo_root, login_mode=login_mode)
