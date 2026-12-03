import tomllib

from collections.abc import Mapping

from cli.constant import CONFIG_FILE_DEFAULT
from cli.util.common import as_list, dig, expand_vars


def load(file: str = CONFIG_FILE_DEFAULT, env: Mapping[str, str] | None = None) -> dict:
    """
    Loads the configuration from the specified file and expands any environment variables.
    """

    with open(expand_vars(file, env), "rb") as f:
        return tomllib.load(f)


def get(
    config: object,
    path: list[str | int] | None = None,
    env: Mapping[str, str] | None = None,
) -> object | None:
    """
    Retrieves a value from the configuration using the specified path and expands any environment variables.
    """

    value = dig(config, path or [])
    return expand_vars(value, env) if isinstance(value, str) else value


def to_args(
    config: object,
    path: list[str] | None = None,
    env: Mapping[str, str] | None = None,
):
    """
    Converts a configuration section into command-line arguments and expands any environment variables.
    """

    def flags(section: object, env: Mapping[str, str] | None):
        return [
            arg
            for table in as_list(section)
            if isinstance(table, dict)
            for key, value in table.items()
            if not key.startswith("_")
            for v in as_list(value)
            if not isinstance(v, dict)
            for arg in (
                [f"--{key}"]
                if v is True
                else (
                    [f"--{key}", str(v).lower()]
                    if v is False
                    else [f"--{key}", expand_vars(v, env)]
                )
            )
        ]

    return [
        arg
        for i, key in enumerate(path, 1)
        for arg in [key, *flags(dig(config, path[:i]), env)]
    ]
