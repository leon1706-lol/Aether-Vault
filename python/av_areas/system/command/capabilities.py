"""av capabilities — what is available here: installed software, this repository, its remote, the account."""
import click

from av_cli import frame, output

from .. import area, contracts


@click.command()
def capabilities() -> None:
    """Show what can be used here, in four layers: installed software, repository, remote server and account.
    Installing AV Main does not by itself give an account permission to use every hosted service."""
    data = frame.run(area.CAPABILITIES, contracts.Nothing(), command="capabilities")
    if output.finish("capabilities", data):
        return
    click.echo(f"Aether Vault Edition: {data['edition'].capitalize()}\n")
    for row in data["software"]:
        click.echo(f"{row['name']}: {row['status']}")
    repository = data["repository"]
    if repository is None:
        click.echo("\nRepository: none here")
    else:
        click.echo(f"\nRepository format: {'Compatible' if repository['compatible'] else repository['problem']}")
        for feature in repository["features"]:
            click.echo(f"  {feature['name']} ({feature['where']}, {feature['edition']})")
    remote = data["remote"]
    click.echo(f"\nRemote server: {remote['url']} ({remote['status']})" if remote else "\nRemote server: none configured")
    account = data["account"]
    click.echo(f"Account: {account['name']}" if account["signed_in"] else "Account: not signed in")
