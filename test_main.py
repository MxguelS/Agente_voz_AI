import os
import threading
import unittest
from unittest.mock import Mock, call, patch

import main
from tools import CreditStatus


class GuiBootstrapTests(unittest.TestCase):
    @patch("main.ElevenLabs")
    @patch("main.load_settings", return_value=("agent", "secret"))
    def test_create_application_passes_client_not_api_key_to_session(
        self, _settings, client_type
    ):
        client = client_type.return_value

        app, window, session = main.create_application()

        self.assertIs(session.client, client)
        self.assertFalse(hasattr(window, "api_key"))
        window.allow_close()
        window.close()
        session.shutdown_worker()
        app.processEvents()


class DeterministicTimer:
    created = []

    def __init__(self, seconds, callback, args=None, kwargs=None):
        self.seconds = seconds
        self.callback = callback
        self.args = args or ()
        self.kwargs = kwargs or {}
        self.cancelled = False
        self.daemon = False
        DeterministicTimer.created.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    def fire(self):
        self.callback(*self.args, **self.kwargs)


class MainLifecycleTests(unittest.TestCase):
    def setUp(self):
        DeterministicTimer.created = []

    def test_audio_stop_requested_during_start_waits_and_runs_on_worker(self):
        start_entered = threading.Event()
        release_start = threading.Event()
        stop_called = threading.Event()
        callback_finished = threading.Event()
        callback_thread_ids = []
        stop_thread_ids = []
        stop_thread_daemons = []

        class StopSignal:
            def set(self):
                stop_thread_ids.append(threading.get_ident())
                stop_thread_daemons.append(threading.current_thread().daemon)
                stop_called.set()

        def start_audio(audio, *_):
            audio.should_stop = StopSignal()
            start_entered.set()
            release_start.wait(1)

        with (
            patch.object(main.DefaultAudioInterface, "__init__", return_value=None),
            patch.object(main.DefaultAudioInterface, "start", new=start_audio),
        ):
            audio = main._SafeDefaultAudioInterface()
            starter = threading.Thread(target=audio.start, args=(Mock(),))
            starter.start()
            self.assertTrue(start_entered.wait(1))

            def request_stop():
                callback_thread_ids.append(threading.get_ident())
                audio.stop()
                callback_finished.set()

            callback = threading.Thread(target=request_stop)
            callback.start()
            self.assertTrue(callback_finished.wait(1))
            self.assertFalse(stop_called.is_set())

            release_start.set()
            self.assertTrue(stop_called.wait(1))
            starter.join(1)
            callback.join(1)

        self.assertFalse(starter.is_alive())
        self.assertFalse(callback.is_alive())
        self.assertEqual(len(stop_thread_ids), 1)
        self.assertEqual(stop_thread_daemons, [False])
        self.assertNotEqual(stop_thread_ids[0], callback_thread_ids[0])

    def test_failed_audio_start_automatically_cleans_partial_resources_once(self):
        resources_ready = threading.Event()
        release_start = threading.Event()
        warning_seen = threading.Event()
        calls = []
        start_errors = []
        start_error = RuntimeError("fallo secreto de arranque")

        class StopSignal:
            def set(self):
                calls.append("should_stop")

        class UnstartedOutputThread:
            ident = None

            def join(self):
                calls.append("join")

        class InputStream:
            def stop_stream(self):
                calls.append("in_stop")
                raise RuntimeError("detalle secreto del cleanup")

            def close(self):
                calls.append("in_close")

        class OutputStream:
            def close(self):
                calls.append("out_close")

        class PyAudio:
            def terminate(self):
                calls.append("terminate")

        def start_audio(audio, *_):
            audio.should_stop = StopSignal()
            audio.output_thread = UnstartedOutputThread()
            audio.in_stream = InputStream()
            audio.out_stream = OutputStream()
            audio.p = PyAudio()
            resources_ready.set()
            release_start.wait(1)
            raise start_error

        def call_start(audio):
            try:
                audio.start(Mock())
            except Exception as error:
                start_errors.append(error)

        def record_warning(message):
            calls.append(message)
            warning_seen.set()

        with (
            patch.object(main.DefaultAudioInterface, "__init__", return_value=None),
            patch.object(main.DefaultAudioInterface, "start", new=start_audio),
            patch("builtins.print", side_effect=record_warning),
            patch("threading.excepthook") as thread_error,
        ):
            audio = main._SafeDefaultAudioInterface()
            starter = threading.Thread(target=call_start, args=(audio,))
            starter.start()
            self.assertTrue(resources_ready.wait(1))

            self.assertFalse(warning_seen.is_set())
            release_start.set()

            starter.join(1)
            self.assertTrue(warning_seen.wait(1))

        self.assertFalse(starter.is_alive())
        self.assertEqual(len(start_errors), 1)
        self.assertIs(start_errors[0], start_error)
        self.assertEqual(
            calls,
            [
                "should_stop",
                "in_stop",
                "in_close",
                "out_close",
                "terminate",
                "ADVERTENCIA: no se pudo completar la limpieza de audio.",
            ],
        )
        thread_error.assert_not_called()

    def test_run_cli_reports_audio_start_failure_without_sensitive_details(self):
        secret_detail = "private audio startup detail"
        start_error = RuntimeError(secret_detail)
        messages = []
        created = {}

        class FailingConversation:
            def __init__(self, *args, **kwargs):
                self.audio = kwargs["audio_interface"]
                self.end_calls = 0
                created["conversation"] = self

            def start_session(self):
                self.thread = threading.Thread(target=self.audio.start, args=(Mock(),))
                self.thread.start()

            def wait_for_session_end(self):
                self.thread.join(1)
                if self.thread.is_alive():
                    raise AssertionError("audio startup thread did not finish")

            def end_session(self):
                self.end_calls += 1
                self.audio.stop()

        with (
            patch.dict("os.environ", {"AGENT_ID": "agent", "ELEVENLABS_API_KEY": "secret"}),
            patch("main.load_dotenv", return_value=False),
            patch("main.threading.Timer", DeterministicTimer),
            patch.object(main.DefaultAudioInterface, "__init__", return_value=None),
            patch.object(main.DefaultAudioInterface, "start", side_effect=start_error),
            patch("main.signal.signal"),
            patch("main.configure_elevenlabs_client"),
            patch("threading.excepthook") as thread_error,
            patch(
                "main.get_credit_status",
                side_effect=(CreditStatus(100, 1000), CreditStatus(100, 1000)),
            ),
            patch("builtins.print", side_effect=lambda message: messages.append(str(message))),
        ):
            try:
                result = main.run_cli(
                    client_factory=lambda api_key: object(),
                    conversation_factory=FailingConversation,
                )
            except RuntimeError:
                self.fail("run_cli propagated the audio startup failure")

        self.assertEqual(result, 1)
        self.assertIs(created["conversation"].audio.start_error, start_error)
        self.assertEqual(created["conversation"].end_calls, 1)
        self.assertTrue(any("no se pudo iniciar" in message.lower() for message in messages))
        self.assertFalse(any(secret_detail in message for message in messages))
        thread_error.assert_not_called()

    def test_concurrent_end_session_requests_finalize_once(self):
        class FakeConversation:
            def __init__(self):
                self.calls = 0
                self.started = threading.Event()
                self.release = threading.Event()

            def end_session(self):
                self.calls += 1
                self.started.set()
                self.release.wait(1)

        conversation = FakeConversation()
        main._guard_end_session(conversation)
        callers_ready = threading.Barrier(3)

        def request_end():
            callers_ready.wait()
            conversation.end_session()

        callers = [threading.Thread(target=request_end) for _ in range(2)]
        for caller in callers:
            caller.start()
        callers_ready.wait()

        self.assertTrue(conversation.started.wait(1))
        conversation.release.set()
        for caller in callers:
            caller.join(1)
        self.assertFalse(any(caller.is_alive() for caller in callers))
        self.assertEqual(conversation.calls, 1)

    def test_missing_settings_fail_before_client_creation(self):
        with patch.dict("os.environ", {}, clear=True):
            with patch("main.load_dotenv", return_value=False, create=True):
                with self.assertRaisesRegex(RuntimeError, "AGENT_ID"):
                    main.load_settings()

    def test_load_settings_uses_loader_before_reading_environment(self):
        def populate_environment():
            os.environ.update(AGENT_ID="agent", ELEVENLABS_API_KEY="secret")

        with patch.dict("os.environ", {}, clear=True):
            with patch("main.load_dotenv", create=True) as loader:
                loader.side_effect = populate_environment
                self.assertEqual(main.load_settings(), ("agent", "secret"))
        loader.assert_called_once_with()

    @patch("main.get_credit_status")
    @patch("main.can_start_session", return_value=False)
    def test_reserve_blocks_conversation(self, allowed, credits):
        client_factory = Mock()
        conversation_factory = Mock()
        with (
            patch.dict("os.environ", {"AGENT_ID": "agent", "ELEVENLABS_API_KEY": "secret"}),
            patch("main.load_dotenv", return_value=False),
            patch("builtins.print"),
        ):
            self.assertEqual(
                main.run_cli(
                    client_factory=client_factory,
                    conversation_factory=conversation_factory,
                ),
                2,
            )
        client_factory.assert_called_once_with(api_key="secret")
        conversation_factory.assert_not_called()

    def test_stale_idle_timer_does_not_expire_after_new_activity(self):
        expired = Mock()
        with patch("main.threading.Timer", DeterministicTimer):
            limiter = main.SessionLimiter(max_seconds=300, idle_seconds=30, on_expire=expired)
            limiter.note_activity()
            stale_timer = limiter.idle_timer
            limiter.note_activity()
            current_timer = limiter.idle_timer

            stale_timer.fire()
            expired.assert_not_called()
            current_timer.fire()

        expired.assert_called_once_with()

    def test_transcript_callback_replaces_idle_timer_and_updates_transcript(self):
        conversation = Mock()
        cleanup_finished = threading.Event()
        real_end_session = conversation.end_session
        real_end_session.side_effect = cleanup_finished.set
        callbacks = {}
        transcripts = Mock()

        def build_conversation(*args, **kwargs):
            callbacks.update(kwargs)
            return conversation

        def wait_for_session_end():
            callbacks["callback_user_transcript"]("primera")
            stale_timer = DeterministicTimer.created[-1]
            callbacks["callback_user_transcript"]("reciente")
            current_timer = DeterministicTimer.created[-1]
            self.assertTrue(stale_timer.cancelled)
            stale_timer.fire()
            real_end_session.assert_not_called()
            current_timer.fire()
            current_timer.fire()
            return "conversation"

        conversation.wait_for_session_end.side_effect = wait_for_session_end
        with (
            patch.dict("os.environ", {"AGENT_ID": "agent", "ELEVENLABS_API_KEY": "secret"}),
            patch("main.load_dotenv", return_value=False),
            patch("main.threading.Timer", DeterministicTimer),
            patch(
                "main._SafeDefaultAudioInterface",
                **{"return_value.start_error": None},
            ),
            patch("main.signal.signal"),
            patch("main.configure_elevenlabs_client"),
            patch("main.set_latest_user_transcript", transcripts),
            patch(
                "main.get_credit_status",
                side_effect=(CreditStatus(100, 1000), CreditStatus(130, 1000)),
            ),
            patch("builtins.print"),
        ):
            self.assertEqual(
                main.run_cli(client_factory=lambda api_key: object(), conversation_factory=build_conversation),
                0,
            )

        transcripts.assert_has_calls([call("primera"), call("reciente")])
        self.assertTrue(cleanup_finished.wait(1))
        real_end_session.assert_called_once_with()

    def test_signal_and_limit_expiration_end_conversation_once(self):
        callbacks = {}
        cleanup_finished = threading.Event()

        class FakeConversation:
            def __init__(self):
                self.end_calls = 0

            def start_session(self):
                pass

            def wait_for_session_end(self):
                callbacks["expire"]()
                callbacks["signal"](None, None)
                return "conversation"

            def end_session(self):
                self.end_calls += 1
                cleanup_finished.set()

        conversation = FakeConversation()

        class FakeLimiter:
            def __init__(self, max_seconds, idle_seconds, on_expire):
                callbacks["limits"] = (max_seconds, idle_seconds)
                callbacks["expire"] = on_expire

            def start(self):
                pass

            def note_activity(self):
                pass

            def cancel(self):
                pass

        def register_signal(signum, handler):
            callbacks["signal"] = handler

        with (
            patch.dict("os.environ", {"AGENT_ID": "agent", "ELEVENLABS_API_KEY": "secret"}),
            patch("main.load_dotenv", return_value=False),
            patch("main.SessionLimiter", FakeLimiter),
            patch(
                "main._SafeDefaultAudioInterface",
                **{"return_value.start_error": None},
            ),
            patch("main.signal.signal", side_effect=register_signal),
            patch("main.configure_elevenlabs_client"),
            patch(
                "main.get_credit_status",
                side_effect=(CreditStatus(100, 1000), CreditStatus(130, 1000)),
            ),
            patch("builtins.print"),
        ):
            self.assertEqual(
                main.run_cli(
                    client_factory=lambda api_key: object(),
                    conversation_factory=lambda *args, **kwargs: conversation,
                ),
                0,
            )

        self.assertTrue(cleanup_finished.is_set())
        self.assertEqual(conversation.end_calls, 1)
        self.assertEqual(callbacks["limits"], (300, 30))

    @patch("main.threading.Timer", DeterministicTimer)
    @patch("main._SafeDefaultAudioInterface")
    @patch("main.signal.signal")
    @patch(
        "main.get_credit_status",
        side_effect=(CreditStatus(100, 1000), CreditStatus(130, 1000)),
    )
    def test_credit_summary_is_printed_after_session_end(self, credits, signal_handler, audio):
        events = []
        audio.return_value.start_error = None

        class FakeConversation:
            def start_session(self):
                events.append("start")

            def wait_for_session_end(self):
                events.append("wait")
                return "conversation"

            def end_session(self):
                events.append("end")

        with (
            patch.dict("os.environ", {"AGENT_ID": "agent", "ELEVENLABS_API_KEY": "secret"}),
            patch("main.load_dotenv", return_value=False),
            patch("builtins.print", side_effect=lambda message: events.append(f"print:{message}")),
        ):
            self.assertEqual(
                main.run_cli(
                    client_factory=lambda api_key: object(),
                    conversation_factory=lambda *args, **kwargs: FakeConversation(),
                ),
                0,
            )

        self.assertEqual(events[:2], ["start", "wait"])
        self.assertFalse(any("Conversation ID" in event for event in events))
        self.assertEqual(credits.call_args_list, [call(force=True), call(force=True)])
        self.assertEqual(
            events,
            [
                "start",
                "wait",
                "print:Credito inicial: 900 de 1000 (90%).",
                "print:Credito final: 870 de 1000 (87%).",
                "print:Diferencia observada: 30 creditos.",
            ],
        )
