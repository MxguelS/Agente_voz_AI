import os
import threading
import time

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
        self.addCleanup(session.shutdown_worker)
        errors = QSignalSpy(session.error_changed)

        session.start()

        self.assertTrue(errors or errors.wait(1000))
        deadline = time.monotonic() + 1
        while (
            session.state != agent_session.AgentState.IDLE
            and time.monotonic() < deadline
        ):
            self.app.processEvents()
            time.sleep(0.001)
        self.assertEqual(session.state, agent_session.AgentState.IDLE)
        self.assertIn("reserva", errors[-1][0].lower())

    def test_audio_adapter_drops_input_while_muted(self):
        audio = agent_session.ControllableAudioInterface.__new__(
            agent_session.ControllableAudioInterface
        )
        audio._muted = True
        audio.input_callback = Mock()
        audio.pyaudio = Mock(paContinue=0)

        audio._in_callback(b"audio", 1, None, None)

        audio.input_callback.assert_not_called()

    @patch("agent_session.os.close")
    @patch("agent_session.os.dup2")
    @patch("agent_session.os.open", return_value=12)
    @patch("agent_session.os.dup", return_value=11)
    @patch.object(
        agent_session.DefaultAudioInterface,
        "start",
        side_effect=RuntimeError("audio unavailable"),
    )
    def test_audio_start_restores_native_stderr_after_failure(
        self, _start, duplicate, open_file, duplicate_to, close_file
    ):
        with patch.object(agent_session.DefaultAudioInterface, "__init__", return_value=None):
            audio = agent_session.ControllableAudioInterface()

        with self.assertRaises(RuntimeError):
            audio.start(Mock())

        duplicate.assert_called_once_with(2)
        open_file.assert_called_once()
        self.assertEqual(duplicate_to.call_args_list[-1].args, (11, 2))
        self.assertEqual(close_file.call_count, 2)

    def test_stop_is_idempotent(self):
        worker = agent_session._SessionWorker(Mock(), "agent")
        worker.conversation = Mock()

        worker.stop()
        worker.stop()

        worker.conversation.end_session.assert_called_once()

    @patch("agent_session.QTimer.singleShot")
    def test_finish_schedules_credit_refresh_after_provider_settlement(self, single_shot):
        session = agent_session.AgentSession(Mock(), "agent")
        self.addCleanup(session.shutdown_worker)

        session._finish()

        single_shot.assert_called_once_with(2000, session.refresh_status)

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

    @patch("agent_session.set_latest_user_transcript")
    def test_regular_transcript_is_processed_once_by_llm(self, set_transcript):
        worker = agent_session._SessionWorker(Mock(), "agent")
        messages = QSignalSpy(worker.agent_message)
        states = QSignalSpy(worker.state_changed)

        worker._on_transcript("Cierra Spotify")

        set_transcript.assert_called_once_with("Cierra Spotify")
        self.assertEqual(len(messages), 0)
        self.assertEqual(states[-1][0], agent_session.AgentState.PROCESSING)

    @patch("agent_session.can_start_session", return_value=True)
    @patch("agent_session.get_credit_status")
    @patch("agent_session.Conversation")
    def test_each_session_gets_fresh_client_tools(
        self, conversation, _credits, _allowed
    ):
        worker = agent_session._SessionWorker(Mock(), "agent")

        worker.start()
        worker.start()

        first = conversation.call_args_list[0].kwargs["client_tools"]
        second = conversation.call_args_list[1].kwargs["client_tools"]
        self.assertIsNot(first, second)


if __name__ == "__main__":
    unittest.main()
