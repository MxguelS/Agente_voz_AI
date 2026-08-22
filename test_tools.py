import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import tools


class ExistingToolsTests(unittest.TestCase):
    def test_output_is_confined_to_generated(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(tools, "GENERATED_DIR", Path(directory)):
                result = tools.save_to_txt({"filename": "nota", "data": "hola"})
                self.assertEqual(Path(directory, "nota.txt").read_text(), "hola\n")
                self.assertIn("nota.txt", result)

    def test_output_rejects_traversal_and_env(self):
        for filename in ("../escape", ".env", "/tmp/escape"):
            with self.subTest(filename=filename):
                with self.assertRaises(ValueError):
                    tools.safe_output_path(filename, ".txt")

    @patch("tools.WEB_SEARCH.invoke", return_value="resultado")
    def test_search_executes_query(self, invoke):
        self.assertEqual(tools.search_web({"query": "Python 3.14"}), "resultado")
        invoke.assert_called_once_with("Python 3.14")


class DesktopFileToolsTests(unittest.TestCase):
    @patch("tools.run_command")
    @patch("tools.APPLICATION_DIRS")
    def test_open_application_uses_desktop_id(self, app_dirs, run_command):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "firefox.desktop").write_text(
                "[Desktop Entry]\nName=Firefox\nExec=firefox %u\n", encoding="utf-8"
            )
            app_dirs.__iter__.return_value = iter([Path(directory)])
            message = tools.open_application({"name": "Firefox"})
        run_command.assert_called_once_with(("gtk-launch", "firefox"))
        self.assertIn("Firefox", message)

    @patch("tools.run_command")
    def test_open_path_rejects_env(self, run_command):
        with self.assertRaises(ValueError):
            tools.open_path({"path": ".env"})
        run_command.assert_not_called()

    def test_find_files_limits_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index in range(15):
                (root / f"informe-{index}.txt").write_text("x")
            with patch.object(tools, "HOME_DIR", root):
                result = tools.find_files({"query": "informe"})
            self.assertLessEqual(len(result.splitlines()), 10)

    def test_find_files_does_not_descend_into_protected_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            protected = root / ".ssh"
            protected.mkdir()
            (protected / "informe-secreto.txt").write_text("x")
            (root / "informe-publico.txt").write_text("x")
            with patch.object(tools, "HOME_DIR", root):
                result = tools.find_files({"query": "informe"})
        self.assertIn("informe-publico.txt", result)
        self.assertNotIn("secreto", result)

    @patch("tools.subprocess.run", side_effect=FileNotFoundError)
    def test_run_command_sanitizes_missing_command_error(self, run):
        with self.assertRaisesRegex(tools.ToolError, "^La funcion no esta disponible en este equipo\\.$"):
            tools.run_command(("missing",))
        run.assert_called_once()

    def test_observer_emits_only_label_and_fixed_states(self):
        observer = Mock()
        tools.set_tool_observer(observer)
        try:
            handler = tools.observe_tool("Abrir aplicacion", lambda parameters: "ok")
            self.assertEqual(handler({"name": "secreto", "path": "/tmp/.env"}), "ok")
        finally:
            tools.set_tool_observer(None)
        self.assertEqual(
            observer.call_args_list,
            [
                (("Abrir aplicacion", "ejecutando"),),
                (("Abrir aplicacion", "completada"),),
            ],
        )

    def test_observer_hides_handler_exception_text(self):
        observer = Mock()
        tools.set_tool_observer(observer)
        try:
            handler = tools.observe_tool(
                "Buscar archivos", lambda parameters: (_ for _ in ()).throw(ValueError("/tmp/.env"))
            )
            with self.assertRaises(ValueError):
                handler({"query": "secreto"})
        finally:
            tools.set_tool_observer(None)
        self.assertEqual(
            observer.call_args_list,
            [
                (("Buscar archivos", "ejecutando"),),
                (("Buscar archivos", "error"),),
            ],
        )
