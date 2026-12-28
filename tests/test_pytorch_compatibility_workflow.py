"""Regression tests for the pinned PyTorch application compatibility workflow."""

import unittest
from pathlib import Path


class PyTorchApplicationCompatibilityWorkflowTest(unittest.TestCase):
    def test_comfyui_import_smoke_selects_cpu_before_runtime_import(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github/workflows/pytorch-application-compatibility.yml"
        ).read_text(encoding="utf-8")
        cpu_import = "from comfy.cli_args import args"
        cpu_selection = "args.cpu = True"
        import_statement = 'module = importlib.import_module(os.environ["SMOKE_MODULE"])'
        self.assertIn('APPLICATION: ${{ matrix.application }}', workflow)
        self.assertIn(cpu_import, workflow)
        self.assertIn(cpu_selection, workflow)
        self.assertIn(import_statement, workflow)
        self.assertLess(workflow.index(cpu_import), workflow.index(import_statement))
        self.assertLess(workflow.index(cpu_selection), workflow.index(import_statement))


if __name__ == "__main__":
    unittest.main()
