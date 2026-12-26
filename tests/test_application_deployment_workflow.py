"""Regression guard for duplicate application deployment workflow jobs."""

import re
import unittest
from pathlib import Path


class ApplicationDeploymentWorkflowStructureTest(unittest.TestCase):
    def test_application_jobs_are_unique_and_complete(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github/workflows/application-deployment.yml"
        ).read_text(encoding="utf-8")
        jobs_section = workflow.split("\njobs:\n", 1)[1]
        job_keys = re.findall(r"^  ([a-z][a-z0-9_-]*):$", jobs_section, re.MULTILINE)
        self.assertEqual(
            job_keys,
            [
                "application-deployment",
                "comfyui-deployment",
                "forge-deployment",
                "gpu-runtime",
            ],
        )
        self.assertEqual(len(job_keys), len(set(job_keys)))


if __name__ == "__main__":
    unittest.main()
