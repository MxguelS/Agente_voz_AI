
import os
import signal
import sys
import threading

from dotenv import load_dotenv
from elevenlabs.client import ElevenLabs
from elevenlabs.conversational_ai.conversation import Conversation
from elevenlabs.conversational_ai.default_audio_interface import DefaultAudioInterface
from PyQt6.QtWidgets import QApplication

from agent_session import AgentSession, ControllableAudioInterface
from jarvis_window import JarvisWindow

from tools import (
    can_start_session,
    client_tools,
    configure_elevenlabs_client,
    get_credit_status,
    set_tool_observer,
    set_latest_user_transcript,
)


_SafeDefaultAudioInterface = ControllableAudioInterface


class SessionLimiter:
    def __init__(self, max_seconds: int, idle_seconds: int, on_expire) -> None:
        self.idle_seconds = idle_seconds
        self.on_expire = on_expire
        self.idle_timer = None
        self._idle_generation = 0
        self._expired = False
        self._lock = threading.Lock()
        self.session_timer = self._new_timer(max_seconds)

    def _new_timer(self, seconds: int, idle_generation: int | None = None) -> threading.Timer:
        callback = self._expire if idle_generation is None else lambda: self._expire(idle_generation)
        timer = threading.Timer(seconds, callback)
        timer.daemon = True
        return timer

    def _expire(self, idle_generation: int | None = None) -> None:
        with self._lock:
            if idle_generation is not None and idle_generation != self._idle_generation:
                return
            if self._expired:
                return
            self._expired = True
            self.session_timer.cancel()
            if self.idle_timer is not None:
                self.idle_timer.cancel()
        self.on_expire()

    def start(self) -> None:
        self.session_timer.start()
        self.note_activity()

    def note_activity(self) -> None:
        with self._lock:
            if self._expired:
                return
            if self.idle_timer is not None:
                self.idle_timer.cancel()
            self._idle_generation += 1
            self.idle_timer = self._new_timer(self.idle_seconds, self._idle_generation)
            self.idle_timer.start()

    def cancel(self) -> None:
        with self._lock:
            self._expired = True
            self._idle_generation += 1
            self.session_timer.cancel()
            if self.idle_timer is not None:
                self.idle_timer.cancel()


def load_settings() -> tuple[str, str]:
    load_dotenv()
    agent_id = os.getenv("AGENT_ID", "").strip()
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not agent_id:
        raise RuntimeError("Falta AGENT_ID.")
    if not api_key:
        raise RuntimeError("Falta ELEVENLABS_API_KEY.")
    return agent_id, api_key


def _credit_status(label: str):
    try:
        status = get_credit_status(force=True)
    except Exception:
        print(f"ADVERTENCIA: no se pudo consultar el credito {label}.")
        return None
    return status


def _guard_end_session(conversation) -> None:
    ended = False
    end_lock = threading.Lock()
    real_end_session = conversation.end_session

    def end_session() -> None:
        nonlocal ended
        with end_lock:
            if ended:
                return
            ended = True
        real_end_session()

    conversation.end_session = end_session


def run_cli(client_factory=ElevenLabs, conversation_factory=Conversation) -> int:
    agent_id, api_key = load_settings()
    elevenlabs = client_factory(api_key=api_key)
    configure_elevenlabs_client(elevenlabs)

    initial_credit = _credit_status("inicial")
    if initial_credit is not None:
        try:
            if not can_start_session(initial_credit):
                print("ADVERTENCIA: la reserva de credito impide iniciar la sesion.")
                return 2
        except Exception:
            print("ADVERTENCIA: no se pudo validar la reserva de credito.")

    conversation = None

    def end_session() -> None:
        active_conversation = conversation
        if active_conversation is not None:
            active_conversation.end_session()

    limiter = SessionLimiter(max_seconds=300, idle_seconds=30, on_expire=end_session)

    def on_transcript(text: str) -> None:
        set_latest_user_transcript(text)
        limiter.note_activity()
        print(f"User: {text}")

    audio_interface = _SafeDefaultAudioInterface(on_start_failure=end_session)
    conversation = conversation_factory(
        elevenlabs,
        agent_id,
        requires_auth=True,
        audio_interface=audio_interface,
        client_tools=client_tools,
        callback_agent_response=lambda response: print(f"Agent: {response}"),
        callback_agent_response_correction=lambda original, corrected: print(
            f"Agent: {original} -> {corrected}"
        ),
        callback_user_transcript=on_transcript,
    )
    _guard_end_session(conversation)

    signal.signal(signal.SIGINT, lambda *_: end_session())
    limiter.start()
    exit_code = 0
    try:
        try:
            conversation.start_session()
        except Exception:
            print("ERROR: no se pudo iniciar la sesion de audio.")
            exit_code = 1
        else:
            conversation.wait_for_session_end()
            if audio_interface.start_error is not None:
                print("ERROR: no se pudo iniciar la sesion de audio.")
                exit_code = 1
    finally:
        limiter.cancel()
        final_credit = _credit_status("final")
        if initial_credit is not None:
            print(
                f"Credito inicial: {initial_credit.remaining} de {initial_credit.limit} "
                f"({initial_credit.available_percent}%)."
            )
        if final_credit is not None:
            print(
                f"Credito final: {final_credit.remaining} de {final_credit.limit} "
                f"({final_credit.available_percent}%)."
            )
        if initial_credit is not None and final_credit is not None:
            print(f"Diferencia observada: {final_credit.used - initial_credit.used} creditos.")
    return exit_code


def create_application() -> tuple[QApplication, JarvisWindow, AgentSession]:
    agent_id, api_key = load_settings()
    application = QApplication.instance() or QApplication(sys.argv)
    application.setQuitOnLastWindowClosed(False)
    client = ElevenLabs(api_key=api_key)
    configure_elevenlabs_client(client)
    session = AgentSession(client, agent_id)
    window = JarvisWindow(reduced_motion=os.getenv("JARVIS_REDUCED_MOTION") == "1")

    window.start_requested.connect(session.start)
    window.mute_requested.connect(session.toggle_mute)
    window.expand_requested.connect(session.set_panel_expanded)
    window.confirm_requested.connect(session.confirm)
    window.cancel_requested.connect(session.cancel)
    window.stop_requested.connect(session.stop)
    window.exit_requested.connect(application.quit)
    session.state_changed.connect(window.apply_state)
    session.user_message.connect(lambda text: window.append_message("Tu", text))
    session.agent_message.connect(lambda text: window.append_message("Jarvis", text))
    session.credits_changed.connect(window.update_credits)
    session.telemetry_changed.connect(
        lambda metrics: window.update_telemetry(metrics.cpu, metrics.memory, metrics.volume)
    )
    session.tool_changed.connect(lambda label: window.append_message("Sistema", label))
    session.error_changed.connect(lambda message: window.append_message("Error", message))
    session.finished.connect(window.session_finished)
    set_tool_observer(session.handle_tool_event)

    application.aboutToQuit.connect(lambda: set_tool_observer(None))
    application.aboutToQuit.connect(session.shutdown_worker)
    session.refresh_status()
    return application, window, session


def run_gui() -> int:
    application, window, _session = create_application()
    window.show()
    return application.exec()


if __name__ == "__main__":
    raise SystemExit(run_gui())
