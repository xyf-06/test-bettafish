import sys
import unittest
from pathlib import Path
from unittest import mock


project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from mcp_server import bettafish_mcp, bettafish_mcp_streamable_http


class TestMcpEngineCommandResolution(unittest.TestCase):
    def test_streamable_http_project_root_defaults_to_source_tree_root(self):
        fake_cwd = r"C:\Users\admin"
        expected_root = Path(__file__).resolve().parents[1]

        with mock.patch.object(
            bettafish_mcp_streamable_http,
            "__file__",
            str(expected_root / "mcp_server" / "bettafish_mcp_streamable_http.py"),
        ):
            project_root = bettafish_mcp_streamable_http._default_project_root()

        self.assertEqual(project_root, expected_root)
        self.assertNotEqual(project_root, Path(fake_cwd))

    def test_resolve_engine_command_prefers_bettafish_env_over_active_base_conda_prefix(self):
        target = r"C:\Users\admin\anaconda3\envs\bettafish\python.exe"
        base_python = r"C:\Users\admin\anaconda3\python.exe"

        with mock.patch.dict(
            bettafish_mcp.os.environ,
            {"CONDA_PREFIX": r"C:\Users\admin\anaconda3"},
            clear=True,
        ):
            with mock.patch.object(bettafish_mcp.os.path, "isfile", side_effect=lambda path: path in {target, base_python}):
                with mock.patch.object(bettafish_mcp.shutil, "which", return_value=None):
                    self.assertEqual(bettafish_mcp._resolve_engine_command(), [target])

        with mock.patch.dict(
            bettafish_mcp_streamable_http.os.environ,
            {"CONDA_PREFIX": r"C:\Users\admin\anaconda3"},
            clear=True,
        ):
            with mock.patch("pathlib.Path.is_file", new=lambda path_self: str(path_self) in {target, base_python}):
                with mock.patch.object(bettafish_mcp_streamable_http.shutil, "which", return_value=None):
                    self.assertEqual(bettafish_mcp_streamable_http._resolve_engine_command(), [target])

    def test_resolve_engine_command_prefers_bettafish_env_near_current_anaconda(self):
        target = r"C:\Users\admin\anaconda3\envs\bettafish\python.exe"

        def fake_expanduser(value):
            if value == "~":
                return r"C:\Users\sandbox"
            return value

        with mock.patch.dict(bettafish_mcp.os.environ, {}, clear=True):
            with mock.patch.object(bettafish_mcp.sys, "executable", r"C:\Users\admin\anaconda3\python.exe"):
                with mock.patch.object(bettafish_mcp.os.path, "expanduser", side_effect=fake_expanduser):
                    with mock.patch.object(bettafish_mcp.os.path, "isfile", side_effect=lambda path: path == target):
                        with mock.patch.object(bettafish_mcp.shutil, "which", return_value=None):
                            self.assertEqual(bettafish_mcp._resolve_engine_command(), [target])

        with mock.patch.dict(bettafish_mcp_streamable_http.os.environ, {}, clear=True):
            with mock.patch.object(bettafish_mcp_streamable_http.sys, "executable", r"C:\Users\admin\anaconda3\python.exe"):
                with mock.patch.object(bettafish_mcp_streamable_http.Path, "home", return_value=Path(r"C:\Users\sandbox")):
                    with mock.patch("pathlib.Path.is_file", new=lambda path_self: str(path_self) == target):
                        with mock.patch.object(bettafish_mcp_streamable_http.shutil, "which", return_value=None):
                            self.assertEqual(bettafish_mcp_streamable_http._resolve_engine_command(), [target])

    def test_resolve_engine_command_uses_compatible_conda_run_without_no_capture_output(self):
        conda_exe = r"C:\Users\admin\anaconda3\Scripts\conda.exe"
        expected = [conda_exe, "run", "-n", "bettafish", "python"]

        with mock.patch.object(bettafish_mcp, "_iter_engine_python_candidates", return_value=iter(())):
            with mock.patch.dict(bettafish_mcp.os.environ, {}, clear=True):
                with mock.patch.object(bettafish_mcp.sys, "executable", r"C:\Users\admin\anaconda3\python.exe"):
                    with mock.patch.object(bettafish_mcp.os.path, "isfile", side_effect=lambda path: path == conda_exe):
                        with mock.patch.object(bettafish_mcp.shutil, "which", return_value=None):
                            self.assertEqual(bettafish_mcp._resolve_engine_command(), expected)

        with mock.patch.object(bettafish_mcp_streamable_http, "_iter_engine_python_candidates", return_value=iter(())):
            with mock.patch.dict(bettafish_mcp_streamable_http.os.environ, {}, clear=True):
                with mock.patch.object(bettafish_mcp_streamable_http.sys, "executable", r"C:\Users\admin\anaconda3\python.exe"):
                    with mock.patch("pathlib.Path.is_file", new=lambda path_self: str(path_self) == conda_exe):
                        with mock.patch.object(bettafish_mcp_streamable_http.shutil, "which", return_value=None):
                            self.assertEqual(bettafish_mcp_streamable_http._resolve_engine_command(), expected)


if __name__ == "__main__":
    unittest.main()
