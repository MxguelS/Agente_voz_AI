import os
import signal
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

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

    def test_output_rejects_symlinked_generated_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            external = root / "external"
            external.mkdir()
            generated_link = root / "generated"
            generated_link.symlink_to(external, target_is_directory=True)

            with patch.object(tools, "GENERATED_DIR", generated_link):
                with self.assertRaises(ValueError):
                    tools.save_to_txt({"filename": "nota", "data": "nuevo"})

            self.assertFalse((external / "nota.txt").exists())

    def test_output_rejects_symlinked_generated_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            external = root / "external"
            external.mkdir()
            linked_parent = root / "linked-parent"
            linked_parent.symlink_to(external, target_is_directory=True)

            with patch.object(tools, "GENERATED_DIR", linked_parent / "generated"):
                with self.assertRaises(ValueError):
                    tools.save_to_txt({"filename": "nota", "data": "nuevo"})

            self.assertFalse((external / "generated" / "nota.txt").exists())

    def test_output_does_not_follow_final_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generated = root / "generated"
            generated.mkdir()
            external = root / "external.txt"
            external.write_text("original", encoding="utf-8")
            (generated / "nota.txt").symlink_to(external)

            with patch.object(tools, "GENERATED_DIR", generated):
                with self.assertRaises(ValueError):
                    tools.save_to_txt({"filename": "nota", "data": "nuevo"})

            self.assertEqual(external.read_text(encoding="utf-8"), "original")

    def test_output_replaces_hardlink_without_modifying_external_peer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generated = root / "generated"
            generated.mkdir()
            external = root / "external.txt"
            external.write_text("original", encoding="utf-8")
            os.link(external, generated / "nota.txt")

            with patch.object(tools, "GENERATED_DIR", generated):
                tools.save_to_txt({"filename": "nota", "data": "nuevo"})

            self.assertEqual((generated / "nota.txt").read_text(), "nuevo\n")
            self.assertEqual(external.read_text(), "original")

    def test_output_keeps_opened_project_anchor_during_ancestor_swap(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            generated = project / "generated"
            generated.mkdir(parents=True)
            moved_project = root / "anchored-project"
            external = root / "external"
            (external / "generated").mkdir(parents=True)
            real_open = os.open
            swapped = False

            def swap_after_project_open(path, flags, mode=0o777, *, dir_fd=None):
                nonlocal swapped
                descriptor = real_open(path, flags, mode, dir_fd=dir_fd)
                if not swapped and Path(path).name == project.name:
                    project.rename(moved_project)
                    project.symlink_to(external, target_is_directory=True)
                    swapped = True
                return descriptor

            with (
                patch.object(tools, "GENERATED_DIR", generated),
                patch("tools.os.open", side_effect=swap_after_project_open),
            ):
                tools.save_to_txt({"filename": "nota", "data": "nuevo"})

            self.assertTrue(swapped)
            self.assertEqual((moved_project / "generated" / "nota.txt").read_text(), "nuevo\n")
            self.assertFalse((external / "generated" / "nota.txt").exists())

    def test_output_replaces_regular_file_with_private_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            generated = Path(directory)
            destination = generated / "nota.txt"
            destination.write_text("anterior", encoding="utf-8")
            destination.chmod(0o644)

            with patch.object(tools, "GENERATED_DIR", generated):
                tools.save_to_txt({"filename": "nota", "data": "nuevo"})

            self.assertEqual(destination.read_text(), "nuevo\n")
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)

    def test_output_removes_temporary_entry_after_replace_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            generated = Path(directory)
            with (
                patch.object(tools, "GENERATED_DIR", generated),
                patch("tools.os.replace", side_effect=OSError),
            ):
                with self.assertRaises(ValueError):
                    tools.save_to_txt({"filename": "nota", "data": "nuevo"})

            self.assertEqual(list(generated.iterdir()), [])

    def test_output_removes_temporary_entry_after_write_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            generated = Path(directory)
            with (
                patch.object(tools, "GENERATED_DIR", generated),
                patch("tools.os.write", side_effect=OSError),
            ):
                with self.assertRaises(ValueError):
                    tools.save_to_txt({"filename": "nota", "data": "nuevo"})

            self.assertEqual(list(generated.iterdir()), [])

    def test_text_output_requires_non_empty_data(self):
        for data in (None, "", "   ", 0):
            with self.subTest(data=data), tempfile.TemporaryDirectory() as directory:
                with patch.object(tools, "GENERATED_DIR", Path(directory)):
                    with self.assertRaises(ValueError):
                        tools.save_to_txt({"filename": "nota", "data": data})
                self.assertEqual(list(Path(directory).iterdir()), [])

    def test_html_output_requires_non_empty_title_and_data(self):
        invalid_parameters = (
            {"filename": "pagina", "title": "", "data": "contenido"},
            {"filename": "pagina", "title": "Titulo", "data": None},
            {"filename": "pagina", "title": 0, "data": "contenido"},
            {"filename": "pagina", "title": "Titulo", "data": "   "},
        )
        for parameters in invalid_parameters:
            with self.subTest(parameters=parameters), tempfile.TemporaryDirectory() as directory:
                with patch.object(tools, "GENERATED_DIR", Path(directory)):
                    with self.assertRaises(ValueError):
                        tools.create_html_file(parameters)
                self.assertEqual(list(Path(directory).iterdir()), [])

    @patch("tools.WEB_SEARCH.invoke", return_value="resultado")
    def test_search_executes_query(self, invoke):
        self.assertEqual(tools.search_web({"query": "Python 3.14"}), "resultado")
        invoke.assert_called_once_with("Python 3.14")


class DesktopFileToolsTests(unittest.TestCase):
    def setUp(self):
        tools.cancel_pending_action()

    def _native_executable(self, directory: Path, name: str) -> Path:
        executable = directory / name
        executable.write_bytes(b"\x7fELF")
        executable.chmod(0o700)
        return executable

    def test_resolve_application_uses_executable_basename(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            applications = root / "applications"
            applications.mkdir()
            executable = self._native_executable(root, "discord-native")
            (applications / "discord.desktop").write_text(
                f"[Desktop Entry]\nName=Discord\nExec={executable} %U\n",
                encoding="utf-8",
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": directory, "XDG_DATA_DIRS": ""},
                clear=True,
            ):
                try:
                    resolved = tools.resolve_application("Discord")
                except ValueError:
                    resolved = None
        self.assertEqual(
            resolved,
            ("discord", ("native", str(executable.resolve()))),
        )

    def test_spotify_name_matches_launcher_desktop_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            applications = Path(directory, "applications")
            applications.mkdir()
            (applications / "spotify-launcher.desktop").write_text(
                "[Desktop Entry]\nName=Spotify (Launcher)\nExec=spotify-launcher %U\n",
                encoding="utf-8",
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": directory, "XDG_DATA_DIRS": ""},
                clear=True,
            ):
                desktop_id, _ = tools._find_application("Spotify")

        self.assertEqual(desktop_id, "spotify-launcher")

    @patch("tools.run_command")
    def test_open_application_uses_desktop_id(self, run_command):
        with tempfile.TemporaryDirectory() as directory:
            applications = Path(directory, "applications")
            applications.mkdir()
            (applications / "firefox.desktop").write_text(
                "[Desktop Entry]\nName=Firefox\nExec=firefox %u\n", encoding="utf-8"
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": directory, "XDG_DATA_DIRS": ""},
                clear=True,
            ):
                try:
                    message = tools.open_application({"name": "Firefox"})
                except ValueError:
                    self.fail("open_application did not use XDG_DATA_HOME")
        run_command.assert_called_once_with(
            ("gtk-launch", "firefox"), capture_output=False
        )
        self.assertIn("Firefox", message)

    def test_resolve_application_uses_default_user_data_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            applications = home / ".local" / "share" / "applications"
            applications.mkdir(parents=True)
            executable = self._native_executable(home, "editor-native")
            (applications / "editor.desktop").write_text(
                f"[Desktop Entry]\nName=Editor\nExec={executable} %F\n",
                encoding="utf-8",
            )
            with (
                patch.object(tools, "HOME_DIR", home),
                patch.dict(tools.os.environ, {}, clear=True),
            ):
                try:
                    resolved = tools.resolve_application("Editor")
                except ValueError:
                    resolved = None
        self.assertEqual(
            resolved,
            ("editor", ("native", str(executable.resolve()))),
        )

    def test_resolve_application_uses_xdg_data_dirs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data_home = root / "home-data"
            system_data = root / "system-data"
            applications = system_data / "applications"
            applications.mkdir(parents=True)
            executable = self._native_executable(root, "viewer-native")
            (applications / "viewer.desktop").write_text(
                f"[Desktop Entry]\nName=Viewer\nExec={executable} %U\n",
                encoding="utf-8",
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": str(data_home), "XDG_DATA_DIRS": str(system_data)},
                clear=True,
            ):
                try:
                    resolved = tools.resolve_application("Viewer")
                except ValueError:
                    resolved = None
        self.assertEqual(
            resolved,
            ("viewer", ("native", str(executable.resolve()))),
        )

    def test_resolve_application_uses_user_flatpak_exports(self):
        with tempfile.TemporaryDirectory() as directory:
            data_home = Path(directory)
            applications = data_home / "flatpak" / "exports" / "share" / "applications"
            applications.mkdir(parents=True)
            (applications / "org.example.Reader.desktop").write_text(
                "[Desktop Entry]\nName=Reader\nExec=flatpak run org.example.Reader %U\n",
                encoding="utf-8",
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": str(data_home), "XDG_DATA_DIRS": ""},
                clear=True,
            ):
                try:
                    resolved = tools.resolve_application("Reader")
                except ValueError:
                    resolved = None
        self.assertEqual(
            resolved,
            ("org.example.Reader", ("flatpak", "kill", "org.example.Reader")),
        )

    @patch("tools.run_command")
    def test_env_wrapper_opens_but_cannot_be_a_close_target(self, run_command):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            applications = root / "applications"
            applications.mkdir()
            executable = self._native_executable(root, "discord-native")
            (applications / "discord.desktop").write_text(
                "[Desktop Entry]\nName=Discord\n"
                f"Exec=env --ignore-environment -u OLD LANG=C {executable} %U\n",
                encoding="utf-8",
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": directory, "XDG_DATA_DIRS": ""},
                clear=True,
            ):
                self.assertEqual(tools.open_application({"name": "Discord"}), "Abierto: Discord")
                with self.assertRaises(ValueError):
                    tools.close_application({"name": "Discord"}, now=100)

        run_command.assert_called_once_with(
            ("gtk-launch", "discord"), capture_output=False
        )

    def test_resolve_application_parses_flatpak_app_id(self):
        with tempfile.TemporaryDirectory() as directory:
            applications = Path(directory, "applications")
            applications.mkdir()
            (applications / "org.mozilla.firefox.desktop").write_text(
                "[Desktop Entry]\nName=Firefox\n"
                "Exec=/usr/bin/flatpak run --branch=stable org.mozilla.firefox %U\n",
                encoding="utf-8",
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": directory, "XDG_DATA_DIRS": ""},
                clear=True,
            ):
                try:
                    resolved = tools.resolve_application("Firefox")
                except ValueError:
                    resolved = None
        self.assertEqual(
            resolved,
            ("org.mozilla.firefox", ("flatpak", "kill", "org.mozilla.firefox")),
        )

    def test_resolve_application_rejects_ambiguous_wrappers(self):
        for executable in (
            'sh -c "firefox %U"',
            "bash -c firefox",
            "gamemoderun firefox",
            "nice firefox",
            "systemd-run firefox",
            "env LANG=C",
            "flatpak run",
            "python3 launcher.py",
        ):
            with self.subTest(executable=executable), tempfile.TemporaryDirectory() as directory:
                applications = Path(directory, "applications")
                applications.mkdir()
                (applications / "ambiguous.desktop").write_text(
                    f"[Desktop Entry]\nName=Ambiguous\nExec={executable}\n",
                    encoding="utf-8",
                )
                with patch.dict(
                    tools.os.environ,
                    {"XDG_DATA_HOME": directory, "XDG_DATA_DIRS": ""},
                    clear=True,
                ):
                    with self.assertRaises(ValueError):
                        tools.resolve_application("Ambiguous")

    @patch("tools.run_command")
    def test_ambiguous_exec_opens_but_cannot_be_a_close_target(self, run_command):
        with tempfile.TemporaryDirectory() as directory:
            applications = Path(directory, "applications")
            applications.mkdir()
            (applications / "game.desktop").write_text(
                "[Desktop Entry]\nName=Game\nExec=gamemoderun game %U\n",
                encoding="utf-8",
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": directory, "XDG_DATA_DIRS": ""},
                clear=True,
            ):
                self.assertEqual(tools.open_application({"name": "Game"}), "Abierto: Game")
                with self.assertRaises(ValueError):
                    tools.close_application({"name": "Game"}, now=100)

        run_command.assert_called_once_with(
            ("gtk-launch", "game"), capture_output=False
        )

    @patch("tools.run_command")
    def test_unknown_wrapper_opens_but_cannot_be_a_close_target(self, run_command):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            applications = root / "applications"
            applications.mkdir()
            wrapper = self._native_executable(root, "unknown-wrapper")
            target = self._native_executable(root, "target-game")
            (applications / "wrapped.desktop").write_text(
                f"[Desktop Entry]\nName=Wrapped\nExec={wrapper} {target}\n",
                encoding="utf-8",
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": directory, "XDG_DATA_DIRS": ""},
                clear=True,
            ):
                self.assertEqual(tools.open_application({"name": "Wrapped"}), "Abierto: Wrapped")
                with self.assertRaises(ValueError):
                    tools.close_application({"name": "Wrapped"}, now=100)

        run_command.assert_called_once_with(
            ("gtk-launch", "wrapped"), capture_output=False
        )

    @patch("tools.run_command")
    def test_unknown_interpreter_opens_but_cannot_be_a_close_target(self, run_command):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            applications = root / "applications"
            applications.mkdir()
            interpreter = self._native_executable(root, "unknown-interpreter")
            script = root / "launcher.script"
            script.write_text("contenido", encoding="utf-8")
            (applications / "interpreted.desktop").write_text(
                f"[Desktop Entry]\nName=Interpreted\nExec={interpreter} {script}\n",
                encoding="utf-8",
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": directory, "XDG_DATA_DIRS": ""},
                clear=True,
            ):
                self.assertEqual(
                    tools.open_application({"name": "Interpreted"}), "Abierto: Interpreted"
                )
                with self.assertRaises(ValueError):
                    tools.close_application({"name": "Interpreted"}, now=100)

        run_command.assert_called_once_with(
            ("gtk-launch", "interpreted"), capture_output=False
        )

    @patch("tools.run_command")
    def test_flatpak_confirmation_uses_exact_kill_command(self, run_command):
        with tempfile.TemporaryDirectory() as directory:
            applications = Path(directory, "applications")
            applications.mkdir()
            (applications / "org.example.Reader.desktop").write_text(
                "[Desktop Entry]\nName=Reader\nExec=flatpak run org.example.Reader %U\n",
                encoding="utf-8",
            )
            with patch.dict(
                tools.os.environ,
                {"XDG_DATA_HOME": directory, "XDG_DATA_DIRS": ""},
                clear=True,
            ):
                tools.close_application({"name": "Reader"}, now=100)
                tools.set_latest_user_transcript("confirmo cerrar Reader")
                tools.confirm_pending_action(now=120)

        run_command.assert_called_once_with(("flatpak", "kill", "org.example.Reader"))

    @patch("tools.run_command")
    def test_open_path_rejects_env(self, run_command):
        with self.assertRaises(ValueError):
            tools.open_path({"path": ".env"})
        run_command.assert_not_called()

    @patch("tools.run_command")
    def test_open_path_rejects_resolved_proc_environment(self, run_command):
        with self.assertRaises(ValueError):
            tools.open_path({"path": "/proc/self/environ"})
        run_command.assert_not_called()

    @patch("tools.run_command")
    def test_open_path_keeps_safe_files_available(self, run_command):
        with tempfile.TemporaryDirectory() as directory:
            safe_file = Path(directory, "informe.txt")
            safe_file.write_text("contenido", encoding="utf-8")
            self.assertEqual(tools.open_path({"path": str(safe_file)}), "Abierto: informe.txt")
        run_command.assert_called_once_with(("gio", "open", str(safe_file.resolve())))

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

    @patch("tools.os.walk", return_value=[("/safe", [], [".env", "informe.txt"])])
    def test_find_files_never_returns_env_files(self, walk):
        result = tools.find_files({"query": "."})
        names = {Path(item).name.casefold() for item in result.splitlines()}
        self.assertIn("informe.txt", names)
        self.assertNotIn(".env", names)

    @patch("tools.subprocess.run", side_effect=FileNotFoundError)
    def test_run_command_sanitizes_missing_command_error(self, run):
        with self.assertRaisesRegex(tools.ToolError, "^La funcion no esta disponible en este equipo\\.$"):
            tools.run_command(("missing",))
        run.assert_called_once()

    @patch("tools.subprocess.run")
    def test_run_command_sanitizes_agent_environment(self, run):
        with patch.dict(
            tools.os.environ,
            {
                "PATH": "/safe/bin",
                "DESKTOP_SESSION": "test-session",
                "AGENT_ID": "private-agent",
                "ELEVENLABS_API_KEY": "private-key",
            },
            clear=True,
        ):
            tools.run_command(("safe-command",))

        child_environment = run.call_args.kwargs.get("env")
        self.assertIsNotNone(child_environment)
        self.assertEqual(child_environment["PATH"], "/safe/bin")
        self.assertEqual(child_environment["DESKTOP_SESSION"], "test-session")
        self.assertNotIn("AGENT_ID", child_environment)
        self.assertNotIn("ELEVENLABS_API_KEY", child_environment)

    @patch("tools.subprocess.run")
    def test_run_command_discards_graphical_launcher_output(self, run):
        tools.run_command(("gtk-launch", "firefox"), capture_output=False)

        self.assertNotIn("capture_output", run.call_args.kwargs)
        self.assertIs(run.call_args.kwargs["stdout"], subprocess.DEVNULL)
        self.assertIs(run.call_args.kwargs["stderr"], subprocess.DEVNULL)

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


class NativeCloseTargetTests(unittest.TestCase):
    def setUp(self):
        tools.cancel_pending_action()

    def _native_executable(self, directory: Path, name: str) -> Path:
        executable = directory / name
        executable.write_bytes(b"\x7fELF")
        executable.chmod(0o700)
        return executable

    def _pending_native_close(self, executable: Path) -> None:
        tools.PENDING_ACTION.update(
            app="Juego", command=("native", str(executable)), expires_at=130
        )

    @patch("tools.run_command")
    @patch("tools.os.kill")
    @patch("tools.signal.pidfd_send_signal")
    @patch("tools.os.pidfd_open", return_value=77)
    def test_long_executable_name_closes_by_exact_proc_exe_identity(
        self, pidfd_open, pidfd_send_signal, kill, run_command
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._native_executable(root, "very-long-native-game-executable")
            proc = root / "proc"
            process = proc / "4242"
            process.mkdir(parents=True)
            (process / "exe").symlink_to(executable)
            self._pending_native_close(executable)

            with (
                patch.object(tools, "PROC_DIR", proc, create=True),
                patch("tools.os.close") as close,
            ):
                result = tools.confirm_pending_action(now=120, confirmed_by_ui=True)

        self.assertEqual(result, "Aplicacion cerrada: Juego.")
        pidfd_open.assert_called_once_with(4242)
        pidfd_send_signal.assert_called_once_with(77, signal.SIGTERM)
        close.assert_called_once_with(77)
        kill.assert_not_called()
        run_command.assert_not_called()

    @patch("tools.signal.pidfd_send_signal")
    @patch("tools.os.pidfd_open", side_effect=[77, 78])
    def test_native_close_signals_entire_exact_process_tree(
        self, pidfd_open, pidfd_send_signal
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._native_executable(root, "native-game")
            proc = root / "proc"
            for pid, parent in ((4242, 1), (4243, 4242)):
                process = proc / str(pid)
                process.mkdir(parents=True)
                (process / "exe").symlink_to(executable)
                (process / "stat").write_text(
                    f"{pid} (native-game) S {parent} 0 0 0\n", encoding="utf-8"
                )

            with (
                patch.object(tools, "PROC_DIR", proc, create=True),
                patch("tools.os.close"),
            ):
                closed = tools._close_owned_native_processes(str(executable))

        self.assertTrue(closed)
        self.assertEqual(pidfd_open.call_count, 2)
        self.assertEqual(
            pidfd_send_signal.call_args_list,
            [
                call(77, signal.SIGTERM),
                call(78, signal.SIGTERM),
            ],
        )

    @patch("tools._wait_for_pidfds", return_value=False, create=True)
    @patch("tools.signal.pidfd_send_signal")
    @patch("tools.os.pidfd_open", return_value=77)
    def test_native_close_reports_failure_when_process_does_not_exit(
        self, pidfd_open, pidfd_send_signal, wait_for_exit
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._native_executable(root, "native-game")
            process = root / "proc" / "4242"
            process.mkdir(parents=True)
            (process / "exe").symlink_to(executable)

            with (
                patch.object(tools, "PROC_DIR", root / "proc", create=True),
                patch("tools.os.close"),
            ):
                closed = tools._close_owned_native_processes(str(executable))

        self.assertFalse(closed)
        wait_for_exit.assert_called_once_with((77,))

    @patch(
        "tools._owned_native_pidfds",
        side_effect=[((4242, 77),), ((4243, 78),), ()],
        create=True,
    )
    @patch("tools._wait_for_pidfds", return_value=True)
    @patch("tools.signal.pidfd_send_signal")
    def test_native_close_catches_process_spawned_during_shutdown(
        self, pidfd_send_signal, wait_for_exit, owned_pidfds
    ):
        with tempfile.TemporaryDirectory() as directory:
            executable = self._native_executable(Path(directory), "native-game")
            with patch("tools.os.close"):
                closed = tools._close_owned_native_processes(str(executable))

        self.assertTrue(closed)
        self.assertEqual(
            pidfd_send_signal.call_args_list,
            [call(77, signal.SIGTERM), call(78, signal.SIGTERM)],
        )
        self.assertEqual(wait_for_exit.call_count, 2)

    @patch("tools.run_command")
    @patch("tools.os.kill")
    @patch("tools.signal.pidfd_send_signal")
    @patch("tools.os.pidfd_open", return_value=77)
    def test_native_close_ignores_process_owned_by_another_user(
        self, pidfd_open, pidfd_send_signal, kill, run_command
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._native_executable(root, "native-game")
            proc = root / "proc"
            process = proc / "4242"
            process.mkdir(parents=True)
            (process / "exe").symlink_to(executable)
            self._pending_native_close(executable)

            with (
                patch.object(tools, "PROC_DIR", proc, create=True),
                patch("tools.os.getuid", return_value=os.getuid() + 1),
                patch("tools.os.close") as close,
            ):
                result = tools.confirm_pending_action(now=120, confirmed_by_ui=True)

        self.assertEqual(result, "Aplicacion no esta en ejecucion: Juego.")
        pidfd_open.assert_called_once_with(4242)
        pidfd_send_signal.assert_not_called()
        close.assert_called_once_with(77)
        kill.assert_not_called()
        run_command.assert_not_called()

    @patch("tools.run_command")
    @patch("tools.os.kill")
    @patch("tools.signal.pidfd_send_signal")
    @patch("tools.os.pidfd_open", return_value=77)
    def test_native_close_ignores_similarly_named_executable(
        self, pidfd_open, pidfd_send_signal, kill, run_command
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._native_executable(root, "native-game")
            similar = self._native_executable(root, "native-game-helper")
            proc = root / "proc"
            process = proc / "4242"
            process.mkdir(parents=True)
            (process / "exe").symlink_to(similar)
            self._pending_native_close(executable)

            with (
                patch.object(tools, "PROC_DIR", proc, create=True),
                patch("tools.os.close") as close,
            ):
                result = tools.confirm_pending_action(now=120, confirmed_by_ui=True)

        self.assertEqual(result, "Aplicacion no esta en ejecucion: Juego.")
        pidfd_open.assert_called_once_with(4242)
        pidfd_send_signal.assert_not_called()
        close.assert_called_once_with(77)
        kill.assert_not_called()
        run_command.assert_not_called()

    @patch("tools.run_command")
    @patch("tools.os.kill")
    @patch("tools.signal.pidfd_send_signal")
    @patch("tools.os.pidfd_open")
    def test_native_close_skips_invalid_and_own_pids(
        self, pidfd_open, pidfd_send_signal, kill, run_command
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._native_executable(root, "native-game")
            proc = root / "proc"
            for pid in ("0", "123"):
                process = proc / pid
                process.mkdir(parents=True)
                (process / "exe").symlink_to(executable)
            self._pending_native_close(executable)

            with (
                patch.object(tools, "PROC_DIR", proc, create=True),
                patch("tools.os.getpid", return_value=123),
                patch("tools.os.close") as close,
            ):
                result = tools.confirm_pending_action(now=120, confirmed_by_ui=True)

        self.assertEqual(result, "Aplicacion no esta en ejecucion: Juego.")
        pidfd_open.assert_not_called()
        pidfd_send_signal.assert_not_called()
        close.assert_not_called()
        kill.assert_not_called()
        run_command.assert_not_called()

    @patch("tools.run_command")
    @patch("tools.os.kill")
    @patch("tools.signal.pidfd_send_signal", side_effect=OSError)
    @patch("tools.os.pidfd_open", return_value=77)
    def test_native_close_closes_pidfd_after_signal_failure(
        self, pidfd_open, pidfd_send_signal, kill, run_command
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._native_executable(root, "native-game")
            proc = root / "proc"
            process = proc / "4242"
            process.mkdir(parents=True)
            (process / "exe").symlink_to(executable)
            self._pending_native_close(executable)

            with (
                patch.object(tools, "PROC_DIR", proc, create=True),
                patch("tools.os.close") as close,
            ):
                result = tools.confirm_pending_action(now=120, confirmed_by_ui=True)

        self.assertEqual(result, "Aplicacion no esta en ejecucion: Juego.")
        pidfd_open.assert_called_once_with(4242)
        pidfd_send_signal.assert_called_once_with(77, signal.SIGTERM)
        close.assert_called_once_with(77)
        kill.assert_not_called()
        run_command.assert_not_called()

    def test_native_close_requires_an_existing_elf_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = root / "missing-native"
            script = root / "launcher"
            script.write_text("#!/bin/sh\n", encoding="utf-8")
            script.chmod(0o700)

            with self.assertRaises(ValueError):
                tools._close_command(str(missing))
            with self.assertRaises(ValueError):
                tools._close_command(str(script))

    def test_native_close_resolves_bare_elf_from_trusted_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = self._native_executable(root, "native-player")

            with patch.object(tools, "TRUSTED_EXECUTABLE_DIRS", (root,)):
                command = tools._close_command("native-player %U")

        self.assertEqual(command, ("native", str(executable.resolve())))

    def test_spotify_launcher_targets_its_installed_player(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = self._native_executable(root, "spotify-launcher")
            (root / ".local/share/spotify-launcher/install/usr/share/spotify").mkdir(
                parents=True
            )
            player = self._native_executable(
                root / ".local/share/spotify-launcher/install/usr/share/spotify",
                "spotify",
            )

            with (
                patch.object(tools, "TRUSTED_EXECUTABLE_DIRS", (root,)),
                patch.object(tools, "HOME_DIR", root),
            ):
                command = tools._close_command("spotify-launcher %U")

        self.assertEqual(command, ("native", str(player.resolve())))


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

    @patch(
        "tools.resolve_application",
        return_value=("firefox", ("flatpak", "kill", "org.example.Firefox")),
    )
    @patch("tools.run_command")
    def test_close_requires_exact_recent_confirmation(self, run_command, resolve):
        first = tools.close_application({"name": "Firefox"}, now=100)
        self.assertIn("confirmo cerrar Firefox", first)
        run_command.assert_not_called()

        tools.set_latest_user_transcript("confirmo cerrar Firefox")
        tools.confirm_pending_action(now=120)
        run_command.assert_called_once_with(("flatpak", "kill", "org.example.Firefox"))

    @patch(
        "tools.resolve_application",
        return_value=("firefox", ("flatpak", "kill", "org.example.Firefox")),
    )
    @patch("tools.run_command")
    def test_wrong_voice_phrase_clears_pending(self, run_command, resolve):
        tools.close_application({"name": "Firefox"}, now=100)
        tools.set_latest_user_transcript("confirmo cerrar Chrome")

        with self.assertRaisesRegex(ValueError, "frase de confirmacion"):
            tools.confirm_pending_action(now=120)

        self.assertFalse(tools.PENDING_ACTION)
        run_command.assert_not_called()

    @patch(
        "tools.resolve_application",
        return_value=("firefox", ("flatpak", "kill", "org.example.Firefox")),
    )
    @patch("tools.run_command")
    def test_transcript_from_before_request_cannot_confirm(self, run_command, resolve):
        tools.set_latest_user_transcript("confirmo cerrar Firefox")
        tools.close_application({"name": "Firefox"}, now=100)

        with self.assertRaisesRegex(ValueError, "posterior"):
            tools.confirm_pending_action(now=120)

        self.assertFalse(tools.PENDING_ACTION)
        run_command.assert_not_called()

    @patch(
        "tools.resolve_application",
        return_value=("musica", ("flatpak", "kill", "org.example.Music")),
    )
    @patch("tools.run_command")
    def test_voice_confirmation_ignores_case_and_accents(self, run_command, resolve):
        tools.close_application({"name": "Música"}, now=100)
        tools.set_latest_user_transcript("CONFIRMO CERRAR musica")

        tools.confirm_pending_action(now=120)

        run_command.assert_called_once_with(("flatpak", "kill", "org.example.Music"))

    @patch(
        "tools.resolve_application",
        return_value=("spotify", ("flatpak", "kill", "com.spotify.Client")),
    )
    @patch("tools.run_command")
    def test_pending_close_accepts_short_natural_confirmation(
        self, run_command, resolve
    ):
        for transcript in ("Sí.", "Confirmo."):
            with self.subTest(transcript=transcript):
                tools.close_application({"name": "Spotify"}, now=100)
                tools.set_latest_user_transcript(transcript)

                result = tools.confirm_pending_action(now=120)

                self.assertEqual(result, "Aplicacion cerrada: Spotify.")
        self.assertEqual(run_command.call_count, 2)

    @patch("tools.run_command")
    def test_local_ui_confirmation_does_not_require_voice_phrase(self, run_command):
        tools.PENDING_ACTION.update(
            app="Firefox", command=("flatpak", "kill", "org.example.Firefox"), expires_at=130
        )
        tools.set_latest_user_transcript("")
        tools.confirm_pending_action(now=120, confirmed_by_ui=True)
        run_command.assert_called_once_with(("flatpak", "kill", "org.example.Firefox"))

    @patch("tools.run_command")
    def test_expired_confirmation_clears_pending_and_does_nothing(self, run_command):
        tools.PENDING_ACTION.update(
            app="Firefox", command=("flatpak", "kill", "org.example.Firefox"), expires_at=130
        )
        tools.set_latest_user_transcript("confirmo cerrar Firefox")
        with self.assertRaisesRegex(ValueError, "vencio"):
            tools.confirm_pending_action(now=131)
        self.assertFalse(tools.PENDING_ACTION)
        run_command.assert_not_called()

    @patch("tools.run_command")
    def test_cancelled_confirmation_does_nothing(self, run_command):
        tools.PENDING_ACTION.update(
            app="Firefox", command=("flatpak", "kill", "org.example.Firefox"), expires_at=130
        )
        self.assertEqual(tools.cancel_pending_action(), "Accion cancelada.")

        with self.assertRaisesRegex(ValueError, "vencio"):
            tools.confirm_pending_action(now=120, confirmed_by_ui=True)

        run_command.assert_not_called()

    @patch("tools.run_command")
    def test_second_confirmation_cannot_close_twice(self, run_command):
        tools.PENDING_ACTION.update(
            app="Firefox", command=("flatpak", "kill", "org.example.Firefox"), expires_at=130
        )

        tools.confirm_pending_action(now=120, confirmed_by_ui=True)
        with self.assertRaisesRegex(ValueError, "vencio"):
            tools.confirm_pending_action(now=121, confirmed_by_ui=True)

        run_command.assert_called_once_with(("flatpak", "kill", "org.example.Firefox"))

    @patch("tools.run_command")
    def test_confirmation_never_executes_a_non_kill_flatpak_command(self, run_command):
        tools.PENDING_ACTION.update(
            app="Firefox", command=("flatpak", "run", "org.example.Firefox"), expires_at=130
        )

        with self.assertRaises(ValueError):
            tools.confirm_pending_action(now=120, confirmed_by_ui=True)

        run_command.assert_not_called()

    @patch("tools.run_command")
    def test_concurrent_confirmations_consume_action_once(self, run_command):
        tools.PENDING_ACTION.update(
            app="Firefox", command=("flatpak", "kill", "org.example.Firefox"), expires_at=130
        )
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
        run_command.assert_called_once_with(("flatpak", "kill", "org.example.Firefox"))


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
