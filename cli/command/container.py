import typer

from cli.constant import CONTAINER_STOP_LABEL, CONTAINER_EXEC_LABEL
from cli.service import docker
from cli.logger import log

app = typer.Typer()


@app.command()
def start(label: str = CONTAINER_STOP_LABEL):
    containers = docker.get_containers(f"label={label}", "status=exited")

    docker.start_containers(*containers)
    log.info("started containers", containers=containers)


@app.command()
def stop(label: str = CONTAINER_STOP_LABEL):
    containers = docker.get_containers(f"label={label}", "status=running")

    docker.stop_containers(*containers)
    log.info("stopped containers", containers=containers)


@app.command()
def exec(label: str = CONTAINER_EXEC_LABEL):
    for inspect in docker.inspect_containers(
        *docker.get_containers(f"label={label}", "status=running")
    ):
        container = inspect["Id"]
        command = inspect["Config"]["Labels"][label.split("=")[0]]

        docker.exec_container(container, "/bin/sh", "-c", command)
        log.info("executed container command", container=container, command=command)
