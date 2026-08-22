import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import Mock, patch

from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication

import agent_session


class AgentSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @patch("agent_session.can_start_session", return_value=False)
    @patch("agent_session.get_credit_status")
    def test_reserve_keeps_session_idle(self, credits, allowed):
        session = agent_session.AgentSession(Mock(), "agent")
        errors = QSignalSpy(session.error_changed)

        session.start()

        self.assertTrue(errors.wait(1000))
        self.assertEqual(session.state, agent_session.AgentState.IDLE)
        self.assertIn("reserva", errors[-1][0].lower())
        session.shutdown_worker()

    def test_audio_adapter_drops_input_while_muted(self):
        audio = agent_session.ControllableAudioInterface.__new__(
            agent_session.ControllableAudioInterface
        )
        audio._muted = True
        audio.input_callback = Mock()
        audio.pyaudio = Mock(paContinue=0)

        audio._in_callback(b"audio", 1, None, None)

        audio.input_callback.assert_not_called()

    def test_stop_is_idempotent(self):
        worker = agent_session._SessionWorker(Mock(), "agent")
        worker.conversation = Mock()

        worker.stop()
        worker.stop()

        worker.conversation.end_session.assert_called_once()

    def test_tool_events_expose_only_safe_label_and_state(self):
        session = agent_session.AgentSession(Mock(), "agent")
        self.addCleanup(session.shutdown_worker)
        labels = []
        session.tool_changed.connect(labels.append)

        session.handle_tool_event("Abrir aplicacion", "ejecutando")

        self.assertEqual(session.state, agent_session.AgentState.EXECUTING)
        self.assertEqual(labels, ["Abrir aplicacion"])

    def test_tool_event_from_sdk_thread_is_queued_to_qt(self):
        session = agent_session.AgentSession(Mock(), "agent")
        self.addCleanup(session.shutdown_worker)
        labels = QSignalSpy(session.tool_changed)

        caller = threading.Thread(
            target=session.handle_tool_event,
            args=("Buscar archivos", "ejecutando"),
        )
        caller.start()
        caller.join()

        self.assertTrue(labels.wait(1000))
        self.assertEqual(session.state, agent_session.AgentState.EXECUTING)


if __name__ == "__main__":
    unittest.main()
