import os
import subprocess

import typer
import dotenv

from contextlib import nullcontext
from pathlib import Path

from cli.service import config, restic
from cli.command import container
from cli.util.common import defer
from cli.logger import log

app = typer.Typer()


@app.callback(
    invoke_without_command=True,
    context_settings={
        "allow_extra_args": True,
        "ignore_unknown_options": True,
    },
)
def exec(
    profiles: list[str] = typer.Option(..., "--profile", "-p"),
    container_exec: bool = typer.Option(False, "--container-exec", "-x"),
    container_stop: bool = typer.Option(False, "--container-stop", "-s"),
    args: list[str] = typer.Argument([]),
):
    config_data = config.load()

    for profile in profiles:
        _validate_profile(config_data, profile)

    if container_exec:
        container.exec()

    with defer(container.start) if container_stop else nullcontext():
        if container_stop:
            container.stop()

        exit_codes = [_run_profile(config_data, profile, args) for profile in profiles]

    if any(exit_codes):
        raise typer.Exit(code=exit_codes[0] if len(exit_codes) == 1 else 1)


def _validate_profile(config_data: dict, profile: str) -> None:
    if profile not in config_data:
        raise ValueError(f"Unknown profile: {profile}")


def _validate_env(env_file: object) -> None:
    if env_file is not None and (
        not isinstance(env_file, str) or not Path(env_file).is_file()
    ):
        raise ValueError(f"Invalid environment file: {env_file}")


def _run_profile(config_data: dict, profile: str, args: list[str]) -> int:
    try:
        _validate_profile(config_data, profile)

        env_file = config.get(config_data, [profile, "_meta", "env-file"])

        _validate_env(env_file)

        env_data = dotenv.dotenv_values(env_file) if env_file else {}

        command_env = {
            **{k: v for k, v in env_data.items() if v is not None},
            **os.environ,
        }

        command_args = config.to_args(config_data, [profile, *args], command_env)[1:]

        log.info("run restic", profile=profile, env=env_file, args=command_args)
        restic.restic(*command_args, env=command_env)
    except subprocess.CalledProcessError as e:
        log.error("failed to run restic", profile=profile, error=str(e))

        return e.returncode if e.returncode > 0 else 1
    except (OSError, ValueError) as e:
        log.error("failed to run restic", profile=profile, error=str(e))

        return 1

    return 0
