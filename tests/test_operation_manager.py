import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sunshinecloud.operation_manager import OperationManager


class OperationManagerTests(unittest.TestCase):
    def test_orders_lock_precondition_record_execution_postcondition_and_unlock(self):
        events = []

        @contextmanager
        def lock(application):
            events.append(("lock", application))
            try:
                yield
            finally:
                events.append(("unlock", application))

        @contextmanager
        def record(application, operation, backend, argv):
            events.append(("record-start", application, operation, backend, argv))
            try:
                yield "/tmp/op.log"
            except Exception:
                events.append(("record-failed",))
                raise
            else:
                events.append(("record-finished",))

        manager = OperationManager(record, lock)
        with manager.run(
            "demo", "install", "cpu", ["install", "demo"],
            precondition=lambda: events.append(("precondition",)),
            postcondition=lambda: events.append(("postcondition",)),
        ) as path:
            self.assertEqual(path, "/tmp/op.log")
            events.append(("execute",))

        self.assertEqual(events, [
            ("lock", "demo"),
            ("precondition",),
            ("record-start", "demo", "install", "cpu", ["install", "demo"]),
            ("execute",),
            ("postcondition",),
            ("record-finished",),
            ("unlock", "demo"),
        ])

    def test_precondition_failure_does_not_create_operation_record(self):
        events = []

        @contextmanager
        def lock(application):
            events.append("lock")
            try:
                yield
            finally:
                events.append("unlock")

        @contextmanager
        def record(*_args):
            events.append("record")
            yield None

        manager = OperationManager(record, lock)
        with self.assertRaisesRegex(RuntimeError, "precondition"):
            with manager.run(
                "demo", "start", None, ["start", "demo"],
                precondition=lambda: (_ for _ in ()).throw(RuntimeError("precondition")),
            ):
                pass
        self.assertEqual(events, ["lock", "unlock"])

    def test_postcondition_failure_is_captured_by_operation_record(self):
        events = []

        @contextmanager
        def record(*_args):
            try:
                yield None
            except Exception:
                events.append("failed")
                raise

        manager = OperationManager(record, lambda _app: _null_lock())
        with self.assertRaisesRegex(RuntimeError, "postcondition"):
            with manager.run(
                "demo", "start", None, ["start", "demo"],
                postcondition=lambda: (_ for _ in ()).throw(RuntimeError("postcondition")),
            ):
                pass
        self.assertEqual(events, ["failed"])

    def test_same_application_lock_is_reentrant_without_a_second_flock(self):
        from sunshinecloud import locks

        with tempfile.TemporaryDirectory() as directory:
            lock_dir = Path(directory)
            lock_dir.chmod(0o3770)
            original_stat = Path.stat

            def safe_directory_stat(path, *args, **kwargs):
                result = original_stat(path, *args, **kwargs)
                if path == lock_dir:
                    return SimpleNamespace(st_uid=0, st_gid=os.getgid(), st_mode=result.st_mode)
                return result

            with patch.object(locks, "LOCK_DIR", lock_dir), patch(
                "sunshinecloud.locks.grp.getgrnam",
                return_value=SimpleNamespace(gr_gid=os.getgid()),
            ), patch.object(Path, "stat", autospec=True, side_effect=safe_directory_stat):
                with locks.application_lock("demo"):
                    with locks.application_lock("demo"):
                        self.assertTrue((lock_dir / "demo.lock").is_file())

    def test_application_lock_requires_preprovisioned_data_directory(self):
        from sunshinecloud import locks

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(locks, "LOCK_DIR", Path(directory) / "missing"):
                with self.assertRaisesRegex(RuntimeError, "missing application lock directory"):
                    with locks.application_lock("demo"):
                        pass

    def test_rejects_invalid_requests_before_locking(self):
        manager = OperationManager()
        with self.assertRaisesRegex(ValueError, "application"):
            with manager.run("", "start", None, ["start"]):
                pass
        with self.assertRaisesRegex(ValueError, "argv"):
            with manager.run("demo", "start", None, []):
                pass


@contextmanager
def _null_lock():
    yield


if __name__ == "__main__":
    unittest.main()
