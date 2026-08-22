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


class SystemToolsTests(unittest.TestCase):
    @patch("tools.run_command")
    def test_absolute_volume_is_bounded(self, run_command):
        self.assertIn("35", tools.set_volume({"level": 35}))
        run_command.assert_called_once_with(
            ("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "35%")
        )
        with self.assertRaises(ValueError):
            tools.set_volume({"level": 101})

    @patch("tools.run_command")
    def test_relative_volume_uses_signed_wpctl_value(self, run_command):
        tools.set_volume({"change": -5})
        run_command.assert_called_once_with(
            ("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-")
        )

    @patch("tools.run_command")
    def test_media_action_uses_allowlist(self, run_command):
        tools.media_control({"action": "pausar"})
        run_command.assert_called_once_with(("playerctl", "pause"))
        with self.assertRaises(ValueError):
            tools.media_control({"action": "$(shutdown)"})

    @patch("tools.shutil.disk_usage", return_value=(100, 40, 60))
    @patch("tools.read_memory_percent", return_value=25)
    @patch("tools.read_cpu_percent", return_value=12)
    @patch("tools.read_volume_percent", return_value=35)
    def test_system_status_is_short(self, volume, cpu, memory, disk):
        result = tools.system_status({})
        self.assertIn("CPU 12%", result)
        self.assertIn("RAM 25%", result)
        self.assertIn("Disco 60% libre", result)

    @patch("tools.run_command")
    def test_volume_requires_one_bounded_mode(self, run_command):
        for parameters in ({}, {"level": 5, "change": 1}, {"change": -101}):
            with self.subTest(parameters=parameters):
                with self.assertRaises(ValueError):
                    tools.set_volume(parameters)
        run_command.assert_not_called()

    @patch("tools.run_command")
    def test_volume_rejects_boolean_values(self, run_command):
        for parameters in ({"level": True}, {"change": False}):
            with self.subTest(parameters=parameters):
                with self.assertRaises(ValueError):
                    tools.set_volume(parameters)
        run_command.assert_not_called()

    @patch("tools.run_command")
    def test_volume_rejects_float_values(self, run_command):
        for parameters in ({"level": 35.9}, {"change": -5.5}):
            with self.subTest(parameters=parameters):
                with self.assertRaises(ValueError):
                    tools.set_volume(parameters)
        run_command.assert_not_called()
