import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid
from unittest.mock import patch

from typer.testing import CliRunner

from cli.command import container
from cli.constant import CONTAINER_EXEC_LABEL


class ContainerExecTests(unittest.TestCase):
    def test_selected_label_contains_the_command(self):
        labels = {
            CONTAINER_EXEC_LABEL: "default command",
            "custom.command": "custom command",
        }
        labels["custom.equals"] = "echo a=b"
        for option, selector, command in (
            ([], CONTAINER_EXEC_LABEL, "default command"),
            (["--label", "custom.command"], "custom.command", "custom command"),
            (["--label", "custom.equals=echo a=b"], "custom.equals=echo a=b", "echo a=b"),
        ):
            with (
                self.subTest(label=selector),
                patch.object(container.docker, "get_containers", return_value=["id"]) as get,
                patch.object(container.docker, "inspect_containers", return_value=[
                    {"Id": "id", "Config": {"Labels": labels}}
                ]),
                patch.object(container.docker, "exec_container") as execute,
            ):
                result = CliRunner().invoke(container.app, ["exec", *option])

                self.assertEqual(result.exit_code, 0, result.output)
                get.assert_called_once_with(f"label={selector}", "status=running")
                execute.assert_called_once_with("id", "/bin/sh", "-c", command)

    def test_missing_selected_label_fails(self):
        with (
            patch.object(container.docker, "get_containers", return_value=["id"]),
            patch.object(container.docker, "inspect_containers", return_value=[
                {"Id": "id", "Config": {"Labels": {}}}
            ]),
            patch.object(container.docker, "exec_container") as execute,
        ):
            result = CliRunner().invoke(container.app, ["exec", "--label", "custom.command"])

        self.assertEqual(result.exit_code, 1)
        execute.assert_not_called()
        self.assertIsInstance(result.exception, KeyError)


@unittest.skipUnless(
    os.environ.get("DOCKER_RESTIC_INTEGRATION_TESTS") == "1",
    "set DOCKER_RESTIC_INTEGRATION_TESTS=1 to run real Docker tests",
)
class ContainerExecIntegrationTests(unittest.TestCase):
    def create_container(self, label):
        result = subprocess.run(
            [
                "docker", "create", "--pull=never", "--network", "none",
                "--label", label, "alpine:3.24", "sleep", "300",
            ],
            check=True, capture_output=True, text=True,
        )
        container_id = result.stdout.strip()
        self.addCleanup(
            subprocess.run, ["docker", "rm", "-f", container_id],
            check=True, capture_output=True,
        )
        subprocess.run(["docker", "start", container_id], check=True, capture_output=True)
        return container_id

    def invoke(self, *args):
        return subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[1] / "cli/main.py"),
             "container", *args],
            check=True, capture_output=True,
        )

    def test_quoted_label_command_runs_in_matching_containers(self):
        label = f"docker-restic.test.{uuid.uuid4().hex}"
        command = "echo 'this is a test' >> /tmp/docker-restic-result; echo unwanted-output"
        other_command = "echo 'other container' >> /tmp/docker-restic-result"

        selected = self.create_container(f"{label}={command}")
        other = self.create_container(f"{label}={other_command}")

        for selector in (label, f"{label}={command}"):
            result = self.invoke("exec", "--label", selector)
            self.assertEqual(result.stdout, b"")

        def contents(container_id):
            return subprocess.run(
                ["docker", "exec", container_id, "cat", "/tmp/docker-restic-result"],
                check=True, capture_output=True, text=True,
            ).stdout

        self.assertEqual(contents(selected), "this is a test\nthis is a test\n")
        self.assertEqual(contents(other), "other container\n")

    def test_stop_and_start_only_matching_containers(self):
        label = f"docker-restic.test.{uuid.uuid4().hex}"
        selected = self.create_container(f"{label}=selected")
        other = self.create_container(f"{label}=other")

        def running(container_id):
            return subprocess.run(
                ["docker", "inspect", "--format", "{{.State.Running}}", container_id],
                check=True, capture_output=True, text=True,
            ).stdout.strip() == "true"

        self.assertEqual(self.invoke("stop", "--label", f"{label}=selected").stdout, b"")
        self.assertFalse(running(selected))
        self.assertTrue(running(other))

        self.assertEqual(self.invoke("start", "--label", f"{label}=selected").stdout, b"")
        self.assertTrue(running(selected))
        self.assertTrue(running(other))


if __name__ == "__main__":
    unittest.main()
