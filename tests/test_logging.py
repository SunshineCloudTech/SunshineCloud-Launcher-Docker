import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sunshinecloud import logging as sunshine_logging
from sunshinecloud import runtime


class OperationLoggingTest(unittest.TestCase):
    def test_operation_log_persists_successful_operation_and_command_details(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sunshine_logging, "OPERATIONS_DIR", Path(directory)):
                logger = logging.getLogger("sunshinecloud")
                old_level = logger.level
                logger.setLevel(logging.INFO)
                try:
                    with sunshine_logging.operation_log(
                        "automatic1111", "install", "cuda-12.6",
                        ["install", "automatic1111", "--backend", "cuda-12.6"],
                    ) as path:
                        logging.getLogger("sunshinecloud.command").info(
                            "$ uv pip install torch"
                        )
                        logging.getLogger("sunshinecloud.command").info(
                            "command exit code: 0"
                        )
                    content = path.read_text(encoding="utf-8")
                    self.assertIn("operation=install", content)
                    self.assertIn("backend=cuda-12.6", content)
                    self.assertIn("$ uv pip install torch", content)
                    self.assertIn("operation completed successfully", content)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o640)
                finally:
                    logger.setLevel(old_level)

    def test_operation_log_records_failure_before_propagating(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sunshine_logging, "OPERATIONS_DIR", Path(directory)):
                logger = logging.getLogger("sunshinecloud")
                old_level = logger.level
                logger.setLevel(logging.INFO)
                try:
                    with self.assertRaisesRegex(RuntimeError, "simulated failure"):
                        with sunshine_logging.operation_log(
                            "automatic1111", "install", "cpu", ["install", "automatic1111"]
                        ) as path:
                            raise RuntimeError("simulated failure")
                    content = path.read_text(encoding="utf-8")
                    self.assertIn("operation failed", content)
                    self.assertIn("simulated failure", content)
                finally:
                    logger.setLevel(old_level)

    def test_runtime_run_records_command_output_and_exit_status(self):
        import subprocess

        completed = subprocess.CompletedProcess(
            ["echo", "hello"], 0, "hello from command\\n"
        )
        with patch("sunshinecloud.runtime.subprocess.run", return_value=completed):
            with self.assertLogs("sunshinecloud.command", level="INFO") as captured:
                result = runtime.run(["echo", "hello"])
        self.assertEqual(result.returncode, 0)
        transcript = "\\n".join(captured.output)
        self.assertIn("$ echo hello", transcript)
        self.assertIn("hello from command", transcript)
        self.assertIn("command exit code: 0", transcript)

    def test_redact_command_hides_passwords_and_url_credentials(self):
        result = sunshine_logging.redact_command([
            "tool", "--password", "sensitive",
            "https://user:secret@example.invalid/repo.git",
        ])
        self.assertEqual(result[2], "<redacted>")
        self.assertEqual(result[3], "https://<redacted>@example.invalid/repo.git")

    def test_read_operation_logs_lists_and_reads_latest_transcript(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "automatic1111-install-1.log").write_text("first\nsecond\n", encoding="utf-8")
            (root / "automatic1111-upgrade-2.log").write_text("upgrade\ncomplete\n", encoding="utf-8")
            with patch.object(sunshine_logging, "OPERATIONS_DIR", root):
                listing = sunshine_logging.read_operation_logs(
                    "automatic1111", list_only=True
                )
                self.assertIn("automatic1111-install-1.log", listing)
                self.assertIn("automatic1111-upgrade-2.log", listing)
                latest = sunshine_logging.read_operation_logs("automatic1111", lines=1)
                self.assertIn("complete", latest)


if __name__ == "__main__":
    unittest.main()
