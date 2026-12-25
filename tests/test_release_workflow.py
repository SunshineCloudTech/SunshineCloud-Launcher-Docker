import unittest
from pathlib import Path


REPOSITORY = Path(__file__).resolve().parents[1]
WORKFLOW = REPOSITORY / ".github/workflows/debian-package.yml"


class ReleaseWorkflowIdempotencyTest(unittest.TestCase):
    def test_release_publish_is_gated_by_preparation_output(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("      - name: Prepare release assets and checksums\n        id: prepare", workflow)
        self.assertIn('echo "publish=false" >> "$GITHUB_OUTPUT"', workflow)
        self.assertIn('echo "publish=true" >> "$GITHUB_OUTPUT"', workflow)
        self.assertIn("if: steps.prepare.outputs.publish == 'true'", workflow)

    def test_existing_release_exits_before_release_assets_are_prepared(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        existing_release_check = workflow.index('if gh release view "$tag"')
        first_asset_creation = workflow.index('cp scripts/install-ubuntu.sh')
        release_notes = workflow.index("cat > RELEASE_NOTES.md")
        self.assertLess(existing_release_check, first_asset_creation)
        self.assertLess(first_asset_creation, release_notes)

    def test_stale_release_run_defaults_to_skip(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn('echo "publish=false" >> "$GITHUB_OUTPUT"', workflow)
        stale_check = workflow.index('if [[ "$latest_sha" != "$SOURCE_SHA" ]]')
        stale_exit = workflow.index("exit 0", stale_check)
        enable_publish = workflow.index('echo "publish=true" >> "$GITHUB_OUTPUT"')
        self.assertLess(stale_check, stale_exit)
        self.assertLess(stale_exit, enable_publish)


if __name__ == "__main__":
    unittest.main()
