import unittest
from unittest.mock import patch

from sunshinecloud import runtime


class RuntimeTest(unittest.TestCase):
    @patch("sunshinecloud.runtime.run")
    def test_pytorch_backend_rejects_unknown_backend(self, run_mock):
        with self.assertRaisesRegex(RuntimeError, "unsupported compute backend"):
            runtime.install_pytorch("/tmp/missing", "rocm")
        run_mock.assert_not_called()

    @patch("sunshinecloud.runtime.run")
    def test_pytorch_cpu_index(self, run_mock):
        runtime.install_pytorch("/tmp/missing", "cpu")
        command = run_mock.call_args.args[0]
        self.assertIn("https://download.pytorch.org/whl/cpu", command)


if __name__ == "__main__":
    unittest.main()
