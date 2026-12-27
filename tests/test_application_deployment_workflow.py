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

    def test_repository_agent_rules_require_official_docs_and_exact_head_audits(self):
        repository = Path(__file__).resolve().parents[1]
        rules = (repository / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("Official documentation before implementation", rules)
        self.assertIn("current exact head", rules)
        self.assertIn("Never merge a PR without explicit user authorization", rules)
        self.assertIn("Hosted CI may prove wheel resolution", rules)
        self.assertIn("compute-capability/hardware policy", rules)
        self.assertIn("official PyTorch as the primary index", rules)
        self.assertIn("Fresh A1111 source is", rules)
        runtime = (repository / "src/sunshinecloud/runtime.py").read_text(encoding="utf-8")
        self.assertIn('"index_url": spec.index_url', runtime)
        self.assertIn('"UV_INDEX": spec.index_url', runtime)
        self.assertIn('"UV_INDEX_STRATEGY": "first-index"', runtime)
        self.assertIn('"UV_DEFAULT_INDEX": default_index_url', runtime)
        self.assertIn('"UV_CONSTRAINT": str(constraints_path)', runtime)
        self.assertIn('f"torch=={spec.torch}+{wheel_channel}', runtime)
        self.assertIn('_PYTORCH_UV_CONSTRAINTS_FILE', runtime)
        self.assertIn("Keep Base intentionally empty:", rules)

    def test_pytorch_family_workflow_checks_compiled_architecture_policy(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github/workflows/pytorch-family-compatibility.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("torch._C._cuda_getArchFlags()", workflow)
        self.assertIn('"sm_50"', workflow)
        self.assertIn('"sm_60"', workflow)
        self.assertIn('"sm_75"', workflow)

    def test_all_three_adapters_cover_the_complete_four_backend_matrix(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github/workflows/application-deployment.yml"
        ).read_text(encoding="utf-8")
        matrices = re.findall(r"^        backend: \[([^\]]+)\]$", workflow, re.MULTILINE)
        self.assertEqual(len(matrices), 3)
        expected = ["cpu", "cuda-12.6", "cuda-12.8", "cuda-13.0"]
        for matrix in matrices:
            with self.subTest(matrix=matrix):
                self.assertEqual([item.strip() for item in matrix.split(",")], expected)
        self.assertIn('"cuda-13.0": "13.0"', workflow)
        self.assertIn('torchaudio.__version__.split("+")[0] == "2.11.0"', workflow)
        self.assertIn("grep -Eq '^use_uv:", workflow)
        self.assertNotIn("micromamba config list --sources", workflow)
        self.assertIn("comm -12", workflow)
        self.assertIn("shares hardlinked files with Micromamba package cache", workflow)
        self.assertIn('assert "sm_50" in compiled_cuda_architectures', workflow)
        self.assertIn('assert "sm_75" in compiled_cuda_architectures', workflow)
        self.assertIn('assert "sm_50" in compiled_architectures', workflow)
        self.assertIn('assert "sm_75" in compiled_architectures', workflow)
        self.assertIn("UV_NO_INDEX=1", workflow)
        self.assertIn('UV_FIND_LINKS="$wheelhouse"', workflow)
        self.assertIn("check_path /app/stable-diffusion-webui directory", workflow)
        self.assertIn("git -C /app/stable-diffusion-webui", workflow)
        self.assertIn("-e /apps/automatic1111", workflow)


if __name__ == "__main__":
    unittest.main()
