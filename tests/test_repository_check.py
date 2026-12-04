import io
import json
import os
from datetime import date, datetime, time
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import call, patch

from typer.testing import CliRunner

from cli.command import exec as exec_command
from cli.command import profile as profile_command
from cli.service import config, docker, restic

ROOT = Path(__file__).resolve().parents[1]


class ExecExitCodeTests(unittest.TestCase):
    def test_run_profile_rejects_unknown_profile(self):
        with (
            patch.object(exec_command.restic, "restic") as restic,
            patch.object(exec_command, "log") as log,
        ):
            result = exec_command._run_profile({}, "missing", ["snapshots"])

        self.assertEqual(result, 1)
        restic.assert_not_called()
        log.error.assert_called_once_with(
            "failed to run restic",
            profile="missing",
            error="Unknown profile: missing",
        )

    def invoke(self, profiles, error):
        args = [arg for profile in profiles for arg in ("-p", profile)]
        args.extend(("cat", "config"))
        with (
            patch.object(
                exec_command.config,
                "load",
                return_value={name: {} for name in profiles},
            ),
            patch.object(exec_command.config, "get", return_value=None),
            patch.object(
                exec_command.config, "to_args", return_value=["cat", "config"]
            ),
            patch.object(exec_command.restic, "restic", side_effect=error),
        ):
            return CliRunner().invoke(exec_command.app, args)

    def test_single_profile_preserves_restic_exit_codes(self):
        for code in (3, 10):
            with self.subTest(code=code):
                result = self.invoke(
                    ["test"], subprocess.CalledProcessError(code, "restic")
                )
                self.assertEqual(result.exit_code, code, result.output)

    def test_signal_and_multiple_profile_failures_exit_one(self):
        for profiles, error in (
            (["test"], subprocess.CalledProcessError(-9, "restic")),
            (["first", "second"], subprocess.CalledProcessError(10, "restic")),
            (["first", "second"], [subprocess.CalledProcessError(10, "restic"), None]),
            (["first", "second"], [None, subprocess.CalledProcessError(10, "restic")]),
        ):
            with self.subTest(profiles=profiles, error=error):
                result = self.invoke(profiles, error)
                self.assertEqual(result.exit_code, 1, result.output)

    def test_execution_error_fails_profile_and_continues(self):
        error = OSError("restic could not start")
        with (
            patch.object(config, "load", return_value={"first": {}, "second": {}}),
            patch.object(exec_command.container, "stop"),
            patch.object(exec_command.container, "start") as start,
            patch.object(
                exec_command.restic, "restic", side_effect=[error, None]
            ) as restic,
            patch.object(exec_command, "log") as log,
        ):
            result = CliRunner().invoke(
                exec_command.app, ["-p", "first", "-p", "second", "-s", "snapshots"]
            )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(restic.call_count, 2)
        start.assert_called_once_with()
        log.error.assert_called_once_with(
            "failed to run restic",
            profile="first",
            error=str(error),
        )

    def test_configuration_error_fails_profile_and_continues(self):
        error = ValueError("invalid configuration")
        with (
            patch.object(config, "load", return_value={"first": {}, "second": {}}),
            patch.object(
                config, "to_args", side_effect=[error, ["second", "snapshots"]]
            ),
            patch.object(exec_command.restic, "restic") as restic,
            patch.object(exec_command, "log") as log,
        ):
            result = CliRunner().invoke(
                exec_command.app, ["-p", "first", "-p", "second", "snapshots"]
            )
        self.assertEqual(result.exit_code, 1)
        restic.assert_called_once()
        log.error.assert_called_once_with(
            "failed to run restic",
            profile="first",
            error=str(error),
        )

    def test_environment_file_read_failures_only_fail_their_profile(self):
        with tempfile.TemporaryDirectory() as temp:
            invalid_file = Path(temp) / "invalid.env"
            invalid_file.write_bytes(b"KEY=\xff\n")
            for path, error_text in ((invalid_file, "utf-8"),):
                for profiles in (["first"], ["first", "second"]):
                    with (
                        self.subTest(path=path, profiles=profiles),
                        patch.object(
                            config,
                            "load",
                            return_value={
                                "first": {"_meta": {"env-file": str(path)}},
                                "second": {},
                            },
                        ),
                        patch.object(exec_command.restic, "restic") as restic,
                        patch.object(exec_command.container, "stop"),
                        patch.object(exec_command.container, "start") as start,
                        patch.object(exec_command, "log") as log,
                    ):
                        args = [arg for profile in profiles for arg in ("-p", profile)]
                        result = CliRunner().invoke(
                            exec_command.app, [*args, "-s", "snapshots"]
                        )
                        self.assertEqual(result.exit_code, 1)
                        self.assertEqual(restic.call_count, len(profiles) - 1)
                        start.assert_called_once_with()
                        log.error.assert_called_once()
                        self.assertEqual(log.error.call_args.kwargs["profile"], "first")
                        self.assertIn(error_text, log.error.call_args.kwargs["error"])

    def test_inaccessible_environment_file_fails_profile(self):
        error = PermissionError("access denied")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "profile.env"
            path.write_text("KEY=value\n")
            with (
                patch.object(
                    config,
                    "load",
                    return_value={"test": {"_meta": {"env-file": str(path)}}},
                ),
                patch("dotenv.main.open", side_effect=error, create=True),
                patch.object(exec_command.restic, "restic") as restic,
                patch.object(exec_command, "log") as log,
            ):
                result = CliRunner().invoke(
                    exec_command.app, ["-p", "test", "snapshots"]
                )
        self.assertEqual(result.exit_code, 1)
        restic.assert_not_called()
        log.error.assert_called_once_with(
            "failed to run restic",
            profile="test",
            error=str(error),
        )

    def test_missing_environment_file_is_skipped_with_warning(self):
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / "missing.env")
            with (
                patch.object(
                    config,
                    "load",
                    return_value={"first": {"_meta": {"env-file": path}}},
                ),
                patch.object(exec_command.restic, "restic") as restic,
                patch.object(exec_command, "log") as log,
            ):
                result = CliRunner().invoke(
                    exec_command.app, ["-p", "first", "snapshots"]
                )
        self.assertEqual(result.exit_code, 0, result.output)
        restic.assert_called_once()
        log.warning.assert_called_once_with(
            "environment file invalid or not found", env=path
        )
        log.error.assert_not_called()

    def test_success_exits_zero(self):
        result = self.invoke(["test"], None)
        self.assertEqual(result.exit_code, 0, result.output)
        result = self.invoke(["first", "second"], None)
        self.assertEqual(result.exit_code, 0, result.output)

    def test_outer_error_propagates(self):
        with (
            patch.object(
                exec_command.config, "load", side_effect=ValueError("invalid config")
            ),
        ):
            result = CliRunner().invoke(exec_command.app, ["-p", "test", "snapshots"])
        self.assertEqual(result.exit_code, 1)
        self.assertIsInstance(result.exception, ValueError)
        self.assertEqual(str(result.exception), "invalid config")

    def test_profile_errors_are_logged_before_cleanup(self):
        events = []
        with (
            patch.object(config, "load", return_value={"first": {}, "second": {}}),
            patch.object(exec_command.container, "stop"),
            patch.object(
                exec_command.container,
                "start",
                side_effect=lambda: events.append("start"),
            ),
            patch.object(
                exec_command.restic,
                "restic",
                side_effect=[
                    subprocess.CalledProcessError(3, "first"),
                    subprocess.CalledProcessError(10, "second"),
                ],
            ),
            patch.object(exec_command, "log") as log,
        ):
            log.error.side_effect = lambda message, **context: events.append(
                (message, context)
            )
            result = CliRunner().invoke(
                exec_command.app, ["-p", "first", "-p", "second", "-s", "snapshots"]
            )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(
            events,
            [
                (
                    "failed to run restic",
                    {
                        "profile": "first",
                        "error": "Command 'first' returned non-zero exit status 3.",
                    },
                ),
                (
                    "failed to run restic",
                    {
                        "profile": "second",
                        "error": "Command 'second' returned non-zero exit status 10.",
                    },
                ),
                "start",
            ],
        )

    def test_profile_errors_are_logged_when_interrupted(self):
        with (
            patch.object(config, "load", return_value={"first": {}, "second": {}}),
            patch.object(
                exec_command.restic,
                "restic",
                side_effect=[
                    subprocess.CalledProcessError(3, "first"),
                    KeyboardInterrupt,
                ],
            ),
            patch.object(exec_command, "log") as log,
        ):
            CliRunner().invoke(
                exec_command.app, ["-p", "first", "-p", "second", "snapshots"]
            )
        log.error.assert_called_once_with(
            "failed to run restic",
            profile="first",
            error="Command 'first' returned non-zero exit status 3.",
        )


class EntrypointRepositoryTests(unittest.TestCase):
    def run_entrypoint(
        self,
        check_status,
        init_status=0,
        profile="test",
        uid="1234",
        chown_status=0,
        chown_error="",
    ):
        with tempfile.TemporaryDirectory() as temp:
            temp_path = Path(temp)
            commands = {
                "id": (
                    '#!/bin/sh\ncase "$*" in *-u) echo 1234;; '
                    "*-g) echo 1234;; *) echo restic;; esac\n"
                ),
                "capsh": "#!/bin/sh\nexit 1\n",
                "usermod": "#!/bin/sh\nexit 0\n",
                "chown": (
                    '#!/bin/sh\nprintf "chown %s\\n" "$*" >> "$CALLS"\n'
                    'printf "%s" "$CHOWN_ERROR" >&2\nexit "$CHOWN_STATUS"\n'
                ),
                "su-exec": '#!/bin/sh\necho started >> "$CALLS"\n',
                "docker-restic": """#!/bin/sh
case "$1 $2" in
  "profile ls") printf '%s\\n' "$PROFILE" ;;
  "exec -p")
    [ "$3" = "$PROFILE" ] || exit 99
    case "$4" in
      cat) echo "check diagnostic" >&2; exit "$CHECK_STATUS" ;;
      init) echo init >> "$CALLS"; exit "$INIT_STATUS" ;;
      *) exit 99 ;;
    esac ;;
  *) exit 99 ;;
esac
""",
            }
            for name, content in commands.items():
                command = temp_path / name
                command.write_text(content)
                command.chmod(0o755)
            calls = temp_path / "calls"
            env = {
                **os.environ,
                "PATH": f"{temp}:/usr/bin:/bin",
                "UID": uid,
                "GID": "1234",
                "CALLS": str(calls),
                "DOCKER_RESTIC_DATA_DIR": "/data",
                "DOCKER_RESTIC_CONFIG_DIR": "/config",
                "RESTIC_CACHE_DIR": "/cache",
                "CHOWN_STATUS": str(chown_status),
                "CHOWN_ERROR": chown_error,
                "CHECK_STATUS": str(check_status),
                "INIT_STATUS": str(init_status),
                "PROFILE": profile,
            }
            result = subprocess.run(
                ["sh", str(ROOT / "entrypoint.sh")],
                env=env,
                text=True,
                capture_output=True,
            )
            return result, calls.read_text().splitlines() if calls.exists() else []

    def test_existing_repository_starts_without_initializing(self):
        result, calls = self.run_entrypoint(0)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(calls, ["started"])

    def test_missing_repository_is_initialized(self):
        result, calls = self.run_entrypoint(10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(calls, ["init", "started"])

    def test_profile_name_with_spaces_is_passed_unchanged(self):
        result, calls = self.run_entrypoint(0, profile="space name")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(calls, ["started"])
        self.assertRegex(
            result.stdout,
            r"time=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ level=info "
            r'msg="checking restic status" profile=space name',
        )

    def test_profile_name_with_special_characters_is_passed_unchanged(self):
        result, calls = self.run_entrypoint(0, profile='space "name"\\tab\tend')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(calls, ["started"])

    def test_other_check_errors_stop_startup(self):
        result, calls = self.run_entrypoint(3)
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertEqual(calls, [])
        self.assertIn("error=3", result.stdout)
        self.assertIn("check diagnostic", result.stderr)

    def test_failed_initialization_stops_startup(self):
        result, calls = self.run_entrypoint(10, init_status=5)
        self.assertEqual(result.returncode, 5, result.stdout + result.stderr)
        self.assertEqual(calls, ["init"])

    def test_read_only_ownership_errors_stop_startup(self):
        error = "chown: /config/readonly: Read-only file system\n"
        result, calls = self.run_entrypoint(
            0, uid="1235", chown_status=1, chown_error=error
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, ["chown -R restic:restic /data /config /cache"])
        self.assertIn(error, result.stderr)

    def test_other_ownership_errors_stop_startup(self):
        for error in (
            "chown: /data: Operation not permitted\n",
            "chown: /config: Read-only file system\nchown: /data: Operation not permitted\n",
            "",
        ):
            with self.subTest(error=error):
                result, calls = self.run_entrypoint(
                    0, uid="1235", chown_status=1, chown_error=error
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, ["chown -R restic:restic /data /config /cache"])
                if error:
                    self.assertIn(error, result.stderr)


class ProfileTests(unittest.TestCase):
    def test_get_returns_raw_strings_and_json_values(self):
        settings = {
            "default": {
                "path": "a/b c's",
                "enabled": True,
                "paths": ["a", "b c"],
                "date": date(2025, 1, 2),
                "time": time(12, 34),
                "datetime": datetime(2025, 1, 2, 12, 34),
            }
        }
        with patch.object(config, "load", return_value=settings):
            for path, expected in (
                ("default.path", "a/b c's\n"),
                ("default.enabled", "true\n"),
                ("default.paths", '["a", "b c"]\n'),
                ("default.date", '"2025-01-02"\n'),
                ("default.time", '"12:34:00"\n'),
                ("default.datetime", '"2025-01-02 12:34:00"\n'),
                ("default.missing", "null\n"),
            ):
                with self.subTest(path=path):
                    result = CliRunner().invoke(profile_command.app, ["get", path])
                    self.assertEqual(result.exit_code, 0)
                    self.assertEqual(result.stdout, expected)

    def test_config_get_supports_integer_list_indices(self):
        settings = {"default": {"paths": ["first", "second"]}}
        self.assertEqual(config.get(settings, ["default", "paths", 1]), "second")

    def test_profile_get_resolves_list_indices_and_numeric_table_keys(self):
        settings = {"default": {"paths": [{"1": "nested"}, "second"], "1": "key"}}
        with patch.object(config, "load", return_value=settings):
            for path, expected in (
                ("default.paths.0.1", "nested\n"),
                ("default.paths.1", "second\n"),
                ("default.paths.-1", "null\n"),
                ("default.paths.2", "null\n"),
                ("default.paths.invalid", "null\n"),
                ("default.1", "key\n"),
            ):
                with self.subTest(path=path):
                    result = CliRunner().invoke(profile_command.app, ["get", path])
                    self.assertEqual(result.exit_code, 0, result.output)
                    self.assertEqual(result.stdout, expected)

    def test_list_outputs_names_without_shell_quotes(self):
        with patch.object(config, "load", return_value={"space name": {}}):
            result = CliRunner().invoke(profile_command.app, ["ls"])
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "space name\n")

    def test_arguments_match_only_consecutive_paths(self):
        settings = {"default": {"_private": "ignored", "forget": {"keep-daily": 7}}}
        self.assertEqual(
            config.to_args(settings["default"], ["--verbose", "forget"]),
            ["--verbose", "forget"],
        )
        self.assertEqual(
            config.to_args(settings["default"], ["forget", "--verbose"]),
            ["forget", "--keep-daily", "7", "--verbose"],
        )
        self.assertEqual(
            config.to_args(settings["default"], ["test", "forget"]),
            ["test", "forget"],
        )

    def test_config_flags_preserve_types_lists_and_environment(self):
        settings = {
            "default": {
                "_private": "ignored",
                "repo": "${TEST_REPO}",
                "verbose": True,
                "quiet": False,
                "tag": ["one", "two"],
                "backup": {"exclude": ["cache", "tmp"], "nested": {"ignored": True}},
            }
        }
        self.assertEqual(
            config.to_args(
                settings, ["default", "backup", "/data"], {"TEST_REPO": "repo"}
            ),
            [
                "default",
                "--repo",
                "repo",
                "--verbose",
                "--quiet",
                "false",
                "--tag",
                "one",
                "--tag",
                "two",
                "backup",
                "--exclude",
                "cache",
                "--exclude",
                "tmp",
                "/data",
            ],
        )

    def test_config_flags_skip_dictionary_items_individually(self):
        settings = {
            "default": {
                "_private": ["ignored"],
                "mixed": ["first", {"nested": "ignored"}, False, 0, True, "last"],
                "nested": {"ignored": True},
            }
        }
        self.assertEqual(
            config.to_args(settings, ["default"]),
            [
                "default",
                "--mixed",
                "first",
                "--mixed",
                "false",
                "--mixed",
                "0",
                "--mixed",
                "--mixed",
                "last",
            ],
        )

    def test_profile_names_starting_with_underscore_are_supported(self):
        with (
            patch.object(
                config, "load", return_value={"_profile": {"repo": "repository"}}
            ),
            patch.object(exec_command.restic, "restic") as run,
        ):
            result = CliRunner().invoke(
                exec_command.app, ["-p", "_profile", "snapshots"]
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(run.call_args.args, ("--repo", "repository", "snapshots"))

    def test_scalar_profiles_run_without_configuration_flags(self):
        for value in ("repository", True, 42):
            with self.subTest(value=value):
                with (
                    patch.object(config, "load", return_value={"default": value}),
                    patch.object(exec_command.restic, "restic") as run,
                ):
                    result = CliRunner().invoke(
                        exec_command.app, ["-p", "default", "snapshots"]
                    )
                self.assertEqual(result.exit_code, 0)
                self.assertEqual(run.call_args.args, ("snapshots",))

    def test_config_supports_arrays_of_tables(self):
        settings = {"default": {"backup": [{"tag": "one"}, {"tag": "two"}]}}
        self.assertEqual(
            config.to_args(settings["default"], ["backup", "/data"]),
            ["backup", "--tag", "one", "--tag", "two", "/data"],
        )

    def test_unknown_profile_is_rejected(self):
        for profile in ("missing", ""):
            with (
                self.subTest(profile=profile),
                patch.object(config, "load", return_value={"default": {}}),
                patch.object(exec_command.restic, "restic") as restic,
            ):
                result = CliRunner().invoke(
                    exec_command.app, ["-p", profile, "snapshots"]
                )
                self.assertEqual(result.exit_code, 1)
                restic.assert_not_called()


@unittest.skipUnless(
    os.environ.get("DOCKER_RESTIC_INTEGRATION_TESTS") == "1",
    "set DOCKER_RESTIC_INTEGRATION_TESTS=1 to run real Restic tests",
)
class RealResticIntegrationTests(unittest.TestCase):
    def test_dump_preserves_file_and_archive_contents(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            source = path / "source"
            source.mkdir()
            payload = b"readable data\n\x00\xffbinary data\n"
            file = source / "data.bin"
            file.write_bytes(payload)
            (path / "profiles.toml").write_text("[test]\n")
            env = {
                key: value
                for key, value in os.environ.items()
                if not key.startswith("RESTIC_")
            }
            env.update(
                {
                    "DOCKER_RESTIC_CONFIG_DIR": str(path),
                    "RESTIC_REPOSITORY": str(path / "repository"),
                    "RESTIC_PASSWORD": "temporary-test-password",
                    "RESTIC_CACHE_DIR": str(path / "cache"),
                    "PYTHONPATH": str(ROOT),
                }
            )

            def invoke(*args):
                result = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "cli/main.py"),
                        "exec",
                        "-p",
                        "test",
                        *args,
                    ],
                    env=env,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout

            invoke("init")
            invoke("backup", str(source))
            self.assertEqual(invoke("dump", "latest", str(file)), payload)

            archive = invoke("dump", "latest", str(source))
            with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
                files = [member for member in tar.getmembers() if member.isfile()]
                self.assertEqual(len(files), 1)
                self.assertTrue(files[0].name.endswith("/data.bin"))
                with tar.extractfile(files[0]) as extracted:
                    self.assertEqual(extracted.read(), payload)

            self.assertEqual(len(json.loads(invoke("snapshots", "--json"))), 1)


class CliIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        (self.path / "bin").mkdir()
        self.restic = self.path / "bin" / "restic"
        self.restic.write_text(
            '#!/bin/sh\nprintf "%s|%s\\n" "$*" "$RESTIC_TEST_REPO"\n'
        )
        self.restic.chmod(0o755)
        (self.path / "first.env").write_text("RESTIC_TEST_REPO=first-repo\n")
        (self.path / "second.env").write_text("RESTIC_TEST_REPO=second-repo\n")
        (self.path / "profiles.toml").write_text(
            f'[first._meta]\nenv-file = "{self.path}/first.env"\n'
            '[first]\nrepo = "${RESTIC_TEST_REPO}"\n'
            f'[second._meta]\nenv-file = "{self.path}/second.env"\n'
            '[second]\nrepo = "${RESTIC_TEST_REPO}"\n'
        )
        self.env = {
            **os.environ,
            "PATH": f"{self.path / 'bin'}:{os.environ['PATH']}",
            "PYTHONPATH": str(ROOT),
            "DOCKER_RESTIC_CONFIG_DIR": str(self.path),
        }
        self.env.pop("RESTIC_TEST_REPO", None)

    def invoke(self, *args):
        return subprocess.run(
            [sys.executable, str(ROOT / "cli/main.py"), *args],
            env=self.env,
            capture_output=True,
        )

    def test_profile_environments_are_isolated_and_expand_arguments(self):
        result = self.invoke("exec", "-p", "first", "-p", "second", "snapshots")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            b"--repo first-repo snapshots|first-repo\n"
            b"--repo second-repo snapshots|second-repo\n",
        )

    def test_missing_environment_file_is_warned_and_all_profiles_run(self):
        env_file = self.path / "first.env"
        env_file.unlink()
        result = self.invoke("exec", "-p", "first", "-p", "second", "snapshots")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count(b"snapshots|"), 2)
        self.assertTrue(result.stdout.endswith(b"second-repo snapshots|second-repo\n"))
        self.assertEqual(result.stderr.count(b"level=warning"), 1)
        self.assertIn(b"environment file invalid or not found", result.stderr)
        self.assertIn(str(env_file).encode(), result.stderr)

    def test_dump_stdout_contains_only_restic_output(self):
        self.restic.write_text("#!/bin/sh\nprintf '\\000\\377data'\n")
        result = self.invoke("exec", "-p", "first", "dump", "latest", "/")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"\x00\xffdata")

    def test_standalone_container_failure_is_logged_once(self):
        docker_command = self.path / "bin" / "docker"
        docker_command.write_text("#!/bin/sh\nexit 7\n")
        docker_command.chmod(0o755)
        result = self.invoke("container", "exec")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.count(b"level=error"), 1)
        self.assertIn(b"unexpected error", result.stderr)
        self.assertIn(b"exit status 7", result.stderr)

    def test_restart_failure_is_logged_once(self):
        docker_command = self.path / "bin" / "docker"
        docker_command.write_text(
            "#!/bin/sh\n" 'case "$1" in ps) echo container;; start) exit 7;; esac\n'
        )
        docker_command.chmod(0o755)
        result = self.invoke("exec", "-p", "first", "-s", "snapshots")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.count(b"failed to run deferred callback"), 1)
        self.assertIn(b"exit status 7", result.stderr)

    def test_restart_failure_does_not_mask_stop_failure(self):
        docker_command = self.path / "bin" / "docker"
        docker_command.write_text(
            "#!/bin/sh\n"
            'case "$1" in ps) echo container;; stop) exit 7;; start) exit 8;; esac\n'
        )
        docker_command.chmod(0o755)
        result = self.invoke("exec", "-p", "first", "-s", "snapshots")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.count(b"failed to run deferred callback"), 1)
        self.assertEqual(result.stderr.count(b"unexpected error"), 1)
        self.assertIn(b"exit status 8", result.stderr)
        self.assertIn(b"exit status 7", result.stderr)
        self.assertNotIn(b"During handling of the above exception", result.stderr)

    def test_restart_failure_does_not_mask_interruption(self):
        script = """
import runpy
import sys
from unittest.mock import patch
from cli.command import container
from cli.service import config
main_path = sys.argv[1]
sys.argv = ["docker-restic", "exec", "-p", "first", "-s", "snapshots"]
with (patch.object(config, "load", return_value={"first": {}}),
      patch.object(container, "stop", side_effect=KeyboardInterrupt()),
      patch.object(container, "start", side_effect=OSError("restart failed"))):
    runpy.run_path(main_path, run_name="__main__")
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(ROOT / "cli/main.py")],
            env=self.env,
            capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stderr.count(b"failed to run deferred callback"), 1)
        self.assertIn(b"restart failed", result.stderr)
        self.assertNotIn(b"During handling of the above exception", result.stderr)

    def test_inherited_environment_takes_precedence_over_profile_file(self):
        self.env["RESTIC_TEST_REPO"] = "inherited"
        result = self.invoke("exec", "-p", "first", "snapshots")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"--repo inherited snapshots|inherited\n")

    def test_scheduled_job_stops_containers_once_and_skips_check_after_backup_failure(
        self,
    ):
        events = self.path / "events"
        with (self.path / "profiles.toml").open("a") as profiles:
            profiles.write(
                f'[default._meta]\nenv-file = "{self.path}/first.env"\n'
                '[default]\nrepo = "${RESTIC_TEST_REPO}"\n'
            )
        self.env.update(
            {
                "EVENTS": str(events),
                "CLI_PYTHON": sys.executable,
                "CLI_MAIN": str(ROOT / "cli/main.py"),
            }
        )
        wrapper = self.path / "bin" / "docker-restic"
        wrapper.write_text('#!/bin/sh\nexec "$CLI_PYTHON" "$CLI_MAIN" "$@"\n')
        wrapper.chmod(0o755)
        docker_command = self.path / "bin" / "docker"
        docker_command.write_text(
            '#!/bin/sh\nprintf "docker %s\\n" "$*" >> "$EVENTS"\n'
            'if [ "$1" = ps ]; then echo container; fi\n'
        )
        docker_command.chmod(0o755)
        self.restic.write_text(
            '#!/bin/sh\nprintf "restic %s\\n" "$*" >> "$EVENTS"\n'
            'case "$*" in *"first-repo backup"*) exit 7;; esac\n'
            "exit 0\n"
        )
        command = (ROOT / "jobs.cron").read_text().split(maxsplit=5)[5]
        result = subprocess.run(
            ["sh", "-c", command], env=self.env, capture_output=True
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            events.read_text().splitlines(),
            [
                "docker ps -q --filter label=docker-restic.container.stop=true --filter status=running",
                "docker stop container",
                "restic --repo first-repo backup /backup",
                "docker ps -q --filter label=docker-restic.container.stop=true --filter status=exited",
                "docker start container",
            ],
        )


class ContainerTests(unittest.TestCase):
    def test_starts_matching_exited_containers_when_stop_fails(self):
        with (
            patch.object(config, "load", return_value={"default": {}}),
            patch.object(
                docker,
                "get_containers",
                side_effect=[["running"], ["previously-stopped"]],
            ) as get,
            patch.object(
                docker, "stop_containers", side_effect=OSError("stop failed")
            ) as stop,
            patch.object(docker, "start_containers") as start,
        ):
            result = CliRunner().invoke(
                exec_command.app,
                ["-p", "default", "--container-stop", "backup", "/source"],
            )
        self.assertEqual(result.exit_code, 1)
        get.assert_has_calls(
            [
                call("label=docker-restic.container.stop=true", "status=running"),
                call("label=docker-restic.container.stop=true", "status=exited"),
            ]
        )
        stop.assert_called_once_with("running")
        start.assert_called_once_with("previously-stopped")

    def test_starts_matching_exited_containers_when_restic_fails(self):
        with (
            patch.object(config, "load", return_value={"default": {}}),
            patch.object(
                docker,
                "get_containers",
                side_effect=[["running"], ["previously-stopped", "running"]],
            ),
            patch.object(docker, "stop_containers"),
            patch.object(docker, "start_containers") as start,
            patch.object(
                exec_command.restic,
                "restic",
                side_effect=subprocess.CalledProcessError(3, "restic"),
            ),
        ):
            result = CliRunner().invoke(
                exec_command.app,
                ["-p", "default", "--container-stop", "backup", "/source"],
            )
        self.assertEqual(result.exit_code, 3)
        start.assert_called_once_with("previously-stopped", "running")

    def test_container_actions_run_once_for_multiple_profiles(self):
        events = []
        with (
            patch.object(config, "load", return_value={"first": {}, "second": {}}),
            patch.object(
                docker,
                "get_containers",
                side_effect=[["container"], ["running"], ["stopped"]],
            ) as get,
            patch.object(
                docker,
                "inspect_containers",
                return_value=[
                    {
                        "Id": "container",
                        "Config": {
                            "Labels": {"docker-restic.container.exec": "command"}
                        },
                    }
                ],
            ) as inspect,
            patch.object(
                docker,
                "exec_container",
                side_effect=lambda *args: events.append("exec"),
            ),
            patch.object(
                docker,
                "stop_containers",
                side_effect=lambda container: events.append("stop"),
            ) as stop,
            patch.object(
                docker,
                "start_containers",
                side_effect=lambda container: events.append("start"),
            ) as start,
            patch.object(
                exec_command.restic,
                "restic",
                side_effect=lambda *args, **kwargs: events.append("restic"),
            ),
        ):
            result = CliRunner().invoke(
                exec_command.app,
                [
                    "-p",
                    "first",
                    "-p",
                    "second",
                    "--container-exec",
                    "--container-stop",
                    "backup",
                    "/source",
                ],
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(events, ["exec", "stop", "restic", "restic", "start"])
        get.assert_has_calls(
            [
                call("label=docker-restic.container.exec", "status=running"),
                call("label=docker-restic.container.stop=true", "status=running"),
                call("label=docker-restic.container.stop=true", "status=exited"),
            ]
        )
        inspect.assert_called_once_with("container")
        stop.assert_called_once_with("running")
        start.assert_called_once_with("stopped")

    def test_all_containers_are_included_in_restart_after_failure(self):
        error = OSError("start failed")
        with (
            patch.object(config, "load", return_value={"default": {}}),
            patch.object(
                docker, "get_containers", side_effect=[[], ["first", "second"]]
            ),
            patch.object(docker, "docker", side_effect=error) as start,
            patch.object(exec_command.restic, "restic"),
        ):
            result = CliRunner().invoke(
                exec_command.app,
                ["-p", "default", "--container-stop", "backup", "/source"],
            )
        self.assertEqual(result.exit_code, 1)
        start.assert_called_once_with(
            "start", "first", "second", stdout=subprocess.DEVNULL
        )
        self.assertIs(result.exception, error)

    def test_does_not_start_containers_if_validation_fails(self):
        with (
            patch.object(config, "load", return_value={}),
            patch.object(docker, "get_containers", return_value=["stopped"]) as get,
            patch.object(docker, "stop_containers") as stop,
            patch.object(docker, "start_containers") as start,
        ):
            result = CliRunner().invoke(
                exec_command.app,
                ["-p", "missing", "--container-stop", "backup", "/source"],
            )
        self.assertEqual(result.exit_code, 1)
        stop.assert_not_called()
        get.assert_not_called()
        start.assert_not_called()

    def test_container_failures_are_logged_once(self):
        for options, cleanup in (
            (["-x"], False),
            (["-s"], True),
            (["-x", "-s"], False),
        ):
            with (
                self.subTest(options=options),
                patch.object(config, "load", return_value={"default": {}}),
                patch.object(
                    docker, "get_containers", side_effect=OSError("docker failed")
                ),
                patch.object(exec_command.container, "start") as start,
                patch.object(exec_command, "log") as exec_log,
            ):
                result = CliRunner().invoke(
                    exec_command.app, ["-p", "default", *options, "snapshots"]
                )
                self.assertEqual(result.exit_code, 1)
                self.assertIsInstance(result.exception, OSError)
                self.assertEqual(str(result.exception), "docker failed")
                exec_log.error.assert_not_called()
                self.assertEqual(start.call_count, int(cleanup))

    def test_unexpected_cleanup_failure_is_logged(self):
        error = OSError("start failed")
        with (
            patch.object(config, "load", return_value={"default": {}}),
            patch.object(exec_command.container, "stop"),
            patch.object(exec_command.container, "start", side_effect=error),
            patch.object(exec_command.restic, "restic"),
        ):
            result = CliRunner().invoke(
                exec_command.app, ["-p", "default", "-s", "snapshots"]
            )
        self.assertEqual(result.exit_code, 1)
        self.assertIs(result.exception, error)

    def test_cleanup_failure_overrides_restic_exit_code(self):
        error = subprocess.CalledProcessError(10, "restic")
        cleanup_error = OSError("start failed")
        with (
            patch.object(config, "load", return_value={"default": {}}),
            patch.object(exec_command.container, "stop"),
            patch.object(exec_command.container, "start", side_effect=cleanup_error),
            patch.object(exec_command.restic, "restic", side_effect=error),
            patch.object(exec_command, "log") as log,
            patch("cli.util.common.log", log),
        ):
            result = CliRunner().invoke(
                exec_command.app, ["-p", "default", "-s", "snapshots"]
            )
        self.assertEqual(result.exit_code, 1)
        self.assertIs(result.exception, cleanup_error)
        self.assertEqual(
            log.error.call_args_list,
            [
                call(
                    "failed to run restic",
                    profile="default",
                    error=str(error),
                ),
                call("failed to run deferred callback", error="start failed"),
            ],
        )

    def test_cleanup_failure_does_not_mask_original_error(self):
        for original in (KeyboardInterrupt(), OSError("stop failed")):
            with (
                self.subTest(original=original),
                patch.object(config, "load", return_value={"default": {}}),
                patch.object(exec_command.container, "stop", side_effect=original),
                patch.object(
                    exec_command.container, "start", side_effect=OSError("start failed")
                ),
                patch.object(exec_command, "log") as log,
                patch("cli.util.common.log", log),
            ):
                with self.assertRaises(type(original)) as raised:
                    exec_command.exec(["default"], False, True, ["snapshots"])
                self.assertIs(raised.exception, original)
                log.error.assert_called_once_with(
                    "failed to run deferred callback", error="start failed"
                )

    def test_interrupt_during_cleanup_chains_stop_failure(self):
        for cleanup_error in (KeyboardInterrupt(), SystemExit(2)):
            stop_error = OSError("stop failed")
            with (
                self.subTest(cleanup_error=cleanup_error),
                patch.object(config, "load", return_value={"default": {}}),
                patch.object(exec_command.container, "stop", side_effect=stop_error),
                patch.object(
                    exec_command.container, "start", side_effect=cleanup_error
                ) as start,
            ):
                with self.assertRaises(type(cleanup_error)) as raised:
                    exec_command.exec(["default"], False, True, ["snapshots"])
                self.assertIs(raised.exception, cleanup_error)
                self.assertIs(cleanup_error.__context__, stop_error)
                start.assert_called_once_with()

    def test_container_operations_use_provided_ids(self):
        with patch.object(docker, "docker") as run:
            docker.stop_containers("first", "second")
            docker.start_containers("first", "second")
        run.assert_has_calls(
            [
                call("stop", "first", "second", stdout=subprocess.DEVNULL),
                call("start", "first", "second", stdout=subprocess.DEVNULL),
            ]
        )

    def test_empty_container_operations_do_not_call_docker(self):
        with patch.object(docker, "docker") as run:
            docker.stop_containers()
            docker.start_containers()
            self.assertEqual(docker.inspect_containers(), [])
        run.assert_not_called()

    def test_no_matching_containers_still_runs_restic(self):
        with (
            patch.object(config, "load", return_value={"default": {}}),
            patch.object(docker, "get_containers", return_value=[]),
            patch.object(docker, "docker") as run,
            patch.object(exec_command.restic, "restic") as restic,
        ):
            result = CliRunner().invoke(
                exec_command.app, ["-p", "default", "-x", "-s", "snapshots"]
            )
        self.assertEqual(result.exit_code, 0)
        run.assert_not_called()
        restic.assert_called_once()

    def test_cleanup_runs_on_interruption(self):
        with (
            patch.object(config, "load", return_value={"default": {}}),
            patch.object(docker, "get_containers", side_effect=[[], ["stopped"]]),
            patch.object(docker, "start_containers") as start,
            patch.object(exec_command.restic, "restic", side_effect=KeyboardInterrupt),
        ):
            CliRunner().invoke(exec_command.app, ["-p", "default", "-s", "snapshots"])
        start.assert_called_once_with("stopped")

    def test_container_list_and_inspection(self):
        with patch.object(
            docker, "docker", side_effect=["first\nsecond\n", '[{"Id": "first"}]']
        ):
            self.assertEqual(
                docker.get_containers("status=running"), ["first", "second"]
            )
            self.assertEqual(docker.inspect_containers("first"), [{"Id": "first"}])

    def test_docker_overrides_subprocess_options(self):
        with patch.object(docker.subprocess, "run") as run:
            run.return_value.stdout = b"binary output"
            result = docker.docker(
                "ps", text=False, check=False, stdout=subprocess.PIPE
            )
        self.assertEqual(result, b"binary output")
        run.assert_called_once_with(
            ["docker", "ps"], text=False, check=False, stdout=subprocess.PIPE, env=None
        )

    def test_exec_container_uses_docker_with_discarded_stdout(self):
        with patch.object(docker, "docker") as run:
            docker.exec_container("container-id", "/bin/sh", "-c", "command")
        run.assert_called_once_with(
            "exec",
            "container-id",
            "/bin/sh",
            "-c",
            "command",
            text=False,
            stdout=subprocess.DEVNULL,
        )


class ResticWrapperTests(unittest.TestCase):
    def test_restic_defaults_to_streaming_output(self):
        with patch.object(restic.subprocess, "run") as run:
            restic.restic("snapshots")
        run.assert_called_once_with(
            ["restic", "snapshots"],
            text=False,
            check=True,
            stdout=None,
            env=None,
        )

    def test_restic_overrides_subprocess_options(self):
        with patch.object(restic.subprocess, "run") as run:
            run.return_value.stdout = "snapshots"
            result = restic.restic(
                "snapshots",
                text=True,
                check=False,
                stdout=subprocess.PIPE,
                env={"RESTIC_TEST": "value"},
            )
        self.assertEqual(result, "snapshots")
        run.assert_called_once_with(
            ["restic", "snapshots"],
            text=True,
            check=False,
            stdout=subprocess.PIPE,
            env={"RESTIC_TEST": "value"},
        )

    def test_wrappers_support_binary_output_and_optional_error_checking(self):
        with tempfile.TemporaryDirectory() as temp:
            for name in ("docker", "restic"):
                executable = Path(temp) / name
                executable.write_text("#!/bin/sh\nprintf '\\377output'\nexit 7\n")
                executable.chmod(0o755)
            with patch.dict(os.environ, {"PATH": f"{temp}:{os.environ['PATH']}"}):
                for wrapper in (docker.docker, restic.restic):
                    with self.subTest(wrapper=wrapper.__name__):
                        self.assertEqual(
                            wrapper(
                                "test", text=False, check=False, stdout=subprocess.PIPE
                            ),
                            b"\xffoutput",
                        )
                        self.assertIsNone(
                            wrapper("test", check=False, stdout=subprocess.DEVNULL)
                        )
                        with self.assertRaises(subprocess.CalledProcessError):
                            wrapper("test", stdout=subprocess.DEVNULL)


class ScheduledJobTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.calls = self.path / "calls"
        script = self.path / "docker-restic"
        script.write_text(
            "#!/bin/sh\n"
            'printf "%s\\n" "$*" >> "$CALLS"\n'
            'case " $* " in *" $FAIL_COMMAND "*) exit 7;; esac\n'
            "exit 0\n"
        )
        script.chmod(0o755)

    def run_job(self, fail="none"):
        command = (ROOT / "jobs.cron").read_text().split(maxsplit=5)[5]
        self.calls.write_text("")
        return subprocess.run(
            ["sh", "-c", command],
            cwd=self.path,
            env={
                **os.environ,
                "PATH": f"{self.path}:{os.environ['PATH']}",
                "CALLS": str(self.calls),
                "FAIL_COMMAND": fail,
            },
            capture_output=True,
        )

    def test_each_step_runs_only_if_previous_succeeded(self):
        steps = ["backup", "forget", "check"]
        commands = {
            "backup": "exec -p default -s backup /backup",
            "forget": "exec -p default forget",
            "check": "exec -p default check",
        }
        for fail in ("none", *steps):
            with self.subTest(fail=fail):
                result = self.run_job(fail=fail)
                self.assertEqual(result.returncode, 0 if fail == "none" else 7)
                ran = steps[: steps.index(fail) + 1] if fail != "none" else steps
                self.assertEqual(
                    self.calls.read_text().splitlines(),
                    [commands[step] for step in ran],
                )


class ReleaseTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("just"), "just is not installed")
    def test_failed_publish_returns_failure_after_restoring_version(self):
        just = shutil.which("just")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            fake_just = path / "just"
            fake_just.write_text(
                '#!/bin/sh\nprintf "%s\\n" "$1" >> "$CALLS"\n'
                '[ "$1" != docker-publish ]\n'
            )
            fake_just.chmod(0o755)
            calls = path / "calls"
            result = subprocess.run(
                [just, "--justfile", str(ROOT / "justfile"), "publish"],
                env={
                    **os.environ,
                    "PATH": f"{temp}:{os.environ['PATH']}",
                    "CALLS": str(calls),
                },
                capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(
                calls.read_text().splitlines(),
                ["docker-publish", "restore-version", "clean-up"],
            )


if __name__ == "__main__":
    unittest.main()
