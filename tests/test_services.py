import configparser
import os
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

from sunshinecloud.errors import SunshineCloudError
from sunshinecloud.manifest import load_manifest
from sunshinecloud.services import supervisor


class SupervisorTest(unittest.TestCase):
    def _patch_paths(self, root, stack):
        main_config = root / "etc" / "supervisor" / "supervisord.conf"
        main_config.parent.mkdir(parents=True)
        main_config.write_text(
            "[unix_http_server]\n"
            "file=/run/supervisor.sock\n"
            "chmod=0700\n"
            "[supervisord]\n"
            "pidfile=/run/supervisord.pid\n"
            "logfile=/var/log/supervisor/supervisord.log\n"
            "childlogdir=/var/log/supervisor\n"
            "[supervisorctl]\n"
            "serverurl=unix:///run/supervisor.sock\n"
            "[include]\n"
            "files=conf.d/*.conf\n",
            encoding="utf-8",
        )
        supervisorctl = root / "bin" / "supervisorctl"
        supervisord = root / "bin" / "supervisord"
        supervisorctl.parent.mkdir()
        supervisorctl.touch()
        supervisord.touch()
        for name, value in (
            ("MAIN_CONFIG", main_config),
            ("SUPERVISORCTL", str(supervisorctl)),
            ("SUPERVISORD", str(supervisord)),
            ("CONFIG_DIR", main_config.parent / "conf.d"),
            ("LOG_DIR", root / "var" / "log" / "sunshinecloud"),
        ):
            stack.enter_context(patch.object(supervisor, name, value))
        stack.enter_context(patch.object(supervisor.os, "geteuid", return_value=0))
        stack.enter_context(patch.object(supervisor.os, "chown"))
        stack.enter_context(patch.object(supervisor.os, "chmod"))
        group = stack.enter_context(patch.object(supervisor.grp, "getgrnam"))
        group.return_value.gr_gid = 2000
        return main_config, supervisorctl, supervisord

    @staticmethod
    def _result(command, returncode=0, stdout="", stderr=""):
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    def test_detects_openrc_pid_one(self):
        with ExitStack() as stack:
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.Path.read_text",
                return_value="openrc-init\n",
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.Path.resolve",
                return_value=Path("/sbin/openrc-init"),
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.Path.exists", return_value=True
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.shutil.which", return_value="/sbin/rc-service"
            ))
            self.assertEqual(supervisor._detect_service_manager(), "openrc")

    def test_detects_sysvinit_only_with_init_pid_one_and_script(self):
        with ExitStack() as stack:
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.Path.read_text",
                return_value="init\n",
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.Path.resolve",
                return_value=Path("/lib/sysvinit/init"),
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.Path.is_file", return_value=True
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.shutil.which", return_value="/usr/sbin/service"
            ))
            self.assertEqual(supervisor._detect_service_manager(), "sysvinit")

    def test_does_not_detect_sysvinit_from_service_wrapper_alone(self):
        with ExitStack() as stack:
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.Path.read_text",
                return_value="bash\n",
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.Path.resolve",
                return_value=Path("/usr/bin/bash"),
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.shutil.which", return_value="/usr/sbin/service"
            ))
            self.assertIsNone(supervisor._detect_service_manager())

    def test_does_not_start_supervisor_without_supported_init(self):
        with patch(
            "sunshinecloud.services.supervisor._detect_service_manager",
            return_value=None,
        ), patch("sunshinecloud.services.supervisor._execute") as execute:
            self.assertFalse(supervisor._start_supervisor_service())
            execute.assert_not_called()

    def test_starts_supervisor_with_openrc(self):
        with ExitStack() as stack:
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor._detect_service_manager",
                return_value="openrc",
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.shutil.which",
                return_value="/sbin/rc-service",
            ))
            execute = stack.enter_context(patch(
                "sunshinecloud.services.supervisor._execute"
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor._run",
                return_value=self._result(["supervisorctl", "pid"], stdout="7121\n"),
            ))
            self.assertTrue(supervisor._start_supervisor_service())
        execute.assert_called_once_with(["/sbin/rc-service", "supervisor", "start"])

    def test_starts_supervisor_with_sysvinit(self):
        with ExitStack() as stack:
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor._detect_service_manager",
                return_value="sysvinit",
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor.shutil.which",
                return_value="/usr/sbin/service",
            ))
            execute = stack.enter_context(patch(
                "sunshinecloud.services.supervisor._execute"
            ))
            stack.enter_context(patch(
                "sunshinecloud.services.supervisor._run",
                return_value=self._result(["supervisorctl", "pid"], stdout="7121\n"),
            ))
            self.assertTrue(supervisor._start_supervisor_service())
        execute.assert_called_once_with(["/usr/sbin/service", "supervisor", "start"])


    def test_wait_for_running_healthcheck_waits_for_supervisor_startsecs(self):
        program = "sunshinecloud-forge"
        statuses = iter(
            (
                f"{program} STARTING",
                f"{program} RUNNING pid 8123, uptime 0:00:30",
            )
        )
        healthcheck = Mock(return_value=True)
        with (
            patch.object(supervisor, "control", side_effect=lambda *_args: next(statuses)) as control_mock,
            patch.object(supervisor.time, "sleep") as sleep_mock,
        ):
            self.assertTrue(
                supervisor.wait_for_running_healthcheck(
                    program, "forge", healthcheck, timeout=5, interval=1
                )
            )
        self.assertEqual(control_mock.call_count, 2)
        healthcheck.assert_called_once_with()
        sleep_mock.assert_called_once_with(1)

    def test_wait_for_running_healthcheck_waits_for_http_after_supervisor_running(self):
        program = "sunshinecloud-comfyui"
        healthcheck = Mock(side_effect=(False, True))
        with (
            patch.object(supervisor, "control", return_value=f"{program} RUNNING pid 8123") as control_mock,
            patch.object(supervisor.time, "sleep"),
        ):
            self.assertTrue(
                supervisor.wait_for_running_healthcheck(
                    program, "comfyui", healthcheck, timeout=5, interval=1
                )
            )
        self.assertEqual(control_mock.call_count, 2)
        self.assertEqual(healthcheck.call_count, 2)

    def test_wait_for_running_healthcheck_fails_when_supervisor_stops(self):
        program = "sunshinecloud-automatic1111"
        healthcheck = Mock(return_value=True)
        with (
            patch.object(supervisor, "control", return_value=f"{program} STOPPED Not started"),
            patch.object(supervisor.time, "sleep") as sleep_mock,
        ):
            self.assertFalse(
                supervisor.wait_for_running_healthcheck(
                    program, "automatic1111", healthcheck, timeout=5, interval=1
                )
            )
        healthcheck.assert_not_called()
        sleep_mock.assert_not_called()

    def test_explicit_stopped_status_exit_three_is_accepted(self):
        program = "sunshinecloud-automatic1111"
        command = [supervisor.SUPERVISORCTL, "status", program]
        outputs = (
            f"{program}      STOPPED   Dec 23 11:47 AM\n",
            f"{program}\tSTOPPED\tNot started\n",
        )
        for stdout in outputs:
            with self.subTest(stdout=stdout):
                result = self._result(command, 3, stdout=stdout)
                with patch("sunshinecloud.services.supervisor._run", return_value=result):
                    output = supervisor._execute(command, stopped_program=program)
                self.assertIn("STOPPED", output)

    def test_stopped_status_does_not_mask_missing_program_or_rpc_errors(self):
        command = [supervisor.SUPERVISORCTL, "status", "sunshinecloud-automatic1111"]
        invalid_results = (
            self._result(command, 3, stderr="ERROR (no such process)"),
            self._result(command, 3, stdout="unrelated-program STOPPED Not started\n"),
            self._result(command, 3, stdout="sunshinecloud-automatic1111 STOPPED\n",
                         stderr="permission denied"),
            self._result(command, 1, stdout="sunshinecloud-automatic1111 STOPPED\n"),
            self._result(command, 3, stdout=""),
        )
        for result in invalid_results:
            with self.subTest(result=result):
                with patch("sunshinecloud.services.supervisor._run", return_value=result):
                    with self.assertRaises(SunshineCloudError):
                        supervisor._execute(
                            command, stopped_program="sunshinecloud-automatic1111"
                        )

    def test_lifecycle_config_generation_is_deferred_for_unprivileged_users(self):
        manifest = load_manifest("automatic1111")
        with (
            patch("sunshinecloud.services.supervisor.os.geteuid", return_value=1001),
            patch.object(supervisor, "generate_config") as generate,
        ):
            self.assertIsNone(supervisor.generate_config_for_lifecycle(manifest, autostart=False))
        generate.assert_not_called()

    def test_lifecycle_config_generation_runs_in_privileged_helper(self):
        manifest = load_manifest("automatic1111")
        expected = Path("/etc/supervisor/conf.d/sunshinecloud-automatic1111.conf")
        with (
            patch("sunshinecloud.services.supervisor.os.geteuid", return_value=0),
            patch.object(supervisor, "generate_config", return_value=expected) as generate,
        ):
            result = supervisor.generate_config_for_lifecycle(manifest, autostart=True)
        self.assertEqual(result, expected)
        generate.assert_called_once_with(manifest, allow_inactive=False, autostart=True)

    def test_config_has_non_root_user_and_process_group_cleanup(self):
        manifest = load_manifest("automatic1111")
        rendered = supervisor.render_config(manifest)
        self.assertIn("user=sdwebui", rendered)
        self.assertIn("stopasgroup=true", rendered)
        self.assertIn("killasgroup=true", rendered)
        self.assertIn("stdout_logfile_maxbytes=50MB", rendered)
        self.assertIn("stdout_logfile_backups=5", rendered)
        self.assertIn('environment=HOME="/var/lib/sunshinecloud/automatic1111"', rendered)
        self.assertIn('XDG_CACHE_HOME="/var/lib/sunshinecloud/automatic1111/.cache"', rendered)
        self.assertNotIn("user=root", rendered)

    def test_render_config_can_disable_autostart_for_deferred_cuda_service(self):
        manifest = load_manifest("comfyui")
        rendered = supervisor.render_config(manifest, autostart=False)
        self.assertIn("autostart=false", rendered)

    def test_running_supervisor_rereads_and_updates_only_sunshinecloud_group(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = []

            def run(command, **_kwargs):
                calls.append(command)
                if command[-1] == "pid":
                    return self._result(command, stdout="7121\n")
                if command[-1] == "reread":
                    return self._result(
                        command,
                        stdout=(
                            "sunshinecloud-automatic1111: available\n"
                            "unrelated-program: changed\n"
                        ),
                    )
                if command[-2:] == ["update", "sunshinecloud-automatic1111"]:
                    return self._result(command, stdout="sunshinecloud-automatic1111: added process group")
                if command[-2:] == ["status", "sunshinecloud-automatic1111"]:
                    return self._result(command, stdout="sunshinecloud-automatic1111 RUNNING pid 8123")
                raise AssertionError(f"unexpected Supervisor command: {command}")

            with ExitStack() as stack:
                main_config, supervisorctl, _ = self._patch_paths(root, stack)
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor.subprocess.run", side_effect=run
                ))
                path = supervisor.generate_config(load_manifest("automatic1111"))
            self.assertTrue(path.is_file())
            self.assertIn("sunshinecloud-automatic1111", path.read_text())
            self.assertIn(
                [str(supervisorctl), "-c", str(main_config),
                 "update", "sunshinecloud-automatic1111"],
                calls,
            )
            self.assertFalse(any(call[-2:] == ["update", "all"] for call in calls))
            self.assertFalse(any("supervisord" in call[0] for call in calls))
            self.assertFalse(any(call[-2:] == ["update", "unrelated-program"] for call in calls))

    def test_no_supervisor_changes_is_success_if_program_is_already_loaded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def run(command, **_kwargs):
                if command[-1] == "pid":
                    return self._result(command, stdout="7121\n")
                if command[-1] == "reread":
                    return self._result(command, stdout="No config updates to processes\n")
                if command[-2:] == ["status", "sunshinecloud-automatic1111"]:
                    return self._result(command, stdout="sunshinecloud-automatic1111 STOPPED Not started")
                raise AssertionError(f"unexpected Supervisor command: {command}")

            with ExitStack() as stack:
                self._patch_paths(root, stack)
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor.subprocess.run", side_effect=run
                ))
                supervisor.reload_supervisor("sunshinecloud-automatic1111")

    def test_no_supervisor_changes_does_not_hide_a_missing_program(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def run(command, **_kwargs):
                if command[-1] == "pid":
                    return self._result(command, stdout="7121\n")
                if command[-1] == "reread":
                    return self._result(command, stdout="No config updates to processes\n")
                if command[-2:] == ["status", "sunshinecloud-automatic1111"]:
                    return self._result(command, 3, stderr="ERROR (no such process)")
                raise AssertionError(f"unexpected Supervisor command: {command}")

            with ExitStack() as stack:
                self._patch_paths(root, stack)
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor.subprocess.run", side_effect=run
                ))
                with self.assertRaisesRegex(
                    SunshineCloudError,
                    "did not load program sunshinecloud-automatic1111",
                ):
                    supervisor.reload_supervisor("sunshinecloud-automatic1111")

    def test_update_failure_rolls_back_config_and_removes_new_process_group(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rereads = iter((
                "sunshinecloud-automatic1111: available\n",
                "sunshinecloud-automatic1111: disappeared\n",
            ))
            updates = 0

            def run(command, **_kwargs):
                nonlocal updates
                if command[-1] == "pid":
                    return self._result(command, stdout="7121\n")
                if command[-1] == "reread":
                    return self._result(command, stdout=next(rereads))
                if command[-2:] == ["update", "sunshinecloud-automatic1111"]:
                    updates += 1
                    if updates == 1:
                        return self._result(command, 1, stderr="injected update failure")
                    return self._result(command)
                if command[-2:] == ["status", "sunshinecloud-automatic1111"]:
                    return self._result(command, 3, stderr="ERROR (no such process)")
                raise AssertionError(f"unexpected Supervisor command: {command}")

            with ExitStack() as stack:
                self._patch_paths(root, stack)
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor.subprocess.run", side_effect=run
                ))
                with self.assertRaisesRegex(
                    SunshineCloudError,
                    "injected update failure",
                ):
                    supervisor.generate_config(load_manifest("automatic1111"))
                path = supervisor.CONFIG_DIR / "sunshinecloud-automatic1111.conf"
                self.assertFalse(path.exists())
                self.assertEqual(updates, 2)

    def test_running_supervisor_rpc_permission_failure_is_not_misclassified_as_stopped(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def run(command, **_kwargs):
                if command[-1] == "pid":
                    return self._result(command, 1, stderr="Permission denied")
                raise AssertionError(f"unexpected Supervisor command: {command}")

            with ExitStack() as stack:
                main_config, _, _ = self._patch_paths(root, stack)
                pidfile = root / "running.pid"
                pidfile.write_text(f"{os.getpid()}\n", encoding="ascii")
                text = main_config.read_text(encoding="utf-8")
                main_config.write_text(
                    text.replace("/run/supervisord.pid", str(pidfile)),
                    encoding="utf-8",
                )
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor.subprocess.run", side_effect=run
                ))
                with self.assertRaisesRegex(
                    SunshineCloudError,
                    "RPC interface is unavailable.*Permission denied",
                ):
                    supervisor.validate_config()

    def test_reread_failure_keeps_exit_code_and_stderr_and_rolls_back_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rereads = iter((
                self._result(
                    ["supervisorctl", "reread"],
                    7,
                    stderr="SyntaxError: invalid program definition",
                ),
                self._result(
                    ["supervisorctl", "reread"],
                    stdout="No config updates to processes\n",
                ),
            ))

            def run(command, **_kwargs):
                if command[-1] == "pid":
                    return self._result(command, stdout="7121\n")
                if command[-1] == "reread":
                    result = next(rereads)
                    return subprocess.CompletedProcess(
                        command, result.returncode, result.stdout, result.stderr
                    )
                if command[-2:] == ["status", "sunshinecloud-automatic1111"]:
                    return self._result(command, 3, stderr="ERROR (no such process)")
                raise AssertionError(f"unexpected Supervisor command: {command}")

            with ExitStack() as stack:
                self._patch_paths(root, stack)
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor.subprocess.run", side_effect=run
                ))
                with self.assertRaises(SunshineCloudError) as raised:
                    supervisor.generate_config(load_manifest("automatic1111"))
            message = str(raised.exception)
            self.assertIn("exit code 7", message)
            self.assertIn("SyntaxError: invalid program definition", message)
            self.assertFalse(
                (root / "etc/supervisor/conf.d/sunshinecloud-automatic1111.conf").exists()
            )

    def test_stopped_supervisor_uses_isolated_temporary_paths_and_cleans_them(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            commands = []
            validated_config = []

            def run(command, **_kwargs):
                commands.append(command)
                if command[-1] == "pid":
                    return self._result(command, 1, stderr="Connection refused")
                if command[0] == supervisor.SUPERVISORD:
                    config = Path(command[-1])
                    parser = configparser.RawConfigParser()
                    parser.read(config)
                    validated_config.append(config)
                    self.assertNotEqual(
                        parser.get("unix_http_server", "file"), "/run/supervisor.sock"
                    )
                    self.assertNotEqual(
                        parser.get("supervisord", "pidfile"), "/run/supervisord.pid"
                    )
                    self.assertNotEqual(
                        parser.get("supervisord", "logfile"),
                        "/var/log/supervisor/supervisord.log",
                    )
                    self.assertNotEqual(
                        parser.get("supervisord", "childlogdir"),
                        "/var/log/supervisor",
                    )
                    self.assertEqual(
                        parser.get("include", "files"),
                        str(supervisor.MAIN_CONFIG.parent / "conf.d" / "*.conf"),
                    )
                    self.assertEqual(command[1], "-t")
                    return self._result(command)
                raise AssertionError(f"unexpected Supervisor command: {command}")

            with ExitStack() as stack:
                self._patch_paths(root, stack)
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor._supervisor_process_is_alive",
                    return_value=False,
                ))
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor.subprocess.run", side_effect=run
                ))
                supervisor.validate_config()
            self.assertEqual(len(validated_config), 1)
            self.assertFalse(validated_config[0].exists())
            self.assertEqual(len(commands), 2)

    def test_non_root_cannot_manage_supervisor_socket_directly(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = []

            def run(command, **_kwargs):
                calls.append(command)
                return self._result(command, stdout="7121\n")

            with ExitStack() as stack:
                self._patch_paths(root, stack)
                stack.enter_context(patch.object(supervisor.os, "geteuid", return_value=1000))
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor.subprocess.run", side_effect=run
                ))
                with self.assertRaisesRegex(SunshineCloudError, "requires root"):
                    supervisor.reload_supervisor("sunshinecloud-automatic1111")
            self.assertEqual(calls, [])



    def test_generate_config_can_validate_and_write_when_supervisor_is_inactive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with ExitStack() as stack:
                self._patch_paths(root, stack)
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor._run",
                    return_value=self._result(["supervisorctl", "pid"], 1, stderr="connection refused"),
                ))
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor._supervisor_process_is_alive",
                    return_value=False,
                ))
                stack.enter_context(patch("sunshinecloud.services.supervisor._validate_isolated"))
                path = supervisor.generate_config(load_manifest("automatic1111"), allow_inactive=True)
            self.assertTrue(path.is_file())


    def test_no_supervisor_changes_accepts_stopped_program_exit_three(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def run(command, **_kwargs):
                if command[-1] == "pid":
                    return self._result(command, stdout="7121\n")
                if command[-1] == "reread":
                    return self._result(command, stdout="No config updates to processes\n")
                if command[-2:] == ["status", "sunshinecloud-automatic1111"]:
                    return self._result(
                        command, 3,
                        stdout="sunshinecloud-automatic1111 STOPPED Not started\n",
                    )
                raise AssertionError(f"unexpected Supervisor command: {command}")
            with ExitStack() as stack:
                self._patch_paths(root, stack)
                stack.enter_context(patch(
                    "sunshinecloud.services.supervisor.subprocess.run", side_effect=run
                ))
                supervisor.reload_supervisor("sunshinecloud-automatic1111")

if __name__ == "__main__":
    unittest.main()
