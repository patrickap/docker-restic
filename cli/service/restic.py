import subprocess

from collections.abc import Mapping
from typing import Any, IO


def restic(
    *args: str,
    text: bool = False,
    check: bool = True,
    stdout: int | IO[Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> str | bytes | None:
    """
    Executes a restic command with the specified arguments and options.
    """

    result = subprocess.run(
        ["restic", *args],
        text=text,
        check=check,
        stdout=stdout,
        env=env,
    )

    return result.stdout
