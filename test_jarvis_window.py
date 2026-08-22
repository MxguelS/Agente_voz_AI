import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

from PyQt6.QtWidgets import QApplication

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

    def test_starts_compact_and_idle(self):
        self.assertFalse(self.window.panel.isVisible())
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


if __name__ == "__main__":
    unittest.main()
