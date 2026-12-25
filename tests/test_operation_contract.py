import json
import logging
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sunshinecloud import logging as sunshine_logging
from sunshinecloud import runtime


class OperationOutcomeTests(unittest.TestCase):
    def test_success_writes_machine_readable_outcome(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sunshine_logging, "OPERATIONS_DIR", Path(directory)):
                with patch("sunshinecloud.logging.grp.getgrnam", side_effect=KeyError):
                    with sunshine_logging.operation_log("comfyui", "install", None, ["install", "comfyui"]) as log:
                        running = json.loads(log.with_suffix(".json").read_text(encoding="utf-8"))
                        self.assertEqual(running["state"], "running")
                        log.write_text("operation transcript\n", encoding="utf-8")
                outcome_path = log.with_suffix(".json")
                outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
                self.assertEqual(outcome["application"], "comfyui")
                self.assertEqual(outcome["operation"], "install")
                self.assertEqual(outcome["state"], "succeeded")
                self.assertEqual(outcome["schema_version"], 1)
                self.assertEqual(outcome_path.stat().st_mode & 0o777, 0o640)
                self.assertIsNotNone(outcome["finished_at"])
                self.assertGreaterEqual(outcome["duration_seconds"], 0)

    def test_failure_writes_error_type_and_message(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sunshine_logging, "OPERATIONS_DIR", Path(directory)):
                with patch("sunshinecloud.logging.grp.getgrnam", side_effect=KeyError):
                    with self.assertRaisesRegex(RuntimeError, "failure detail"):
                        with sunshine_logging.operation_log("comfyui", "upgrade", None, ["upgrade"]) as log:
                            raise RuntimeError("failure detail --token=supersecret")
                outcome = json.loads(log.with_suffix(".json").read_text(encoding="utf-8"))
                self.assertEqual(outcome["state"], "failed")
                self.assertEqual(outcome["error_type"], "RuntimeError")
                self.assertEqual(outcome["error_message"], "failure detail --token=<redacted>")
                self.assertNotIn("supersecret", log.read_text(encoding="utf-8"))



    def test_log_setup_failure_is_not_recorded_as_running(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sunshine_logging, "OPERATIONS_DIR", Path(directory)):
                with patch("sunshinecloud.logging.grp.getgrnam", side_effect=KeyError):
                    with patch("sunshinecloud.logging.logging.FileHandler", side_effect=OSError("handler failure")):
                        with self.assertRaisesRegex(OSError, "handler failure"):
                            with sunshine_logging.operation_log("comfyui", "install", None, ["install"]):
                                pass
                path = next(Path(directory).glob("*.json"))
                outcome = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(outcome["state"], "failed")
                self.assertEqual(outcome["error_type"], "OSError")

    def test_cancellation_writes_cancelled_outcome(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sunshine_logging, "OPERATIONS_DIR", Path(directory)):
                with patch("sunshinecloud.logging.grp.getgrnam", side_effect=KeyError):
                    with self.assertRaises(KeyboardInterrupt):
                        with sunshine_logging.operation_log("comfyui", "install", None, ["install"]):
                            raise KeyboardInterrupt()
                path = next(Path(directory).glob("*.json"))
                outcome = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(outcome["state"], "cancelled")
                self.assertEqual(outcome["error_type"], "KeyboardInterrupt")

    def test_credentials_are_redacted_in_split_inline_and_bearer_forms(self):
        self.assertEqual(
            sunshine_logging.redact_command(["tool", "--token=secret", "--password", "pw"])[1:],
            ["--token=<redacted>", "--password", "<redacted>"],
        )
        self.assertEqual(
            sunshine_logging.redact_text('Authorization: Bearer abc.def https://u:p@example.test/x "access_token": "topsecret"'),
            'Authorization: Bearer <redacted> https://<redacted>@example.test/x "access_token": "<redacted>"',
        )

        secret_flags = (
            "--access_token", "--refresh_token", "--client_secret",
            "--api_token", "--api_key", "--client-secret", "--access-token",
        )
        for flag in secret_flags:
            with self.subTest(flag=flag):
                self.assertEqual(
                    sunshine_logging.redact_command(["tool", flag, "sensitive-value"]),
                    ["tool", flag, "<redacted>"],
                )
                self.assertEqual(
                    sunshine_logging.redact_command(["tool", f"{flag}=sensitive-value"]),
                    ["tool", f"{flag}=<redacted>"],
                )


class CommandExecutionContractTests(unittest.TestCase):
    def test_stdout_stderr_cwd_env_and_exit_status_are_preserved(self):
        completed = subprocess.CompletedProcess(["tool"], 0, "out", "err")
        environment = {"PATH": "/test"}
        with patch("sunshinecloud.runtime.subprocess.run", return_value=completed) as mocked:
            with self.assertLogs("sunshinecloud.command", level="INFO") as captured:
                result = runtime.run(["tool"], cwd=Path("/tmp"), env=environment, timeout=5)
        self.assertEqual(result.stdout, "out")
        self.assertEqual(result.stderr, "err")
        self.assertEqual(mocked.call_args.kwargs["cwd"], "/tmp")
        self.assertEqual(mocked.call_args.kwargs["env"], environment)
        self.assertEqual(mocked.call_args.kwargs["timeout"], 5)
        self.assertFalse(mocked.call_args.kwargs["check"])
        self.assertIn("environment variable names: PATH", "\\n".join(captured.output))
        self.assertNotIn("/test", "\\n".join(captured.output))

    def test_nonzero_exit_raises_with_both_streams_when_check_enabled(self):
        completed = subprocess.CompletedProcess(["tool"], 7, "stdout detail", "stderr detail")
        with patch("sunshinecloud.runtime.subprocess.run", return_value=completed):
            with self.assertRaisesRegex(Exception, "exit code 7") as error:
                runtime.run(["tool"])
        self.assertIn("stdout detail", str(error.exception))
        self.assertIn("stderr detail", str(error.exception))

    def test_nonzero_exit_can_be_returned_when_check_disabled(self):
        completed = subprocess.CompletedProcess(["tool"], 7, "stdout", "stderr")
        with patch("sunshinecloud.runtime.subprocess.run", return_value=completed):
            result = runtime.run(["tool"], check=False)
        self.assertEqual(result.returncode, 7)

    def test_timeout_is_reported_as_platform_error(self):
        with patch(
            "sunshinecloud.runtime.subprocess.run",
            side_effect=subprocess.TimeoutExpired(["tool"], 2),
        ):
            with self.assertRaisesRegex(Exception, "timed out after 2 seconds"):
                runtime.run(["tool"], timeout=2)

    def test_invalid_command_and_timeout_are_rejected_before_execution(self):
        with self.assertRaises(ValueError):
            runtime.run([])
        with self.assertRaises(ValueError):
            runtime.run(["tool"], timeout=0)


if __name__ == "__main__":
    unittest.main()
