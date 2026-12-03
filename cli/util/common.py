import os
import re

from collections.abc import Mapping
from contextlib import contextmanager
from functools import reduce
from typing import Callable

from cli.logger import log


def as_list(x) -> list[object]:
    """
    Ensures the input is returned as a list.
    If the input is already a list, it is returned as-is.
    Otherwise, it is wrapped in a list.
    """

    return x if isinstance(x, list) else [x]


def dig(data, path: list[str | int]) -> object | None:
    """
    Safely digs into a nested dictionary or list using the provided path.
    Returns None if any key/index is not found or if the path is invalid.
    """

    def resolve(d, k):
        try:
            return d[k] if isinstance(d, dict | list) else None
        except (KeyError, IndexError, TypeError):
            return None

    return reduce(
        resolve,
        path,
        data,
    )


def expand_vars(value: object, env: Mapping[str, str] | None = None) -> str:
    """
    Expands environment variables in the given value using the provided environment mapping.
    If no environment mapping is provided, os.environ is used.

    Supports both $VAR and ${VAR} syntax.
    """

    env = os.environ if env is None else env

    return re.sub(
        r"\$(\w+|\{[^}]*\})",
        lambda match: env.get(match[1].strip("{}"), match[0]),
        str(value),
    )


@contextmanager
def defer(callback: Callable[[], None]):
    """
    Defer runs the callback when the block exits, whether it
    succeeded, failed or was interrupted. A failing callback is always logged
    but only raised if the block itself did not fail, so the original error
    is never masked.
    """

    error = False

    try:
        yield
    except BaseException:
        error = True
        raise
    finally:
        try:
            callback()
        except Exception as e:
            log.error("failed to run deferred callback", error=str(e))

            if not error:
                raise
