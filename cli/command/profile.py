import json

import typer

from functools import reduce

from cli.service import config

app = typer.Typer()


@app.command()
def ls():
    for key in config.load():
        print(key)


@app.command()
def get(path: str = typer.Argument("")):
    value = reduce(
        lambda curr, part: config.get(
            curr,
            [int(part) if isinstance(curr, list) and part.isdecimal() else part],
        ),
        path.split("."),
        config.load(),
    )

    print(value if isinstance(value, str) else json.dumps(value, default=str))
