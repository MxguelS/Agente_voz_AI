import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QSignalSpy

from agent_session import AgentState
import jarvis_window


class JarvisHudTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = jarvis_window.JarvisWindow()

    def tearDown(self):
        self.window.close()

    def test_starts_as_native_resizable_command_center(self):
        self.assertFalse(
            self.window.windowFlags() & Qt.WindowType.FramelessWindowHint
        )
        self.assertFalse(
            self.window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        )
        self.assertFalse(self.window.panel.isHidden())
        self.assertGreaterEqual(self.window.minimumWidth(), 860)
        self.assertGreaterEqual(self.window.minimumHeight(), 560)
        self.assertEqual(self.window.state_label.text(), "EN ESPERA")

    def test_state_text_never_depends_on_color(self):
        self.window.apply_state(AgentState.CONFIRMATION)

        self.assertEqual(self.window.state_label.text(), "CONFIRMACION")
        self.assertEqual(self.window.ring.accessibleName(), "Confirmacion requerida")

    def test_reduced_motion_never_starts_animation(self):
        window = jarvis_window.JarvisWindow(reduced_motion=True)
        self.addCleanup(window.close)

        window.apply_state(AgentState.PROCESSING)

        self.assertFalse(window.ring.animation_timer.isActive())


class JarvisPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = jarvis_window.JarvisWindow()

    def tearDown(self):
        self.window.close()

    def test_expanded_panel_keeps_session_only_history(self):
        self.window.append_message("Tu", "Abre Firefox")
        self.window.update_telemetry(12, 41, 35)

        self.assertGreaterEqual(self.window.width(), 900)
        self.assertIn("Abre Firefox", self.window.transcript.toPlainText())
        self.window.clear_session()
        self.assertEqual(self.window.transcript.toPlainText(), "")
        self.assertEqual(
            self.window.telemetry_label.text(), "CPU —   RAM —   VOL —   CREDITOS —"
        )

    def test_confirmation_controls_follow_state(self):
        self.window.apply_state(AgentState.CONFIRMATION)
        self.assertFalse(self.window.confirm_button.isHidden())
        self.assertFalse(self.window.cancel_button.isHidden())

        self.window.apply_state(AgentState.LISTENING)
        self.assertTrue(self.window.confirm_button.isHidden())
        self.assertTrue(self.window.cancel_button.isHidden())

    def test_credits_and_telemetry_use_structured_values(self):
        credits = MockCreditStatus(remaining=8940, available_percent=89)

        self.window.update_credits(credits)
        self.window.update_telemetry(12, 41, 35)

        self.assertEqual(self.window.credit_label.text(), "8 940 CREDITOS")
        self.assertIn("CPU 12%", self.window.telemetry_label.text())
        self.assertIn("RAM 41%", self.window.telemetry_label.text())
        self.assertIn("VOL 35%", self.window.telemetry_label.text())

    def test_close_with_active_session_requests_stop_first(self):
        stops = QSignalSpy(self.window.stop_requested)
        self.window.show()
        self.app.processEvents()
        self.window.apply_state(AgentState.LISTENING)

        self.window.close()

        self.assertEqual(len(stops), 1)
        self.assertFalse(self.window.isHidden())

        self.window.allow_close()
        self.window.close()

    def test_ctrl_space_uses_the_state_aware_main_control(self):
        starts = QSignalSpy(self.window.start_requested)

        self.window.main_shortcut.activated.emit()

        self.assertEqual(len(starts), 1)

    def test_balanced_workspace_has_conversation_and_status_panels(self):
        self.assertEqual(self.window.workspace.count(), 2)
        self.assertFalse(self.window.conversation_card.isHidden())
        self.assertFalse(self.window.status_column.isHidden())

    def test_system_messages_use_the_activity_panel(self):
        self.window.append_message("Sistema", "Cerrar aplicacion")

        self.assertIn("Cerrar aplicacion", self.window.activity_log.toPlainText())
        self.assertNotIn("Cerrar aplicacion", self.window.transcript.toPlainText())


class MockCreditStatus:
    def __init__(self, remaining: int, available_percent: int) -> None:
        self.remaining = remaining
        self.available_percent = available_percent


if __name__ == "__main__":
    unittest.main()
