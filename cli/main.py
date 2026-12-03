import typer

from cli.command import container, exec, profile
from cli.logger import log

app = typer.Typer(
    no_args_is_help=True,
    rich_markup_mode=None,
    pretty_exceptions_enable=False,
)

app.add_typer(container.app, name="container")
app.add_typer(exec.app, name="exec")
app.add_typer(profile.app, name="profile")

try:
    app(prog_name="docker-restic")
except Exception as e:
    log.error("unexpected error", error=str(e))
    raise SystemExit(1)
