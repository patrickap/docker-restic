import subprocess
import sys
import unittest


class LoggingTests(unittest.TestCase):
    def test_logfmt_without_extra_fields(self):
        result = subprocess.run(
            [sys.executable, "-c", 'from cli.logger import log; log.error("Failed")'],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertRegex(
            result.stderr,
            r'^time=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ level=error msg=Failed\n$',
        )

    def test_logfmt_on_stderr_with_escaped_fields(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                'from cli.logger import log; log.info("Run command", '
                'profile=\'space "name"\', command="first\\nsecond", args=["a", "b"])',
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertRegex(
            result.stderr,
            r'^time=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ level=info '
            r'msg="Run command" profile="space \\"name\\"" '
            r'command=first\\nsecond args="\[\'a\', \'b\'\]"\n$',
        )

    def test_exception_logging_keeps_fields_and_chained_traceback(self):
        script = """
from cli.logger import log
try:
    try:
        raise ValueError("original")
    finally:
        raise RuntimeError("cleanup")
except Exception as error:
    log.exception("Failed", profile="example", error=str(error))
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("profile=example", result.stderr)
        self.assertIn("error=cleanup", result.stderr)
        self.assertIn("exception=", result.stderr)
        self.assertIn("ValueError: original", result.stderr)
        self.assertIn("RuntimeError: cleanup", result.stderr)


if __name__ == "__main__":
    unittest.main()
