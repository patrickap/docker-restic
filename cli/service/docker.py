import subprocess
import json

from typing import Any, IO, Mapping


def docker(
    *args: str,
    text: bool = False,
    check: bool = True,
    stdout: int | IO[Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> str | bytes | None:
    """
    Executes a docker command with the specified arguments and options.
    """

    result = subprocess.run(
        ["docker", *args],
        text=text,
        check=check,
        stdout=stdout,
        env=env,
    )

    return result.stdout


def get_containers(*filters: str) -> list[str]:
    """
    Retrieves a list of container IDs matching the specified filters.
    """

    result = docker(
        "ps",
        "-q",
        *(arg for f in filters for arg in ("--filter", f)),
        text=True,
        stdout=subprocess.PIPE,
    )

    return result.splitlines()


def start_containers(*containers: str) -> None:
    """
    Starts the specified containers.
    """

    if not containers:
        return

    docker(
        "start",
        *containers,
        stdout=subprocess.DEVNULL,
    )


def stop_containers(*containers: str) -> None:
    """
    Stops the specified containers.
    """

    if not containers:
        return

    docker(
        "stop",
        *containers,
        stdout=subprocess.DEVNULL,
    )


def inspect_containers(*containers: str) -> list[dict]:
    """
    Inspects the specified containers and returns their details as a list of dictionaries.
    """

    if not containers:
        return []

    result = docker(
        "inspect",
        *containers,
        text=True,
        stdout=subprocess.PIPE,
    )

    return json.loads(result) if result else []


def exec_container(container: str, *args: str) -> None:
    """
    Executes a command inside the specified container.
    """

    docker(
        "exec",
        container,
        *args,
        text=False,
        stdout=subprocess.DEVNULL,
    )
