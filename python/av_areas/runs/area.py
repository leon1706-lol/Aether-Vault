"""What the runs area declares. Data only."""
from av_core.area import Area, Command

AREA = Area(
    name="runs",
    edition="main",
    commands=(
        Command("run", "run", module="command.run"),
        Command("sweep", "sweep", module="command.sweep"),
        Command("repro", "repro", module="command.repro"),
        Command("env", "env", module="command.env"),
        Command("replay", "replay", module="command.env"),
        Command("compare", "compare", module="command.compare"),
        Command("card", "card", module="command.card"),
        Command("inspect", "inspect_cmd", module="command.inspect"),
        Command("units", "units", module="command.units"),
        Command("stats", "stats_command", edition="lite", module="command.stats"),
    ),
)
