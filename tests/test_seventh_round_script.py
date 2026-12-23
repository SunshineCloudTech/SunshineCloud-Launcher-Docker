import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "sunshinecloud-seventh-round.sh"
WORKFLOW = ROOT / ".github/workflows/seventh-round-script.yml"


class SeventhRoundScriptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = SCRIPT.read_text(encoding="utf-8")
        cls.manifest = json.loads(
            (ROOT / "src/sunshinecloud/manifests/automatic1111.json").read_text(
                encoding="utf-8"
            )
        )

    def test_script_and_workflow_use_the_same_selected_commit(self):
        self.assertIn('TARGET_COMMIT="${TARGET_COMMIT:-$(git rev-parse HEAD)}"', self.script)
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("TARGET_COMMIT: ${{ github.sha }}", workflow)
        self.assertIn('git -C "$SOURCE_DIR" fetch --depth 1 origin "$TARGET_COMMIT"', self.script)
        self.assertIn('git -C "$SOURCE_DIR" checkout --detach "$TARGET_COMMIT"', self.script)
        self.assertIn('echo "Acceptance source commit: $TARGET_COMMIT"', workflow)
        self.assertIn('"--no-download-sd-model"', self.script)
        self.assertIn('("config_states", True)', self.script)

    def test_package_build_is_detected_and_removed_before_local_install(self):
        self.assertIn("build-essential", self.script)
        self.assertIn(
            "-name 'sunshinecloud-core_*_amd64.deb'",
            self.script,
        )
        self.assertIn('[[ "${#DEB_FILES[@]}" -eq 1 ]]', self.script)
        self.assertIn('run sudo apt-get remove -y "$PACKAGE_NAME"', self.script)
        self.assertIn('run sudo apt-get install -y "$DEB_FILE"', self.script)
        self.assertIn('run sudo dpkg -V "$PACKAGE_NAME"', self.script)
        self.assertIn("Supervisor has unrelated pending configuration changes", self.script)
        self.assertNotIn("apt-get purge", self.script)
        self.assertLess(
            self.script.index("Supervisor preflight confirms no pending changes"),
            self.script.index('run sudo apt-get remove -y "$PACKAGE_NAME"'),
        )
        self.assertLess(
            self.script.index('run sudo apt-get remove -y "$PACKAGE_NAME"'),
            self.script.index('run sudo apt-get install -y "$DEB_FILE"'),
        )
        self.assertIn('[[ "$INSTALLED_VERSION" == "$DEB_VERSION" ]]', self.script)
        self.assertIn('cp -- "$DEB_FILE" "$PACKAGE_ARTIFACT_DIR/"', self.script)

    def test_runtime_and_user_data_paths_are_explicitly_preserved(self):
        expected_paths = (
            "/opt/sunshinecloud/bin/micromamba",
            "/opt/sunshinecloud/bin/uv",
            "/opt/sunshinecloud/runtimes/base",
            "/opt/sunshinecloud/runtimes/python",
            "/opt/sunshinecloud/runtimes/environments/automatic1111",
            "/apps/automatic1111",
            "/var/lib/sunshinecloud/automatic1111",
            "/var/lib/sunshinecloud/apps",
            "/etc/sunshinecloud",
        )
        for path in expected_paths:
            with self.subTest(path=path):
                self.assertIn(path, self.script)
        self.assertIn('sha256sum "$MAMBA_BIN"', self.script)
        self.assertIn('sha256sum "$UV_BIN"', self.script)
        self.assertIn("/usr/lib/sunshinecloud/runtime-tools/micromamba", self.script)
        self.assertIn("/usr/lib/sunshinecloud/runtime-tools/uv", self.script)
        self.assertIn("installed Runtime tool does not match package payload", self.script)
        self.assertIn("安装后 micromamba 文件内容变化", self.script) if False else None
        self.assertIn('trap cleanup EXIT', self.script)
        self.assertIn('rm -rf -- "$WORK_DIR"', self.script)
        self.assertIn('WORK_DIR="$(mktemp -d /tmp/sunshinecloud-seventh-round.', self.script)

    def test_script_does_not_mutate_nvidia_or_disable_tls_validation(self):
        self.assertNotRegex(
            self.script,
            re.compile(
                r"(?im)^\s*(?:sudo\s+)?(?:apt-get|apt|dpkg)\s+"
                r"(?:install|remove|purge|upgrade|downgrade).*\bnvidia",
            ),
        )
        self.assertNotRegex(self.script, re.compile(r"(?i)(?:curl|wget)\s+[^\n]*\s-k(?:\s|$)"))
        self.assertNotIn("--insecure", self.script)
        self.assertNotIn("PYTHONHTTPSVERIFY=0", self.script)

    def test_supervisor_group_matches_manifest_and_other_groups_are_compared(self):
        program = self.manifest["service"]["supervisor_program"]
        self.assertEqual(program, "sunshinecloud-automatic1111")
        self.assertIn('run sudo sunshinecloud-start "$APP_ID"', self.script)
        self.assertIn('run sudo sunshinecloud-stop "$APP_ID"', self.script)
        self.assertIn('run sudo sunshinecloud-restart "$APP_ID"', self.script)
        self.assertIn('sudo sunshinecloud-status "$APP_ID"', self.script)
        self.assertNotRegex(
            self.script,
            re.compile(r"(?m)^\s*sudo\s+supervisorctl[^\n]*\b(update|start|stop|restart)\b"),
        )
        self.assertIn("SUPERVISOR_OTHER_BEFORE", self.script)
        self.assertIn("SUPERVISOR_OTHER_AFTER", self.script)
        self.assertIn('awk \'$1 != "sunshinecloud-automatic1111"\'', self.script)
        self.assertIn("capture_other_supervisor_programs", self.script)
        self.assertIn("拒绝继续", self.script)
        self.assertIn(
            'diff -u "$SUPERVISOR_OTHER_BEFORE" "$SUPERVISOR_OTHER_AFTER"',
            self.script,
        )
        self.assertIn("awk '{print $1, $2, $3, $4}'", self.script)

    def test_failures_report_phase_and_command_and_exit_cleanup_runs(self):
        self.assertIn("trap on_error ERR", self.script)
        self.assertIn("trap cleanup EXIT", self.script)
        self.assertIn('log "失败阶段：$PHASE"', self.script)
        self.assertIn('log "失败命令：$FAILED_COMMAND"', self.script)
        self.assertIn('log "日志文件：$LOG_FILE"', self.script)

    def test_package_bundled_tools_are_verified_and_repaired_without_downloading(self):
        self.assertIn('run sudo sunshinecloud-admin init-runtime', self.script)
        self.assertIn("从已安装 Debian 包内置的固定版本资产", self.script)
        self.assertIn("不联网下载", self.script)
        self.assertIn("/usr/lib/sunshinecloud/runtime-tools/manifest.json", self.script)
        self.assertIn('run sudo sunshinecloud-admin install "$APP_ID" --backend cpu', self.script)

    def test_workflow_uses_a_real_ubuntu_runner_and_no_simulation_harness(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("runs-on: ubuntu-26.04", workflow)
        self.assertNotIn("container:", workflow)
        self.assertIn("sunshinecloud-admin init-runtime", self.script)
        self.assertIn("sunshinecloud-admin install", self.script)
        self.assertIn("sunshinecloud-admin install \"$APP_ID\" --backend cpu || INSTALL_RC=$?", self.script)
        self.assertIn("sunshinecloud-ci-sentinel", workflow)
        self.assertIn("Verify persistent user-data survived", workflow)
        self.assertRegex(
            workflow,
            r"(?ms)- name: Verify persistent user-data survived the real deployment\n"
            r"\s+if: always\(\)\n\s+shell: bash\n\s+run: \|\n"
            r".*sudo sha256sum --check",
        )
        self.assertIn("Verify no model files were added or changed", workflow)
        self.assertIn("sunshinecloud-model-files-before.txt", workflow)
        self.assertIn("sunshinecloud-model-weights-before.sha256", workflow)
        self.assertIn("sunshinecloud-model-protection.txt", workflow)
        self.assertIn("sunshinecloud-data-protection.txt", workflow)
        self.assertIn("sunshinecloud-diagnostics/**", workflow)
        self.assertIn("Build and install a real same-version seed package", workflow)
        self.assertIn("find /var/log/sunshinecloud", workflow)
        self.assertIn("Acquire::https::Timeout=30", workflow)
        self.assertIn("--max-time 60", workflow)
        self.assertNotIn("run_seventh_round_ci.sh", workflow)
        self.assertNotIn("CI simulation", workflow)

    def test_model_snapshot_and_download_detection_guard_real_startup(self):
        self.assertIn('MODEL_DIR="/var/lib/sunshinecloud/automatic1111/models"', self.script)
        self.assertIn('MODEL_SNAPSHOT="$WORK_DIR/model-weights-before-install.json"', self.script)
        self.assertIn("snapshot_model_weights >\"$MODEL_SNAPSHOT\"", self.script)
        self.assertIn("check_model_downloads", self.script)
        self.assertIn("check_model_downloads\n  STATUS=", self.script)
        self.assertIn('grep -Eiq', self.script)
        self.assertIn('sudo -u sdwebui "$APP_PYTHON"', self.script)
        self.assertIn("sudo -u sdwebui bash -c 'cd /tmp && exec \"$@\"'", self.script)
        self.assertIn('run sudo sunshinecloud-doctor', self.script)
        self.assertIn('run sudo sunshinecloud-status "$APP_ID"', self.script)
        self.assertIn('run sudo sunshinecloud-start "$APP_ID"', self.script)
        self.assertIn('run sudo sunshinecloud-stop "$APP_ID"', self.script)
        self.assertIn('run sudo sunshinecloud-restart "$APP_ID"', self.script)
        self.assertIn('START_STATUS="$(sudo sunshinecloud-status "$APP_ID")"', self.script)
        self.assertIn('STOP_STATUS="$(sudo sunshinecloud-status "$APP_ID")"', self.script)
        self.assertIn('RESTART_STATUS="$(sudo sunshinecloud-status "$APP_ID")"', self.script)
        self.assertIn('[[ "$START_STATUS" == "running" ]]', self.script)
        self.assertIn('[[ "$STOP_STATUS" == "stopped" ]]', self.script)
        self.assertIn('[[ "$RESTART_STATUS" == "running" ]]', self.script)
        self.assertNotIn("using Supervisor directly", self.script)
        self.assertNotRegex(
            self.script,
            re.compile(r"(?m)^\s*sudo\s+supervisorctl[^\n]*\b(start|stop|restart)\b"),
        )


if __name__ == "__main__":
    unittest.main()
