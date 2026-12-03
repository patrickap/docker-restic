import typer

from cli.constant import STOP_LABEL_DEFAULT, EXEC_LABEL_DEFAULT
from cli.service import docker
from cli.logger import log

app = typer.Typer()


@app.command()
def start(label: str = STOP_LABEL_DEFAULT):
    containers = docker.get_containers(f"label={label}", "status=exited")

    docker.start_containers(*containers)
    log.info("started containers", containers=containers)


@app.command()
def stop(label: str = STOP_LABEL_DEFAULT):
    containers = docker.get_containers(f"label={label}", "status=running")

    docker.stop_containers(*containers)
    log.info("stopped containers", containers=containers)


@app.command()
def exec(label: str = EXEC_LABEL_DEFAULT):
    for inspect in docker.inspect_containers(
        *docker.get_containers(f"label={label}", "status=running")
    ):
        container = inspect["Id"]
        command = inspect["Config"]["Labels"][label.split("=")[0]]

        docker.exec_container(container, "/bin/sh", "-c", command)
        log.info("executed container command", container=container, command=command)
