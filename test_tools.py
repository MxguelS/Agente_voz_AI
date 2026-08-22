import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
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
    def test_resolve_application_uses_executable_basename(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "discord.desktop").write_text(
                "[Desktop Entry]\nName=Discord\nExec=/usr/bin/discord --start-minimized\n",
                encoding="utf-8",
            )
            with patch.object(tools, "APPLICATION_DIRS", (Path(directory),)):
                self.assertEqual(tools.resolve_application("Discord"), ("discord", "discord"))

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


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        tools.cancel_pending_action()
        tools.set_latest_user_transcript("")

    @patch("tools.resolve_application", return_value=("firefox", "firefox"))
    @patch("tools.run_command")
    def test_close_requires_exact_recent_confirmation(self, run_command, resolve):
        first = tools.close_application({"name": "Firefox"}, now=100)
        self.assertIn("confirmo cerrar Firefox", first)
        run_command.assert_not_called()

        tools.set_latest_user_transcript("confirmo cerrar Firefox")
        tools.confirm_pending_action(now=120)
        run_command.assert_called_once_with(("pkill", "-TERM", "-x", "firefox"))

    @patch("tools.resolve_application", return_value=("firefox", "firefox"))
    @patch("tools.run_command")
    def test_wrong_voice_phrase_does_not_close_or_clear_pending(self, run_command, resolve):
        tools.close_application({"name": "Firefox"}, now=100)
        tools.set_latest_user_transcript("confirmo cerrar Chrome")

        with self.assertRaisesRegex(ValueError, "frase de confirmacion"):
            tools.confirm_pending_action(now=120)

        self.assertTrue(tools.PENDING_ACTION)
        run_command.assert_not_called()

    @patch("tools.run_command")
    def test_voice_confirmation_ignores_case_and_accents(self, run_command):
        tools.PENDING_ACTION.update(app="Música", process="rhythmbox", expires_at=130)
        tools.set_latest_user_transcript("CONFIRMO CERRAR musica")

        tools.confirm_pending_action(now=120)

        run_command.assert_called_once_with(("pkill", "-TERM", "-x", "rhythmbox"))

    @patch("tools.run_command")
    def test_local_ui_confirmation_does_not_require_voice_phrase(self, run_command):
        tools.PENDING_ACTION.update(app="Firefox", process="firefox", expires_at=130)
        tools.set_latest_user_transcript("")
        tools.confirm_pending_action(now=120, confirmed_by_ui=True)
        run_command.assert_called_once_with(("pkill", "-TERM", "-x", "firefox"))

    @patch("tools.run_command")
    def test_expired_confirmation_clears_pending_and_does_nothing(self, run_command):
        tools.PENDING_ACTION.update(app="Firefox", process="firefox", expires_at=130)
        tools.set_latest_user_transcript("confirmo cerrar Firefox")
        with self.assertRaisesRegex(ValueError, "vencio"):
            tools.confirm_pending_action(now=131)
        self.assertFalse(tools.PENDING_ACTION)
        run_command.assert_not_called()

    @patch("tools.run_command")
    def test_cancelled_confirmation_does_nothing(self, run_command):
        tools.PENDING_ACTION.update(app="Firefox", process="firefox", expires_at=130)
        self.assertEqual(tools.cancel_pending_action(), "Accion cancelada.")

        with self.assertRaisesRegex(ValueError, "vencio"):
            tools.confirm_pending_action(now=120, confirmed_by_ui=True)

        run_command.assert_not_called()

    @patch("tools.run_command")
    def test_second_confirmation_cannot_close_twice(self, run_command):
        tools.PENDING_ACTION.update(app="Firefox", process="firefox", expires_at=130)

        tools.confirm_pending_action(now=120, confirmed_by_ui=True)
        with self.assertRaisesRegex(ValueError, "vencio"):
            tools.confirm_pending_action(now=121, confirmed_by_ui=True)

        run_command.assert_called_once_with(("pkill", "-TERM", "-x", "firefox"))

    @patch("tools.run_command")
    def test_concurrent_confirmations_consume_action_once(self, run_command):
        tools.PENDING_ACTION.update(app="Firefox", process="firefox", expires_at=130)
        start = threading.Barrier(3)
        cancellation = threading.Barrier(2)
        original_cancel = tools.cancel_pending_action
        results = []
        errors = []

        def synchronized_cancel():
            cancellation.wait(timeout=1)
            return original_cancel()

        def confirm():
            start.wait(timeout=1)
            try:
                results.append(tools.confirm_pending_action(now=120, confirmed_by_ui=True))
            except ValueError as error:
                errors.append(error)

        with patch.object(tools, "cancel_pending_action", side_effect=synchronized_cancel):
            threads = [threading.Thread(target=confirm) for _ in range(2)]
            for thread in threads:
                thread.start()
            start.wait(timeout=1)
            for thread in threads:
                thread.join(timeout=1)

        self.assertEqual(len(results), 1)
        self.assertEqual(len(errors), 1)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        run_command.assert_called_once_with(("pkill", "-TERM", "-x", "firefox"))


class CreditTests(unittest.TestCase):
    def test_credit_status_calculates_remaining(self):
        status = tools.CreditStatus(used=1100, limit=10000)
        self.assertEqual(status.remaining, 8900)
        self.assertEqual(status.available_percent, 89)
        self.assertTrue(tools.can_start_session(status))

    def test_guard_blocks_final_ten_percent(self):
        self.assertFalse(tools.can_start_session(tools.CreditStatus(9000, 10000)))

    def test_zero_limit_has_no_available_percent(self):
        status = tools.CreditStatus(used=0, limit=0)
        self.assertEqual(status.remaining, 0)
        self.assertEqual(status.available_percent, 0)

    def test_over_limit_never_reports_negative_remaining(self):
        status = tools.CreditStatus(used=12000, limit=10000)
        self.assertEqual(status.remaining, 0)
        self.assertEqual(status.available_percent, 0)

    def test_subscription_is_cached_until_forced(self):
        subscriptions = iter(
            (
                SimpleNamespace(character_count=100, character_limit=10000),
                SimpleNamespace(character_count=200, character_limit=10000),
            )
        )
        calls = []
        client = SimpleNamespace(
            user=SimpleNamespace(
                subscription=SimpleNamespace(get=lambda: calls.append("get") or next(subscriptions))
            )
        )

        tools.configure_elevenlabs_client(client)
        self.assertEqual(tools.get_credit_status().remaining, 9900)
        self.assertEqual(tools.get_credit_status().remaining, 9900)
        self.assertEqual(tools.get_credit_status(force=True).remaining, 9800)
        self.assertEqual(calls, ["get", "get"])

    def test_unavailable_credit_status_hides_client_failure(self):
        secret = "Authorization: Bearer should-never-appear"
        client = SimpleNamespace(
            user=SimpleNamespace(
                subscription=SimpleNamespace(
                    get=lambda: (_ for _ in ()).throw(RuntimeError(secret))
                )
            )
        )
        tools.configure_elevenlabs_client(client)

        with self.assertRaises(tools.CreditStatusUnavailable) as raised:
            tools.get_credit_status()
        self.assertEqual(str(raised.exception), "No se pudo consultar el estado de creditos.")
        self.assertIsNone(raised.exception.__context__)
        self.assertIsNone(raised.exception.__cause__)
        self.assertNotIn(secret, str(raised.exception))
        self.assertNotIn(secret, repr(raised.exception))

    def test_unconfigured_client_is_unavailable(self):
        tools.configure_elevenlabs_client(None)
        with self.assertRaisesRegex(
            tools.CreditStatusUnavailable, "^No se pudo consultar el estado de creditos\\.$"
        ):
            tools.get_credit_status()

    def test_credit_tool_warns_at_low_and_critical_levels(self):
        for used, expected_warning in (
            (7500, "ADVERTENCIA: credito bajo."),
            (9000, "ADVERTENCIA: credito critico."),
        ):
            with self.subTest(used=used):
                client = SimpleNamespace(
                    user=SimpleNamespace(
                        subscription=SimpleNamespace(
                            get=lambda: SimpleNamespace(
                                character_count=used, character_limit=10000
                            )
                        )
                    )
                )
                tools.configure_elevenlabs_client(client)
                result = tools.credit_status_tool({})
                self.assertTrue(result.startswith(expected_warning))
                self.assertIn(f"Quedan {10000 - used} de 10000 creditos", result)

    def test_credit_tool_observer_does_not_receive_client_details(self):
        client = SimpleNamespace(
            user=SimpleNamespace(
                subscription=SimpleNamespace(
                    get=lambda: SimpleNamespace(character_count=100, character_limit=10000)
                )
            ),
            secret="should-never-appear",
        )
        events = []
        tools.configure_elevenlabs_client(client)
        tools.set_tool_observer(lambda label, state: events.append((label, state)))
        try:
            self.assertIn("Quedan 9900 de 10000 creditos", tools.creditStatus({}))
        finally:
            tools.set_tool_observer(None)
        self.assertEqual(
            events,
            [("Estado de creditos", "ejecutando"), ("Estado de creditos", "completada")],
        )
