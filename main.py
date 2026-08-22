
import os
import signal
import threading

from dotenv import load_dotenv
from elevenlabs.client import ElevenLabs
from elevenlabs.conversational_ai.conversation import Conversation
from elevenlabs.conversational_ai.default_audio_interface import DefaultAudioInterface

from tools import (
    can_start_session,
    client_tools,
    configure_elevenlabs_client,
    get_credit_status,
    set_latest_user_transcript,
)


class _SafeDefaultAudioInterface(DefaultAudioInterface):
    CLEANUP_WARNING = "ADVERTENCIA: no se pudo completar la limpieza de audio."

    def __init__(self, on_start_failure=None) -> None:
        super().__init__()
        self._stop_lock = threading.Lock()
        self._start_finished = threading.Event()
        self._stop_requested = False
        self._stop_started = False
        self._on_start_failure = on_start_failure
        self.start_error = None

    def start(self, input_callback) -> None:
        start_error = None
        try:
            super().start(input_callback)
        except BaseException as error:
            self.start_error = error
            start_error = error
        finally:
            with self._stop_lock:
                self._start_finished.set()
                if start_error is not None:
                    self._stop_requested = True
                self._start_stop_worker()
        if start_error is not None:
            if self._on_start_failure is None:
                raise start_error
            self._on_start_failure()

    def stop(self) -> None:
        with self._stop_lock:
            self._stop_requested = True
            self._start_stop_worker()

    def _start_stop_worker(self) -> None:
        if not self._start_finished.is_set() or not self._stop_requested or self._stop_started:
            return
        self._stop_started = True
        worker = threading.Thread(target=self._cleanup)
        worker.daemon = False
        worker.start()

    def _cleanup(self) -> None:
        failed = False

        def attempt(resource_name: str, method_name: str) -> None:
            nonlocal failed
            resource = getattr(self, resource_name, None)
            if resource is None:
                return
            try:
                getattr(resource, method_name)()
            except Exception:
                failed = True

        attempt("should_stop", "set")
        output_thread = getattr(self, "output_thread", None)
        try:
            if (
                output_thread is not None
                and output_thread is not threading.current_thread()
                and output_thread.ident is not None
            ):
                output_thread.join()
        except Exception:
            failed = True
        attempt("in_stream", "stop_stream")
        attempt("in_stream", "close")
        attempt("out_stream", "close")
        attempt("p", "terminate")
        if failed:
            print(self.CLEANUP_WARNING)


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


if __name__ == "__main__":
    raise SystemExit(run_cli())
